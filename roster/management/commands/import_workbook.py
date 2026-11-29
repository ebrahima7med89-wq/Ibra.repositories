from django.core.management.base import BaseCommand

from roster.importer import import_workbook


class Command(BaseCommand):
    help = "Import the nursing-schedule Excel workbook (employees, units, rosters, manpower)."

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("--org", default="My Hospital", help="Hospital name")
        parser.add_argument("--slug", default="hospital", help="Short unique id for the hospital")
        parser.add_argument("--replace", action="store_true", help="Re-import rosters that already exist")

    def handle(self, path, org, slug, replace, **_):
        import_workbook(path, org, slug, replace=replace, log=self.stdout.write)
        self.stdout.write(self.style.SUCCESS("Import finished."))
