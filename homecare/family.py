"""The visit note sent to the family on WhatsApp."""
from urllib.parse import quote

from django.utils import timezone

LABELS = {
    "ar": {"title": "تقرير زيارة", "patient": "المريض/ة", "date": "التاريخ", "nurse": "الممرض/ة",
           "vitals": "العلامات الحيوية", "bp": "الضغط", "pulse": "النبض", "temp": "الحرارة",
           "spo2": "الأكسجين", "glucose": "السكر", "meds": "الأدوية التي أُعطيت",
           "end": "نحن في خدمتكم في أي وقت لأي استفسار."},
    "en": {"title": "Visit note", "patient": "Patient", "date": "Date", "nurse": "Nurse",
           "vitals": "Vital signs", "bp": "BP", "pulse": "Pulse", "temp": "Temp",
           "spo2": "Oxygen", "glucose": "Sugar", "meds": "Medicines given",
           "end": "We're here for any question, any time."},
}


def family_message(visit):
    p = visit.patient
    t = LABELS[p.family_language if p.family_language in LABELS else "ar"]
    v = visit
    vitals = [
        f"{t['bp']} {v.bp_systolic}/{v.bp_diastolic}" if v.bp_systolic and v.bp_diastolic else "",
        f"{t['pulse']} {v.pulse}" if v.pulse else "",
        f"{t['temp']} {v.temperature}°" if v.temperature else "",
        f"{t['spo2']} {v.spo2}%" if v.spo2 else "",
        f"{t['glucose']} {v.glucose}" if v.glucose else "",
    ]
    vitals = " · ".join(x for x in vitals if x)
    meds = ", ".join(d.medication.name for d in v.doses.all() if d.status == "given")
    nurse = (v.nurse.get_full_name() or v.nurse.username) if v.nurse else ""
    lines = [
        f"{p.org.name} · {t['title']}",
        f"{t['patient']}: {p.display_name_family}",
        f"{t['date']}: {timezone.localtime(v.started_at):%d/%m/%Y %H:%M}",
        f"{t['nurse']}: {nurse}" if nurse else "",
        f"{t['vitals']}: {vitals}" if vitals else "",
        f"{t['meds']}: {meds}" if meds else "",
        "",
        v.family_note.strip(),
        "",
        t["end"],
    ]
    return "\n".join(x for x in lines if x is not None).replace("\n\n\n", "\n\n").strip()


def whatsapp_link(visit):
    p = visit.patient
    if not (p.family_updates_consent and p.family_whatsapp):
        return ""
    return f"https://wa.me/{p.family_whatsapp}?text={quote(family_message(visit))}"
