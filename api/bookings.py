"""Check and save a care request. Shared by the website form and the assistant, so both follow the same rules."""
import datetime as dt

from django.core.cache import cache
from django.utils import timezone

from . import notify
from .models import BookingRequest

BOOKINGS_PER_HOUR = 5
LIMITS = {"name": 120, "phone": 30, "service": 120, "care_for": 60, "preferred_time": 60, "area": 200, "notes": 2000}


def over_limit(kind, ip, limit):
    return cache.get(f"{kind}:{ip}", 0) >= limit


def count(kind, ip):
    key = f"{kind}:{ip}"
    cache.set(key, cache.get(key, 0) + 1, 3600)


def clean(data):
    """(fields ready to save, errors by field)"""
    fields = {k: str(data.get(k) or "").strip()[:n] for k, n in LIMITS.items()}
    fields["preferred_date"] = None
    errors = {}
    if not fields["name"]:
        errors["name"] = "Please enter your name"
    digits = sum(c.isdigit() for c in fields["phone"])
    if not 7 <= digits <= 15:
        errors["phone"] = "Please enter a phone number we can call"
    if data.get("preferred_date"):
        try:
            fields["preferred_date"] = dt.date.fromisoformat(str(data["preferred_date"]))
        except ValueError:
            errors["preferred_date"] = "Please choose a date"
        else:
            if fields["preferred_date"] < timezone.localdate():
                errors["preferred_date"] = "Please choose today or a later date"
    return fields, errors


def create(org, fields, ip):
    count("booking", ip)
    b = BookingRequest.objects.create(org=org, **fields)
    b.notified = notify.booking_alert(b)
    b.save(update_fields=["notified"])
    return b
