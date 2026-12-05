"""Automatic roster generation with Google OR-Tools CP-SAT.

For one unit and one period the solver chooses, for every person and every day, either
"off" or one of the allowed shift codes.

Hard rules (never broken)
  • at most one code per person per day
  • locked cells (typed by the head nurse, approved requests) and approved leave stay as they are
  • rest after night: no day shift the morning after N or DN; the day after DN is off
  • no more than N consecutive working days / nights (continues from last period's roster)
  • head nurses only work their morning code, on weekdays

Goals (weighted; the solver minimises the total "cost")
  • coverage: every shift reaches its minimum per role ......... 1000 per missing person
  • hours: each person close to their target (204 h / 180 h) ... weight_target per hour
    (hours above target cost double: overtime)
  • fairness: nights and weekend shifts shared evenly ........... weight_fairness
  • no isolated single day off between two working days ......... weight_isolated_off

Because coverage is a goal and not a hard rule, the solver always returns a roster, and
lists exactly which shifts it could not fill and why (not enough staff available).
"""
import datetime as dt
import time
from collections import defaultdict

from django.conf import settings
from django.db import transaction
from ortools.sat.python import cp_model

from .coverage import Minimums, get_rules, roles_for_level, SHIFTS
from .models import (
    Assignment, AuditLog, CoverageRole, LeaveRequest, Level, Period, RequestStatus, RosterLine,
)
from .services import code_map

COVERAGE_PENALTY = 1000
# one extra day beyond "max days in a row": cheaper than a missing person, dearer than any comfort goal
EXTRA_DAY_PENALTY = 400
# quality of a covered shift: a charge nurse on it, interns never alone, male and female nurses
QUALITY_PENALTY = 300
WEIGHT_EVEN = 30          # per person of spread between the most and least staffed day (above minimum)
WEIGHT_SHIFT_TYPES = 15   # per extra shift type a person rotates through (D, N, DN …)
WEIGHT_NIGHT_BLOCK = 8    # per separate block of nights (nights come in runs, not scattered)
HN_DAYS = {6, 0, 1, 2, 3}  # shortcut: head nurses work M Sunday–Thursday; make it a unit setting if a hospital differs


def gender_of(section):
    t = section.title.lower()
    return "F" if "female" in t else ("M" if "male" in t else None)  # "female" contains "male": test it first


class Var:
    """A day's contribution for one person: either constants (fixed cell) or solver variables."""

    __slots__ = ("work", "day", "night", "dn", "hours", "fixed", "x")

    def __init__(self):
        self.x = {}


def _sum(terms):
    return sum(terms) if terms else 0


