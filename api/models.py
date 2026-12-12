"""Booking requests from the website and online payments for weekly bills."""
import uuid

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
            "New LoyalCare assessment request",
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
