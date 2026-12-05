"""One-off migration of the existing Excel workbook into the database.

Reads:  Data (employees + unit sheet map + selected month), every unit roster tab,
        Department Manpower (required numbers).
Run:    python manage.py import_workbook path/to/file.xlsx --org "My Hospital"
"""
import datetime as dt
import re
from collections import Counter, defaultdict

from django.db import transaction
from openpyxl import load_workbook

from . import services
from .models import (
    DEFAULT_TARGET_HOURS, NURSE_LEVELS, Assignment, Employee, Level, ManpowerRequirement,
    Organization, Period, RosterLine, Section, Unit, UnitRoster,
)

HEADER_WORDS = ("nurse", "aid", "intern", "tech", "porter", "cssd", "admin", "assistant", "imcu",
                "special", "scrub", "anesthesia", "head", "charge", "staff", "supervisor")
MANPOWER_LEVEL = {
    "Head Nurse (HN)": Level.HEAD_NURSE, "Charge Nurse (CN)": Level.CHARGE_NURSE,
    "Staff Nurse": Level.STAFF_NURSE, "Internship (Int.)": Level.INTERN, "Nurse Aid": Level.NURSE_AID,
}
TARGET_RE = re.compile(r"-\s*(\d+(?:\.\d+)?)\)\s*$")


def _as_date(v):
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    return None


def _is_header(text):
    t = text.lower()
    return any(w in t for w in HEADER_WORDS)


class LevelTracker:
    """Reproduces the workbook rule: a row's level comes from the most recent section headers."""

    def __init__(self):
        self.last = defaultdict(lambda: -1)

    def see(self, idx, title):
        t = title.lower()
        hit = False
        for key, words in (("INT", ("intern",)), ("HN", ("head nurse",)), ("CN", ("charge",)),
                           ("NA", ("aid",))):
            if any(w in t for w in words):
                self.last[key] = idx
                hit = True
        if not hit and ("staff" in t or "nurse" in t):
            self.last["SN"] = idx
            hit = True
        if not hit:
            # An unrecognised title (e.g. "IMCU") inside the nurses block stays a nurse section;
            # elsewhere (e.g. "Tech." / "Porter" after aids or interns) it is "other staff".
            self.last["SN" if self.level() in NURSE_LEVELS else "OTH"] = idx

    def level(self):
        L = self.last
        if L["INT"] >= 0 and L["INT"] > max(L["HN"], L["CN"], L["NA"], L["OTH"]):
            return Level.INTERN
        best = max(("HN", "CN", "SN", "NA", "OTH"), key=lambda k: L[k])
        if L[best] < 0:
            return Level.STAFF_NURSE
        return {"HN": Level.HEAD_NURSE, "CN": Level.CHARGE_NURSE, "SN": Level.STAFF_NURSE,
                "NA": Level.NURSE_AID, "OTH": Level.OTHER}[best]