def generate(roster, mode="fill", time_limit=20, user=None, dry_run=False):
    """mode='fill': keep every existing cell, fill empty ones.
       mode='rebuild': keep only locked cells and approved leave, re-plan the rest."""
    t0 = time.time()
    unit, period, org = roster.unit, roster.period, roster.unit.org
    cmap = code_map(org)
    rules = get_rules(unit)
    mins = Minimums(unit)
    days = period.days
    n = len(days)
    weekend = org.weekend_set
    lines = list(roster.lines.select_related("section", "employee"))

    allowed = [c for c in rules.codes if c in cmap and (cmap[c].is_day or cmap[c].is_night)]
    hn_code = rules.head_nurse_code if rules.head_nurse_code in cmap else None

    # ---- fixed cells
    existing = {(a.line_id, a.date): a for a in Assignment.objects.filter(line__roster=roster)}
    leave = defaultdict(dict)
    for req in LeaveRequest.objects.filter(unit=unit, status=RequestStatus.APPROVED,
                                           start_date__lte=period.end_date, end_date__gte=period.start_date):
        for d in req.days:
            leave[req.employee_id][d] = req.code
    fixed = {}
    for l in lines:
        for d in days:
            a = existing.get((l.id, d))
            if a and (a.locked or mode == "fill"):
                fixed[(l.id, d)] = a.code
            elif l.employee_id and d in leave[l.employee_id]:
                fixed[(l.id, d)] = leave[l.employee_id][d]

    # ---- carry-in from the previous period (last 7 days)
    carry = max(7, rules.max_consecutive_work_days, rules.max_consecutive_nights) + 1
    prev = {}
    prev_period = Period.objects.filter(org=org, end_date=period.start_date - dt.timedelta(days=1)).first()
    if prev_period:
        for pl in RosterLine.objects.filter(roster__period=prev_period, roster__unit=unit):
            match = next((l for l in lines if (l.employee_id and l.employee_id == pl.employee_id)
                          or (not l.employee_id and l.name_override and l.name_override == pl.name_override)), None)
            if match:
                for a in pl.assignments.filter(date__gte=period.start_date - dt.timedelta(days=carry)):
                    prev[(match.id, a.date)] = a.code

    model = cp_model.CpModel()
    V = {}

    def flags(code):
        sc = cmap.get(code)
        if not sc:
            return 0, 0, 0, 0, 0
        work = 1 if (sc.is_day or sc.is_night) else 0
        return work, int(sc.is_day), int(sc.is_night), int(sc.is_day and sc.is_night), int(sc.hours)

    for l in lines:
        level = l.section.level
        is_hn = level == Level.HEAD_NURSE
        if is_hn:
            codes = [hn_code] if hn_code else []
        elif level == Level.INTERN:  # interns never get a 24 h shift
            codes = [c for c in allowed if not (cmap[c].is_day and cmap[c].is_night)]
        else:
            codes = allowed
        for i, d in enumerate(days):
            v = Var()
            if (l.id, d) in fixed:
                v.fixed = fixed[(l.id, d)]
                v.work, v.day, v.night, v.dn, v.hours = flags(v.fixed)
            else:
                v.fixed = None
                usable = [c for c in codes if not (is_hn and d.weekday() not in HN_DAYS)]
                for c in usable:
                    v.x[c] = model.NewBoolVar(f"x{l.id}_{i}_{c}")
                if v.x:
                    model.AddAtMostOne(v.x.values())
                if is_hn and v.x:
                    model.Add(sum(v.x.values()) == 1)  # head nurse: M on every Sunday–Thursday
                v.work = _sum(list(v.x.values()))
                v.day = _sum([x for c, x in v.x.items() if cmap[c].is_day])
                v.night = _sum([x for c, x in v.x.items() if cmap[c].is_night])
                v.dn = _sum([x for c, x in v.x.items() if cmap[c].is_day and cmap[c].is_night])
                v.hours = _sum([int(cmap[c].hours) * x for c, x in v.x.items()])
            V[(l.id, i)] = v
        # previous-period days as constants at negative indexes
        for k in range(1, carry + 1):
            d = period.start_date - dt.timedelta(days=k)
            v = Var()
            v.fixed = prev.get((l.id, d), "")
            v.work, v.day, v.night, v.dn, v.hours = flags(v.fixed)
            V[(l.id, -k)] = v

    notes = []

    def add_le(expr_terms, bound, what):
        """Add sum ≤ bound unless it is all constants (then only report if already broken)."""
        if all(isinstance(t, int) for t in expr_terms):
            if sum(expr_terms) > bound:
                notes.append(what)
            return
        model.Add(sum(expr_terms) <= bound)

    costs = []
    extra_days = []
    kw, kn = rules.max_consecutive_work_days, rules.max_consecutive_nights
    for l in lines:
        if l.section.level == Level.HEAD_NURSE:
            continue  # fixed weekday pattern; day-only, so no rest or run-length rules apply
        for i in range(-2, n - 2):  # a 24 h shift is followed by two days off
            a, c = V[(l.id, i)], V[(l.id, i + 2)]
            if a.fixed is None or c.fixed is None:
                add_le([a.dn, c.work], 1, f"{l.name}: works two days after a 24 h shift ({days[i + 2]:%d %b})")
        for i in range(-1, n - 1):
            a, b = V[(l.id, i)], V[(l.id, i + 1)]
            if b.fixed is not None and a.fixed is not None:
                continue
            if rules.rest_after_night:
                add_le([a.night, b.day], 1, f"{l.name}: day shift after night on {days[i + 1]:%d %b}")
            add_le([a.dn, b.work], 1, f"{l.name}: works the day after a 24 h shift ({days[i + 1]:%d %b})")
        for i in range(-kw, n - kw):
            window = [V[(l.id, j)].work for j in range(i, i + kw + 1)]
            if any(V[(l.id, j)].fixed is None for j in range(max(i, 0), i + kw + 1)):
                if all(isinstance(t, int) for t in window):
                    add_le(window, kw, "")
                else:  # may go one day over, only to cover a duty
                    extra = model.NewBoolVar(f"extra{l.id}_{i}")
                    model.Add(sum(window) <= kw + extra)
                    costs.append(EXTRA_DAY_PENALTY * extra)
                    extra_days.append((l, i + kw, extra))
        for i in range(-kw - 1, n - kw - 1):  # never two days over
            window = [V[(l.id, j)].work for j in range(i, i + kw + 2)]
            if any(V[(l.id, j)].fixed is None for j in range(max(i, 0), i + kw + 2)):
                add_le(window, kw + 1, "")
        for i in range(-kn, n - kn):
            window = [V[(l.id, j)].night for j in range(i, i + kn + 1)]
            if any(V[(l.id, j)].fixed is None for j in range(max(i, 0), i + kn + 1)):
                add_le(window, kn, "")

    # ---- coverage (soft, heavy)
    short_vars = {}
    for i, d in enumerate(days):
        for role in CoverageRole:
            for shift in SHIFTS:
                m = mins.get(role, shift, d)
                if not m:
                    continue
                terms = []
                for l in lines:
                    if role in roles_for_level(l.section.level):
                        v = V[(l.id, i)]
                        terms.append(v.day if shift == "day" else v.night)
                short = model.NewIntVar(0, m, f"short_{role}_{shift}_{i}")
                model.Add(sum(terms) + short >= m)
                short_vars[(role, shift, i)] = (short, m, terms)
                costs.append(COVERAGE_PENALTY * short)

    # ---- quality of each covered shift
    nurse_lines = [l for l in lines if l.section.level in (Level.CHARGE_NURSE, Level.STAFF_NURSE)]
    cn_lines = [l for l in lines if l.section.level == Level.CHARGE_NURSE]
    int_lines = [l for l in lines if l.section.level == Level.INTERN]
    by_gender = {g: [l for l in lines if l.section.level == Level.STAFF_NURSE and gender_of(l.section) == g]
                 for g in ("M", "F")}
    quality_vars = defaultdict(list)

    def on(l, i, shift):
        v = V[(l.id, i)]
        return v.day if shift == "day" else v.night

    def need(terms, kind):
        if all(isinstance(t, int) for t in terms):
            if sum(terms) < 1:
                quality_vars[kind].append(1)
            return
        miss = model.NewBoolVar(f"q{kind}{len(quality_vars[kind])}")
        model.Add(sum(terms) + miss >= 1)
        costs.append(QUALITY_PENALTY * miss)
        quality_vars[kind].append(miss)

    for i, d in enumerate(days):
        for shift in SHIFTS:
            if not mins.get(CoverageRole.NURSES, shift, d):
                continue  # a shift nobody has to staff needs no mix
            if cn_lines and not mins.get(CoverageRole.CHARGE, shift, d):  # a charge minimum already does this
                need([on(l, i, shift) for l in cn_lines], "no_charge")
            if by_gender["M"] and by_gender["F"]:
                need([on(l, i, shift) for l in by_gender["M"]], "no_male")
                need([on(l, i, shift) for l in by_gender["F"]], "no_female")
            if nurse_lines:
                nurses = [on(l, i, shift) for l in nurse_lines]
                for l in int_lines:
                    x = on(l, i, shift)
                    if isinstance(x, int) and not x:
                        continue
                    alone = model.NewBoolVar(f"alone{l.id}_{i}_{shift}")
                    model.Add(alone >= x - sum(nurses))
                    costs.append(QUALITY_PENALTY * alone)
                    quality_vars["intern_alone"].append(alone)

    # ---- even staffing: the surplus above minimum should be about the same every day
    spreads = {}
    for role in (CoverageRole.NURSES, CoverageRole.AIDS):
        members = [l for l in lines if role in roles_for_level(l.section.level)]
        if len(members) < 2:
            continue
        for shift in SHIFTS:
            surplus = [sum(on(l, i, shift) for l in members) - mins.get(role, shift, d) for i, d in enumerate(days)]
            if all(isinstance(s, int) for s in surplus):
                continue
            hi = model.NewIntVar(-100, 200, f"hi_{role}_{shift}")
            lo = model.NewIntVar(-100, 200, f"lo_{role}_{shift}")
            for s in surplus:
                model.Add(hi >= s)
                model.Add(lo <= s)
            costs.append(WEIGHT_EVEN * (hi - lo))
            spreads[(role, shift)] = (hi, lo)

    # ---- real rotation patterns: few shift types per person, nights in blocks
    pure_night = [c for c in allowed if cmap[c].is_night and not cmap[c].is_day]
    for l in lines:
        if l.section.level == Level.HEAD_NURSE:
            continue
        codes_used = {c for i in range(n) for c in V[(l.id, i)].x}
        if len(codes_used) > 1:
            for c in codes_used:
                used = model.NewBoolVar(f"used{l.id}_{c}")
                for i in range(n):
                    if c in V[(l.id, i)].x:
                        model.Add(used >= V[(l.id, i)].x[c])
                costs.append(WEIGHT_SHIFT_TYPES * used)
        for c in pure_night:
            for i in range(n):
                x = V[(l.id, i)].x.get(c)
                if x is None:
                    continue
                prev_x = V[(l.id, i - 1)].x.get(c, 1 if V[(l.id, i - 1)].fixed == c else 0)
                start = model.NewBoolVar(f"nb{l.id}_{i}")
                model.Add(start >= x - prev_x)
                costs.append(WEIGHT_NIGHT_BLOCK * start)

    # ---- hours vs target
    hours_expr = {}
    for l in lines:
        h = sum(V[(l.id, i)].hours for i in range(n))
        target = int(l.target_hours)
        hours_expr[l.id] = h
        if l.section.level == Level.HEAD_NURSE or all(V[(l.id, i)].fixed is not None for i in range(n)):
            continue  # head nurse hours follow the fixed Sunday–Thursday pattern
        over = model.NewIntVar(0, 1000, f"over{l.id}")
        under = model.NewIntVar(0, 1000, f"under{l.id}")
        model.Add(h - target == over - under)
        costs.append(rules.weight_target * 2 * over)
        costs.append(rules.weight_target * under)

    # ---- fairness of nights and weekend shifts inside each group of comparable staff
    groups = defaultdict(list)
    for l in lines:
        lvl = l.section.level
        if lvl in (Level.HEAD_NURSE, Level.INTERN):
            continue
        leave_days = sum(1 for i in range(n) if V[(l.id, i)].fixed and not V[(l.id, i)].work)
        if leave_days >= 5:
            continue
        groups["nurse" if lvl in (Level.CHARGE_NURSE, Level.STAFF_NURSE, Level.SUPERVISOR) else "aid"].append(l)
    for g, members in groups.items():
        if len(members) < 2:
            continue
        for label, key in (("nights", lambda v, d: v.night), ("weekends", lambda v, d: v.work if d.weekday() in weekend else 0)):
            vals = [sum(key(V[(l.id, i)], d) for i, d in enumerate(days)) for l in members]
            hi = model.NewIntVar(0, n, f"hi_{g}_{label}")
            lo = model.NewIntVar(0, n, f"lo_{g}_{label}")
            for val in vals:
                model.Add(val <= hi)
                model.Add(val >= lo)
            costs.append(rules.weight_fairness * (hi - lo))

    # ---- isolated single days off
    if rules.weight_isolated_off:
        for l in lines:
            if l.section.level == Level.HEAD_NURSE:
                continue
            for i in range(1, n - 1):
                v = V[(l.id, i)]
                if v.fixed is not None:
                    continue
                iso = model.NewBoolVar(f"iso{l.id}_{i}")
                model.Add(iso >= V[(l.id, i - 1)].work - v.work + V[(l.id, i + 1)].work - 1)
                costs.append(rules.weight_isolated_off * iso)

    model.Minimize(sum(costs))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit
    solver.parameters.num_workers = max(1, settings.SCHEDULER_WORKERS)
    solver.parameters.random_seed = 7
    status = solver.Solve(model)
    status_name = solver.StatusName(status)
    report = {"status": status_name, "seconds": round(time.time() - t0, 1), "mode": mode,
              "notes": [x for x in dict.fromkeys(notes) if x], "shortfalls": [], "hours": [], "written": 0,
              "fixed": len(fixed), "optimal": status == cp_model.OPTIMAL}
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        report["error"] = ("The rules contradict each other (for example locked cells that break the rest "
                           "rules). Check the notes, unlock or change those cells and try again.")
        return report

    for (role, shift, i), (short, m, terms) in short_vars.items():
        s = solver.Value(short)
        if s:
            report["shortfalls"].append({"date": days[i], "role": CoverageRole(role).label, "shift": shift,
                                         "min": m, "count": m - s, "missing": s})
    report["shortfalls"].sort(key=lambda s: (s["date"], s["shift"]))
    report["extra_days"] = sorted({f"{l.name}: {kw + 1} days in a row up to {days[end]:%a %d %b}"
                                   for l, end, e in extra_days if solver.Value(e) and 0 <= end < n})
    tol = rules.target_tolerance_hours
    report["quality"] = {k: sum(solver.Value(x) if not isinstance(x, int) else x for x in xs)
                         for k, xs in quality_vars.items()}
    report["quality"]["spread"] = max((solver.Value(hi) - solver.Value(lo) for hi, lo in spreads.values()), default=0)
    for l in lines:
        if l.section.level == Level.HEAD_NURSE:
            continue
        h = solver.Value(hours_expr[l.id]) if not isinstance(hours_expr[l.id], int) else hours_expr[l.id]
        diff = h - int(l.target_hours)
        if abs(diff) > tol:
            report["hours"].append({"name": l.name, "hours": h, "target": int(l.target_hours), "diff": diff})

    # ---- write the result
    kept = {k for k, a in existing.items() if a.locked or mode == "fill"}
    new_cells = {}
    for l in lines:
        for i, d in enumerate(days):
            v = V[(l.id, i)]
            if v.fixed is not None:
                if (l.id, d) not in kept and v.fixed:
                    new_cells[(l.id, d)] = (v.fixed, "request", True)
                continue
            for c, x in v.x.items():
                if solver.Value(x):
                    new_cells[(l.id, d)] = (c, "scheduler", False)
    report["written"] = sum(1 for _, (c, src, _) in new_cells.items() if src == "scheduler")
    report["coverage_missing"] = sum(s["missing"] for s in report["shortfalls"])
    if dry_run:
        return report
    with transaction.atomic():
        if mode == "rebuild":
            Assignment.objects.filter(line__roster=roster, locked=False).delete()
        Assignment.objects.bulk_create([
            Assignment(line_id=lid, date=d, code=c, source=src, locked=lock)
            for (lid, d), (c, src, lock) in new_cells.items()])
        AuditLog.objects.create(org=org, user=user, action="schedule_generated", roster=roster, detail={
            "mode": mode, "status": status_name, "cells": report["written"],
            "missing_coverage": report["coverage_missing"], "seconds": report["seconds"]})
    return report
