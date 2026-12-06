from django import forms
from django.contrib.auth import get_user_model

from .models import Charge, Equipment, JobOrder, Medication, Patient, Visit


class PatientForm(forms.ModelForm):
    class Meta:
        model = Patient
        fields = ["name", "name_ar", "date_of_birth", "sex", "phone", "address", "diagnosis", "allergies",
                  "care_plan", "family_name", "family_whatsapp", "family_language", "consent_date",
                  "family_updates_consent", "nurses", "active"]
        widgets = {
            "date_of_birth": forms.DateInput(attrs={"type": "date"}),
            "consent_date": forms.DateInput(attrs={"type": "date"}),
            "address": forms.Textarea(attrs={"rows": 2}),
            "diagnosis": forms.Textarea(attrs={"rows": 2}),
            "care_plan": forms.Textarea(attrs={"rows": 3}),
            "nurses": forms.CheckboxSelectMultiple,
        }

    def __init__(self, *args, org, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["nurses"].queryset = get_user_model().objects.filter(memberships__org=org).order_by("username")
        self.fields["nurses"].label_from_instance = lambda u: u.get_full_name() or u.username

    def clean_family_whatsapp(self):
        digits = "".join(c for c in self.cleaned_data["family_whatsapp"] if c.isdigit())
        if digits.startswith("0"):  # local Egyptian mobile 010… → 2010…
            digits = "2" + digits
        return digits


MedicationFormSet = forms.inlineformset_factory(
    Patient, Medication, fields=["name", "dose", "route", "frequency", "active"], extra=2, can_delete=False)


class VisitForm(forms.ModelForm):
    class Meta:
        model = Visit
        fields = ["client_uuid", "setting", "started_at", "bp_systolic", "bp_diastolic", "pulse", "temperature",
                  "spo2", "resp_rate", "glucose", "pain", "care_given", "observations", "family_note"]
        widgets = {
            "client_uuid": forms.HiddenInput,
            "started_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
            "care_given": forms.Textarea(attrs={"rows": 3}),
            "observations": forms.Textarea(attrs={"rows": 3}),
            "family_note": forms.Textarea(attrs={"rows": 3}),
        }
        labels = {"started_at": "Visit time"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ["bp_systolic", "bp_diastolic", "pulse", "spo2", "resp_rate", "glucose", "pain"]:
            self.fields[name].widget.attrs["inputmode"] = "numeric"
        self.fields["temperature"].widget.attrs.update(inputmode="decimal", step="0.1")


def _org_users(org):
    return get_user_model().objects.filter(memberships__org=org).order_by("username")


class JobOrderForm(forms.ModelForm):
    class Meta:
        model = JobOrder
        fields = ["procedure", "due_date", "nurse", "notes"]
        widgets = {"due_date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, org, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["procedure"].queryset = org.procedures.filter(active=True)
        self.fields["nurse"].queryset = _org_users(org)
        self.fields["nurse"].label_from_instance = lambda u: u.get_full_name() or u.username


class EquipmentForm(forms.ModelForm):
    class Meta:
        model = Equipment
        fields = ["name", "serial_no", "status", "patient", "since", "notes"]
        widgets = {"since": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, org, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["patient"].queryset = org.patients.filter(active=True)

    def clean(self):
        d = super().clean()
        if d.get("patient"):
            d["status"] = Equipment.Status.WITH_PATIENT
        elif d.get("status") == Equipment.Status.WITH_PATIENT:
            self.add_error("patient", "Choose which patient has it.")
        return d


class ChargeForm(forms.ModelForm):
    class Meta:
        model = Charge
        fields = ["patient", "date", "description", "amount"]
        widgets = {"date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, org, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["patient"].queryset = org.patients.all()
