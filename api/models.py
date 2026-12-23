"""Booking requests from the website and online payments for weekly bills."""
import uuid

from django.conf import settings
from django.db import models

from homecare.models import Charge, Patient
from roster.models import Organization


class BookingRequest(models.Model):
    class Status(models.TextChoices):
        NEW = "new", "New"
        CONTACTED = "contacted", "Contacted"
        BOOKED = "booked", "Assessment booked"
        CLOSED = "closed", "Closed"

    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="booking_requests")
    name = models.CharField(max_length=120)
    phone = models.CharField(max_length=30)
    service = models.CharField(max_length=120, blank=True)
    care_for = models.CharField(max_length=60, blank=True)
    preferred_date = models.DateField(null=True, blank=True)
    preferred_time = models.CharField(max_length=60, blank=True)
    area = models.CharField(max_length=200, blank=True)
    notes = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.NEW)
    notified = models.CharField(max_length=100, blank=True, help_text="Where the alert went (email, WhatsApp)")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} · {self.service} · {self.created_at:%Y-%m-%d}"

    def summary(self):
        return "\n".join([
            "New VIP Care assessment request",
            f"Name: {self.name}", f"Phone: {self.phone}", f"Service: {self.service or '-'}",
            f"For: {self.care_for or '-'}",
            f"Date: {self.preferred_date or '-'} ({self.preferred_time or '-'})",
            f"Area: {self.area or '-'}", f"Notes: {self.notes or '-'}"])


class Payment(models.Model):
    """One online payment link for a patient's unpaid charges (usually next week's care)."""

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for payment"
        PAID = "paid", "Paid"
        FAILED = "failed", "Failed"

    patient = models.ForeignKey(Patient, on_delete=models.PROTECT, related_name="payments")
    charges = models.ManyToManyField(Charge, related_name="payments")
    amount = models.DecimalField("Amount (EGP)", max_digits=10, decimal_places=2)
    # Sent to Paymob as special_reference; comes back as merchant_order_id.
    reference = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    provider_order_id = models.CharField(max_length=50, blank=True)
    provider_transaction_id = models.CharField(max_length=50, blank=True)
    checkout_url = models.URLField(max_length=500, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.patient} {self.amount} EGP ({self.get_status_display()})"


class AssistantTurn(models.Model):
    """One message to the assistant and its answer: the log used to find out why an answer was wrong.
    Phone numbers are replaced by [phone 1] in the texts. Deleted after 90 days (assistant.KEEP_DAYS)."""

    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="assistant_turns")
    conversation = models.UUIDField(db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE,
                             help_text="Empty for families on the website")
    question = models.TextField()
    reply = models.TextField(blank=True)
    phones = models.JSONField(default=list, blank=True)
    booking = models.ForeignKey(BookingRequest, null=True, blank=True, on_delete=models.SET_NULL)
    model = models.CharField(max_length=60, blank=True, help_text="Empty when no AI call was needed")
    flags = models.CharField(max_length=200, blank=True, help_text="Safety checks that fired")
    steps = models.JSONField(default=list, blank=True, help_text="Each AI call and tool, with milliseconds")
    input_tokens = models.PositiveIntegerField(default=0)
    cached_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    cost_usd = models.DecimalField(max_digits=9, decimal_places=5, default=0)
    prompt_version = models.CharField(max_length=12, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.question[:60]}"

    def shown_reply(self):
        """The reply with the family's own phone number put back."""
        text = self.reply
        for i, phone in enumerate(self.phones, 1):
            text = text.replace(f"[phone {i}]", phone)
        return text
