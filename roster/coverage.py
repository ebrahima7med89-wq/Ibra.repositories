"""Coverage: how many people of each role are on each shift, versus the unit's minimums."""
from collections import defaultdict

from .models import (
    Assignment, CoverageRole, CoverageRule, Level, SchedulingRules, UnitRoster,
)
from .services import code_map

ROLE_LEVELS = {
    CoverageRole.NURSES: {Level.CHARGE_NURSE, Level.STAFF_NURSE, Level.SUPERVISOR},
    CoverageRole.CHARGE: {Level.CHARGE_NURSE},
    CoverageRole.AIDS: {Level.NURSE_AID, Level.OTHER},
}
SHIFTS = ("day", "night")


def roles_for_level(level):
    return [r for r, levels in ROLE_LEVELS.items() if level in levels]


def get_rules(unit):
    rules, _ = SchedulingRules.objects.get_or_create(unit=unit)
    return rules


class Minimums:
    """Looks up the minimum for (role, shift, date): weekday-specific rule wins over 'all days'."""

    def __init__(self, unit):
        self.rules = {(r.role, r.shift, r.weekday): r.minimum for r in CoverageRule.objects.filter(unit=unit)}

    def get(self, role, shift, date):
        key = (role, shift, date.weekday())
        if key in self.rules:
            return self.rules[key]
        return self.rules.get((role, shift, None), 0)

    @property
    def any(self):
        return any(v for v in self.rules.values())


def count_matrix(roster, overrides=None):
    """{(role, shift, date): count}. overrides = {(line_id, date): code} to test a change."""
    cmap = code_map(roster.unit.org)
    level_of = {l.id: l.section.level for l in roster.lines.select_related("section")}
    cells = {(a.line_id, a.date): a.code for a in Assignment.objects.filter(line__roster=roster)}
    if overrides:
        cells.update(overrides)
    counts = defaultdict(int)
    for (line_id, date), code in cells.items():
        sc = cmap.get(code)
        if not sc or line_id not in level_of:
            continue
        for role in roles_for_level(level_of[line_id]):
            if sc.is_day:
                counts[(role, "day", date)] += 1
            if sc.is_night:
                counts[(role, "night", date)] += 1
    return counts


def roster_coverage(roster, overrides=None):
    """Grid for the heatmap: rows = role × shift, columns = days."""
    mins = Minimums(roster.unit)
    counts = count_matrix(roster, overrides)
    days = roster.period.days
    rows, shortfalls = [], []
    for role in CoverageRole:
        for shift in SHIFTS:
            cells = []
            for d in days:
                c, m = counts.get((role, shift, d), 0), mins.get(role, shift, d)
                state = "none" if not m else ("short" if c < m else ("ok" if c == m else "over"))
                cells.append({"date": d, "count": c, "min": m, "state": state})
                if m and c < m:
                    shortfalls.append({"date": d, "role": role.label, "shift": shift, "count": c, "min": m,
                                       "missing": m - c})
            if any(x["min"] or x["count"] for x in cells):
                rows.append({"role": role, "label": role.label, "shift": shift, "cells": cells})
    return {"days": days, "rows": rows, "shortfalls": shortfalls, "has_rules": mins.any}


def coverage_warnings(roster, overrides):
    """Shortfalls a change would create, that are not already there."""
    before = {(s["date"], s["role"], s["shift"]): s for s in roster_coverage(roster)["shortfalls"]}
    out = []
    for s in roster_coverage(roster, overrides)["shortfalls"]:
        b = before.get((s["date"], s["role"], s["shift"]))
        if not b or s["missing"] > b["missing"]:
            out.append(f"{s['date']:%a %d %b} {s['shift']}: {s['role']} would be {s['count']} "
                       f"(minimum {s['min']})")
    return out


def period_overview(org, period, units):
    """Per unit: number of short shifts and the worst day — for the DON dashboard."""
    out = []
    for roster in UnitRoster.objects.filter(period=period, unit__in=units).select_related("unit", "period"):
        cov = roster_coverage(roster)
        short_slots = {(s["date"], s["shift"]) for s in cov["shortfalls"]}
        by_day = defaultdict(int)
        for s in cov["shortfalls"]:
            by_day[s["date"]] += s["missing"]
        out.append({"roster": roster, "unit": roster.unit, "has_rules": cov["has_rules"],
                    "short_shifts": len(short_slots),
                    "missing": sum(s["missing"] for s in cov["shortfalls"]),
                    "strip": [{"date": d, "missing": by_day.get(d, 0)} for d in period.days]})
    return out


def suggest_minimums(roster, save=False):
    """Propose minimums from what the roster already does: the lower-quartile count per role/shift
    (a thin but normal day), learned separately for weekdays and weekend days (e.g. OR closed on
    Fridays). A starting point for the head nurse to confirm, not a staffing standard."""
    counts = count_matrix(roster)
    weekend = roster.unit.org.weekend_set
    weekdays = [d for d in roster.period.days if d.weekday() not in weekend]
    weekend_days = [d for d in roster.period.days if d.weekday() in weekend]
    suggestion = {}

    def med(days, role, shift):
        values = sorted(counts.get((role, shift, d), 0) for d in days)
        m = values[len(values) // 4] if values else 0
        return min(m, 1) if role == CoverageRole.CHARGE else m

    for role in CoverageRole:
        for shift in SHIFTS:
            base = med(weekdays or roster.period.days, role, shift)
            wk = med(weekend_days, role, shift) if weekend_days else base
            suggestion[(role, shift)] = base
            suggestion[(role, shift, "weekend")] = wk
            if save:
                CoverageRule.objects.update_or_create(unit=roster.unit, role=role, shift=shift, weekday=None,
                                                      defaults={"minimum": base})
                for wd in weekend:
                    if wk != base:
                        CoverageRule.objects.update_or_create(unit=roster.unit, role=role, shift=shift,
                                                              weekday=wd, defaults={"minimum": wk})
                    else:
                        CoverageRule.objects.filter(unit=roster.unit, role=role, shift=shift, weekday=wd).delete()
    return suggestion
