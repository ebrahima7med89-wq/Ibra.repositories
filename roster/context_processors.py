from . import permissions as perms
from .workflows import pending_counts


def membership(request):
    m = getattr(request, "membership", None)
    return {
        "membership": m,
        "org": getattr(request, "org", None),
        "can_view_reports": perms.can_view_reports(m),
        "can_manage_periods": perms.can_manage_periods(m),
        "can_approve_requests": perms.decision_units(m) is not None,
        "can_make_requests": perms.can_make_requests(m),
        "can_mark_attendance": m is not None and m.role != "staff",
        "badges": pending_counts(m) if m else {},
        "other_memberships": request.user.memberships.select_related("org").exclude(pk=m.pk)
        if m else [],
    }
