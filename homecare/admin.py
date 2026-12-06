from django.contrib import admin

from .models import Charge, Equipment, JobOrder, MedDose, Medication, Patient, Procedure, Visit


class MedicationInline(admin.TabularInline):
    model = Medication
    extra = 0


class MedDoseInline(admin.TabularInline):
    model = MedDose
    extra = 0


@admin.register(Patient)
class PatientAdmin(admin.ModelAdmin):
    list_display = ["name", "org", "consent_date", "active"]
    list_filter = ["org", "active"]
    search_fields = ["name", "name_ar", "phone"]
    filter_horizontal = ["nurses"]
    inlines = [MedicationInline]


@admin.register(Visit)
class VisitAdmin(admin.ModelAdmin):
    list_display = ["patient", "nurse", "setting", "started_at"]
    list_filter = ["setting", "patient__org"]
    inlines = [MedDoseInline]


@admin.register(Procedure)
class ProcedureAdmin(admin.ModelAdmin):
    list_display = ["name", "price", "org", "active"]
    list_filter = ["org", "active"]


@admin.register(JobOrder)
class JobOrderAdmin(admin.ModelAdmin):
    list_display = ["procedure", "patient", "due_date", "nurse", "status"]
    list_filter = ["status"]


@admin.register(Equipment)
class EquipmentAdmin(admin.ModelAdmin):
    list_display = ["name", "serial_no", "status", "patient"]
    list_filter = ["status"]


@admin.register(Charge)
class ChargeAdmin(admin.ModelAdmin):
    list_display = ["patient", "date", "description", "amount", "paid_on"]
    list_filter = ["paid_on"]
