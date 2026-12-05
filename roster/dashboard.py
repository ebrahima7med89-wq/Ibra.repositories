"""Executive dashboard data: coverage & gaps, staffing on a date, absence & leave."""
from collections import defaultdict

from .coverage import Minimums, period_overview, roles_for_level, roster_coverage
from .models import Attendance, CoverageRole, UNPLANNED_ABSENCE, UnitRoster
from .reports import absence_report
from .services import on_duty


def executive(org, period, date, units):
    units = list(units)
    out = {"days": [], "units": [], "kpi": {}}
    if not period:
        return out

    # ---- coverage & gaps (whole period)
    slots = met = 0
    by_day = {d: {"date": d.isoformat(), "label": d.strftime("%a %d %b"), "day": 0, "night": 0, "gaps": []}
              for d in period.days}
    for r in UnitRoster.objects.filter(period=period, unit__in=units).select_related("unit", "period"):
        cov = roster_coverage(r)
        if not cov["has_rules"]:
            continue
        short = {(s["date"], s["shift"]) for s in cov["shortfalls"]}
        needed = {(c["date"], row["shift"]) for row in cov["rows"] for c in row["cells"] if c["min"]}
        slots += len(needed)
        met += len(needed - short)
        for s in cov["shortfalls"]:
            b = by_day[s["date"]]
            b[s["shift"]] += s["missing"]
            b["gaps"].append({"unit": r.unit.name, "roster": r.pk, "shift": s["shift"], "role": s["role"],
                              "count": s["count"], "min": s["min"]})
    out["days"] = list(by_day.values())
    out["kpi"]["coverage_pct"] = round(100 * met / slots, 1) if slots else None
    out["kpi"]["short_shifts"] = slots - met
    out["kpi"]["missing"] = sum(b["day"] + b["night"] for b in by_day.values())

    # ---- staffing on the chosen date
    _, rows = on_duty(org, date)
    absent = defaultdict(int)
    for a in Attendance.objects.filter(date=date, status__in=list(UNPLANNED_ABSENCE),
                                       line__roster__unit__in=units).select_related("line__roster"):
        absent[a.line.roster.unit_id] += 1
    overview = {o["unit"].id: o for o in period_overview(org, period, units)}
    absence = absence_report(org, units, period.start_date, period.end_date)
    absence_by_unit = {r["unit"].id: r for r in absence["rows"]}
    tot = {"day": 0, "night": 0, "min_day": 0, "min_night": 0}
    for u in units:
        mins = Minimums(u)
        need = {s: mins.get(CoverageRole.NURSES, s, date) + mins.get(CoverageRole.AIDS, s, date)
                for s in ("day", "night")}
        have = {s: sum(1 for r in rows if r["unit"].id == u.id and r[s]
                       and (CoverageRole.NURSES in roles_for_level(r["level"])
                            or CoverageRole.AIDS in roles_for_level(r["level"])))
                for s in ("day", "night")}
        ab = absence_by_unit.get(u.id)
        o = overview.get(u.id)
        scheduled = sum(ab["shifts"][s]["scheduled"] for s in ("day", "night")) if ab else 0
        unplanned = sum(ab["shifts"][s][k] for s in ("day", "night") for k in ("absent", "sick")) if ab else 0
        out["units"].append({
            "id": u.id, "name": u.name, "roster": o["roster"].pk if o else None,
            "day": have["day"], "min_day": need["day"], "night": have["night"], "min_night": need["night"],
            "absent_today": absent[u.id],
            "short_shifts": o["short_shifts"] if o and o["has_rules"] else None,
            "absence_rate": round(100 * unplanned / scheduled, 1) if scheduled else 0.0,
            "unplanned": unplanned,
            "planned": ab["planned_total"] if ab else 0,
        })
        for s in ("day", "night"):
            tot[s] += have[s]
            tot["min_" + s] += need[s]
    out["kpi"]["today"] = tot
    out["kpi"]["absent_today"] = sum(absent.values())
    t = absence["totals"]["shifts"]
    sched = t["day"]["scheduled"] + t["night"]["scheduled"]
    out["kpi"]["absence_rate"] = round(100 * sum(t[s]["absent"] + t[s]["sick"] for s in t) / sched, 1) if sched else 0.0
    out["kpi"]["planned_leave"] = absence["totals"]["planned_total"]
    return out
