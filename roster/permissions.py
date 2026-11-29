"""Who may do what. Every view asks these functions; nothing else decides access.

Role            View rosters      Edit roster (draft)        Approve / unlock   Manage setup
--------------  ----------------  -------------------------  -----------------  ------------
Administrator   all units         all units, any status      yes                yes
DON / ADON      all units         all units, any status      yes                manpower
Supervisor      all units         own units (e.g. Sup. rota)  no                 no
Head Nurse      own units         own units                  no (submits)       no
Charge Nurse    own units         no                         no                 no
Staff           own row only      no                         no                 no
"""
from .models import Role, RosterStatus

ALL_UNIT_VIEWERS = {Role.ADMIN, Role.DON, Role.SUPERVISOR}
MANAGERS = {Role.ADMIN, Role.DON}


def _unit_ids(m):
    if not hasattr(m, "_unit_ids"):
        m._unit_ids = set(m.units.values_list("id", flat=True))
    return m._unit_ids


def can_view_unit(m, unit):
    if m is None:
        return False
    if m.role in ALL_UNIT_VIEWERS:
        return True
    return unit.id in _unit_ids(m)


def visible_units(m, qs):
    if m.role in ALL_UNIT_VIEWERS:
        return qs
    return qs.filter(id__in=_unit_ids(m))


def can_see_whole_roster(m, unit):
    """Staff see only their own row; everyone else with access sees the whole unit."""
    return can_view_unit(m, unit) and m.role != Role.STAFF


def can_edit_roster(m, roster):
    if m is None:
        return False
    if m.role in MANAGERS:
        return True
    if roster.status != RosterStatus.DRAFT:
        return False
    if m.role in (Role.HEAD_NURSE, Role.SUPERVISOR):
        return roster.unit_id in _unit_ids(m)
    return False


def can_submit(m, roster):
    return roster.status == RosterStatus.DRAFT and can_edit_roster(m, roster)


def can_approve(m, roster):
    return m is not None and m.role in MANAGERS and roster.status == RosterStatus.SUBMITTED


def can_reopen(m, roster):
    return m is not None and m.role in MANAGERS and roster.status != RosterStatus.DRAFT


def can_manage_periods(m):
    return m is not None and m.role in MANAGERS


def can_edit_manpower(m):
    return m is not None and m.role in MANAGERS


def can_view_reports(m):
    """Daily allocation, meals list, manpower and organization pages."""
    return m is not None and m.role != Role.STAFF


# ---------------------------------------------------------------- requests, rules, attendance

def decision_units(m):
    """Units whose requests this person may approve (None = none)."""
    from .models import Unit
    if m is None:
        return None
    if m.role in MANAGERS:
        return Unit.objects.filter(org=m.org)
    if m.role == Role.HEAD_NURSE:
        return m.units.all()
    return None


def can_decide_for_unit(m, unit):
    if m is None:
        return False
    return m.role in MANAGERS or (m.role == Role.HEAD_NURSE and unit.id in _unit_ids(m))


def can_edit_rules(m, unit):
    return can_decide_for_unit(m, unit)


def can_mark_attendance(m, unit):
    if m is None:
        return False
    if m.role in ALL_UNIT_VIEWERS:
        return True
    return m.role in (Role.HEAD_NURSE, Role.CHARGE_NURSE) and unit.id in _unit_ids(m)


def can_run_scheduler(m, roster):
    return can_edit_roster(m, roster)


def can_make_requests(m):
    return m is not None and m.employee_id is not None
