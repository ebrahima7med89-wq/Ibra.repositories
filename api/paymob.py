"""Paymob (Egypt) online payments: card, mobile wallets, and the other methods enabled on the account.

Flow: create an "intention" for the amount, send the family the checkout link, and Paymob calls
our webhook when the payment succeeds or fails. Keys come from environment variables only."""
import hashlib
import hmac
import json
import urllib.request
from urllib.parse import urlencode

from django.conf import settings

# Paymob's documented order for the transaction-callback HMAC.
HMAC_FIELDS = ["amount_cents", "created_at", "currency", "error_occured", "has_parent_transaction", "id",
               "integration_id", "is_3d_secure", "is_auth", "is_capture", "is_refunded", "is_standalone_payment",
               "is_voided", "order.id", "owner", "pending", "source_data.pan", "source_data.sub_type",
               "source_data.type", "success"]


class PaymobError(Exception):
    pass


def configured():
    return bool(settings.PAYMOB_SECRET_KEY and settings.PAYMOB_PUBLIC_KEY and settings.PAYMOB_INTEGRATION_IDS)


def create_checkout(payment, notification_url):
    """Create a Paymob intention for this payment and return the checkout link for the family."""
    p = payment.patient
    first, _, last = (p.family_name or p.name).partition(" ")
    cents = int(payment.amount * 100)
    body = {
        "amount": cents,
        "currency": "EGP",
        "payment_methods": settings.PAYMOB_INTEGRATION_IDS,
        "items": [{"name": "LoyalCare services", "amount": cents, "quantity": 1,
                   "description": f"Care for {p.name}"[:255]}],
        # Paymob requires billing details; "NA" is its accepted filler for ones we don't collect.
        "billing_data": {"first_name": first or "NA", "last_name": last or "NA",
                         "phone_number": f"+{p.family_whatsapp}" if p.family_whatsapp else (p.phone or "NA"),
                         "email": "NA", "country": "EG", "city": "Cairo", "street": "NA",
                         "building": "NA", "floor": "NA", "apartment": "NA"},
        "special_reference": str(payment.reference),
        "notification_url": notification_url,
    }
    if settings.PAYMOB_RETURN_URL:
        body["redirection_url"] = settings.PAYMOB_RETURN_URL
    req = urllib.request.Request(settings.PAYMOB_INTENTION_URL, data=json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Token {settings.PAYMOB_SECRET_KEY}",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read())
    except Exception as e:  # network error or a 4xx/5xx from Paymob
        raise PaymobError(f"Paymob did not create the payment: {e}") from e
    if not data.get("client_secret"):
        raise PaymobError("Paymob did not return a checkout link")
    payment.provider_order_id = str(data.get("intention_order_id") or "")
    payment.checkout_url = settings.PAYMOB_CHECKOUT_URL + "?" + urlencode(
        {"publicKey": settings.PAYMOB_PUBLIC_KEY, "clientSecret": data["client_secret"]})
    return payment.checkout_url


def _value(obj, path):
    for key in path.split("."):
        obj = (obj or {}).get(key)
    if isinstance(obj, bool):
        return "true" if obj else "false"
    return "" if obj is None else str(obj)


def valid_hmac(obj, received):
    if not settings.PAYMOB_HMAC_SECRET or not received:
        return False
    text = "".join(_value(obj, f) for f in HMAC_FIELDS)
    expected = hmac.new(settings.PAYMOB_HMAC_SECRET.encode(), text.encode(), hashlib.sha512).hexdigest()
    return hmac.compare_digest(expected, received.lower())
