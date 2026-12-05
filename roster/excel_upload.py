"""Upload a unit schedule from any Excel layout.

The layout is ignored. For each row that carries an employee ID, the dates come from
the nearest date row above it (real dates, or day numbers counting up like 16 17 … 15),
and every cell under a date is that person's code for that day. The roster becomes a
copy of the file for everyone found: codes are written, empty cells clear the day.
People not on the roster yet are added.
"""
import datetime as dt

from django.db import transaction
from openpyxl import load_workbook

from .importer import LevelTracker, _is_header
from .models import (
    DEFAULT_TARGET_HOURS, Assignment, Employee, Level, RosterLine, Section,
)
from .services import code_map

MIN_DATE_CELLS = 7


class UploadError(ValueError):
    pass


def _as_date(v):
    if isinstance(v, dt.datetime):
        return v.date()
    return v if isinstance(v, dt.date) else None


def _int(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)) and float(v).is_integer():
        return int(v)
    if isinstance(v, str) and v.strip().isdigit():
        return int(v.strip())
    return None


def date_columns(row, period):
    """{col: date} if this row is a date header, else None."""
    days = {d.day: d for d in period.days}  # a period is at most 31 days, so day numbers are unique
    by_date, by_day = {}, {}
    for c, v in enumerate(row):
        d = _as_date(v)
        if d and period.start_date <= d <= period.end_date:
            by_date[c] = d
        n = _int(v)
        if n is not None and 1 <= n <= 31 and n in days:
            by_day[c] = n
    if len(by_date) >= MIN_DATE_CELLS:
        return by_date
    if len(by_day) >= MIN_DATE_CELLS:
        seq = list(by_day.values())
        steps = sum(1 for a, b in zip(seq, seq[1:]) if b == a + 1 or (b == 1 and a >= 28))
        if steps >= 0.8 * (len(seq) - 1):  # counting up, so a row of totals (1, 2, 1 …) is not a header
            return {c: days[n] for c, n in by_day.items()}
    return None


def parse_sheet(ws, period, codes, known_ids=frozenset()):
    """[{staff_no, name, level_hint, cells: {date: code or ''}}] plus skipped codes."""
    people, skipped = {}, {}
    header, tracker, idx = None, LevelTracker(), 0
    for row in ws.iter_rows(values_only=True):
        cols = date_columns(row, period)
        if cols:
            header = cols
            continue
        if not header:
            continue
        first = min(header)
        left = row[:first]
        nums = [n for n in map(_int, left) if n is not None]
        # the ID is the largest number before the dates (row counters are smaller);
        # a small one only counts if it is a known employee ID
        staff_no = max(nums) if nums else None
        if staff_no is not None and staff_no < 100 and staff_no not in known_ids:
            staff_no = None
        if staff_no is None:
            text = next((v.strip() for v in left if isinstance(v, str) and v.strip()), "")
            if text and _is_header(text) and not text.lower().startswith(("total", "grand")):
                idx += 1
                tracker.see(idx, text)
            continue
        name = next((v.strip() for v in left if isinstance(v, str) and v.strip() and not v.strip().isdigit()), "")
        cells = {}
        for c, d in header.items():
            v = row[c] if c < len(row) else None
            n = _int(v)
            code = str(n) if n is not None else (v.strip().upper() if isinstance(v, str) else "")
            if code and code not in codes:
                skipped[code] = skipped.get(code, 0) + 1
                continue  # not a shift code (a note, a name): leave that day as it is
            cells[d] = code
        p = people.setdefault(staff_no, {"staff_no": staff_no, "name": name, "cells": {},
                                         "level": tracker.level() if idx else None})
        p["cells"].update(cells)
    return list(people.values()), skipped


def pick_sheet(wb, unit, sheet_name=""):
    names = wb.sheetnames
    if sheet_name:
        match = [n for n in names if n.strip().lower() == sheet_name.strip().lower()]
        if not match:
            raise UploadError(f"No sheet called “{sheet_name}”. Sheets: {', '.join(names)}")
        return wb[match[0]]
    for key in (unit.code, unit.name):
        match = [n for n in names if n.strip().lower() == key.strip().lower()]
        if match:
            return wb[match[0]]
    if len(names) == 1:
        return wb[names[0]]
    raise UploadError(f"The file has several sheets ({', '.join(names)}). Type the sheet name to use.")


@transaction.atomic
def upload_roster(roster, fileobj, sheet_name="", user=None):
    try:
        wb = load_workbook(fileobj, read_only=True, data_only=True)
    except Exception:
        raise UploadError("This is not an Excel .xlsx file (old .xls files: open in Excel and Save As .xlsx).")
    ws = pick_sheet(wb, roster.unit, sheet_name)
    org = roster.unit.org
    cmap = code_map(org)
    known = set(Employee.objects.filter(org=org, staff_no__isnull=False).values_list("staff_no", flat=True))
    people, skipped = parse_sheet(ws, roster.period, cmap, known)
    wb.close()
    if not people:
        raise UploadError(f"No employee IDs with a date row above them were found on sheet “{ws.title}”.")

    report = {"sheet": ws.title, "people": len(people), "added": [], "written": 0, "cleared": 0,
              "skipped_codes": skipped}
    lines = {l.employee.staff_no: l for l in roster.lines.select_related("employee") if l.employee}
    sections = list(roster.unit.sections.all())
    for p in people:
        line = lines.get(p["staff_no"])
        if not line:
            emp = Employee.objects.filter(org=org, staff_no=p["staff_no"]).first() or \
                Employee.objects.create(org=org, staff_no=p["staff_no"], name_en=p["name"])
            level = p["level"] or Level.STAFF_NURSE
            section = next((s for s in sections if s.level == level), None) or \
                next((s for s in sections if s.level == Level.STAFF_NURSE), None)
            if not section:
                section = Section.objects.create(unit=roster.unit, title="Staff Nurses", level=Level.STAFF_NURSE,
                                                 sort_order=len(sections))
                sections.append(section)
            line = RosterLine.objects.create(roster=roster, section=section, employee=emp,
                                             sort_order=roster.lines.filter(section=section).count() + 1,
                                             target_hours=DEFAULT_TARGET_HOURS.get(section.level, 204))
            lines[p["staff_no"]] = line
            report["added"].append(f"{emp.display_name} ({p['staff_no']})")
        dates = list(p["cells"])
        report["cleared"] += Assignment.objects.filter(
            line=line, date__in=[d for d in dates if not p["cells"][d]]).delete()[0]
        Assignment.objects.filter(line=line, date__in=[d for d in dates if p["cells"][d]]).delete()
        new = [Assignment(line=line, date=d, code=c, source="manual", locked=True)
               for d, c in p["cells"].items() if c]
        Assignment.objects.bulk_create(new)
        report["written"] += len(new)
    return report
