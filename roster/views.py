import datetime as dt
import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Max, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import permissions as perms
from . import services
from .exporter import roster_to_xlsx
from .coverage import roster_coverage
from .models import (
    Assignment, LeaveRequest, SwapRequest,
    DEFAULT_TARGET_HOURS, AuditLog, Employee, Level, ManpowerRequirement,
    Membership, Period, RosterLine, RosterStatus, Section, Unit, UnitRoster,
)


# --------------------------------------------------------------------------- helpers

def _m(request):
    if request.membership is None:
        raise PermissionDenied("Your account is not linked to any hospital yet. Ask an administrator.")
    return request.membership


def _period(request):
    org = request.org
    pid = request.GET.get("period") or request.session.get("period_id")
    p = Period.objects.filter(org=org, pk=pid).first() if pid else None
    if not p:
        p = services.period_for_date(org, dt.date.today()) or Period.objects.filter(org=org).first()
    if p:
        request.session["period_id"] = p.pk
    return p


def _date(request, period):
    try:
        return dt.date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        today = dt.date.today()
        if period and not (period.start_date <= today <= period.end_date):
            return period.start_date
        return today


def _log(request, action, roster=None, **detail):
    AuditLog.objects.create(org=request.org, user=request.user, action=action, roster=roster, detail=detail)


def _roster(request, pk):
    roster = get_object_or_404(UnitRoster.objects.select_related("unit", "period"), pk=pk,
                               unit__org=request.org)
    if not perms.can_view_unit(_m(request), roster.unit):
        raise PermissionDenied
    return roster


def _require_reports(request):
    if not perms.can_view_reports(_m(request)):
        raise PermissionDenied


# --------------------------------------------------------------------------- pages

@login_required
def dashboard(request):
    m = _m(request)
    period = _period(request)
    if m.role == "staff":
        return redirect("home")
    rosters = []
    warnings = []
    if period:
        units = perms.visible_units(m, Unit.objects.filter(org=request.org, active=True))
        rosters = (UnitRoster.objects.filter(period=period, unit__in=units).select_related("unit")
                   .annotate(n_lines=Count("lines", distinct=True),
                             n_cells=Count("lines__assignments", distinct=True)))
        if perms.can_manage_periods(m):
            warnings = services.period_warnings(period)
    return render(request, "roster/dashboard.html", {
        "period": period,
        "periods": Period.objects.filter(org=request.org),
        "rosters": rosters,
        "warnings": warnings,
        "status_counts": {s: sum(1 for r in rosters if r.status == s) for s in RosterStatus.values},
    })


@login_required
def roster_view(request, pk):
    m = _m(request)
    roster = _roster(request, pk)
    grid = services.roster_grid(roster)
    own_only = not perms.can_see_whole_roster(m, roster.unit)
    if own_only:
        for s in grid["sections"]:
            s["lines"] = [l for l in s["lines"] if m.employee_id and l["line"].employee_id == m.employee_id]
        grid["sections"] = [s for s in grid["sections"] if s["lines"]]
    weekend = request.org.weekend_set
    days = [{"date": d, "iso": d.isoformat(), "weekend": d.weekday() in weekend} for d in grid["days"]]
    for s in grid["sections"]:
        s["totals"] = list(zip(days, s["day_totals"], s["night_totals"]))
        s["has_day"], s["has_night"] = any(s["day_totals"]), any(s["night_totals"])
        for l in s["lines"]:
            l["row"] = [(d, l["cells"].get(d["iso"], ""), d["iso"] in l["locked"]) for d in days]
            l["mine"] = bool(m.employee_id and l["line"].employee_id == m.employee_id)
    codes = [{"code": c.code, "label": c.label, "color": c.color, "units": float(c.shift_units),
              "hours": float(c.hours), "day": c.is_day, "night": c.is_night}
             for c in grid["codes"].values()]
    editable = perms.can_edit_roster(m, roster)
    cov = roster_coverage(roster) if not own_only else None
    if cov:
        short_by_day = {}
        for sf in cov["shortfalls"]:
            short_by_day.setdefault(sf["date"], []).append(f"{sf['shift']} {sf['role']}: {sf['count']}/{sf['min']}")
        cov["strip"] = [{"d": d, "issues": short_by_day.get(d["date"], [])} for d in days]
    return render(request, "roster/roster.html", {
        "coverage": cov,
        "schedule_report": request.session.pop(f"sched_{roster.pk}", None),
        "can_generate": perms.can_run_scheduler(m, roster),
        "can_edit_rules": perms.can_edit_rules(m, roster.unit),
        "pending_requests": LeaveRequest.objects.filter(unit=roster.unit, status="pending").count()
                            + SwapRequest.objects.filter(roster=roster, status="approval").count(),
        "roster": roster, "period": roster.period, "days": days, "sections": grid["sections"],
        "codes": codes, "codes_json": json.dumps(codes), "editable": editable,
        "own_only": own_only,
        "can_submit": perms.can_submit(m, roster),
        "can_approve": perms.can_approve(m, roster),
        "can_reopen": perms.can_reopen(m, roster),
        "levels": Level.choices,
        "siblings": UnitRoster.objects.filter(period=roster.period,
                                              unit__in=perms.visible_units(m, Unit.objects.filter(org=request.org)))
                    .select_related("unit") if not own_only else [],
        "audit": AuditLog.objects.filter(roster=roster).select_related("user")[:15] if not own_only else [],
    })


