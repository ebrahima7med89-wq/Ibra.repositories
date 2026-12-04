"""Get the live site ready for a hands-on test in one step.

  python manage.py prepare_test

Creates test logins (random password), opens the next roster period so the imported
one stays untouched, auto-schedules ER there, and leaves an off request and a swap
waiting so every role has something to click. Safe to run again.
"""
import datetime as dt
import secrets

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from roster import services, workflows as wf
from roster.models import Assignment, LeaveRequest, Membership, Organization, SwapRequest, UnitRoster
from roster.scheduler import generate


class Command(BaseCommand):
    help = "Create test logins and test data in next month's roster, then print what to click."

    def handle(self, **_):
        org = Organization.objects.first()
        if not org:
            raise CommandError("No hospital yet: import the workbook first (see deploy/PYTHONANYWHERE.md step 3).")
        password = "Test-" + secrets.token_urlsafe(9)
        call_command("create_demo_users", slug=org.slug, password=password, unit="ER", stdout=open("/dev/null", "w"))

        # always the period right after the current one, so running again reuses it
        current = services.period_for_date(org, dt.date.today()) or org.periods.order_by("-start_date").first()
        start, _ = services.period_bounds(org, current.end_date + dt.timedelta(days=1))
        period = org.periods.filter(start_date=start).first() or services.create_next_period(org, copy_from=current)[0]
        roster = UnitRoster.objects.get(period=period, unit__code="ER")
        rep = generate(roster, mode="fill", time_limit=settings.SCHEDULER_TIME_LIMIT)  # fill: a rerun keeps earlier shifts

        User = get_user_model()
        n1, n2 = User.objects.get(username="nurse"), User.objects.get(username="nurse2")
        e1 = Membership.objects.get(user=n1, org=org).employee
        e2 = Membership.objects.get(user=n2, org=org).employee
        cmap = services.code_map(org)
        works = {a.date: a.code for a in Assignment.objects.filter(line__roster=roster, line__employee=e1)
                 if cmap.get(a.code) and (cmap[a.code].is_day or cmap[a.code].is_night)}
        days = sorted(d for d in works if d >= dt.date.today())
        notes = []
        # nurse2 must have a different shift than nurse on some day, or there is nothing to swap
        swap_day = None
        for line in [l for l in roster.lines.filter(employee=e2)] + list(
                roster.lines.filter(section__level="SN").exclude(employee__in=[e1, e2]).exclude(employee=None)):
            other = {a.date: a.code for a in line.assignments.all()}
            swap_day = next((d for d in days if other.get(d, "") != works[d]), None)
            if swap_day:
                if line.employee != e2:
                    e2 = line.employee
                    Membership.objects.filter(user=n2, org=org).update(employee=e2)
                    n2.first_name = e2.display_name
                    n2.save(update_fields=["first_name"])
                break
        if not swap_day and days:  # everyone has identical shifts: free one of nurse2's days (test month only)
            swap_day = days[0]
            Assignment.objects.filter(line__roster=roster, line__employee=e2, date=swap_day).delete()
        if swap_day and not SwapRequest.objects.filter(roster=roster, requester=e1, status__in=["partner", "approval"]).exists():
            wf.create_swap(n1, roster, e1, e2, swap_day, swap_day, "Test swap")
            notes.append(f"swap on {swap_day:%d %b}")
        off_day = next((d for d in days if d != swap_day), None)
        if off_day and not LeaveRequest.objects.filter(employee=e1, status="pending").exists():
            wf.create_leave(n1, e1, roster.unit, off_day, off_day, "R", "Test request")
            notes.append(f"off request for {off_day:%d %b}")

        host = settings.ALLOWED_HOSTS[0] if settings.ALLOWED_HOSTS else "127.0.0.1:8000"
        self.stdout.write(self.style.SUCCESS(f"""
Ready. Test month: {period} ({period.start_date:%d %b} – {period.end_date:%d %b}).
ER auto-scheduled in {rep['seconds']} s; waiting for you: {', '.join(notes) or 'nothing new'}.

Password for every test login:  {password}
Sign in at https://{host} — one person at a time (Sign out between steps).
Test roster (ER, test month):  https://{host}/roster/{roster.pk}/
Test month overview:           https://{host}/?period={period.pk}

  1. nurse2      Home → Accept the swap
  2. headnurse   Approvals → Approve both · then open the TEST ROSTER link → ⚙ Auto-schedule → Submit for approval
  3. don         Open the TEST MONTH link (coverage heatmap) · then the TEST ROSTER link → Approve & lock
  4. supervisor  Attendance → mark someone Late → Save → Absence report · Allocation → Print A4
  5. nurse       Open the TEST MONTH link → My schedule → see the swap and day off
  6. charge      Try Approvals → you are not allowed (correct)

Use only the links above for rosters: the Rosters menu opens the current month, which holds
your real imported data — don't edit it. Running this again prints a new password (use the newest).
"""))
