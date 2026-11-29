"""Data model.

Every business table hangs off an Organization (a hospital). That is what makes the
app SaaS-ready: one database can host many hospitals, and every query is filtered
by the current user's organization.

Workbook → model mapping
  Data sheet (employee table)        → Employee
  Data "Unit sheet map"              → Unit
  One tab per unit (ER, OR, ICU ...) → UnitRoster + Section + RosterLine + Assignment
  Shift letters (D, N, DN, M, AL...) → ShiftCode
  Department Manpower                → ManpowerRequirement
"""
import datetime as dt

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class Organization(models.Model):
    name = models.CharField(max_length=200)
    slug = models.SlugField(unique=True)
    # Day that a roster cycle starts on (the workbook uses the 16th → 15th of next month).
    cycle_start_day = models.PositiveSmallIntegerField(
        default=16, validators=[MinValueValidator(1), MaxValueValidator(28)])
    # Python weekday numbers highlighted as weekend in the grid (0=Mon ... 4=Fri).
    weekend_days = models.CharField(max_length=20, default="4", help_text="Comma separated, 0=Mon … 6=Sun")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name

    @property
    def weekend_set(self):
        return {int(x) for x in self.weekend_days.split(",") if x.strip().isdigit()}


class Role(models.TextChoices):
    ADMIN = "admin", "Administrator"
    DON = "don", "Director / Assistant Director of Nursing"
    SUPERVISOR = "supervisor", "Nursing Supervisor"
    HEAD_NURSE = "head_nurse", "Head Nurse"
    CHARGE_NURSE = "charge_nurse", "Charge Nurse"
    STAFF = "staff", "Staff (view own schedule)"


class Unit(models.Model):
    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="units")
    code = models.CharField(max_length=60, help_text="Short name, e.g. ER, ICU")
    name = models.CharField(max_length=120, help_text="Display name, e.g. Cath. Lab & CCU")
    sort_order = models.PositiveIntegerField(default=0)
    include_in_reports = models.BooleanField(default=True, help_text="Show in allocation, meals and manpower")
    is_supervisor_unit = models.BooleanField(
        default=False, help_text="The nursing-supervisor roster: feeds the supervisor line of the allocation"
    )
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "name"]
        unique_together = [("org", "code")]

    def __str__(self):
        return self.name


