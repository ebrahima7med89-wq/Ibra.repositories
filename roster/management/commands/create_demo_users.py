"""Create one login per role so you can try the permission levels.

All demo accounts use the password given with --password (default: ChangeMe!2026)."""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from roster.models import Level, Membership, Organization, RosterLine, Role, Unit


class Command(BaseCommand):
    help = "Create demo users for every role (admin, don, supervisor, head nurse, charge nurse, 2 staff)."

    def add_arguments(self, parser):
        parser.add_argument("--slug", default="hospital")
        parser.add_argument("--password", default="ChangeMe!2026")
        parser.add_argument("--unit", default="ER", help="Unit used for the head/charge/staff demo users")

    def handle(self, slug, password, unit, **_):
        from django.conf import settings
        if not settings.DEBUG and password == "ChangeMe!2026":
            raise CommandError("This server runs with DEBUG=false (real use). Give a private password: "
                               "--password 'something-long-and-unique'")
        User = get_user_model()
        org = Organization.objects.filter(slug=slug).first()
        if not org:
            raise CommandError(f"No organization '{slug}'. Run import_workbook first.")
        u = Unit.objects.filter(org=org, code=unit).first()
        sup_unit = Unit.objects.filter(org=org, is_supervisor_unit=True).first()

        def line_emp(level, nth=0):
            ls = list(RosterLine.objects.filter(roster__unit=u, section__level=level, employee__isnull=False)
                      .order_by("section__sort_order", "sort_order")[:nth + 1])
            return ls[nth].employee if len(ls) > nth else None

        specs = [
            ("admin", Role.ADMIN, [], None, True),
            ("don", Role.DON, [], None, False),
            ("supervisor", Role.SUPERVISOR, [sup_unit] if sup_unit else [], None, False),
            ("headnurse", Role.HEAD_NURSE, [u], line_emp(Level.HEAD_NURSE), False),
            ("charge", Role.CHARGE_NURSE, [u], line_emp(Level.CHARGE_NURSE), False),
            ("nurse", Role.STAFF, [u], line_emp(Level.STAFF_NURSE), False),
            ("nurse2", Role.STAFF, [u], line_emp(Level.STAFF_NURSE, 1), False),
        ]
        for username, role, units, emp, superuser in specs:
            user, created = User.objects.get_or_create(username=username)
            user.is_staff = superuser
            user.is_superuser = superuser
            user.set_password(password)
            if emp:
                user.first_name = emp.display_name
            user.save()
            m, _ = Membership.objects.update_or_create(user=user, org=org, defaults={"role": role, "employee": emp})
            m.units.set([x for x in units if x])
            self.stdout.write(f"{username:<11} {role.label:<42} units={[x.code for x in units if x]} "
                              f"{'as ' + emp.display_name if emp else ''}")
        self.stdout.write(self.style.SUCCESS(f"Password for all: {password}"))
