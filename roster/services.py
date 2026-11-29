"""Business rules: the same calculations the workbook did with formulas, in one place."""
import datetime as dt
from collections import defaultdict
from decimal import Decimal

from django.db import transaction

from .models import (
    NURSE_LEVELS, Assignment, Level, ManpowerRequirement, Period, RosterLine,
    ShiftCode, Unit, UnitRoster,
)

# code, label, shift_units, hours, is_day, is_night, is_absence, color
DEFAULT_SHIFT_CODES = [
    ("D", "Day shift (12 h)", 1, 12, True, False, False, "#fff4c2"),
    ("N", "Night shift (12 h)", 1, 12, False, True, False, "#cfe0ff"),
    ("DN", "Day + night (24 h)", 2, 24, True, True, False, "#d9c8ff"),
    ("M", "Morning shift (9 h)", 1, 9, True, False, False, "#ffe3c2"),
    ("10", "10-hour day shift", 1, 10, True, False, False, "#fde7a8"),
    ("OT", "Overtime shift (12 h)", 1, 12, True, False, False, "#ffc9c9"),
    ("PH", "Public holiday", 0, 8, False, False, True, "#c8f0d4"),
    ("AL", "Annual leave", 0, 8, False, False, True, "#a8e6be"),
    ("SL", "Sick leave", 0, 0, False, False, True, "#f7d1e3"),
    ("ML", "Maternity leave", 0, 0, False, False, True, "#f1c4f5"),
    ("UL", "Unpaid leave", 0, 0, False, False, True, "#e3e3e3"),
    ("R", "Rest / off", 0, 0, False, False, True, "#eef1f4"),
    ("RESIGN", "Resigned", 0, 0, False, False, True, "#9aa3ad"),
]

STANDARD_HOURS_PER_SHIFT = Decimal(12)  # used to express the hour balance in shifts (workbook "OT" column)


def ensure_shift_codes(org):
    for i, (code, label, units, credit, day, night, absence, color) in enumerate(DEFAULT_SHIFT_CODES):
        ShiftCode.objects.get_or_create(
            org=org, code=code,
            defaults=dict(label=label, shift_units=units, hours=credit, is_day=day,
                          is_night=night, is_absence=absence, color=color, sort_order=i),
        )


def code_map(org):
    return {c.code: c for c in ShiftCode.objects.filter(org=org)}


def tag_for(level):
    return {Level.HEAD_NURSE: "HN", Level.CHARGE_NURSE: "CN", Level.INTERN: "Int."}.get(level, "")


# --------------------------------------------------------------------------- periods

