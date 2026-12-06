"""Patient records nurses fill in on their phones during home and hospital visits.

Records are append-only for nurses: a saved visit is never edited from the app.
Corrections are a new visit note; admins can still fix data in Django admin.
"""
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from roster.models import Organization


def _range(lo, hi):
    return [MinValueValidator(lo), MaxValueValidator(hi)]


class Patient(models.Model):
    class Sex(models.TextChoices):
        FEMALE = "F", "Female"
        MALE = "M", "Male"

    class Language(models.TextChoices):
        ARABIC = "ar", "Arabic"
        ENGLISH = "en", "English"

    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="patients")
    name = models.CharField(max_length=200)
    name_ar = models.CharField("Name in Arabic", max_length=200, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    sex = models.CharField(max_length=1, choices=Sex.choices, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    address = models.TextField(blank=True)
    diagnosis = models.TextField("Diagnosis / reason for care", blank=True)
    allergies = models.CharField(max_length=300, blank=True)
    care_plan = models.TextField(blank=True, help_text="What the nurse should do each visit")
    family_name = models.CharField("Family contact", max_length=200, blank=True)
    family_whatsapp = models.CharField(
        max_length=20, blank=True, help_text="With country code, e.g. 201001234567")
    family_language = models.CharField(max_length=2, choices=Language.choices, default=Language.ARABIC)
    consent_date = models.DateField(
        null=True, blank=True,
        help_text="Date the patient (or guardian) signed written consent to keep health records. "
                  "Visits can't be recorded without it.")
    family_updates_consent = models.BooleanField(
        "Consent to send visit notes to family", default=False)
    nurses = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name="patients",
                                    help_text="Nurses who can open this record")
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @property
    def display_name_family(self):
        return self.name_ar if self.family_language == "ar" and self.name_ar else self.name


class Medication(models.Model):
    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name="medications")
    name = models.CharField(max_length=200)
    dose = models.CharField(max_length=100, blank=True)
    route = models.CharField(max_length=50, blank=True, help_text="e.g. oral, IV, SC")
    frequency = models.CharField(max_length=100, blank=True, help_text="e.g. every 8 hours")
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-active", "name"]

    def __str__(self):
        return " ".join(x for x in [self.name, self.dose, self.route, self.frequency] if x)


class Visit(models.Model):
    class Setting(models.TextChoices):
        HOME = "home", "Home"
        HOSPITAL = "hospital", "Hospital"

    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="visits")
    nurse = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    # Generated on the phone, so a visit saved offline and sent twice is stored once.
    client_uuid = models.UUIDField(null=True, blank=True, unique=True)
    setting = models.CharField(max_length=10, choices=Setting.choices, default=Setting.HOME)
    started_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)
    bp_systolic = models.PositiveSmallIntegerField("BP systolic", null=True, blank=True, validators=_range(40, 300))
    bp_diastolic = models.PositiveSmallIntegerField("BP diastolic", null=True, blank=True, validators=_range(20, 200))
    pulse = models.PositiveSmallIntegerField(null=True, blank=True, validators=_range(20, 250))
    temperature = models.DecimalField("Temp °C", max_digits=3, decimal_places=1, null=True, blank=True,
                                      validators=_range(30, 45))
    spo2 = models.PositiveSmallIntegerField("SpO₂ %", null=True, blank=True, validators=_range(50, 100))
    resp_rate = models.PositiveSmallIntegerField("Resp. rate", null=True, blank=True, validators=_range(4, 60))
    glucose = models.PositiveSmallIntegerField("Glucose mg/dL", null=True, blank=True, validators=_range(20, 800))
    pain = models.PositiveSmallIntegerField("Pain 0-10", null=True, blank=True, validators=_range(0, 10))
    care_given = models.TextField(blank=True, help_text="Procedures, wound care, IV, hygiene…")
    observations = models.TextField("Clinical notes (staff only)", blank=True)
    family_note = models.TextField(blank=True, help_text="Short, kind summary the family will read")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-started_at"]

    def __str__(self):
        return f"{self.patient} · {self.started_at:%Y-%m-%d %H:%M}"

    def flags(self):
        """Vitals outside the usual adult range, for the nurse and supervisor to notice."""
        out = []
        if self.bp_systolic is not None and not 90 <= self.bp_systolic < 160:
            out.append(f"BP {self.bp_systolic}/{self.bp_diastolic or '?'}")
        if self.pulse is not None and not 50 <= self.pulse <= 120:
            out.append(f"Pulse {self.pulse}")
        if self.temperature is not None and not 35 <= self.temperature < 38:
            out.append(f"Temp {self.temperature}")
        if self.spo2 is not None and self.spo2 < 92:
            out.append(f"SpO₂ {self.spo2}%")
        if self.glucose is not None and not 70 <= self.glucose <= 250:
            out.append(f"Glucose {self.glucose}")
        return out


