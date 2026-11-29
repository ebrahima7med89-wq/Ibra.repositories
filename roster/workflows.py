"""Off-duty / leave requests and shift swaps.

Leave:  staff → head nurse approves → cells written (locked) → scheduler treats them as fixed.
Swap:   staff → colleague accepts → head nurse approves → both people's cells exchanged.
"""
import datetime as dt

from django.db import transaction
from django.utils import timezone

from .coverage import coverage_warnings, get_rules
from .models import (
    Assignment, AuditLog, LeaveRequest, Period, RequestStatus, RosterLine, SwapRequest, SwapStatus,
)
from .services import code_map, set_cell


class WorkflowError(ValueError):
    pass


def _log(org, user, action, roster=None, **detail):
    AuditLog.objects.create(org=org, user=user, action=action, roster=roster, detail=detail)


def employee_lines(employee, unit=None, period=None):
    qs = RosterLine.objects.filter(employee=employee).select_related("roster__period", "roster__unit", "section")
    if unit:
        qs = qs.filter(roster__unit=unit)
    if period:
        qs = qs.filter(roster__period=period)
    return qs


def cell_code(line, date):
    a = Assignment.objects.filter(line=line, date=date).first()
    return a.code if a else ""


# --------------------------------------------------------------------------- leave

def create_leave(user, employee, unit, start, end, code, reason=""):
    if end < start:
        raise WorkflowError("The end date is before the start date.")
    if (end - start).days > 62:
        raise WorkflowError("A single request can cover at most 2 months.")
    if start < dt.date.today() - dt.timedelta(days=1) and code == "R":
        raise WorkflowError("Off-duty requests must be for future dates.")
    if LeaveRequest.objects.filter(employee=employee, status__in=[RequestStatus.PENDING, RequestStatus.APPROVED],
                                   start_date__lte=end, end_date__gte=start).exists():
        raise WorkflowError("You already have a request covering some of these dates.")
    req = LeaveRequest.objects.create(org=unit.org, employee=employee, unit=unit, start_date=start, end_date=end,
                                      code=code, reason=reason, created_by=user)
    _log(unit.org, user, "leave_request", employee=str(employee), dates=f"{start}→{end}", code=code)
    return req


def is_late(req):
    """Asked after the unit's request deadline for the period that contains the first date."""
    period = Period.objects.filter(org=req.org, start_date__lte=req.start_date, end_date__gte=req.start_date).first()
    start = period.start_date if period else req.start_date
    deadline = start - dt.timedelta(days=get_rules(req.unit).request_deadline_days)
    return req.created_at.date() > deadline


def leave_preview(req):
    """What approving would change: cells overwritten and coverage warnings."""
    changes, warnings = [], []
    by_roster = {}
    for line in employee_lines(req.employee, req.unit):
        p = line.roster.period
        for d in req.days:
            if p.start_date <= d <= p.end_date:
                old = cell_code(line, d)
                changes.append({"line": line, "date": d, "old": old, "new": req.code})
                by_roster.setdefault(line.roster_id, (line.roster, {}))[1][(line.id, d)] = req.code
    for roster, overrides in by_roster.values():
        warnings += coverage_warnings(roster, overrides)
    return changes, warnings


@transaction.atomic
def decide_leave(user, req, approve, note=""):
    if req.status != RequestStatus.PENDING:
        raise WorkflowError("This request was already decided.")
    req.status = RequestStatus.APPROVED if approve else RequestStatus.REJECTED
    req.decided_by, req.decided_at, req.decision_note = user, timezone.now(), note
    req.save()
    written = apply_leave(req) if approve else 0
    _log(req.org, user, "leave_" + req.status, employee=str(req.employee), dates=f"{req.start_date}→{req.end_date}",
         code=req.code, cells=written, note=note)
    return written


def apply_leave(req):
    cmap = code_map(req.org)
    n = 0
    for c in leave_preview(req)[0]:
        set_cell(c["line"], c["date"], req.code, cmap, source="request", locked=True)
        n += 1
    return n


def apply_approved_leave_to_period(period):
    for req in LeaveRequest.objects.filter(org=period.org, status=RequestStatus.APPROVED,
                                           start_date__lte=period.end_date, end_date__gte=period.start_date):
        apply_leave(req)


@transaction.atomic
def cancel_leave(user, req):
    if req.status not in (RequestStatus.PENDING, RequestStatus.APPROVED):
        raise WorkflowError("Nothing to cancel.")
    was_approved = req.status == RequestStatus.APPROVED
    req.status = RequestStatus.CANCELLED
    req.save()
    if was_approved:  # free the cells again (only those still holding this request's code)
        for line in employee_lines(req.employee, req.unit):
            Assignment.objects.filter(line=line, date__in=req.days, code=req.code, source="request").delete()
    _log(req.org, user, "leave_cancelled", employee=str(req.employee), dates=f"{req.start_date}→{req.end_date}")


# --------------------------------------------------------------------------- swaps

def _swap_lines(swap):
    a = RosterLine.objects.filter(roster=swap.roster, employee=swap.requester).first()
    b = RosterLine.objects.filter(roster=swap.roster, employee=swap.partner).first()
    if not a or not b:
        raise WorkflowError("Both people must be on the same unit roster.")
    return a, b


def _swap_dates(swap):
    return sorted({swap.requester_date, swap.partner_date})


def _current_codes(swap):
    a, b = _swap_lines(swap)
    return {f"{who}|{d.isoformat()}": cell_code(line, d) for who, line in (("r", a), ("p", b))
            for d in _swap_dates(swap)}


