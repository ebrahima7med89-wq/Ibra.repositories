"""Absence and attendance reporting."""
import datetime as dt
from collections import Counter, defaultdict

from .models import Assignment, Attendance, AttendanceStatus, UNPLANNED_ABSENCE
from .services import code_map

PLANNED_CODES = ["AL", "PH", "SL", "ML", "UL"]


def absence_report(org, units, start, end):
    cmap = code_map(org)
    unit_ids = [u.id for u in units]
    assigns = (Assignment.objects.filter(line__roster__unit_id__in=unit_ids, date__gte=start, date__lte=end)
               .select_related("line__roster__unit", "line__employee"))
    scheduled = Counter()            # (unit_id, shift) -> shifts scheduled
    planned = Counter()              # (unit_id, code)
    person = defaultdict(Counter)    # line key -> counters
    names = {}
    for a in assigns:
        u = a.line.roster.unit_id
        key = (a.line.employee_id or f"n{a.line_id}")
        names[key] = (a.line.name, a.line.roster.unit.name)
        sc = cmap.get(a.code)
        if sc and sc.is_day:
            scheduled[(u, "day")] += 1
        if sc and sc.is_night:
            scheduled[(u, "night")] += 1
        if a.code in PLANNED_CODES:
            planned[(u, a.code)] += 1
            person[key]["planned"] += 1
            person[key][a.code] += 1
    att = (Attendance.objects.filter(line__roster__unit_id__in=unit_ids, date__gte=start, date__lte=end)
           .select_related("line__roster__unit"))
    unplanned = Counter()            # (unit_id, shift, status)
    late_minutes = Counter()
    by_date = defaultdict(Counter)
    for x in att:
        u = x.line.roster.unit_id
        key = (x.line.employee_id or f"n{x.line_id}")
        names.setdefault(key, (x.line.name, x.line.roster.unit.name))
        if x.status == AttendanceStatus.PRESENT:
            continue
        unplanned[(u, x.shift, x.status)] += 1
        person[key][x.status] += 1
        if x.status == AttendanceStatus.LATE:
            late_minutes[u] += x.minutes_late
            person[key]["late_minutes"] += x.minutes_late
        if x.status in UNPLANNED_ABSENCE:
            by_date[x.date][x.shift] += 1

    rows = []
    for u in units:
        row = {"unit": u, "shifts": {}}
        for shift in ("day", "night"):
            sch = scheduled[(u.id, shift)]
            absent = sum(unplanned[(u.id, shift, s)] for s in UNPLANNED_ABSENCE)
            row["shifts"][shift] = {
                "scheduled": sch, "absent": unplanned[(u.id, shift, AttendanceStatus.ABSENT)],
                "sick": unplanned[(u.id, shift, AttendanceStatus.SICK)],
                "late": unplanned[(u.id, shift, AttendanceStatus.LATE)],
                "left_early": unplanned[(u.id, shift, AttendanceStatus.LEFT_EARLY)],
                "rate": round(100 * absent / sch, 1) if sch else 0.0,
            }
        row["planned"] = {c: planned[(u.id, c)] for c in PLANNED_CODES}
        row["planned_total"] = sum(row["planned"].values())
        row["late_minutes"] = late_minutes[u.id]
        rows.append(row)

    totals = {"shifts": {}}
    for shift in ("day", "night"):
        t = {k: sum(r["shifts"][shift][k] for r in rows) for k in ("scheduled", "absent", "sick", "late", "left_early")}
        t["rate"] = round(100 * (t["absent"] + t["sick"]) / t["scheduled"], 1) if t["scheduled"] else 0.0
        totals["shifts"][shift] = t
    totals["planned"] = {c: sum(r["planned"][c] for r in rows) for c in PLANNED_CODES}
    totals["planned_total"] = sum(totals["planned"].values())

    people = []
    for key, c in person.items():
        unplanned_n = c[AttendanceStatus.ABSENT] + c[AttendanceStatus.SICK]
        if not (unplanned_n or c[AttendanceStatus.LATE] or c["planned"]):
            continue
        name, unit = names[key]
        people.append({"name": name, "unit": unit, "absent": c[AttendanceStatus.ABSENT],
                       "sick": c[AttendanceStatus.SICK], "late": c[AttendanceStatus.LATE],
                       "late_minutes": c["late_minutes"], "left_early": c[AttendanceStatus.LEFT_EARLY],
                       "planned": c["planned"], **{code: c[code] for code in PLANNED_CODES},
                       "planned_list": [c[code] for code in PLANNED_CODES],
                       "unplanned": unplanned_n})
    people.sort(key=lambda p: (-p["unplanned"], -p["late"], -p["planned"], p["name"]))

    trend = []
    d = start
    peak = max([sum(v.values()) for v in by_date.values()] or [1])
    while d <= end:
        v = by_date.get(d, Counter())
        trend.append({"date": d, "day": v["day"], "night": v["night"],
                      "pct": round(100 * (v["day"] + v["night"]) / peak) if peak else 0})
        d += dt.timedelta(days=1)
    return {"rows": rows, "totals": totals, "people": people, "trend": trend, "codes": PLANNED_CODES}


def absence_to_xlsx(rep, start, end):
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "By unit"
    ws.append([f"Absence report {start:%d %b %Y} – {end:%d %b %Y}"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    head = ["Unit"]
    for s in ("Day", "Night"):
        head += [f"{s} scheduled", f"{s} no-show", f"{s} sick", f"{s} late", f"{s} left early", f"{s} absence %"]
    head += rep["codes"] + ["Planned total", "Late minutes"]
    ws.append(head)
    for c in ws[3]:
        c.font = Font(bold=True)
    for r in rep["rows"]:
        vals = [r["unit"].name]
        for s in ("day", "night"):
            x = r["shifts"][s]
            vals += [x["scheduled"], x["absent"], x["sick"], x["late"], x["left_early"], x["rate"]]
        vals += [r["planned"][c] for c in rep["codes"]] + [r["planned_total"], r["late_minutes"]]
        ws.append(vals)
    ws.column_dimensions["A"].width = 22
    ws2 = wb.create_sheet("By person")
    ws2.append(["Name", "Unit", "No-show", "Sick call-in", "Late", "Late minutes", "Left early"] + rep["codes"])
    for c in ws2[1]:
        c.font = Font(bold=True)
    for p in rep["people"]:
        ws2.append([p["name"], p["unit"], p["absent"], p["sick"], p["late"], p["late_minutes"], p["left_early"]]
                   + [p[c] for c in rep["codes"]])
    ws2.column_dimensions["A"].width = 28
    ws2.column_dimensions["B"].width = 20
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
