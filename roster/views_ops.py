"""Home pages per role, scheduler, coverage rules, manpower dashboard, attendance, absence reports."""
import datetime as dt

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from . import permissions as perms
from . import services
from .coverage import Minimums, get_rules, period_overview, roster_coverage, suggest_minimums
from .models import (
    Attendance, AttendanceStatus, AuditLog, CoverageRole, CoverageRule, LeaveRequest, Period,
    RequestStatus, Role, RosterLine, RosterStatus, SwapRequest, SwapStatus, Unit, UnitRoster,
)
from .reports import absence_report, absence_to_xlsx
from .scheduler import generate
from .views import _date, _m, _period, _roster


# --------------------------------------------------------------------------- home

@login_required
def home(request):
    m = _m(request)
    period = _period(request)
    today = dt.date.today()
    ctx = {"period": period, "today": today}
    cmap = services.code_map(request.org)

    if m.employee_id:  # everyone who is also an employee sees their own next shifts
        upcoming = []
        for l in RosterLine.objects.filter(employee_id=m.employee_id, roster__period__end_date__gte=today) \
                .select_related("roster__unit"):
            for a in l.assignments.filter(date__gte=today, date__lte=today + dt.timedelta(days=13)):
                upcoming.append({"date": a.date, "code": a.code, "unit": l.roster.unit,
                                 "color": cmap[a.code].color if a.code in cmap else "#fff",
                                 "split": a.code in cmap and cmap[a.code].is_day and cmap[a.code].is_night})
        by_date = {u["date"]: u for u in upcoming}
        ctx["next_days"] = [by_date.get(today + dt.timedelta(days=i), {"date": today + dt.timedelta(days=i)})
                            for i in range(14)]
        ctx["my_leaves"] = LeaveRequest.objects.filter(employee_id=m.employee_id).select_related("unit")[:5]
        ctx["swaps_waiting_me"] = SwapRequest.objects.filter(
            partner_id=m.employee_id, status=SwapStatus.AWAITING_PARTNER).select_related("requester", "roster__unit")
        ctx["my_swaps"] = SwapRequest.objects.filter(requester_id=m.employee_id).select_related("partner")[:5]

    units = perms.visible_units(m, Unit.objects.filter(org=request.org, active=True))
    if m.role != Role.STAFF and period:
        ctx["overview"] = period_overview(request.org, period, units)
        ctx["days"] = [{"date": d, "weekend": d.weekday() in request.org.weekend_set} for d in period.days]
    dec_units = perms.decision_units(m)
    if dec_units is not None:
        ctx["pending_leaves"] = LeaveRequest.objects.filter(org=request.org, unit__in=dec_units,
                                                            status=RequestStatus.PENDING).count()
        ctx["pending_swaps"] = SwapRequest.objects.filter(org=request.org, roster__unit__in=dec_units,
                                                          status=SwapStatus.AWAITING_APPROVAL).count()
    if m.role in (Role.ADMIN, Role.DON) and period:
        from .dashboard import executive
        sel = _date(request, period) if request.GET.get("date") else today
        ctx["exec"] = executive(request.org, period, sel, units)
        ctx["exec_date"] = sel
        ctx["periods"] = Period.objects.filter(org=request.org)
        ctx["to_approve"] = UnitRoster.objects.filter(period=period, status=RosterStatus.SUBMITTED).select_related("unit")
        ctx["roster_status"] = {s: UnitRoster.objects.filter(period=period, status=s).count()
                                for s in RosterStatus.values}
    if m.role != Role.STAFF:
        alloc = services.daily_allocation(request.org, today)
        ctx["today_totals"] = alloc["totals"] if alloc["period"] else None
        ctx["today_supervisors"] = alloc["supervisors"]
        att = Attendance.objects.filter(date=today, line__roster__unit__in=units)
        ctx["today_absent"] = att.filter(status__in=[AttendanceStatus.ABSENT, AttendanceStatus.SICK]).count()
        ctx["today_marked"] = att.count()
    return render(request, "roster/home.html", ctx)


# --------------------------------------------------------------------------- scheduler

