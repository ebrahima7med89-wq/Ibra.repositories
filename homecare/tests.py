import datetime as dt
import uuid
from urllib.parse import unquote

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from roster.models import AuditLog, Membership, Organization, Role

from .family import whatsapp_link
from .models import Charge, Equipment, MedDose, Patient, Visit


class CareTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name="LoyalCare", slug="loyalcare")
        other = Organization.objects.create(name="Other", slug="other")
        User = get_user_model()

        def member(name, role, org=cls.org):
            u = User.objects.create_user(name, password="pw-123456!", first_name=name.title())
            Membership.objects.create(user=u, org=org, role=role)
            return u
        cls.admin = member("admin", Role.ADMIN)
        cls.nurse = member("nurse", Role.STAFF)
        cls.nurse2 = member("nurse2", Role.STAFF)
        cls.outsider = member("outsider", Role.ADMIN, other)
        cls.p = Patient.objects.create(org=cls.org, name="Mona Adel", name_ar="منى عادل", consent_date=dt.date(2026, 12, 1),
                                       family_whatsapp="201001234567", family_updates_consent=True)
        cls.p.nurses.add(cls.nurse)
        cls.med = cls.p.medications.create(name="Ceftriaxone", dose="1 g", route="IV")
        cls.url = reverse("care_visit_new", args=[cls.p.pk])

    def visit_data(self, **extra):
        return {"setting": "home", "started_at": "2026-12-05T10:30", "bp_systolic": 170, "bp_diastolic": 95,
                "pulse": 80, "temperature": "37.0", "spo2": 97, "family_note": "Mona rested well.",
                f"dose_{self.med.pk}": "given", **extra}

    def test_nurse_sees_only_assigned_patients(self):
        self.client.force_login(self.nurse2)
        self.assertNotContains(self.client.get(reverse("care_patients")), "Mona Adel")
        self.assertEqual(self.client.get(reverse("care_patient", args=[self.p.pk])).status_code, 404)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(reverse("care_patient", args=[self.p.pk])).status_code, 404)
        self.client.force_login(self.nurse)
        self.assertContains(self.client.get(reverse("care_patients")), "Mona Adel")
        self.assertEqual(self.client.get(reverse("care_patient_new")).status_code, 403)

    def test_record_visit_once_even_if_sent_twice(self):
        self.client.force_login(self.nurse)
        data = self.visit_data(client_uuid=str(uuid.uuid4()))
        r1 = self.client.post(self.url, data)
        r2 = self.client.post(self.url, data)
        self.assertEqual(Visit.objects.count(), 1)
        v = Visit.objects.get()
        self.assertRedirects(r1, reverse("care_visit", args=[v.pk]))
        self.assertRedirects(r2, reverse("care_visit", args=[v.pk]))
        self.assertEqual(v.nurse, self.nurse)
        self.assertEqual(v.doses.get().status, MedDose.Status.GIVEN)
        self.assertEqual(v.flags(), ["BP 170/95"])
        self.assertTrue(AuditLog.objects.filter(action="visit_add", detail__patient=self.p.pk).exists())

    def test_bad_vitals_rejected(self):
        self.client.force_login(self.nurse)
        r = self.client.post(self.url, self.visit_data(spo2=150))
        self.assertEqual(r.status_code, 422)
        self.assertFalse(Visit.objects.exists())

    def test_no_visits_without_consent(self):
        Patient.objects.filter(pk=self.p.pk).update(consent_date=None)
        self.client.force_login(self.nurse)
        self.client.post(self.url, self.visit_data())
        self.assertFalse(Visit.objects.exists())

    def test_family_note_in_arabic_on_whatsapp(self):
        self.client.force_login(self.nurse)
        self.client.post(self.url, self.visit_data())
        v = Visit.objects.get()
        link = whatsapp_link(v)
        self.assertTrue(link.startswith("https://wa.me/201001234567?text="))
        text = unquote(link.split("text=")[1])
        for part in ["منى عادل", "الضغط 170/95", "Ceftriaxone", "Mona rested well."]:
            self.assertIn(part, text)
        self.assertContains(self.client.get(reverse("care_visit", args=[v.pk])), "Send on WhatsApp")
        Patient.objects.filter(pk=self.p.pk).update(family_updates_consent=False)
        v.refresh_from_db()
        self.assertEqual(whatsapp_link(v), "")

    def test_admin_adds_patient_with_medicine(self):
        self.client.force_login(self.admin)
        r = self.client.post(reverse("care_patient_new"), {
            "name": "Hassan", "family_whatsapp": "010 0123 4567", "family_language": "en", "active": "on",
            "nurses": [self.nurse.pk],
            "medications-TOTAL_FORMS": "1", "medications-INITIAL_FORMS": "0",
            "medications-0-name": "Insulin", "medications-0-active": "on"})
        p = Patient.objects.get(name="Hassan")
        self.assertRedirects(r, reverse("care_patient", args=[p.pk]))
        self.assertEqual(p.family_whatsapp, "201001234567")
        self.assertEqual(p.org, self.org)
        self.assertEqual(list(p.medications.values_list("name", flat=True)), ["Insulin"])


class JobsEquipmentBillingTests(CareTests):
    def test_job_done_in_visit_is_charged(self):
        proc = self.org.procedures.create(name="IV antibiotic", price=1000, steps="Check ID\nFlush line")
        self.client.force_login(self.admin)
        self.client.post(reverse("care_job_new", args=[self.p.pk]),
                         {"procedure": proc.pk, "due_date": "2026-12-05", "nurse": self.nurse.pk})
        job = self.p.jobs.get()
        self.client.force_login(self.nurse)
        self.assertContains(self.client.get(reverse("care_jobs")), "Flush line")
        self.client.post(self.url, self.visit_data(**{f"job_{job.pk}": "1"}))
        job.refresh_from_db()
        self.assertEqual(job.status, "done")
        self.assertEqual(job.charge.amount, 1000)
        self.assertNotContains(self.client.get(reverse("care_jobs")), "IV antibiotic")
        self.assertEqual(self.client.get(reverse("care_billing")).status_code, 403)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("care_billing")), "1,000 EGP")
        self.client.post(reverse("care_patient_paid", args=[self.p.pk]))
        self.assertIsNotNone(Charge.objects.get().paid_on)

    def test_job_for_another_nurse_is_hidden(self):
        proc = self.org.procedures.create(name="Wound dressing")
        self.p.jobs.create(procedure=proc, nurse=self.admin)
        self.client.force_login(self.nurse)
        self.assertNotContains(self.client.get(reverse("care_jobs")), "Wound dressing")

    def test_equipment_lent_to_patient(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("care_equipment_new"), {"name": "Oxygen concentrator", "status": "available",
                                                         "patient": self.p.pk})
        self.assertEqual(Equipment.objects.get().status, "with_patient")
        self.client.force_login(self.nurse)
        self.assertContains(self.client.get(reverse("care_patient", args=[self.p.pk])), "Oxygen concentrator")

    def test_patient_pages_are_not_kept_in_browser_cache(self):
        self.client.force_login(self.nurse)
        r = self.client.get(reverse("care_patient", args=[self.p.pk]))
        self.assertIn("no-store", r["Cache-Control"])
