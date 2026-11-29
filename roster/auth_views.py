"""Login with a simple brute-force lock: 5 failed attempts for a username from one address
within 15 minutes locks that pair for 15 minutes."""
from django.contrib.auth import views as auth_views
from django.core.cache import cache

MAX_FAILS = 5
WINDOW = 15 * 60


def _key(request):
    ip = request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR", "")
    user = (request.POST.get("username") or "").strip().lower()
    return f"loginfail:{ip}:{user}"


class LockingLoginView(auth_views.LoginView):
    def post(self, request, *args, **kwargs):
        key = _key(request)
        if cache.get(key, 0) >= MAX_FAILS:
            form = self.get_form()
            form.add_error(None, "Too many failed attempts. Try again in 15 minutes.")
            return self.form_invalid(form)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        if self.request.method == "POST" and not form.non_field_errors().as_text().startswith("* Too many"):
            key = _key(self.request)
            cache.set(key, cache.get(key, 0) + 1, WINDOW)
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(_key(self.request))
        return super().form_valid(form)
