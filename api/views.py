"""JSON API shared by the website (public booking form, price list) and the nurse app
(signed-in job list, payment links), plus Paymob's payment webhook."""
import json
import logging
import uuid
from functools import wraps

from django.conf import settings
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from homecare.models import Procedure
from homecare.views import _manager, _open_jobs, _patients
from roster.models import AuditLog, Organization

from . import assistant, bookings, paymob
from .models import Payment

log = logging.getLogger(__name__)
MESSAGES_PER_HOUR = 30


def _cors(response, request):
    origin = request.headers.get("Origin", "")
    if origin in settings.API_ALLOWED_ORIGINS:
        response["Access-Control-Allow-Origin"] = origin
        response["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response["Access-Control-Allow-Headers"] = "Content-Type"
        response["Vary"] = "Origin"
    return response


def public(view):
    """Callable from the website on another domain (allowed origins only); no cookies involved."""
    @csrf_exempt
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if request.method == "OPTIONS":
            return _cors(JsonResponse({}), request)
        return _cors(view(request, *args, **kwargs), request)
    return wrapped


def signed_in(view):
    """For the nurse app: the normal sign-in session; JSON 401/403 instead of a login page."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return JsonResponse({"error": "Sign in first"}, status=401)
        if request.membership is None:
            return JsonResponse({"error": "No access"}, status=403)
        return view(request, *args, **kwargs)
    return wrapped


def _ip(request):
    return request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR", "")


def _json(request):
    """The JSON object in the request body, or None."""
    try:
        data = json.loads(request.body or b"{}")
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _site_org():
    slug = settings.SITE_ORG_SLUG
    return Organization.objects.filter(slug=slug).first() if slug else Organization.objects.order_by("pk").first()


@public
@require_GET
def plans(request):
    """Active services and prices (EGP), so the website shows the same prices the nurse app bills."""
    org = _site_org()
    rows = Procedure.objects.filter(org=org, active=True) if org else []
    return JsonResponse({"currency": "EGP", "plans": [{"name": p.name, "price": str(p.price)} for p in rows]})


@public
@require_POST
def booking(request):
    data = _json(request)
    if data is None:
        return JsonResponse({"error": "Send the form as JSON"}, status=400)
    if data.get("website"):  # hidden field that only spam robots fill in
        return JsonResponse({"ok": True}, status=201)
    ip = _ip(request)
    if bookings.over_limit("booking", ip, bookings.BOOKINGS_PER_HOUR):
        return JsonResponse({"error": "Too many requests. Please call or WhatsApp us."}, status=429)
    fields, errors = bookings.clean(data)
    if errors:
        return JsonResponse({"errors": errors}, status=400)
    org = _site_org()
    if org is None:
        return JsonResponse({"error": "Bookings are not set up yet"}, status=503)
    b = bookings.create(org, fields, ip)
    return JsonResponse({"ok": True, "id": b.pk}, status=201)


def _ask(request, org, user=None):
    if not assistant.configured() or org is None:
        return JsonResponse({"error": "The assistant is not switched on yet"}, status=503)
    data = _json(request)
    text = str((data or {}).get("message") or "").strip()
    if not text or len(text) > assistant.MAX_CHARS:
        return JsonResponse({"error": f"Send a message of up to {assistant.MAX_CHARS} characters"}, status=400)
    try:
        conversation = uuid.UUID(str(data["conversation"])) if data.get("conversation") else uuid.uuid4()
    except ValueError:
        return JsonResponse({"error": "Unknown conversation"}, status=400)
    ip = _ip(request)
    if bookings.over_limit("assistant", ip, MESSAGES_PER_HOUR):
        return JsonResponse({"error": "Too many messages. Please call or WhatsApp us."}, status=429)
    bookings.count("assistant", ip)
    turn = assistant.answer(org, text, conversation, ip=ip, user=user,
                            jobs=_open_jobs(request) if user else None)
    return JsonResponse({"conversation": str(conversation), "reply": turn.shown_reply(),
                         "booking": turn.booking_id})


@public
@require_POST
def ask(request):
    """The assistant for families: answers from our own facts and can save a care request."""
    return _ask(request, _site_org())


@signed_in
@require_POST
def ask_staff(request):
    """The same assistant for signed-in staff. It sees only the job orders this person may see."""
    return _ask(request, request.org, request.user)


@signed_in
@require_GET
def my_jobs(request):
    """Open job orders for the signed-in nurse (managers: all), for the nurse app."""
    return JsonResponse({"jobs": [{
        "id": j.pk, "patient": {"id": j.patient_id, "name": j.patient.name},
        "procedure": j.procedure.name, "steps": j.procedure.step_list(), "supplies": j.procedure.supplies,
        "due_date": j.due_date.isoformat(), "nurse": j.nurse.get_full_name() if j.nurse else None,
        "notes": j.notes} for j in _open_jobs(request)]})


@signed_in
@require_POST
def payment_link(request, pk):
    """Managers: make one online payment link for all of a patient's unpaid charges."""
    if not _manager(request):
        return JsonResponse({"error": "Only managers can request payments"}, status=403)
    if not paymob.configured():
        return JsonResponse({"error": "Online payment is not set up yet (Paymob keys missing)"}, status=503)
    p = get_object_or_404(_patients(request), pk=pk)
    charges = list(p.charges.filter(paid_on__isnull=True))
    amount = sum(c.amount for c in charges)
    if amount <= 0:
        return JsonResponse({"error": "Nothing to pay"}, status=400)
    with transaction.atomic():
        pay = Payment.objects.create(patient=p, amount=amount)
        pay.charges.set(charges)
        try:
            paymob.create_checkout(pay, request.build_absolute_uri(reverse("api_paymob_webhook")))
        except paymob.PaymobError as e:
            log.warning("Payment link for patient %s: %s", p.pk, e)
            transaction.set_rollback(True)
            return JsonResponse({"error": "Paymob did not create the payment. Try again, or check the keys."},
                                status=502)
        pay.save(update_fields=["provider_order_id", "checkout_url"])
        AuditLog.objects.create(org=request.org, user=request.user, action="payment_link",
                                detail={"patient": p.pk, "amount": str(amount)})
    return JsonResponse({"id": pay.pk, "amount": str(amount), "currency": "EGP", "url": pay.checkout_url},
                        status=201)


@csrf_exempt
@require_POST
def paymob_webhook(request):
    """Paymob's 'transaction processed' callback. Trusted only if its HMAC checks out."""
    try:
        obj = json.loads(request.body)["obj"]
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"error": "bad body"}, status=400)
    if not paymob.valid_hmac(obj, request.GET.get("hmac", "")):
        return JsonResponse({"error": "bad signature"}, status=403)
    try:
        ref = uuid.UUID(str((obj.get("order") or {}).get("merchant_order_id")))
    except ValueError:
        ref = None
    pay = Payment.objects.filter(reference=ref).first() if ref else None
    if pay is None:
        return JsonResponse({"ok": True, "note": "unknown payment"})  # 200 so Paymob stops retrying
    with transaction.atomic():
        pay = Payment.objects.select_for_update().get(pk=pay.pk)
        if pay.status == Payment.Status.PAID or obj.get("pending"):
            return JsonResponse({"ok": True})
        paid = obj.get("success") is True and int(obj.get("amount_cents") or 0) == int(pay.amount * 100)
        pay.provider_transaction_id = str(obj.get("id") or "")
        if paid:
            pay.status, pay.paid_at = Payment.Status.PAID, timezone.now()
            pay.charges.filter(paid_on__isnull=True).update(paid_on=timezone.localdate())
        else:
            pay.status = Payment.Status.FAILED
        pay.save(update_fields=["status", "paid_at", "provider_transaction_id"])
    return JsonResponse({"ok": True})