def create_swap(user, roster, requester, partner, requester_date, partner_date, reason=""):
    if requester == partner:
        raise WorkflowError("Choose a colleague.")
    p = roster.period
    for d in (requester_date, partner_date):
        if not (p.start_date <= d <= p.end_date):
            raise WorkflowError("Dates must be inside the roster period.")
    if requester_date < dt.date.today():
        raise WorkflowError("You can only swap future shifts.")
    swap = SwapRequest(org=roster.unit.org, roster=roster, requester=requester, partner=partner,
                       requester_date=requester_date, partner_date=partner_date, reason=reason)
    a, b = _swap_lines(swap)
    cmap = code_map(roster.unit.org)

    def works(line, d):
        sc = cmap.get(cell_code(line, d))
        return bool(sc and (sc.is_day or sc.is_night))
    if not works(a, requester_date):
        raise WorkflowError("You have no shift on the date you want to give away.")
    if requester_date != partner_date and not works(b, partner_date):
        raise WorkflowError("Your colleague has no shift on the date you want to take.")
    if requester_date == partner_date and cell_code(a, requester_date) == cell_code(b, partner_date):
        raise WorkflowError("You both have the same shift that day — nothing to swap.")
    swap.snapshot = _current_codes(swap)
    swap.save()
    _log(swap.org, user, "swap_request", roster=roster, requester=str(requester), partner=str(partner),
         dates=f"{requester_date}/{partner_date}")
    return swap


def swap_result(swap):
    """{(line_id, date): new_code} after exchanging the two people's cells on the swap dates."""
    a, b = _swap_lines(swap)
    out = {}
    for d in _swap_dates(swap):
        out[(a.id, d)] = cell_code(b, d)
        out[(b.id, d)] = cell_code(a, d)
    return out


def swap_warnings(swap):
    warnings = coverage_warnings(swap.roster, swap_result(swap))
    # rest rule: nobody may end up on a day shift right after a night
    cmap = code_map(swap.org)
    for line in _swap_lines(swap):
        res = swap_result(swap)
        for d in _swap_dates(swap):
            for prev, nxt in ((d - dt.timedelta(days=1), d), (d, d + dt.timedelta(days=1))):
                pc = cmap.get(res.get((line.id, prev), cell_code(line, prev)))
                nc = cmap.get(res.get((line.id, nxt), cell_code(line, nxt)))
                if pc and nc and pc.is_night and nc.is_day:
                    msg = f"{line.name} would work a day shift right after a night ({nxt:%d %b})"
                    if msg not in warnings:
                        warnings.append(msg)
    if _current_codes(swap) != swap.snapshot:
        warnings.insert(0, "The roster changed since this swap was requested — check the shifts below.")
    return warnings


@transaction.atomic
def partner_answer(user, swap, accept):
    if swap.status != SwapStatus.AWAITING_PARTNER:
        raise WorkflowError("This swap is no longer waiting for you.")
    swap.status = SwapStatus.AWAITING_APPROVAL if accept else SwapStatus.DECLINED
    swap.partner_answered_at = timezone.now()
    swap.save()
    _log(swap.org, user, "swap_" + ("accepted" if accept else "declined"), roster=swap.roster)


@transaction.atomic
def decide_swap(user, swap, approve, note=""):
    if swap.status != SwapStatus.AWAITING_APPROVAL:
        raise WorkflowError("This swap is not waiting for approval.")
    if approve:
        if _current_codes(swap) != swap.snapshot:
            raise WorkflowError("The roster changed since this swap was requested. Reject it and ask for a new one.")
        cmap = code_map(swap.org)
        lines = {l.id: l for l in _swap_lines(swap)}
        for (line_id, d), code in swap_result(swap).items():
            # an empty result becomes a locked "R" (off) so the scheduler cannot refill it
            set_cell(lines[line_id], d, code or "R", cmap, source="request", locked=True)
    swap.status = SwapStatus.APPROVED if approve else SwapStatus.REJECTED
    swap.decided_by, swap.decided_at, swap.decision_note = user, timezone.now(), note
    swap.save()
    _log(swap.org, user, "swap_" + swap.status, roster=swap.roster, requester=str(swap.requester),
         partner=str(swap.partner), note=note)


def cancel_swap(user, swap):
    if swap.status not in (SwapStatus.AWAITING_PARTNER, SwapStatus.AWAITING_APPROVAL):
        raise WorkflowError("This swap can no longer be cancelled.")
    swap.status = SwapStatus.CANCELLED
    swap.save()
    _log(swap.org, user, "swap_cancelled", roster=swap.roster)


def pending_counts(m):
    """Badge numbers for the sidebar."""
    from . import permissions as perms
    out = {"approvals": 0, "my_swaps": 0}
    if m is None:
        return out
    units = perms.decision_units(m)
    if units is not None:
        out["approvals"] = (LeaveRequest.objects.filter(org=m.org, status=RequestStatus.PENDING, unit__in=units).count()
                            + SwapRequest.objects.filter(org=m.org, status=SwapStatus.AWAITING_APPROVAL,
                                                         roster__unit__in=units).count())
    if m.employee_id:
        out["my_swaps"] = SwapRequest.objects.filter(partner_id=m.employee_id,
                                                     status=SwapStatus.AWAITING_PARTNER).count()
    return out


def current_roster_for(employee, date=None):
    date = date or dt.date.today()
    line = (RosterLine.objects.filter(employee=employee, roster__period__end_date__gte=date)
            .select_related("roster__unit", "roster__period").order_by("roster__period__start_date").first())
    return line.roster if line else None

