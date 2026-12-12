import hashlib
import hmac
import json
from decimal import Decimal
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from homecare.models import Charge
from homecare import tests as care_tests

from . import paymob
from .models import BookingRequest, Payment

PAYMOB = dict(PAYMOB_SECRET_KEY="sk_test", PAYMOB_PUBLIC_KEY="pk_test", PAYMOB_HMAC_SECRET="hs",
              PAYMOB_INTEGRATION_IDS=[123])


class FakeResponse:
    def __init__(self, data):
        self.data = json.dumps(data).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def read(self):
        return self.data


@override_settings(BOOKING_EMAIL_TO=["team@loyalcare.test"], API_ALLOWED_ORIGINS=["https://loyalcare.test"])
class BookingTests(TestCase):
    setUpTestData = classmethod(care_tests.CareTests.setUpTestData.__func__)

    def setUp(self):
        cache.clear()

    def post(self, **data):
        body = {"name": "Sara", "phone": "+20 100 123 4567", "service": "Day Nurse",
                "preferred_date": "2099-01-01", "notes": "Mother, diabetic", **data}
        return self.client.post(reverse("api_booking"), json.dumps(body), content_type="application/json",
                                HTTP_ORIGIN="https://loyalcare.test")

    def test_booking_saved_and_team_emailed(self):
        r = self.post()
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r["Access-Control-Allow-Origin"], "https://loyalcare.test")
        b = BookingRequest.objects.get()
        self.assertEqual((b.org, b.notified), (self.org, "email"))
        self.assertIn("Mother, diabetic", mail.outbox[0].body)

    def test_bad_input_and_spam_rejected(self):
        r = self.post(name="", phone="12", preferred_date="2000-01-01")
        self.assertEqual(set(r.json()["errors"]), {"name", "phone", "preferred_date"})
        self.assertEqual(self.post(website="http://spam").status_code, 201)  # robot sees success
        self.assertFalse(BookingRequest.objects.exists())
        r = self.client.post(reverse("api_booking"), "{}", content_type="application/json",
                             HTTP_ORIGIN="https://evil.test")
        self.assertNotIn("Access-Control-Allow-Origin", r)

    def test_rate_limited(self):
        for _ in range(5):
            self.post()
        self.assertEqual(self.post().status_code, 429)
        self.assertEqual(BookingRequest.objects.count(), 5)

    def test_plans_and_jobs(self):
        proc = self.org.procedures.create(name="IV antibiotic", price=1000)
        self.assertEqual(self.client.get(reverse("api_plans")).json()["plans"],
                         [{"name": "IV antibiotic", "price": "1000.00"}])
        self.assertEqual(self.client.get(reverse("api_jobs")).status_code, 401)
        self.p.jobs.create(procedure=proc)
        self.client.force_login(self.nurse)
        self.assertEqual(self.client.get(reverse("api_jobs")).json()["jobs"][0]["procedure"], "IV antibiotic")
        self.client.force_login(self.nurse2)
        self.assertEqual(self.client.get(reverse("api_jobs")).json()["jobs"], [])


@override_settings(**PAYMOB)
class PaymentTests(TestCase):
    setUpTestData = classmethod(care_tests.CareTests.setUpTestData.__func__)

    def setUp(self):
        self.c1 = Charge.objects.create(patient=self.p, description="Week 13-19 Dec", amount=Decimal("8700"))
        self.pay_url = reverse("api_payment_link", args=[self.p.pk])

    def make_link(self):
        self.client.force_login(self.admin)
        with mock.patch("urllib.request.urlopen",
                        return_value=FakeResponse({"client_secret": "cs_1", "intention_order_id": 99})) as m:
            r = self.client.post(self.pay_url)
        return r, json.loads(m.call_args[0][0].data)

    def callback(self, pay, **obj):
        obj = {"id": 555, "amount_cents": 870000, "success": True, "pending": False, "created_at": "2026-12-10",
               "currency": "EGP", "order": {"id": 99, "merchant_order_id": str(pay.reference)},
               "source_data": {"pan": "2346", "type": "card", "sub_type": "MasterCard"}, **obj}
        text = "".join(paymob._value(obj, f) for f in paymob.HMAC_FIELDS)
        sig = hmac.new(b"hs", text.encode(), hashlib.sha512).hexdigest()
        return self.client.post(reverse("api_paymob_webhook") + "?hmac=" + sig, json.dumps({"obj": obj}),
                                content_type="application/json")

    def test_link_then_paid_by_webhook(self):
        r, sent = self.make_link()
        self.assertEqual(r.status_code, 201)
        self.assertEqual((sent["amount"], sent["currency"], sent["payment_methods"]), (870000, "EGP", [123]))
        self.assertEqual(r.json()["url"], "https://eg.checkout.paymob.com/?publicKey=pk_test&clientSecret=cs_1")
        pay = Payment.objects.get()
        self.assertEqual(sent["special_reference"], str(pay.reference))
        self.assertEqual(self.callback(pay).status_code, 200)
        self.assertEqual(self.callback(pay).status_code, 200)  # sent twice: still paid once
        pay.refresh_from_db()
        self.c1.refresh_from_db()
        self.assertEqual(pay.status, "paid")
        self.assertIsNotNone(self.c1.paid_on)

    def test_forged_or_short_payment_not_accepted(self):
        self.make_link()
        pay = Payment.objects.get()
        r = self.client.post(reverse("api_paymob_webhook") + "?hmac=00", json.dumps({"obj": {"success": True}}),
                             content_type="application/json")
        self.assertEqual(r.status_code, 403)
        self.callback(pay, amount_cents=100)
        pay.refresh_from_db()
        self.c1.refresh_from_db()
        self.assertEqual((pay.status, self.c1.paid_on), ("failed", None))

    def test_only_managers_and_own_org(self):
        self.client.force_login(self.nurse)
        self.assertEqual(self.client.post(self.pay_url).status_code, 403)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.post(self.pay_url).status_code, 404)
        self.assertFalse(Payment.objects.exists())

    @override_settings(PAYMOB_SECRET_KEY="")
    def test_not_set_up(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(self.pay_url).status_code, 503)

    def test_paymob_error_leaves_nothing(self):
        self.client.force_login(self.admin)
        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            self.assertEqual(self.client.post(self.pay_url).status_code, 502)
        self.assertFalse(Payment.objects.exists())