@transaction.atomic
def import_workbook(path, org_name, org_slug, replace=False, log=print):
    log(f"Reading {path} (formulas) …")
    wf = load_workbook(path)
    log("Reading cached values …")
    wv = load_workbook(path, data_only=True)

    org, _ = Organization.objects.get_or_create(slug=org_slug, defaults={"name": org_name})
    services.ensure_shift_codes(org)
    cmap = services.code_map(org)
    report = Counter()
    skipped_codes = Counter()

    # ---- employees
    data = wv["Data"]
    emp_by_no = {e.staff_no: e for e in Employee.objects.filter(org=org, staff_no__isnull=False)}
    new = []
    for r in range(2, data.max_row + 1):
        no = data.cell(r, 1).value
        if not isinstance(no, (int, float)):
            continue
        no = int(no)
        vals = dict(name_ar=(data.cell(r, 2).value or "").strip(), job_title=(data.cell(r, 3).value or "").strip(),
                    department=(data.cell(r, 5).value or "").strip())
        if no in emp_by_no:
            e = emp_by_no[no]
            for k, v in vals.items():
                setattr(e, k, v)
            e.save()
        else:
            e = Employee(org=org, staff_no=no, **vals)
            new.append(e)
            emp_by_no[no] = e
    Employee.objects.bulk_create(new)
    report["employees"] = len(emp_by_no)

    # ---- period
    month = _as_date(data["I48"].value) or dt.date.today()
    start, end = services.period_bounds(org, month.replace(day=org.cycle_start_day))
    period, _ = Period.objects.get_or_create(org=org, start_date=start,
                                             defaults={"end_date": end, "label": f"{end:%B %Y}"})
    log(f"Period: {period} ({start} → {period.end_date})")

    # ---- unit map
    unit_rows = []
    for r in range(5, 45):
        sheet = data.cell(r, 8).value
        if sheet and sheet in wv.sheetnames:
            unit_rows.append((sheet, data.cell(r, 9).value, str(data.cell(r, 11).value or "").lower() == "yes"))

    for order, (sheet, alloc, include) in enumerate(unit_rows):
        ws, wsf = wv[sheet], wf[sheet]
        display = str(ws["J1"].value or sheet).strip()
        is_sup = "supervisor" in sheet.lower()
        unit, _ = Unit.objects.update_or_create(org=org, code=sheet, defaults=dict(
            name=display, sort_order=order, is_supervisor_unit=is_sup,
            include_in_reports=include and (bool(alloc) or is_sup)))
        roster, _ = UnitRoster.objects.get_or_create(period=period, unit=unit)
        if roster.lines.exists():
            if not replace:
                log(f"  {sheet}: already imported, skipped (use --replace to re-import)")
                continue
            roster.lines.all().delete()

        date_cols = {}
        for c in range(4, ws.max_column + 1):
            d = _as_date(ws.cell(3, c).value)
            if d:
                date_cols[c] = d
            elif date_cols:
                break
        first_stat_col = max(date_cols) + 1

        tracker = LevelTracker()
        sections = {}
        current = None
        pending = []  # (section_key, line kwargs, codes)
        idx = 0
        for r in range(5, ws.max_row + 1):
            a, b, c = ws.cell(r, 1).value, ws.cell(r, 2).value, ws.cell(r, 3).value
            b = b.strip() if isinstance(b, str) else b
            if (isinstance(a, str) and a.strip().lower().startswith(("total", "grand"))) or \
               (isinstance(b, str) and b.lower().startswith(("total", "grand"))):
                continue
            codes = {}
            for col, d in date_cols.items():
                v = ws.cell(r, col).value
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    v = str(int(v)) if float(v).is_integer() else str(v)
                if isinstance(v, str) and v.strip():
                    code = v.strip().upper()
                    if code in cmap:
                        codes[d] = code
                    elif "sign" not in code.lower():
                        skipped_codes[code] += 1
            staff_no = int(c) if isinstance(c, (int, float)) and c else None
            if staff_no is None and isinstance(b, str) and b and not codes and _is_header(b):
                idx += 1
                tracker.see(idx, b)
                level = Level.SUPERVISOR if is_sup else tracker.level()
                current = (b, level)
                continue
            if staff_no is None and not (isinstance(b, str) and b):
                continue
            if current is None:
                current = ("Nursing Supervisors" if is_sup else "Staff",
                           Level.SUPERVISOR if is_sup else Level.STAFF_NURSE)
            formula = wsf.cell(r, first_stat_col + 5).value
            m = TARGET_RE.search(formula) if isinstance(formula, str) else None
            pending.append((current, dict(staff_no=staff_no, name=b if isinstance(b, str) else "",
                                          target_hours=float(m.group(1)) if m else None), codes))

        # Sections with an unrecognised title (e.g. "IMCU") become nurse sections when their
        # members are nurses by job title, as the workbook did.
        jobs = defaultdict(list)
        for key, kw, _ in pending:
            e = emp_by_no.get(kw["staff_no"])
            jobs[key].append(e.job_title if e else "")
        for n, key in enumerate(dict.fromkeys(k for k, _, _ in pending)):
            title, level = key
            if level == Level.OTHER and any(("تمريض" in j or "ممرض" in j) for j in jobs[key]):
                level = Level.STAFF_NURSE
            sec, _ = Section.objects.get_or_create(unit=unit, title=title, level=level,
                                                   defaults={"sort_order": n})
            sections[key] = sec

        lines, assigns = [], []
        for n, (key, kw, codes) in enumerate(pending):
            sec = sections[key]
            emp = emp_by_no.get(kw["staff_no"]) if kw["staff_no"] else None
            if kw["staff_no"] and not emp:
                emp = Employee.objects.create(org=org, staff_no=kw["staff_no"], name_en=kw["name"])
                emp_by_no[kw["staff_no"]] = emp
            if emp and kw["name"] and not emp.name_en:
                emp.name_en = kw["name"]
                emp.save(update_fields=["name_en"])
            line = RosterLine(roster=roster, section=sec, employee=emp,
                              name_override="" if emp else kw["name"], sort_order=n,
                              target_hours=kw["target_hours"] or DEFAULT_TARGET_HOURS.get(sec.level, 204))
            lines.append((line, codes))
        RosterLine.objects.bulk_create([l for l, _ in lines])
        for line, codes in lines:
            for d, code in codes.items():
                if period.start_date <= d <= period.end_date:
                    assigns.append(Assignment(line=line, date=d, code=code, source="import"))
                else:
                    report["cells outside period (ignored)"] += 1
        Assignment.objects.bulk_create(assigns)
        report["roster rows"] += len(lines)
        report["shift cells"] += len(assigns)
        log(f"  {sheet}: {len(lines)} rows, {len(assigns)} shifts, {len(sections)} sections")

    # ---- manpower
    if "Department Manpower" in wv.sheetnames:
        mp = wv["Department Manpower"]
        units = {u.name.lower(): u for u in Unit.objects.filter(org=org)}
        units.update({u.code.lower(): u for u in Unit.objects.filter(org=org)})
        for r in range(5, mp.max_row + 1):
            dept, lvl, req = mp.cell(r, 1).value, mp.cell(r, 2).value, mp.cell(r, 4).value
            unit = units.get(str(dept or "").strip().lower())
            if unit and lvl in MANPOWER_LEVEL and isinstance(req, (int, float)):
                ManpowerRequirement.objects.update_or_create(
                    unit=unit, level=MANPOWER_LEVEL[lvl], defaults={"required": int(req)})
                report["manpower targets"] += 1

    # ---- scheduler settings & coverage minimums learned from the imported rosters
    from .coverage import get_rules, suggest_minimums
    from .models import CoverageRule, SchedulingRules
    order = [c for c, *_ in services.DEFAULT_SHIFT_CODES]
    for roster in UnitRoster.objects.filter(period=period).select_related("unit"):
        used = Counter(a.code for a in Assignment.objects.filter(
            line__roster=roster).exclude(line__section__level=Level.HEAD_NURSE))
        working = [c for c in order if used.get(c) and (cmap[c].is_day or cmap[c].is_night) and c not in ("M", "OT")]
        # first import only: a re-import must not undo rules and minimums the head nurses set
        if not SchedulingRules.objects.filter(unit=roster.unit).exists():
            rules = get_rules(roster.unit)
            if working:
                rules.allowed_codes = ",".join(working)
                rules.save()
        if not CoverageRule.objects.filter(unit=roster.unit).exists():
            suggest_minimums(roster, save=True)

    for k, v in report.items():
        log(f"{k}: {v}")
    if skipped_codes:
        log("Cell values that are not shift codes were skipped: " +
            ", ".join(f"{k!r}×{v}" for k, v in skipped_codes.most_common()))
    return org, period, report