def period_bounds(org, any_date):
    """Return (start, end) of the cycle containing any_date."""
    d = max(1, min(org.cycle_start_day, 28))
    if any_date.day >= d:
        start = any_date.replace(day=d)
    else:
        start = (any_date.replace(day=1) - dt.timedelta(days=1)).replace(day=d)
    nxt_month = (start.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
    end = nxt_month.replace(day=d) - dt.timedelta(days=1)
    return start, end


def period_for_date(org, date):
    return Period.objects.filter(org=org, start_date__lte=date, end_date__gte=date).first()


@transaction.atomic
def create_next_period(org, copy_from=None):
    """Create the next roster cycle and copy every unit's staff list (no shifts) from copy_from."""
    last = copy_from or Period.objects.filter(org=org).order_by("-start_date").first()
    if last:
        start, end = period_bounds(org, last.end_date + dt.timedelta(days=1))
    else:
        start, end = period_bounds(org, dt.date.today())
    period, created = Period.objects.get_or_create(
        org=org, start_date=start, defaults={"end_date": end, "label": f"{end:%B %Y}"})
    for unit in Unit.objects.filter(org=org, active=True):
        roster, _ = UnitRoster.objects.get_or_create(period=period, unit=unit)
        if last and not roster.lines.exists():
            src = UnitRoster.objects.filter(period=last, unit=unit).first()
            if src:
                RosterLine.objects.bulk_create([
                    RosterLine(roster=roster, section=l.section, employee=l.employee,
                               name_override=l.name_override, sort_order=l.sort_order,
                               target_hours=l.target_hours)
                    for l in src.lines.all()
                ])
    if created:
        from .workflows import apply_approved_leave_to_period
        apply_approved_leave_to_period(period)
    return period, created


# --------------------------------------------------------------------------- roster grid

def line_stats(codes_by_date, line, cmap):
    """Totals shown at the right of each roster row (workbook columns AI…AU)."""
    shifts = Decimal(0)
    hours = Decimal(0)
    counts = defaultdict(int)
    for code in codes_by_date.values():
        sc = cmap.get(code)
        counts[code] += 1
        if sc:
            shifts += sc.shift_units
            hours += sc.hours
    balance = hours - line.target_hours
    return {
        "shifts": float(shifts),
        "hours": float(hours),
        "balance": float(balance),
        "balance_shifts": float(round(balance / STANDARD_HOURS_PER_SHIFT, 2)),
        "counts": dict(counts),
    }


def roster_grid(roster):
    """Everything the grid page needs, as plain data (also used for Excel export)."""
    period = roster.period
    days = period.days
    cmap = code_map(roster.unit.org)
    lines = list(roster.lines.select_related("section", "employee"))
    assigns = defaultdict(dict)
    locked = defaultdict(set)
    for a in Assignment.objects.filter(line__roster=roster):
        assigns[a.line_id][a.date.isoformat()] = a.code
        if a.locked:
            locked[a.line_id].add(a.date.isoformat())

    sections = []
    by_section = {}
    for sec in roster.unit.sections.all():
        by_section[sec.id] = {"section": sec, "lines": []}
        sections.append(by_section[sec.id])
    for line in lines:
        cells = assigns.get(line.id, {})
        by_section[line.section_id]["lines"].append({
            "line": line,
            "id": line.id,
            "name": line.name,
            "staff_no": line.employee.staff_no if line.employee else None,
            "cells": cells,
            "locked": locked.get(line.id, set()),
            "stats": line_stats(cells, line, cmap),
        })
    for s in sections:
        s["day_totals"] = [sum(1 for l in s["lines"] if (c := cmap.get(l["cells"].get(d.isoformat()))) and c.is_day)
                           for d in days]
        s["night_totals"] = [sum(1 for l in s["lines"] if (c := cmap.get(l["cells"].get(d.isoformat()))) and c.is_night)
                             for d in days]
    return {"days": days, "sections": sections, "codes": cmap}


def set_cell(line, date, code, cmap, source="manual", locked=None):
    """Write one cell. Empty code clears it. Returns the normalised code.

    Hand-entered and request cells are locked by default so the scheduler keeps them."""
    code = (code or "").strip().upper()
    if code and code not in cmap:
        raise ValueError(f"Unknown shift code '{code}'")
    if not (line.roster.period.start_date <= date <= line.roster.period.end_date):
        raise ValueError("Date is outside the roster period")
    if locked is None:
        locked = source in ("manual", "request")
    if code:
        Assignment.objects.update_or_create(line=line, date=date,
                                            defaults={"code": code, "source": source, "locked": locked})
    else:
        Assignment.objects.filter(line=line, date=date).delete()
    return code


def period_warnings(period):
    """Problems the workbook flagged with red highlighting, plus cross-unit clashes."""
    warnings = []
    lines = RosterLine.objects.filter(roster__period=period, employee__isnull=False).select_related(
        "employee", "roster__unit")
    by_emp = defaultdict(list)
    for l in lines:
        by_emp[l.employee_id].append(l)
    cmap = code_map(period.org)
    for emp_lines in by_emp.values():
        if len(emp_lines) < 2:
            continue
        units = ", ".join(sorted({l.roster.unit.code for l in emp_lines}))
        emp = emp_lines[0].employee
        dates = defaultdict(list)
        for a in Assignment.objects.filter(line__in=emp_lines):
            sc = cmap.get(a.code)
            if sc and (sc.is_day or sc.is_night):
                dates[a.date].append(a.line.roster.unit.code)
        clashes = sorted(d for d, u in dates.items() if len(u) > 1)
        if clashes:
            warnings.append(f"{emp} ({emp.staff_no}) is on duty in two places on "
                            f"{', '.join(d.strftime('%d %b') for d in clashes[:5])}"
                            f"{'…' if len(clashes) > 5 else ''} ({units})")
        else:
            warnings.append(f"{emp} ({emp.staff_no}) is listed more than once ({units})")
    return warnings


# --------------------------------------------------------------------------- daily reports

def on_duty(org, date):
    """Everyone with a working code on `date`, with the context reports need."""
    period = period_for_date(org, date)
    if not period:
        return None, []
    cmap = code_map(org)
    rows = []
    qs = (Assignment.objects.filter(date=date, line__roster__period=period)
          .select_related("line__section", "line__employee", "line__roster__unit"))
    for a in qs:
        sc = cmap.get(a.code)
        if not sc or not (sc.is_day or sc.is_night):
            continue
        line = a.line
        unit = line.roster.unit
        level = line.section.level
        rows.append({
            "unit": unit, "line": line, "name": line.name, "level": level, "tag": tag_for(level),
            "section": line.section, "code": a.code, "day": sc.is_day, "night": sc.is_night,
            "staff_no": line.employee.staff_no if line.employee else None,
            "is_nurse": level in NURSE_LEVELS or level in (Level.INTERN, Level.SUPERVISOR),
        })
    rows.sort(key=lambda r: (r["unit"].sort_order, r["section"].sort_order, r["line"].sort_order))
    return period, rows


GENERIC_SECTION_WORDS = ("staff nurse", "charge", "head nurse", "nurse aid")


def _group(rows):
    """Split a column into the plain list and titled sub-groups (Interns, Tech., Scrub …)."""
    plain, groups = [], {}
    for r in rows:
        title = r["section"].title
        if r["level"] == Level.INTERN:
            groups.setdefault("Interns", []).append(r)
        elif r["level"] == Level.OTHER or not any(w in title.lower() for w in GENERIC_SECTION_WORDS):
            if r["level"] in (Level.HEAD_NURSE, Level.CHARGE_NURSE):
                plain.append(r)
            else:
                groups.setdefault(title, []).append(r)
        else:
            plain.append(r)
    return {"plain": plain, "groups": list(groups.items()), "count": len(rows)}


def daily_allocation(org, date):
    period, rows = on_duty(org, date)
    units = list(Unit.objects.filter(org=org, active=True, include_in_reports=True, is_supervisor_unit=False))
    table = []
    for u in units:
        ur = [r for r in rows if r["unit"].id == u.id]
        cell = {}
        for shift in ("day", "night"):
            sr = [r for r in ur if r[shift]]
            cell[shift] = {
                "nurses": _group([r for r in sr if r["is_nurse"]]),
                "aids": _group([r for r in sr if not r["is_nurse"]]),
                "summary": {
                    "HN": sum(1 for r in sr if r["level"] == Level.HEAD_NURSE),
                    "CN": sum(1 for r in sr if r["level"] == Level.CHARGE_NURSE),
                    "SN": sum(1 for r in sr if r["level"] == Level.STAFF_NURSE),
                    "INT": sum(1 for r in sr if r["level"] == Level.INTERN),
                    "NA": sum(1 for r in sr if r["level"] in (Level.NURSE_AID, Level.OTHER)),
                },
            }
        for c in cell.values():
            c["cols"] = [c["nurses"], c["aids"]]
        table.append({"unit": u, **cell, "shifts": [cell["day"], cell["night"]]})
    sup = {"day": [], "night": []}
    for r in rows:
        if r["unit"].is_supervisor_unit:
            if r["day"]:
                sup["day"].append(r["name"])
            if r["night"]:
                sup["night"].append(r["name"])

    def total(shift, nurse):
        return sum(1 for r in rows if r[shift] and not r["unit"].is_supervisor_unit
                   and r["unit"].include_in_reports and r["is_nurse"] == nurse
                   and r["level"] not in (Level.HEAD_NURSE, Level.INTERN))
    totals = {s: {"nurses": total(s, True), "aids": total(s, False)} for s in ("day", "night")}
    for s in totals.values():
        s["all"] = s["nurses"] + s["aids"]
    return {"period": period, "table": table, "supervisors": sup, "totals": totals}


def meals_list(org, date):
    period, rows = on_duty(org, date)
    out = []
    for r in rows:
        if r["level"] == Level.HEAD_NURSE or not (r["unit"].include_in_reports or r["unit"].is_supervisor_unit):
            continue
        duty = "DN" if (r["day"] and r["night"]) else ("D" if r["day"] else "N")
        out.append({**r, "duty": duty})
    out.sort(key=lambda r: (r["unit"].sort_order, 0 if r["is_nurse"] else 1))

    def cnt(nurse, shift):
        return sum(1 for r in out if r["is_nurse"] == nurse and r[shift])
    totals = {
        "nurse": {"day": cnt(True, "day"), "night": cnt(True, "night")},
        "aid": {"day": cnt(False, "day"), "night": cnt(False, "night")},
    }
    totals["all"] = {k: totals["nurse"][k] + totals["aid"][k] for k in ("day", "night")}
    return {"period": period, "rows": out, "totals": totals}


MANPOWER_LEVELS = [Level.HEAD_NURSE, Level.CHARGE_NURSE, Level.STAFF_NURSE, Level.INTERN, Level.NURSE_AID]


def manpower(org, period):
    req = {(m.unit_id, m.level): m.required for m in ManpowerRequirement.objects.filter(unit__org=org)}
    counts = defaultdict(int)
    if period:
        for l in RosterLine.objects.filter(roster__period=period).select_related("section"):
            lvl = Level.NURSE_AID if l.section.level == Level.OTHER else l.section.level
            counts[(l.roster.unit_id, lvl)] += 1
    rows = []
    for u in Unit.objects.filter(org=org, active=True, include_in_reports=True, is_supervisor_unit=False):
        levels = []
        for lvl in MANPOWER_LEVELS:
            cur = counts[(u.id, lvl)]
            r = req.get((u.id, lvl), 0)
            levels.append({"level": lvl, "label": Level(lvl).label, "current": cur, "required": r,
                           "variance": cur - r})
        rows.append({"unit": u, "levels": levels, "current": sum(x["current"] for x in levels),
                     "required": sum(x["required"] for x in levels)})
    for r in rows:
        r["variance"] = r["current"] - r["required"]
    return rows


def org_chart(org, period):
    """Directory: DON → supervisors / unit heads → staff; interns report to Education."""
    units = []
    if period:
        for roster in UnitRoster.objects.filter(period=period, unit__active=True).select_related("unit"):
            lines = list(roster.lines.select_related("section", "employee"))
            heads = [l for l in lines if l.section.level in (Level.HEAD_NURSE, Level.SUPERVISOR)]
            units.append({
                "unit": roster.unit,
                "heads": heads,
                "staff": [l for l in lines if l.section.level not in (Level.HEAD_NURSE, Level.SUPERVISOR,
                                                                         Level.INTERN)],
                "interns": [l for l in lines if l.section.level == Level.INTERN],
            })
    return units
