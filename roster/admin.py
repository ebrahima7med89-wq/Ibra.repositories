from django.contrib import admin

from .models import (
    Assignment, AuditLog, Employee, ManpowerRequirement, Membership, Organization, Period,
    RosterLine, Section, ShiftCode, Unit, UnitRoster,
)


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "cycle_start_day", "created_at")


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "org", "role", "employee")
    list_filter = ("org", "role")
    filter_horizontal = ("units",)
    autocomplete_fields = ("employee",)
    search_fields = ("user__username", "user__first_name", "user__last_name")


class SectionInline(admin.TabularInline):
    model = Section
    extra = 0


@admin.register(Unit)
class UnitAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "org", "sort_order", "include_in_reports", "is_supervisor_unit", "active")
    list_editable = ("sort_order", "include_in_reports", "active")
    list_filter = ("org",)
    inlines = [SectionInline]


@admin.register(Employee)
class EmployeeAdmin(admin.ModelAdmin):
    list_display = ("staff_no", "name_en", "name_ar", "job_title", "department", "active")
    search_fields = ("staff_no", "name_en", "name_ar", "job_title")
    list_filter = ("org", "active")


@admin.register(ShiftCode)
class ShiftCodeAdmin(admin.ModelAdmin):
    list_display = ("code", "label", "shift_units", "hours", "is_day", "is_night", "is_absence",
                    "color", "sort_order", "org")
    list_editable = ("label", "shift_units", "hours", "is_day", "is_night", "is_absence", "color",
                     "sort_order")
    list_filter = ("org",)


@admin.register(Period)
class PeriodAdmin(admin.ModelAdmin):
    list_display = ("__str__", "start_date", "end_date", "org")


@admin.register(UnitRoster)
class UnitRosterAdmin(admin.ModelAdmin):
    list_display = ("unit", "period", "status", "submitted_by", "approved_by")
    list_filter = ("status", "period", "unit__org")


@admin.register(RosterLine)
class RosterLineAdmin(admin.ModelAdmin):
    list_display = ("name", "roster", "section", "target_hours")
    list_filter = ("roster__period", "roster__unit")


@admin.register(ManpowerRequirement)
class ManpowerAdmin(admin.ModelAdmin):
    list_display = ("unit", "level", "required")
    list_editable = ("required",)


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("at", "user", "action", "roster")
    list_filter = ("action",)
    readonly_fields = [f.name for f in AuditLog._meta.fields]


admin.site.register(Assignment)
admin.site.site_header = "Nursing Roster administration"
