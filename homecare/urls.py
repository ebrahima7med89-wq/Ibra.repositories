from django.urls import path
from django.views.decorators.cache import never_cache

from . import views

urlpatterns = [
    path("", views.patients, name="care_patients"),
    path("sw.js", views.service_worker, name="care_sw"),
    path("patients/new", views.patient_edit, name="care_patient_new"),
    path("patients/<int:pk>/", views.patient_detail, name="care_patient"),
    path("patients/<int:pk>/edit", views.patient_edit, name="care_patient_edit"),
    path("patients/<int:pk>/visit/", views.visit_new, name="care_visit_new"),
    path("visits/<int:pk>/", views.visit_detail, name="care_visit"),
    path("patients/<int:pk>/jobs/new", views.job_new, name="care_job_new"),
    path("patients/<int:pk>/paid", views.patient_paid, name="care_patient_paid"),
    path("jobs/", views.jobs, name="care_jobs"),
    path("jobs/<int:pk>/cancel", views.job_cancel, name="care_job_cancel"),
    path("equipment/", views.equipment, name="care_equipment"),
    path("equipment/new", views.equipment_edit, name="care_equipment_new"),
    path("equipment/<int:pk>/edit", views.equipment_edit, name="care_equipment_edit"),
    path("billing/", views.billing, name="care_billing"),
]

# Patient pages must not stay in the browser's cache, where Back could show them after sign-out.
# (Offline copies live in the service worker's cache, which the login page clears.)
for _p in urlpatterns:
    _p.callback = never_cache(_p.callback)
