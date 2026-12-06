"""Pages for staff requests (off duty, leave, swaps) and the head-nurse approval queue."""
import datetime as dt

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import permissions as perms
from . import workflows as wf
from .models import (
    Assignment, LeaveRequest, RequestStatus, RosterLine, SwapRequest, SwapStatus, UnitRoster,
)
from .services import code_map


def _m(request):
    if request.membership is None:
        raise PermissionDenied("Your account is not linked to a hospital yet.")
    return request.membership


def _back(request):
    """Return to the page the form came from, but never to another website."""
    nxt = request.POST.get("next", "")
    ok = url_has_allowed_host_and_scheme(nxt, {request.get_host()}, request.is_secure())
    return redirect(nxt if ok else "my_requests")


def _parse_date(s):
    try:
        return dt.date.fromisoformat(s)
    except (TypeError, ValueError):
        raise wf.WorkflowError("Please choose valid dates.")


# --------------------------------------------------------------------------- staff side

@login_required
def my_requests(request):
    m = _m(request)
    if not perms.can_make_requests(m):
        messages.error(request, "Your login is not linked to an employee record, so you cannot make requests.")
        return redirect("home")
    emp = m.employee
    today = dt.date.today()
    lines = (RosterLine.objects.filter(employee=emp, roster__period__end_date__gte=today)
             .select_related("roster__unit", "roster__period").order_by("roster__period__start_date"))
    units = {l.roster.unit for l in lines} or set(m.units.all())
    cmap = code_map(request.org)
    # my upcoming working days, for the swap form
    my_shifts = []
    for l in lines:
        for a in l.assignments.filter(date__gte=today).order_by("date"):
            sc = cmap.get(a.code)
            if sc and (sc.is_day or sc.is_night):
                my_shifts.append({"roster": l.roster, "date": a.date, "code": a.code})
    colleagues = {}
    for l in lines:
        colleagues[l.roster_id] = [x for x in l.roster.lines.select_related("employee")
                                   if x.employee_id and x.employee_id != emp.id]
    return render(request, "roster/requests.html", {
        "units": sorted(units, key=lambda u: u.sort_order),
        "leave_types": LeaveRequest.TYPES,
        "leaves": LeaveRequest.objects.filter(employee=emp).select_related("unit", "decided_by")[:30],
        "swaps_out": SwapRequest.objects.filter(requester=emp).select_related("partner", "roster__unit")[:30],
        "swaps_in": SwapRequest.objects.filter(partner=emp).select_related("requester", "roster__unit")[:30],
        "my_shifts": my_shifts[:60],
        "rosters": [l.roster for l in lines],
        "colleagues": colleagues,
        "today": today,
    })


@login_required
@require_POST
def leave_create(request):
    m = _m(request)
    if not perms.can_make_requests(m):
        raise PermissionDenied
    try:
        unit = get_object_or_404(perms_units(m), pk=request.POST.get("unit"))
        code = request.POST.get("code", "R")
        if code not in dict(LeaveRequest.TYPES):
            raise wf.WorkflowError("Choose a request type.")
        start = _parse_date(request.POST.get("start"))
        end = _parse_date(request.POST.get("end") or request.POST.get("start"))
        wf.create_leave(request.user, m.employee, unit, start, end, code, request.POST.get("reason", "").strip())
        messages.success(request, "Request sent to your head nurse.")
    except wf.WorkflowError as e:
        messages.error(request, str(e))
    return redirect("my_requests")


def perms_units(m):
    """Units a staff member may file requests for: the ones they are rostered in, or assigned to."""
    from .models import Unit
    ids = set(RosterLine.objects.filter(employee_id=m.employee_id).values_list("roster__unit_id", flat=True))
    ids |= set(m.units.values_list("id", flat=True))
    return Unit.objects.filter(org=m.org, id__in=ids)


@login_required
@require_POST
def leave_cancel(request, pk):
    m = _m(request)
    req = get_object_or_404(LeaveRequest, pk=pk, org=request.org)
    if req.employee_id != m.employee_id and not perms.can_decide_for_unit(m, req.unit):
        raise PermissionDenied
    try:
        wf.cancel_leave(request.user, req)
        messages.success(request, "Request cancelled.")
    except wf.WorkflowError as e:
        messages.error(request, str(e))
    return _back(request)


@login_required
@require_POST
def swap_create(request):
    m = _m(request)
    if not perms.can_make_requests(m):
        raise PermissionDenied
    try:
        roster = get_object_or_404(UnitRoster, pk=request.POST.get("roster"), unit__org=request.org)
        if not RosterLine.objects.filter(roster=roster, employee_id=m.employee_id).exists():
            raise PermissionDenied
        partner_line = get_object_or_404(RosterLine, roster=roster, employee_id=request.POST.get("partner"))
        my_date = _parse_date(request.POST.get("my_date"))
        their_date = _parse_date(request.POST.get("their_date") or request.POST.get("my_date"))
        wf.create_swap(request.user, roster, m.employee, partner_line.employee, my_date, their_date,
                       request.POST.get("reason", "").strip())
        messages.success(request, f"Swap request sent to {partner_line.name}. "
                                  "After they accept, your head nurse approves it.")
    except wf.WorkflowError as e:
        messages.error(request, str(e))
    return redirect("my_requests")


