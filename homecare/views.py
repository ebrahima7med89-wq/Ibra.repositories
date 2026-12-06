import uuid

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_POST

from roster.models import AuditLog, Role

from .family import family_message, whatsapp_link
from .forms import ChargeForm, EquipmentForm, JobOrderForm, MedicationFormSet, PatientForm, VisitForm
from .models import Charge, Equipment, JobOrder, MedDose, Patient, Visit

MANAGERS = {Role.ADMIN, Role.DON, Role.SUPERVISOR}


def _manager(request):
    return request.membership is not None and request.membership.role in MANAGERS


def _patients(request):
    """Managers see every patient of their organization; nurses only the patients assigned to them."""
    if request.membership is None:
        raise PermissionDenied
    qs = Patient.objects.filter(org=request.org)
    return qs if _manager(request) else qs.filter(nurses=request.user)


def _require_manager(request):
    if not _manager(request):
        raise PermissionDenied


def _open_jobs(request, qs=None):
    jobs = JobOrder.objects.filter(status=JobOrder.Status.OPEN, patient__in=qs if qs is not None else _patients(request))
    if not _manager(request):
        jobs = jobs.filter(Q(nurse=request.user) | Q(nurse__isnull=True))
    return jobs.select_related("patient", "procedure", "nurse")


def _log(request, action, patient):
    # Health data: keep a trail of who opened or changed each record (Egypt PDPL).
    AuditLog.objects.create(org=request.org, user=request.user, action=action, detail={"patient": patient.pk})


@login_required
def patients(request):
    qs = _patients(request)
    show_all = request.GET.get("all") == "1"
    if not show_all:
        qs = qs.filter(active=True)
    return render(request, "homecare/patients.html", {
        "patients": qs.prefetch_related("visits"), "is_manager": _manager(request), "show_all": show_all})


@login_required
def patient_detail(request, pk):
    p = get_object_or_404(_patients(request), pk=pk)
    _log(request, "patient_view", p)
    return render(request, "homecare/patient.html", {
        "p": p, "meds": p.medications.filter(active=True),
        "visits": p.visits.select_related("nurse").prefetch_related("doses__medication")[:30],
        "jobs": _open_jobs(request, Patient.objects.filter(pk=p.pk)), "equipment": p.equipment.all(),
        "unpaid": p.charges.filter(paid_on__isnull=True).aggregate(t=Sum("amount"))["t"] or 0,
        "job_form": JobOrderForm(org=request.org) if _manager(request) else None,
        "is_manager": _manager(request)})


@login_required
def patient_edit(request, pk=None):
    _require_manager(request)
    p = get_object_or_404(_patients(request), pk=pk) if pk else Patient(org=request.org)
    form = PatientForm(request.POST or None, instance=p, org=request.org)
    meds = MedicationFormSet(request.POST or None, instance=p)
    if request.method == "POST" and form.is_valid() and meds.is_valid():
        with transaction.atomic():
            p = form.save()
            meds.instance = p
            meds.save()
            _log(request, "patient_edit", p)
        messages.success(request, "Patient saved.")
        return redirect("care_patient", p.pk)
    return render(request, "homecare/patient_form.html", {"form": form, "meds": meds, "p": p})


@login_required
def visit_new(request, pk):
    p = get_object_or_404(_patients(request), pk=pk)
    if not p.consent_date:
        messages.error(request, "Record the patient's signed consent before adding visits.")
        return redirect("care_patient", p.pk)
    meds = list(p.medications.filter(active=True))
    jobs = list(_open_jobs(request, Patient.objects.filter(pk=p.pk)))
    if request.method == "POST":
        try:
            uid = uuid.UUID(request.POST.get("client_uuid", ""))
        except ValueError:
            uid = None
        if uid and (done := Visit.objects.filter(client_uuid=uid, patient=p).first()):
            return redirect("care_visit", done.pk)  # same visit sent twice from the phone's offline queue
        form = VisitForm(request.POST)
        if form.is_valid():
            with transaction.atomic():
                visit = form.save(commit=False)
                visit.patient, visit.nurse = p, request.user
                visit.save()
                MedDose.objects.bulk_create(
                    MedDose(visit=visit, medication=m, status=request.POST[f"dose_{m.pk}"])
                    for m in meds if request.POST.get(f"dose_{m.pk}") in MedDose.Status.values)
                for job in jobs:
                    if request.POST.get(f"job_{job.pk}"):
                        complete_job(job, visit)
                _log(request, "visit_add", p)
            messages.success(request, "Visit saved.")
            return redirect("care_visit", visit.pk)
        status = 422
    else:
        form = VisitForm(initial={"started_at": timezone.localtime().replace(second=0, microsecond=0)})
        status = 200
    form.fields["family_note"].help_text = f"Short, kind summary the family will read. Write it in {p.get_family_language_display()}."
    return render(request, "homecare/visit_form.html", {
        "p": p, "form": form, "meds": meds, "jobs": jobs, "statuses": MedDose.Status.choices}, status=status)


