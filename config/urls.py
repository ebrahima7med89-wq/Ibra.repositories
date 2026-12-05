from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

from roster.auth_views import LockingLoginView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("login/", LockingLoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("password/", auth_views.PasswordChangeView.as_view(success_url="/"), name="password_change"),
    path("care/", include("homecare.urls")),
    path("", include("roster.urls")),
]
