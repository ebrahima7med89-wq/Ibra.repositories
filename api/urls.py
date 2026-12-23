from django.urls import path

from . import views

urlpatterns = [
    path("plans", views.plans, name="api_plans"),
    path("bookings", views.booking, name="api_booking"),
    path("assistant", views.ask, name="api_assistant"),
    path("staff-assistant", views.ask_staff, name="api_staff_assistant"),
    path("jobs", views.my_jobs, name="api_jobs"),
    path("patients/<int:pk>/payment-link", views.payment_link, name="api_payment_link"),
    path("payments/paymob", views.paymob_webhook, name="api_paymob_webhook"),
]