@login_required
@require_POST
def roster_generate(request, pk):
    m = _m(request)
    roster = _roster(request, pk)
    if not perms.can_run_scheduler(m, roster):
        raise PermissionDenied("This roster is locked or you may not edit it.")
    mode = "rebuild" if request.POST.get("mode") == "rebuild" else "fill"
    thorough = request.POST.get("depth") == "thorough"
    limit = settings.SCHEDULER_THOROUGH_LIMIT if thorough else settings.SCHEDULER_TIME_LIMIT
    report = generate(roster, mode=mode, time_limit=limit, user=request.user)
    request.session[f"sched_{roster.pk}"] = {
        **{k: v for k, v in report.items() if k not in ("shortfalls", "hours")},
        "shortfalls": [{**s, "date": s["date"].strftime("%a %d %b")} for s in report["shortfalls"][:40]],
        "n_shortfalls": len(report["shortfalls"]),
        "hours": report["hours"][:40],
    }
    if report.get("error"):
        messages.error(request, report["error"])
    else:
        messages.success(request, f"Schedule generated: {report['written']} shifts placed in {report['seconds']} s.")
    return redirect("roster", pk=roster.pk)


# --------------------------------------------------------------------------- coverage rules

@login_required
def roster_rules(request, pk):
    m = _m(request)
    roster = _roster(request, pk)
    unit = roster.unit
    editable = perms.can_edit_rules(m, unit)
    rules = get_rules(unit)
    weekend = sorted(request.org.weekend_set)
    if request.method == "POST":
        if not editable:
            raise PermissionDenied
        if "suggest" in request.POST:
            suggest_minimums(roster, save=True)
            messages.success(request, "Minimums set from what this roster currently does. Review and adjust.")
            return redirect("roster_rules", pk=pk)
        with transaction.atomic():
            for role in CoverageRole:
                for shift in ("day", "night"):
                    base = int(request.POST.get(f"min_{role}_{shift}") or 0)
                    CoverageRule.objects.update_or_create(unit=unit, role=role, shift=shift, weekday=None,
                                                          defaults={"minimum": base})
                    wk = request.POST.get(f"wk_{role}_{shift}", "").strip()
                    for wd in weekend:
                        if wk == "":
                            CoverageRule.objects.filter(unit=unit, role=role, shift=shift, weekday=wd).delete()
                        else:
                            CoverageRule.objects.update_or_create(unit=unit, role=role, shift=shift, weekday=wd,
                                                                  defaults={"minimum": int(wk)})
            codes = [c for c in request.POST.getlist("allowed") if c in services.code_map(request.org)]
            rules.allowed_codes = ",".join(codes) or rules.allowed_codes
            for f in ("max_consecutive_work_days", "max_consecutive_nights", "target_tolerance_hours",
                      "weight_target", "weight_fairness", "weight_isolated_off", "request_deadline_days"):
                if request.POST.get(f, "").isdigit():
                    setattr(rules, f, int(request.POST[f]))
            rules.rest_after_night = bool(request.POST.get("rest_after_night"))
            rules.head_nurse_code = request.POST.get("head_nurse_code", rules.head_nurse_code)
            rules.save()
        AuditLog.objects.create(org=request.org, user=request.user, action="rules_update", roster=roster)
        messages.success(request, "Rules saved.")
        return redirect("roster_rules", pk=pk)

    mins = Minimums(unit)
    table = []
    for role in CoverageRole:
        row = {"role": role, "label": role.label, "shifts": []}
        for shift in ("day", "night"):
            wk = [mins.rules.get((role, shift, wd)) for wd in weekend]
            row["shifts"].append({"shift": shift, "base": mins.rules.get((role, shift, None), 0),
                                  "weekend": wk[0] if wk and wk[0] is not None else ""})
        table.append(row)
    cmap = services.code_map(request.org)
    work_codes = [c for c in cmap.values() if c.is_day or c.is_night]
    cov = roster_coverage(roster)
    weekend_set = request.org.weekend_set
    return render(request, "roster/rules.html", {
        "roster": roster, "period": roster.period, "rules": rules, "table": table, "editable": editable,
        "work_codes": work_codes, "allowed": rules.codes, "coverage": cov,
        "days": [{"date": d, "weekend": d.weekday() in weekend_set} for d in cov["days"]],
        "weekend_names": ", ".join(dt.date(2024, 1, 1 + wd).strftime("%A") for wd in weekend),
    })


# --------------------------------------------------------------------------- manpower dashboard