class MedDose(models.Model):
    class Status(models.TextChoices):
        GIVEN = "given", "Given"
        HELD = "held", "Held"
        REFUSED = "refused", "Refused"

    visit = models.ForeignKey(Visit, on_delete=models.CASCADE, related_name="doses")
    medication = models.ForeignKey(Medication, on_delete=models.PROTECT)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.GIVEN)

    def __str__(self):
        return f"{self.medication.name}: {self.get_status_display()}"


class Procedure(models.Model):
    """A service the agency offers, with its price and what the nurse must do and bring."""

    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="procedures")
    name = models.CharField(max_length=200)
    price = models.DecimalField("Price (EGP)", max_digits=9, decimal_places=2, default=0)
    steps = models.TextField(blank=True, help_text="One step per line; the nurse sees this as a checklist")
    supplies = models.TextField("Supplies & equipment to bring", blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        unique_together = [("org", "name")]

    def __str__(self):
        return self.name

    def step_list(self):
        return [s.strip() for s in self.steps.splitlines() if s.strip()]


class JobOrder(models.Model):
    class Status(models.TextChoices):
        OPEN = "open", "Open"
        DONE = "done", "Done"
        CANCELLED = "cancelled", "Cancelled"

    patient = models.ForeignKey(Patient, on_delete=models.CASCADE, related_name="jobs")
    procedure = models.ForeignKey(Procedure, on_delete=models.PROTECT)
    due_date = models.DateField(default=timezone.localdate)
    nurse = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="+", help_text="Leave empty for any nurse on the patient")
    notes = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.OPEN)
    visit = models.ForeignKey(Visit, null=True, blank=True, on_delete=models.SET_NULL, related_name="jobs")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["due_date", "pk"]

    def __str__(self):
        return f"{self.procedure} for {self.patient} ({self.due_date})"


class Equipment(models.Model):
    class Status(models.TextChoices):
        AVAILABLE = "available", "Available"
        WITH_PATIENT = "with_patient", "With patient"
        MAINTENANCE = "maintenance", "Maintenance"

    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="equipment")
    name = models.CharField(max_length=200, help_text="e.g. Oxygen concentrator, Hospital bed")
    serial_no = models.CharField("Serial / asset no.", max_length=100, blank=True)
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.AVAILABLE)
    patient = models.ForeignKey(Patient, null=True, blank=True, on_delete=models.SET_NULL, related_name="equipment")
    since = models.DateField(null=True, blank=True, help_text="Date it went to the patient")
    notes = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["name", "serial_no"]
        verbose_name_plural = "equipment"

    def __str__(self):
        return f"{self.name} {self.serial_no}".strip()


class Charge(models.Model):
    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="charges")
    date = models.DateField(default=timezone.localdate)
    description = models.CharField(max_length=200)
    amount = models.DecimalField("Amount (EGP)", max_digits=9, decimal_places=2)
    job = models.OneToOneField(JobOrder, null=True, blank=True, on_delete=models.SET_NULL, related_name="charge")
    paid_on = models.DateField(null=True, blank=True)

    class Meta:
        ordering = ["-date", "-pk"]

    def __str__(self):
        return f"{self.description} {self.amount}"