class Membership(models.Model):
    """A user's role inside one organization, optionally limited to some units."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships")
    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="memberships")
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.STAFF)
    units = models.ManyToManyField(Unit, blank=True, help_text="Units this person manages / belongs to")
    employee = models.ForeignKey("Employee", null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        unique_together = [("user", "org")]

    def __str__(self):
        return f"{self.user} @ {self.org} ({self.get_role_display()})"


class Employee(models.Model):
    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="employees")
    staff_no = models.BigIntegerField(null=True, blank=True, help_text="HR employee ID")
    name_en = models.CharField(max_length=200, blank=True)
    name_ar = models.CharField(max_length=200, blank=True)
    job_title = models.CharField(max_length=200, blank=True)
    department = models.CharField(max_length=200, blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name_en", "name_ar"]
        constraints = [
            models.UniqueConstraint(fields=["org", "staff_no"], name="uniq_staff_no_per_org",
                                    condition=models.Q(staff_no__isnull=False)),
        ]

    def __str__(self):
        return self.display_name

    @property
    def display_name(self):
        return self.name_en or self.name_ar or f"#{self.staff_no}"


class ShiftCode(models.Model):
    """A letter that can be typed into a roster cell."""

    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="shift_codes")
    code = models.CharField(max_length=10)
    label = models.CharField(max_length=60)
    shift_units = models.DecimalField(max_digits=3, decimal_places=1, default=0,
                                      help_text="How many shifts this counts as (D=1, DN=2)")
    hours = models.DecimalField(max_digits=4, decimal_places=1, default=0,
                                help_text="Hours credited toward the monthly target (D=12, DN=24, M=9, PH/AL=8)")
    is_day = models.BooleanField(default=False, help_text="Counts in day-shift totals")
    is_night = models.BooleanField(default=False, help_text="Counts in night-shift totals")
    is_absence = models.BooleanField(default=False)
    color = models.CharField(max_length=7, default="#ffffff")
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "code"]
        unique_together = [("org", "code")]

    def __str__(self):
        return self.code


class Level(models.TextChoices):
    HEAD_NURSE = "HN", "Head Nurse"
    CHARGE_NURSE = "CN", "Charge Nurse"
    STAFF_NURSE = "SN", "Staff Nurse"
    INTERN = "INT", "Internship"
    NURSE_AID = "NA", "Nurse Aid"
    SUPERVISOR = "SUP", "Nursing Supervisor"
    OTHER = "OTH", "Other staff"


NURSE_LEVELS = {Level.HEAD_NURSE, Level.CHARGE_NURSE, Level.STAFF_NURSE}
DEFAULT_TARGET_HOURS = {Level.HEAD_NURSE: 180}


class Section(models.Model):
    """A block of rows inside a unit roster, e.g. 'Charge Nurses' or 'Female Nurse Aid'."""

    unit = models.ForeignKey(Unit, on_delete=models.CASCADE, related_name="sections")
    title = models.CharField(max_length=120)
    level = models.CharField(max_length=4, choices=Level.choices, default=Level.STAFF_NURSE)
    sort_order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "id"]

    def __str__(self):
        return f"{self.unit.code} · {self.title}"


class Period(models.Model):
    """A roster cycle, e.g. 16 Nov 2026 → 15 Dec 2026."""

    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="periods")
    start_date = models.DateField()
    end_date = models.DateField()
    label = models.CharField(max_length=60, blank=True)

    class Meta:
        ordering = ["-start_date"]
        unique_together = [("org", "start_date")]

    def __str__(self):
        return self.label or f"{self.start_date:%d %b} – {self.end_date:%d %b %Y}"

    @property
    def days(self):
        n = (self.end_date - self.start_date).days + 1
        return [self.start_date + dt.timedelta(days=i) for i in range(n)]


class RosterStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    SUBMITTED = "submitted", "Submitted for approval"
    APPROVED = "approved", "Approved"


class UnitRoster(models.Model):
    period = models.ForeignKey(Period, on_delete=models.CASCADE, related_name="rosters")
    unit = models.ForeignKey(Unit, on_delete=models.CASCADE, related_name="rosters")
    status = models.CharField(max_length=12, choices=RosterStatus.choices, default=RosterStatus.DRAFT)
    submitted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name="+")
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=models.SET_NULL, related_name="+")
    approved_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)

    class Meta:
        unique_together = [("period", "unit")]
        ordering = ["unit__sort_order"]

    def __str__(self):
        return f"{self.unit} · {self.period}"


class RosterLine(models.Model):
    """One person's row in one unit roster for one period."""

    roster = models.ForeignKey(UnitRoster, on_delete=models.CASCADE, related_name="lines")
    section = models.ForeignKey(Section, on_delete=models.PROTECT, related_name="lines")
    employee = models.ForeignKey(Employee, null=True, blank=True, on_delete=models.SET_NULL)
    name_override = models.CharField(max_length=200, blank=True,
                                     help_text="Used when the person is not in the employee list")
    sort_order = models.PositiveIntegerField(default=0)
    target_hours = models.DecimalField(max_digits=5, decimal_places=1, default=204)

    class Meta:
        ordering = ["section__sort_order", "sort_order", "id"]

    @property
    def name(self):
        if self.name_override:
            return self.name_override
        return self.employee.display_name if self.employee else "—"


class Assignment(models.Model):
    line = models.ForeignKey(RosterLine, on_delete=models.CASCADE, related_name="assignments")
    date = models.DateField()
    code = models.CharField(max_length=10)
    source = models.CharField(max_length=10, default="manual")
    locked = models.BooleanField(default=False, help_text="The scheduler never changes a locked cell")

    class Meta:
        unique_together = [("line", "date")]
        indexes = [models.Index(fields=["date"])]


class ManpowerRequirement(models.Model):
    unit = models.ForeignKey(Unit, on_delete=models.CASCADE, related_name="manpower")
    level = models.CharField(max_length=4, choices=Level.choices)
    required = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [("unit", "level")]


class AuditLog(models.Model):
    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="audit")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    at = models.DateTimeField(auto_now_add=True)
    action = models.CharField(max_length=40)
    roster = models.ForeignKey(UnitRoster, null=True, blank=True, on_delete=models.SET_NULL)
    detail = models.JSONField(default=dict)

    class Meta:
        ordering = ["-at"]


# =========================================================================== v2: requests, rules, attendance

class CellSource(models.TextChoices):
    MANUAL = "manual", "Entered by hand"
    REQUEST = "request", "From an approved request"
    SCHEDULER = "scheduler", "Generated by the scheduler"
    IMPORT = "import", "Imported from Excel"


class RequestStatus(models.TextChoices):
    PENDING = "pending", "Waiting for head nurse"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"
    CANCELLED = "cancelled", "Cancelled"


class LeaveRequest(models.Model):
    """Staff asks for days off / leave. Approved requests are written into the roster
    and are hard constraints for the scheduler."""

    TYPES = [("R", "Off duty"), ("AL", "Annual leave"), ("PH", "Public holiday"),
             ("SL", "Sick leave"), ("ML", "Maternity leave"), ("UL", "Unpaid leave")]
    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="leave_requests")
    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="leave_requests")
    unit = models.ForeignKey(Unit, on_delete=models.CASCADE, related_name="leave_requests")
    start_date = models.DateField()
    end_date = models.DateField()
    code = models.CharField(max_length=10, choices=TYPES, default="R")
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=RequestStatus.choices, default=RequestStatus.PENDING)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def days(self):
        n = (self.end_date - self.start_date).days + 1
        return [self.start_date + dt.timedelta(days=i) for i in range(max(n, 0))]