@login_required
@require_POST
def swap_answer(request, pk):
    m = _m(request)
    swap = get_object_or_404(SwapRequest, pk=pk, org=request.org)
    if swap.partner_id != m.employee_id:
        raise PermissionDenied
    try:
        wf.partner_answer(request.user, swap, request.POST.get("answer") == "accept")
        messages.success(request, "Answer sent.")
    except wf.WorkflowError as e:
        messages.error(request, str(e))
    return _back(request)


@login_required
@require_POST
def swap_cancel(request, pk):
    m = _m(request)
    swap = get_object_or_404(SwapRequest, pk=pk, org=request.org)
    if swap.requester_id != m.employee_id and not perms.can_decide_for_unit(m, swap.roster.unit):
        raise PermissionDenied
    try:
        wf.cancel_swap(request.user, swap)
        messages.success(request, "Swap cancelled.")
    except wf.WorkflowError as e:
        messages.error(request, str(e))
    return _back(request)


@login_required
def api_colleague_codes(request, pk):
    """Codes of everyone on a roster for one date — used by the swap form."""
    m = _m(request)
    roster = get_object_or_404(UnitRoster, pk=pk, unit__org=request.org)
    if not RosterLine.objects.filter(roster=roster, employee_id=m.employee_id).exists() and \
            not perms.can_view_unit(m, roster.unit):
        raise PermissionDenied
    try:
        d = dt.date.fromisoformat(request.GET.get("date", ""))
    except ValueError:
        return JsonResponse({"codes": {}})
    codes = {str(a.line.employee_id): a.code for a in
             Assignment.objects.filter(line__roster=roster, date=d, line__employee__isnull=False).select_related("line")}
    return JsonResponse({"codes": codes})


# --------------------------------------------------------------------------- head nurse side

@login_required
def approvals(request):
    m = _m(request)
    units = perms.decision_units(m)
    if units is None:
        raise PermissionDenied
    leaves = LeaveRequest.objects.filter(org=request.org, unit__in=units, status=RequestStatus.PENDING) \
        .select_related("employee", "unit").order_by("start_date")
    swaps = SwapRequest.objects.filter(org=request.org, roster__unit__in=units,
                                       status__in=[SwapStatus.AWAITING_APPROVAL, SwapStatus.AWAITING_PARTNER]) \
        .select_related("requester", "partner", "roster__unit").order_by("requester_date")
    leave_items = []
    for r in leaves:
        changes, warnings = wf.leave_preview(r)
        leave_items.append({"r": r, "changes": changes, "warnings": warnings, "late": wf.is_late(r),
                            "overwrites": [c for c in changes if c["old"] and c["old"] != r.code]})
    swap_items = []
    for s in swaps:
        try:
            a, b = wf._swap_lines(s)
            dates = sorted({s.requester_date, s.partner_date})
            result = wf.swap_result(s)
            rows = [{"name": line.name, "cells": [{"date": d, "now": wf.cell_code(line, d),
                                                   "after": result[(line.id, d)]} for d in dates]}
                    for line in (a, b)]
            swap_items.append({"s": s, "rows": rows, "dates": dates,
                               "warnings": wf.swap_warnings(s) if s.status == SwapStatus.AWAITING_APPROVAL else []})
        except wf.WorkflowError as e:
            swap_items.append({"s": s, "rows": [], "dates": [], "warnings": [str(e)]})
    recent = LeaveRequest.objects.filter(org=request.org, unit__in=units).exclude(
        status=RequestStatus.PENDING).select_related("employee", "unit", "decided_by")[:15]
    return render(request, "roster/approvals.html", {
        "leave_items": leave_items, "swap_items": swap_items, "recent": recent})


@login_required
@require_POST
def leave_decide(request, pk):
    m = _m(request)
    req = get_object_or_404(LeaveRequest, pk=pk, org=request.org)
    if not perms.can_decide_for_unit(m, req.unit):
        raise PermissionDenied
    approve = request.POST.get("decision") == "approve"
    try:
        n = wf.decide_leave(request.user, req, approve, request.POST.get("note", "").strip())
        messages.success(request, f"Approved — {n} roster cell{'s' if n != 1 else ''} updated." if approve
                         else "Request rejected.")
    except wf.WorkflowError as e:
        messages.error(request, str(e))
    return redirect("approvals")


@login_required
@require_POST
def swap_decide(request, pk):
    m = _m(request)
    swap = get_object_or_404(SwapRequest, pk=pk, org=request.org)
    if not perms.can_decide_for_unit(m, swap.roster.unit):
        raise PermissionDenied
    approve = request.POST.get("decision") == "approve"
    try:
        wf.decide_swap(request.user, swap, approve, request.POST.get("note", "").strip())
        messages.success(request, "Swap approved — roster updated." if approve else "Swap rejected.")
    except wf.WorkflowError as e:
        messages.error(request, str(e))
    return redirect("approvals")