@login_required
def visit_detail(request, pk):
    v = get_object_or_404(Visit.objects.select_related("patient__org", "nurse"), pk=pk,
                          patient__in=_patients(request))
    _log(request, "visit_view", v.patient)
    return render(request, "homecare/visit.html", {
        "v": v, "p": v.patient, "message": family_message(v), "wa": whatsapp_link(v)})


def service_worker(request):
    return HttpResponse(render_to_string("homecare/sw.js"), content_type="text/javascript")


def complete_job(job, visit):
    """Mark a job order done in a visit and bill the procedure's price."""
    job.status, job.visit = JobOrder.Status.DONE, visit
    job.save(update_fields=["status", "visit"])
    if job.procedure.price:
        Charge.objects.create(patient=job.patient, date=timezone.localtime(visit.started_at).date(),
                              description=job.procedure.name, amount=job.procedure.price, job=job)


@login_required
def jobs(request):
    return render(request, "homecare/jobs.html", {
        "jobs": _open_jobs(request), "today": timezone.localdate(), "is_manager": _manager(request)})


@login_required
@require_POST
def job_new(request, pk):
    _require_manager(request)
    p = get_object_or_404(_patients(request), pk=pk)
    form = JobOrderForm(request.POST, org=request.org)
    if form.is_valid():
        job = form.save(commit=False)
        job.patient = p
        job.save()
        messages.success(request, f"Job order added: {job.procedure}.")
    else:
        messages.error(request, "Job order not added: " + "; ".join(e for errs in form.errors.values() for e in errs))
    return redirect("care_patient", p.pk)


@login_required
@require_POST
def job_cancel(request, pk):
    _require_manager(request)
    job = get_object_or_404(JobOrder, pk=pk, patient__org=request.org, status=JobOrder.Status.OPEN)
    job.status = JobOrder.Status.CANCELLED
    job.save(update_fields=["status"])
    return redirect("care_patient", job.patient_id)


@login_required
def equipment(request):
    _require_manager(request)
    return render(request, "homecare/equipment.html", {
        "items": Equipment.objects.filter(org=request.org).select_related("patient")})


@login_required
def equipment_edit(request, pk=None):
    _require_manager(request)
    item = get_object_or_404(Equipment, pk=pk, org=request.org) if pk else Equipment(org=request.org)
    form = EquipmentForm(request.POST or None, instance=item, org=request.org)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Equipment saved.")
        return redirect("care_equipment")
    return render(request, "homecare/edit.html", {"form": form, "title": str(item) if pk else "New equipment",
                                                  "back": "care_equipment"})


@login_required
def billing(request):
    _require_manager(request)
    form = ChargeForm(request.POST or None, org=request.org)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Charge added.")
        return redirect("care_billing")
    unpaid = Charge.objects.filter(patient__org=request.org, paid_on__isnull=True).select_related("patient")
    by_patient = {}
    for c in unpaid.order_by("patient__name", "date"):
        by_patient.setdefault(c.patient, []).append(c)
    rows = [(p, items, sum(c.amount for c in items)) for p, items in by_patient.items()]
    return render(request, "homecare/billing.html", {
        "rows": rows, "total": sum(r[2] for r in rows), "form": form,
        "paid": Charge.objects.filter(patient__org=request.org, paid_on__isnull=False).select_related("patient")[:20]})


@login_required
@require_POST
def patient_paid(request, pk):
    """Mark every unpaid charge of a patient as paid today (families pay the week in one go)."""
    _require_manager(request)
    p = get_object_or_404(_patients(request), pk=pk)
    n = p.charges.filter(paid_on__isnull=True).update(paid_on=timezone.localdate())
    messages.success(request, f"{n} charge(s) for {p.name} marked paid.")
    return redirect("care_billing")