@login_required
def manpower_dashboard(request):
    m = _m(request)
    if not perms.can_view_reports(m):
        raise PermissionDenied
    period = _period(request)
    units = perms.visible_units(m, Unit.objects.filter(org=request.org, active=True))
    overview = period_overview(request.org, period, units) if period else []
    unit_id = request.GET.get("unit")
    detail = None
    if unit_id and period:
        r = UnitRoster.objects.filter(period=period, unit_id=unit_id, unit__in=units).select_related("unit").first()
        if r:
            detail = {"roster": r, "cov": roster_coverage(r)}
    weekend = request.org.weekend_set
    return render(request, "roster/manpower_dashboard.html", {
        "period": period, "periods": Period.objects.filter(org=request.org), "overview": overview,
        "days": [{"date": d, "weekend": d.weekday() in weekend} for d in (period.days if period else [])],
        "detail": detail,
        "totals": {"short": sum(o["short_shifts"] for o in overview), "missing": sum(o["missing"] for o in overview),
                   "units_ok": sum(1 for o in overview if o["has_rules"] and not o["short_shifts"]),
                   "units": len(overview)},
    })


# --------------------------------------------------------------------------- attendance

@login_required
def attendance(request):
    m = _m(request)
    period = _period(request)
    date = _date(request, period)
    shift = "night" if request.GET.get("shift") == "night" else "day"
    period_for_day = services.period_for_date(request.org, date)
    units = [u for u in Unit.objects.filter(org=request.org, active=True) if perms.can_mark_attendance(m, u)]
    if not units:
        raise PermissionDenied
    _, rows = services.on_duty(request.org, date)
    rows = [r for r in rows if r["unit"] in units and r[shift]]
    existing = {(a.line_id): a for a in Attendance.objects.filter(date=date, shift=shift,
                                                                    line__in=[r["line"] for r in rows])}
    if request.method == "POST":
        n = 0
        with transaction.atomic():
            for r in rows:
                st = request.POST.get(f"st_{r['line'].id}", "")
                if st not in AttendanceStatus.values:
                    continue
                late = request.POST.get(f"late_{r['line'].id}", "0")
                Attendance.objects.update_or_create(line=r["line"], date=date, shift=shift, defaults={
                    "status": st, "minutes_late": int(late) if late.isdigit() else 0,
                    "note": request.POST.get(f"note_{r['line'].id}", "")[:200], "marked_by": request.user})
                n += 1
        AuditLog.objects.create(org=request.org, user=request.user, action="attendance",
                                detail={"date": str(date), "shift": shift, "marked": n})
        messages.success(request, f"Attendance saved for {n} people.")
        return redirect(f"{request.path}?date={date}&shift={shift}")
    for r in rows:
        r["att"] = existing.get(r["line"].id)
    groups = {}
    for r in rows:
        groups.setdefault(r["unit"], []).append(r)
    return render(request, "roster/attendance.html", {
        "date": date, "shift": shift, "groups": list(groups.items()), "statuses": AttendanceStatus.choices,
        "period": period_for_day, "prev": date - dt.timedelta(days=1), "next": date + dt.timedelta(days=1),
        "marked": len(existing), "total": len(rows),
    })


# --------------------------------------------------------------------------- reports

@login_required
def absence(request):
    m = _m(request)
    if not perms.can_view_reports(m):
        raise PermissionDenied
    period = _period(request)
    try:
        start = dt.date.fromisoformat(request.GET["from"])
        end = dt.date.fromisoformat(request.GET["to"])
    except (KeyError, ValueError):
        start, end = (period.start_date, period.end_date) if period else (dt.date.today().replace(day=1), dt.date.today())
    if end < start:
        start, end = end, start
    units = perms.visible_units(m, Unit.objects.filter(org=request.org, active=True))
    if request.GET.get("unit"):
        units = units.filter(pk=request.GET["unit"])
    rep = absence_report(request.org, list(units), start, end)
    if request.GET.get("export") == "xlsx":
        resp = HttpResponse(absence_to_xlsx(rep, start, end),
                            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp["Content-Disposition"] = f'attachment; filename="absence {start} to {end}.xlsx"'
        return resp
    return render(request, "roster/absence.html", {
        "rep": rep, "start": start, "end": end,
        "all_units": perms.visible_units(m, Unit.objects.filter(org=request.org, active=True)),
        "unit_id": request.GET.get("unit", ""), "periods": Period.objects.filter(org=request.org)[:6],
    })
