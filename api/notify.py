"""Tell the team about a new website booking, by email and/or WhatsApp. Never blocks saving it."""
import json
import logging
import urllib.request

from django.conf import settings
from django.core.mail import send_mail

log = logging.getLogger(__name__)


def booking_alert(booking):
    sent = []
    if settings.BOOKING_EMAIL_TO:
        try:
            send_mail(f"New assessment request: {booking.name}", booking.summary(), None,
                      settings.BOOKING_EMAIL_TO)
            sent.append("email")
        except Exception:
            log.exception("Booking %s: email alert failed", booking.pk)
    if settings.WHATSAPP_TOKEN and settings.WHATSAPP_PHONE_NUMBER_ID and settings.BOOKING_WHATSAPP_TO:
        try:
            _whatsapp_template(booking)
            sent.append("whatsapp")
        except Exception:
            log.exception("Booking %s: WhatsApp alert failed", booking.pk)
    return ", ".join(sent)


def _whatsapp_template(booking):
    """WhatsApp Cloud API. Business-started messages must use a template approved in Meta's
    WhatsApp Manager; ours has 4 body variables: name, phone, service, date and time."""
    params = [booking.name, booking.phone, booking.service or "-",
              f"{booking.preferred_date or '-'} {booking.preferred_time}".strip()]
    body = {"messaging_product": "whatsapp", "to": settings.BOOKING_WHATSAPP_TO, "type": "template",
            "template": {"name": settings.WHATSAPP_TEMPLATE, "language": {"code": settings.WHATSAPP_TEMPLATE_LANG},
                         "components": [{"type": "body",
                                         "parameters": [{"type": "text", "text": p} for p in params]}]}}
    req = urllib.request.Request(
        f"https://graph.facebook.com/{settings.WHATSAPP_API_VERSION}/{settings.WHATSAPP_PHONE_NUMBER_ID}/messages",
        data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {settings.WHATSAPP_TOKEN}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        r.read()