@login_required
def roster_export(request, pk):
    roster = _roster(request, pk)
    if not perms.can_see_whole_roster(_m(request), roster.unit):
        raise PermissionDenied
    data = roster_to_xlsx(roster)
    resp = HttpResponse(data, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{roster.unit.code} {roster.period}.xlsx"'
    return resp


@login_required
def my_schedule(request):
    m = _m(request)
    period = _period(request)
    lines = []
    if m.employee_id and period:
        cmap = services.code_map(request.org)
        for l in RosterLine.objects.filter(roster__period=period, employee_id=m.employee_id).select_related(
                "roster__unit", "section"):
            cells = {a.date.isoformat(): a.code for a in l.assignments.all()}
            lines.append({"line": l, "cells": cells, "stats": services.line_stats(cells, l, cmap),
                          "cells_json": json.dumps(cells).replace("<", "\\u003c")})
    days = period.days if period else []
    return render(request, "roster/my_schedule.html", {
        "period": period, "periods": Period.objects.filter(org=request.org),
        "days": [{"date": d, "iso": d.isoformat(), "weekend": d.weekday() in request.org.weekend_set}
                 for d in days],
        "lines": lines,
        "colors": {c.code: c.color for c in services.code_map(request.org).values()},
        "splits": [c.code for c in services.code_map(request.org).values() if c.is_day and c.is_night],
    })


@login_required
def allocation(request):
    _require_reports(request)
    period = _period(request)
    date = _date(request, period)
    data = services.daily_allocation(request.org, date)
    # print: one portrait page per shift
    data["pages"] = [{"label": label, "key": key, "supervisors": data["supervisors"][key], "totals": data["totals"][key],
                      "rows": [(row["unit"], row[key]) for row in data["table"]]}
                     for label, key in (("Day shift", "day"), ("Night shift", "night"))]
    return render(request, "roster/allocation.html", {"date": date, **data,
                                                       "prev": date - dt.timedelta(days=1),
                                                       "next": date + dt.timedelta(days=1)})


@login_required
def meals(request):
    _require_reports(request)
    period = _period(request)
    date = _date(request, period)
    data = services.meals_list(request.org, date)
    if request.GET.get("export") == "xlsx":
        from .exporter import meals_to_xlsx
        resp = HttpResponse(meals_to_xlsx(request.org, date, data),
                            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        resp["Content-Disposition"] = f'attachment; filename="meals {date}.xlsx"'
        return resp
    return render(request, "roster/meals.html", {"date": date, **data,
                                                  "prev": date - dt.timedelta(days=1),
                                                  "next": date + dt.timedelta(days=1)})


@login_required
def manpower(request):
    m = _m(request)
    _require_reports(request)
    period = _period(request)
    if request.method == "POST":
        if not perms.can_edit_manpower(m):
            raise PermissionDenied
        with transaction.atomic():
            for key, val in request.POST.items():
                if key.startswith("req_"):
                    _, unit_id, level = key.split("_", 2)
                    unit = get_object_or_404(Unit, pk=unit_id, org=request.org)
                    ManpowerRequirement.objects.update_or_create(
                        unit=unit, level=level, defaults={"required": max(0, int(val or 0))})
        _log(request, "manpower_update")
        messages.success(request, "Required manpower saved.")
        return redirect("manpower")
    rows = services.manpower(request.org, period)
    return render(request, "roster/manpower.html", {
        "period": period, "periods": Period.objects.filter(org=request.org), "rows": rows,
        "levels": services.MANPOWER_LEVELS, "level_labels": [Level(l).label for l in services.MANPOWER_LEVELS],
        "editable": perms.can_edit_manpower(m),
        "totals": {"current": sum(r["current"] for r in rows), "required": sum(r["required"] for r in rows)},
    })


@login_required
def organization(request):
    _require_reports(request)
    period = _period(request)
    leaders = Membership.objects.filter(org=request.org, role__in=["admin", "don"]).select_related("user", "employee")
    return render(request, "roster/organization.html", {
        "period": period, "periods": Period.objects.filter(org=request.org),
        "units": services.org_chart(request.org, period), "leaders": leaders,
    })


@login_required
def audit_log(request):
    m = _m(request)
    if not perms.can_manage_periods(m):
        raise PermissionDenied
    return render(request, "roster/audit.html", {
        "entries": AuditLog.objects.filter(org=request.org).select_related("user", "roster__unit")[:300]})


# --------------------------------------------------------------------------- actions

@login_required
@require_POST
def new_period(request):
    if not perms.can_manage_periods(_m(request)):
        raise PermissionDenied
    period, created = services.create_next_period(request.org)
    _log(request, "period_create", period=str(period))
    messages.success(request, f"{'Created' if created else 'Opened'} roster period {period}. "
                              "Staff lists were copied from the previous period; shifts start empty.")
    request.session["period_id"] = period.pk
    return redirect("dashboard")


@login_required
@require_POST
def roster_action(request, pk, action):
    m = _m(request)
    roster = _roster(request, pk)
    note = request.POST.get("note", "").strip()
    now = timezone.now()
    if action == "submit" and perms.can_submit(m, roster):
        roster.status, roster.submitted_by, roster.submitted_at = RosterStatus.SUBMITTED, request.user, now
        msg = "Roster submitted for approval."
    elif action == "approve" and perms.can_approve(m, roster):
        roster.status, roster.approved_by, roster.approved_at = RosterStatus.APPROVED, request.user, now
        msg = "Roster approved and locked."
    elif action == "reopen" and perms.can_reopen(m, roster):
        roster.status = RosterStatus.DRAFT
        msg = "Roster returned to draft for changes."
    else:
        raise PermissionDenied
    roster.review_note = note or roster.review_note
    roster.save()
    _log(request, f"roster_{action}", roster=roster, note=note)
    messages.success(request, msg)
    return redirect("roster", pk=roster.pk)


def _editable_roster(request, pk):
    roster = _roster(request, pk)
    if not perms.can_edit_roster(_m(request), roster):
        raise PermissionDenied("This roster is locked or you are not allowed to edit it.")
    return roster


@login_required
@require_POST
def line_add(request, pk):
    roster = _editable_roster(request, pk)
    section = get_object_or_404(Section, pk=request.POST.get("section"), unit=roster.unit)
    staff_no = request.POST.get("staff_no", "").strip()
    name = request.POST.get("name", "").strip()
    employee = None
    if staff_no:
        employee = Employee.objects.filter(org=request.org, staff_no=staff_no).first()
        if not employee:
            employee = Employee.objects.create(org=request.org, staff_no=int(staff_no), name_en=name)
    elif not name:
        messages.error(request, "Enter an employee ID or a name.")
        return redirect("roster", pk=pk)
    order = (roster.lines.filter(section=section).aggregate(x=Max("sort_order"))["x"] or 0) + 1
    line = RosterLine.objects.create(
        roster=roster, section=section, employee=employee, name_override="" if employee else name,
        sort_order=order, target_hours=DEFAULT_TARGET_HOURS.get(section.level, 204))
    _log(request, "line_add", roster=roster, name=line.name, section=section.title)
    messages.success(request, f"Added {line.name} to {section.title}.")
    return redirect("roster", pk=pk)


@login_required
@require_POST
def roster_upload(request, pk):
    from .excel_upload import UploadError, upload_roster
    roster = _editable_roster(request, pk)
    f = request.FILES.get("file")
    if not f:
        messages.error(request, "Choose an Excel file first.")
        return redirect("roster", pk=pk)
    if f.size > 25 * 1024 * 1024:
        messages.error(request, "That file is larger than 25 MB.")
        return redirect("roster", pk=pk)
    try:
        rep = upload_roster(roster, f, request.POST.get("sheet", ""), request.user)
    except UploadError as e:
        messages.error(request, str(e))
        return redirect("roster", pk=pk)
    _log(request, "excel_upload", roster=roster, sheet=rep["sheet"], people=rep["people"],
         written=rep["written"], added=len(rep["added"]))
    msg = (f"Uploaded sheet “{rep['sheet']}”: {rep['people']} people, {rep['written']} shifts written, "
           f"{rep['cleared']} days cleared.")
    if rep["added"]:
        msg += f" Added to the roster: {', '.join(rep['added'])}."
    if rep["skipped_codes"]:
        msg += " Not shift codes, left as they were: " + ", ".join(
            f"“{k}” ×{v}" for k, v in sorted(rep["skipped_codes"].items(), key=lambda x: -x[1])[:8]) + "."
    messages.success(request, msg)
    return redirect("roster", pk=pk)


@login_required
@require_POST
def line_update(request, pk, line_id):
    roster = _editable_roster(request, pk)
    line = get_object_or_404(RosterLine, pk=line_id, roster=roster)
    if "remove" in request.POST:
        _log(request, "line_remove", roster=roster, name=line.name)
        line.delete()
        messages.success(request, "Row removed.")
        return redirect("roster", pk=pk)
    sec = request.POST.get("section")
    if sec:
        line.section = get_object_or_404(Section, pk=sec, unit=roster.unit)
    if request.POST.get("target_hours"):
        line.target_hours = request.POST["target_hours"]
    if "move" in request.POST:
        siblings = list(roster.lines.filter(section=line.section).order_by("sort_order", "id"))
        i = siblings.index(line)
        j = i - 1 if request.POST["move"] == "up" else i + 1
        if 0 <= j < len(siblings):
            siblings[i], siblings[j] = siblings[j], siblings[i]
        for n, l in enumerate(siblings):
            RosterLine.objects.filter(pk=l.pk).update(sort_order=n)
        line.sort_order = siblings.index(line)
    line.save()
    _log(request, "line_update", roster=roster, name=line.name)
    return redirect("roster", pk=pk)


@login_required
@require_POST
def section_add(request, pk):
    roster = _editable_roster(request, pk)
    title = request.POST.get("title", "").strip()
    level = request.POST.get("level")
    if not title or level not in Level.values:
        messages.error(request, "Section needs a title and a level.")
        return redirect("roster", pk=pk)
    order = (roster.unit.sections.aggregate(x=Max("sort_order"))["x"] or 0) + 1
    Section.objects.create(unit=roster.unit, title=title, level=level, sort_order=order)
    _log(request, "section_add", roster=roster, title=title)
    return redirect("roster", pk=pk)


@login_required
@require_POST
def api_cells(request, pk):
    """Save one or many cells: {"cells": [{"line": 1, "date": "2026-11-16", "code": "D"}, ...]}"""
    roster = _roster(request, pk)
    if not perms.can_edit_roster(_m(request), roster):
        return JsonResponse({"error": "This roster is locked or you are not allowed to edit it."}, status=403)
    try:
        payload = json.loads(request.body)
        cells = payload["cells"]
    except (ValueError, KeyError):
        return JsonResponse({"error": "Bad request"}, status=400)
    if len(cells) > 2000:
        return JsonResponse({"error": "Too many cells in one request"}, status=400)
    cmap = services.code_map(request.org)
    lines = {l.id: l for l in roster.lines.select_related("roster__period")}
    op = payload.get("op", "set")
    if op in ("lock", "unlock"):
        q = Q()
        for c in cells:
            if int(c["line"]) in lines:
                q |= Q(line_id=int(c["line"]), date=c["date"])
        n = Assignment.objects.filter(q, line__roster=roster).update(locked=(op == "lock")) if q else 0
        _log(request, op, roster=roster, count=n)
        return JsonResponse({"saved": [], "stats": {}, "updated": n})
    saved, changed_lines = [], set()
    try:
        with transaction.atomic():
            for c in cells:
                line = lines.get(int(c["line"]))
                if not line:
                    raise ValueError("Row not found in this roster")
                code = services.set_cell(line, dt.date.fromisoformat(c["date"]), c.get("code", ""), cmap)
                saved.append({"line": line.id, "date": c["date"], "code": code})
                changed_lines.add(line.id)
    except (ValueError, KeyError, TypeError) as e:
        return JsonResponse({"error": str(e)}, status=400)
    _log(request, "cells", roster=roster, count=len(saved),
         sample=[f"{lines[s['line']].name} {s['date']} {s['code'] or '∅'}" for s in saved[:5]])
    stats = {}
    for lid in changed_lines:
        l = lines[lid]
        cells_now = {a.date.isoformat(): a.code for a in l.assignments.all()}
        stats[lid] = services.line_stats(cells_now, l, cmap)
    return JsonResponse({"saved": saved, "stats": stats})


@login_required
def api_employees(request):
    _m(request)
    q = request.GET.get("q", "").strip()
    qs = Employee.objects.filter(org=request.org, active=True)
    if q:
        f = Q(name_en__icontains=q) | Q(name_ar__icontains=q) | Q(job_title__icontains=q)
        if q.isdigit():
            f |= Q(staff_no=int(q))
        qs = qs.filter(f)
    return JsonResponse({"results": [
        {"staff_no": e.staff_no, "name": e.display_name, "name_ar": e.name_ar, "job": e.job_title}
        for e in qs[:20]]})


@login_required
@require_POST
def switch_org(request, org_id):
    if Membership.objects.filter(user=request.user, org_id=org_id).exists():
        request.session["org_id"] = org_id
        request.session.pop("period_id", None)
    return redirect("home")