class SwapStatus(models.TextChoices):
    AWAITING_PARTNER = "partner", "Waiting for colleague"
    AWAITING_APPROVAL = "approval", "Waiting for head nurse"
    APPROVED = "approved", "Approved"
    DECLINED = "declined", "Declined by colleague"
    REJECTED = "rejected", "Rejected by head nurse"
    CANCELLED = "cancelled", "Cancelled"


class SwapRequest(models.Model):
    """Exchange of shifts between two people on the same unit roster.

    Both people's cells on `requester_date` and `partner_date` are exchanged, which covers
    a same-day swap (my D for your N) and a cover-for-cover swap on two different days."""

    org = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="swap_requests")
    roster = models.ForeignKey("UnitRoster", on_delete=models.CASCADE, related_name="swap_requests")
    requester = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="swaps_requested")
    partner = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="swaps_received")
    requester_date = models.DateField(help_text="The shift I give away")
    partner_date = models.DateField(help_text="The colleague's shift I take")
    reason = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=SwapStatus.choices, default=SwapStatus.AWAITING_PARTNER)
    snapshot = models.JSONField(default=dict, help_text="Codes at request time")
    created_at = models.DateTimeField(auto_now_add=True)
    partner_answered_at = models.DateTimeField(null=True, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_note = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]


class CoverageRole(models.TextChoices):
    NURSES = "nurses", "Nurses (charge + staff)"
    CHARGE = "charge", "Charge nurse"
    AIDS = "aids", "Nurse aids & support"


class CoverageRule(models.Model):
    """Minimum staff on a shift. weekday=None means every day."""

    unit = models.ForeignKey(Unit, on_delete=models.CASCADE, related_name="coverage_rules")
    role = models.CharField(max_length=10, choices=CoverageRole.choices)
    shift = models.CharField(max_length=5, choices=[("day", "Day"), ("night", "Night")])
    weekday = models.PositiveSmallIntegerField(null=True, blank=True, help_text="0=Mon … 6=Sun; empty = all days")
    minimum = models.PositiveSmallIntegerField(default=0)

    class Meta:
        unique_together = [("unit", "role", "shift", "weekday")]
        ordering = ["unit", "role", "shift", "weekday"]


class SchedulingRules(models.Model):
    """Per-unit settings for the auto-scheduler."""

    unit = models.OneToOneField(Unit, on_delete=models.CASCADE, related_name="rules")
    allowed_codes = models.CharField(max_length=60, default="D,N,DN",
                                     help_text="Shift codes the scheduler may give staff (comma separated)")
    head_nurse_code = models.CharField(max_length=10, default="M", help_text="Head nurses work this on weekdays")
    max_consecutive_work_days = models.PositiveSmallIntegerField(default=3)
    max_consecutive_nights = models.PositiveSmallIntegerField(default=3)
    rest_after_night = models.BooleanField(default=True, help_text="No day shift the morning after a night / DN")
    target_tolerance_hours = models.PositiveSmallIntegerField(default=12, help_text="Allowed distance from target")
    weight_target = models.PositiveSmallIntegerField(default=10)
    weight_fairness = models.PositiveSmallIntegerField(default=5)
    weight_isolated_off = models.PositiveSmallIntegerField(default=2)
    request_deadline_days = models.PositiveSmallIntegerField(
        default=10, help_text="Off requests close this many days before the period starts")

    @property
    def codes(self):
        return [c.strip().upper() for c in self.allowed_codes.split(",") if c.strip()]


class AttendanceStatus(models.TextChoices):
    PRESENT = "present", "Present"
    ABSENT = "absent", "Absent (no-show)"
    SICK = "sick", "Sick call-in"
    LATE = "late", "Late"
    LEFT_EARLY = "left_early", "Left early"


UNPLANNED_ABSENCE = {AttendanceStatus.ABSENT, AttendanceStatus.SICK}


class Attendance(models.Model):
    line = models.ForeignKey("RosterLine", on_delete=models.CASCADE, related_name="attendance")
    date = models.DateField()
    shift = models.CharField(max_length=5, choices=[("day", "Day"), ("night", "Night")])
    status = models.CharField(max_length=12, choices=AttendanceStatus.choices, default=AttendanceStatus.PRESENT)
    minutes_late = models.PositiveSmallIntegerField(default=0)
    note = models.CharField(max_length=200, blank=True)
    marked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    marked_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("line", "date", "shift")]
        indexes = [models.Index(fields=["date"])]
