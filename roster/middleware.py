from .models import Membership


class CurrentOrganizationMiddleware:
    """Puts the signed-in user's membership on the request (request.membership / request.org).

    A user can belong to several organizations (SaaS); the active one is kept in the session."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.membership = None
        request.org = None
        if request.user.is_authenticated:
            qs = Membership.objects.select_related("org", "employee").filter(user=request.user)
            org_id = request.session.get("org_id")
            m = (qs.filter(org_id=org_id).first() if org_id else None) or qs.first()
            if m:
                request.membership = m
                request.org = m.org
                request.session["org_id"] = m.org_id
        return self.get_response(request)
