"""Create (or update) a real login with a role, asking for the password privately.

  python manage.py add_user head1 --role head_nurse --unit ER --employee 100001
  python manage.py add_user director --role admin --superuser
"""
import getpass

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from roster.models import Employee, Membership, Organization, Role, Unit


class Command(BaseCommand):
    help = "Create or update a login with a role in a hospital (password is asked, never typed on the command line)."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--role", required=True, choices=Role.values)
        parser.add_argument("--org", help="Hospital slug (default: the only hospital)")
        parser.add_argument("--unit", action="append", default=[], help="Unit code, repeatable (e.g. --unit ER)")
        parser.add_argument("--employee", type=int, help="Employee ID to link (for My schedule / requests)")
        parser.add_argument("--name", default="", help="Display name")
        parser.add_argument("--superuser", action="store_true", help="Also allow the Setup (admin) screens")

    def handle(self, username, role, org, unit, employee, name, superuser, **_):
        orgs = Organization.objects.filter(slug=org) if org else Organization.objects.all()
        if orgs.count() != 1:
            raise CommandError("Say which hospital with --org <slug>." if orgs.exists() else
                               "No hospital yet: run import_workbook first.")
        o = orgs.get()
        units = []
        for code in unit:
            u = Unit.objects.filter(org=o, code=code).first()
            if not u:
                raise CommandError(f"No unit '{code}'. Units: {', '.join(Unit.objects.filter(org=o).values_list('code', flat=True))}")
            units.append(u)
        emp = None
        if employee:
            emp = Employee.objects.filter(org=o, staff_no=employee).first()
            if not emp:
                raise CommandError(f"No employee with ID {employee}")
        User = get_user_model()
        user, created = User.objects.get_or_create(username=username)
        while True:
            pw = getpass.getpass(f"Password for {username}: ")
            if pw != getpass.getpass("Again: "):
                self.stderr.write("Passwords differ, try again.")
                continue
            try:
                validate_password(pw, user)
                break
            except ValidationError as e:
                self.stderr.write(" ".join(e.messages))
        user.set_password(pw)
        user.first_name = name or (emp.display_name if emp else user.first_name)
        user.is_staff = user.is_superuser = bool(superuser)
        user.save()
        m, _ = Membership.objects.update_or_create(user=user, org=o, defaults={"role": role, "employee": emp})
        m.units.set(units)
        self.stdout.write(self.style.SUCCESS(
            f"{'Created' if created else 'Updated'} {username}: {Role(role).label}"
            f"{' · units ' + ', '.join(u.code for u in units) if units else ''}"
            f"{' · linked to ' + emp.display_name if emp else ''}"))
