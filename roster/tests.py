import datetime as dt
import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from . import services
from .models import (
    Employee, Level, Membership, Organization, Period, Role, RosterLine, RosterStatus,
    Section, Unit, UnitRoster,
)


class RosterTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.org = Organization.objects.create(name="Test Hospital", slug="test")
        services.ensure_shift_codes(cls.org)
        cls.er = Unit.objects.create(org=cls.org, code="ER", name="ER", sort_order=1)
        cls.icu = Unit.objects.create(org=cls.org, code="ICU", name="ICU", sort_order=2)
        cls.sup = Unit.objects.create(org=cls.org, code="SUP", name="Supervisors", is_supervisor_unit=True)
        cls.period = Period.objects.create(org=cls.org, start_date=dt.date(2026, 11, 16),
                                           end_date=dt.date(2026, 12, 15))
        cls.sec_hn = Section.objects.create(unit=cls.er, title="Head Nurse", level=Level.HEAD_NURSE, sort_order=0)
        cls.sec_sn = Section.objects.create(unit=cls.er, title="Staff Nurses", level=Level.STAFF_NURSE, sort_order=1)
        cls.sec_na = Section.objects.create(unit=cls.er, title="Nurse Aid", level=Level.NURSE_AID, sort_order=2)
        cls.sec_icu = Section.objects.create(unit=cls.icu, title="Staff Nurses", level=Level.STAFF_NURSE)
        cls.roster = UnitRoster.objects.create(period=cls.period, unit=cls.er)
        cls.icu_roster = UnitRoster.objects.create(period=cls.period, unit=cls.icu)
        cls.emp_hn = Employee.objects.create(org=cls.org, staff_no=1, name_en="Head")
        cls.emp_sn = Employee.objects.create(org=cls.org, staff_no=2, name_en="Nurse One")
        cls.emp_na = Employee.objects.create(org=cls.org, staff_no=3, name_en="Aid One")
        cls.l_hn = RosterLine.objects.create(roster=cls.roster, section=cls.sec_hn, employee=cls.emp_hn,
                                             target_hours=180)
        cls.l_sn = RosterLine.objects.create(roster=cls.roster, section=cls.sec_sn, employee=cls.emp_sn)
        cls.l_na = RosterLine.objects.create(roster=cls.roster, section=cls.sec_na, employee=cls.emp_na)
        User = get_user_model()

        def member(name, role, units=(), emp=None):
            u = User.objects.create_user(name, password="pw-123456!")
            m = Membership.objects.create(user=u, org=cls.org, role=role, employee=emp)
            m.units.set(units)
            return u
        cls.u_admin = member("admin", Role.ADMIN)
        cls.u_don = member("don", Role.DON)
        cls.u_hn = member("hn", Role.HEAD_NURSE, [cls.er], cls.emp_hn)
        cls.u_cn = member("cn", Role.CHARGE_NURSE, [cls.er])
        cls.u_staff = member("staff", Role.STAFF, [cls.er], cls.emp_sn)
        cls.u_icu_hn = member("icuhn", Role.HEAD_NURSE, [cls.icu])

    def post_cells(self, user, cells, roster=None):
        self.client.force_login(user)
        return self.client.post(reverse("api_cells", args=[(roster or self.roster).pk]),
                                json.dumps({"cells": cells}), content_type="application/json")


class CalculationTests(RosterTestCase):
    def test_line_stats_match_workbook_rules(self):
        cmap = services.code_map(self.org)
        # 10 DN (=20 shifts, 240 h) + 1 D (12 h) + 1 AL (8 h) against 204 h target
        cells = {f"2026-11-{16 + i}": "DN" for i in range(10)}
        cells["2026-11-27"] = "D"
        cells["2026-11-28"] = "AL"
        st = services.line_stats(cells, self.l_sn, cmap)
        self.assertEqual(st["shifts"], 21)
        self.assertEqual(st["hours"], 260)
        self.assertEqual(st["balance"], 56)
        self.assertAlmostEqual(st["balance_shifts"], 4.67, places=2)

    def test_head_nurse_morning_hours(self):
        cmap = services.code_map(self.org)
        st = services.line_stats({f"2026-11-{16 + i}": "M" for i in range(14)}, self.l_hn, cmap)
        self.assertEqual(st["balance"], 14 * 9 - 180)  # -54, as in the workbook

    def test_allocation_and_meals(self):
        d = dt.date(2026, 11, 20)
        for line, code in ((self.l_hn, "M"), (self.l_sn, "DN"), (self.l_na, "N")):
            services.set_cell(line, d, code, services.code_map(self.org))
        a = services.daily_allocation(self.org, d)
        self.assertEqual(a["totals"]["day"], {"nurses": 1, "aids": 0, "all": 1})  # HN excluded
        self.assertEqual(a["totals"]["night"], {"nurses": 1, "aids": 1, "all": 2})
        m = services.meals_list(self.org, d)
        self.assertEqual([r["name"] for r in m["rows"]], ["Nurse One", "Aid One"])  # HN excluded

    def test_period_bounds_and_next_period(self):
        self.assertEqual(services.period_bounds(self.org, dt.date(2026, 12, 3)),
                         (dt.date(2026, 11, 16), dt.date(2026, 12, 15)))
        self.assertEqual(services.period_bounds(self.org, dt.date(2026, 12, 20)),
                         (dt.date(2026, 12, 16), dt.date(2027, 1, 15)))
        p, created = services.create_next_period(self.org, copy_from=self.period)
        self.assertTrue(created)
        self.assertEqual(p.start_date, dt.date(2026, 12, 16))
        self.assertEqual(RosterLine.objects.filter(roster__period=p, roster__unit=self.er).count(), 3)

    def test_double_booking_warning(self):
        RosterLine.objects.create(roster=self.icu_roster, section=self.sec_icu, employee=self.emp_sn)
        d = dt.date(2026, 11, 18)
        cmap = services.code_map(self.org)
        services.set_cell(self.l_sn, d, "D", cmap)
        services.set_cell(RosterLine.objects.get(roster=self.icu_roster), d, "N", cmap)
        w = services.period_warnings(self.period)
        self.assertEqual(len(w), 1)
        self.assertIn("two places", w[0])


class PermissionTests(RosterTestCase):
    cell = {"date": "2026-11-20", "code": "D"}

    def test_head_nurse_edits_own_unit_only(self):
        self.assertEqual(self.post_cells(self.u_hn, [{**self.cell, "line": self.l_sn.pk}]).status_code, 200)
        self.assertEqual(self.post_cells(self.u_icu_hn, [{**self.cell, "line": self.l_sn.pk}]).status_code, 403)

    def test_charge_and_staff_cannot_edit(self):
        for u in (self.u_cn, self.u_staff):
            self.assertEqual(self.post_cells(u, [{**self.cell, "line": self.l_sn.pk}]).status_code, 403)

    def test_submitted_roster_is_locked_for_head_nurse_not_don(self):
        self.client.force_login(self.u_hn)
        self.client.post(reverse("roster_action", args=[self.roster.pk, "submit"]))
        self.roster.refresh_from_db()
        self.assertEqual(self.roster.status, RosterStatus.SUBMITTED)
        self.assertEqual(self.post_cells(self.u_hn, [{**self.cell, "line": self.l_sn.pk}]).status_code, 403)
        self.assertEqual(self.post_cells(self.u_don, [{**self.cell, "line": self.l_sn.pk}]).status_code, 200)
        # head nurse cannot approve; DON can
        self.client.force_login(self.u_hn)
        self.assertEqual(self.client.post(reverse("roster_action", args=[self.roster.pk, "approve"])).status_code, 403)
        self.client.force_login(self.u_don)
        self.client.post(reverse("roster_action", args=[self.roster.pk, "approve"]))
        self.roster.refresh_from_db()
        self.assertEqual(self.roster.status, RosterStatus.APPROVED)

    def test_unit_visibility(self):
        self.client.force_login(self.u_icu_hn)
        self.assertEqual(self.client.get(reverse("roster", args=[self.roster.pk])).status_code, 403)
        self.client.force_login(self.u_cn)
        self.assertEqual(self.client.get(reverse("roster", args=[self.roster.pk])).status_code, 200)

    def test_staff_sees_only_own_row_and_no_reports(self):
        self.client.force_login(self.u_staff)
        r = self.client.get(reverse("roster", args=[self.roster.pk]))
        self.assertContains(r, "Nurse One")
        self.assertNotContains(r, "Aid One")
        self.assertEqual(self.client.get(reverse("allocation")).status_code, 403)
        self.assertEqual(self.client.get(reverse("roster_export", args=[self.roster.pk])).status_code, 403)
        services.set_cell(self.l_sn, dt.date(2026, 11, 20), "N", services.code_map(self.org))
        r = self.client.get(reverse("my_schedule") + f"?period={self.period.pk}")
        self.assertContains(r, '"2026-11-20": "N"')

    def test_invalid_code_rejected(self):
        r = self.post_cells(self.u_hn, [{"line": self.l_sn.pk, "date": "2026-11-20", "code": "XYZ"}])
        self.assertEqual(r.status_code, 400)
        r = self.post_cells(self.u_hn, [{"line": self.l_sn.pk, "date": "2027-01-20", "code": "D"}])
        self.assertEqual(r.status_code, 400)

    def test_other_org_is_invisible(self):
        other = Organization.objects.create(name="Other", slug="other")
        ou = Unit.objects.create(org=other, code="ER", name="ER")
        op = Period.objects.create(org=other, start_date=self.period.start_date, end_date=self.period.end_date)
        orr = UnitRoster.objects.create(period=op, unit=ou)
        self.client.force_login(self.u_admin)
        self.assertEqual(self.client.get(reverse("roster", args=[orr.pk])).status_code, 404)

    def test_pages_render_for_admin(self):
        self.client.force_login(self.u_admin)
        for name in ("dashboard", "allocation", "meals", "manpower", "organization", "audit"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(reverse("roster", args=[self.roster.pk])).status_code, 200)
        r = self.client.get(reverse("roster_export", args=[self.roster.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"PK"))


# =========================================================================== v2
from . import workflows as wf  # noqa: E402
from .coverage import get_rules, roster_coverage  # noqa: E402
from .models import (  # noqa: E402
    Assignment, Attendance, CoverageRule, LeaveRequest, SwapRequest, SwapStatus,
)
from .reports import absence_report  # noqa: E402
from .scheduler import generate  # noqa: E402


class FutureTestCase(RosterTestCase):
    """Moves the test period into the future so requests are allowed."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        start = dt.date.today() + dt.timedelta(days=5)
        cls.period.start_date, cls.period.end_date = start, start + dt.timedelta(days=27)
        cls.period.save()
        cls.d1 = start + dt.timedelta(days=3)
        cls.d2 = start + dt.timedelta(days=4)
        # a second staff nurse for swaps / coverage
        cls.emp_sn2 = Employee.objects.create(org=cls.org, staff_no=4, name_en="Nurse Two")
        cls.l_sn2 = RosterLine.objects.create(roster=cls.roster, section=cls.sec_sn, employee=cls.emp_sn2)
        User = get_user_model()
        cls.u_staff2 = User.objects.create_user("staff2", password="pw-123456!")
        m = Membership.objects.create(user=cls.u_staff2, org=cls.org, role=Role.STAFF, employee=cls.emp_sn2)
        m.units.set([cls.er])


class LeaveWorkflowTests(FutureTestCase):
    def test_staff_request_head_nurse_approves_cells_locked(self):
        services.set_cell(self.l_sn, self.d1, "D", services.code_map(self.org), source="scheduler")
        self.client.force_login(self.u_staff)
        self.client.post(reverse("leave_create"), {"unit": self.er.pk, "code": "AL", "start": self.d1,
                                                   "end": self.d2, "reason": "family"})
        req = LeaveRequest.objects.get()
        self.assertEqual(req.status, "pending")
        # other unit's head nurse and charge nurse cannot decide
        for u in (self.u_icu_hn, self.u_cn, self.u_staff):
            self.client.force_login(u)
            self.assertEqual(self.client.post(reverse("leave_decide", args=[req.pk]),
                                              {"decision": "approve"}).status_code, 403)
        self.client.force_login(self.u_hn)
        self.assertContains(self.client.get(reverse("approvals")), "family")
        self.client.post(reverse("leave_decide", args=[req.pk]), {"decision": "approve"})
        req.refresh_from_db()
        self.assertEqual(req.status, "approved")
        cells = {a.date: a for a in Assignment.objects.filter(line=self.l_sn)}
        self.assertEqual(cells[self.d1].code, "AL")
        self.assertTrue(cells[self.d1].locked)
        self.assertEqual(cells[self.d2].source, "request")
        # cancelling frees the cells
        wf.cancel_leave(self.u_hn, req)
        self.assertFalse(Assignment.objects.filter(line=self.l_sn, code="AL").exists())

    def test_coverage_warning_on_approval(self):
        CoverageRule.objects.create(unit=self.er, role="nurses", shift="day", minimum=1)
        services.set_cell(self.l_sn, self.d1, "D", services.code_map(self.org))
        req = wf.create_leave(self.u_staff, self.emp_sn, self.er, self.d1, self.d1, "R")
        changes, warnings = wf.leave_preview(req)
        self.assertEqual(len(changes), 1)
        self.assertTrue(any("minimum 1" in w for w in warnings))

    def test_overlapping_request_rejected(self):
        wf.create_leave(self.u_staff, self.emp_sn, self.er, self.d1, self.d2, "R")
        with self.assertRaises(wf.WorkflowError):
            wf.create_leave(self.u_staff, self.emp_sn, self.er, self.d2, self.d2, "AL")


class SwapWorkflowTests(FutureTestCase):
    def setUp(self):
        cmap = services.code_map(self.org)
        services.set_cell(self.l_sn, self.d1, "D", cmap)
        services.set_cell(self.l_sn2, self.d1, "N", cmap)

    def test_full_swap_flow(self):
        self.client.force_login(self.u_staff)
        self.client.post(reverse("swap_create"), {"roster": self.roster.pk, "partner": self.emp_sn2.pk,
                                                  "my_date": self.d1, "their_date": self.d1})
        swap = SwapRequest.objects.get()
        self.assertEqual(swap.status, SwapStatus.AWAITING_PARTNER)
        # head nurse cannot approve before the colleague accepts
        with self.assertRaises(wf.WorkflowError):
            wf.decide_swap(self.u_hn, swap, True)
        # only the partner can answer
        self.assertEqual(self.client.post(reverse("swap_answer", args=[swap.pk]), {"answer": "accept"}).status_code, 403)
        self.client.force_login(self.u_staff2)
        self.client.post(reverse("swap_answer", args=[swap.pk]), {"answer": "accept"})
        swap.refresh_from_db()
        self.assertEqual(swap.status, SwapStatus.AWAITING_APPROVAL)
        self.client.force_login(self.u_hn)
        self.client.post(reverse("swap_decide", args=[swap.pk]), {"decision": "approve"})
        swap.refresh_from_db()
        self.assertEqual(swap.status, SwapStatus.APPROVED)
        self.assertEqual(Assignment.objects.get(line=self.l_sn, date=self.d1).code, "N")
        self.assertEqual(Assignment.objects.get(line=self.l_sn2, date=self.d1).code, "D")

    def test_back_link_never_leaves_the_site(self):
        self.client.force_login(self.u_staff)
        self.client.post(reverse("swap_create"), {"roster": self.roster.pk, "partner": self.emp_sn2.pk,
                                                  "my_date": self.d1, "their_date": self.d1})
        swap = SwapRequest.objects.get()
        r = self.client.post(reverse("swap_cancel", args=[swap.pk]), {"next": "https://evil.example/"})
        self.assertEqual(r["Location"], reverse("my_requests"))

    def test_swap_to_off_survives_rebuild(self):
        """Giving a shift to someone who was off leaves a locked R, which the scheduler keeps."""
        Assignment.objects.filter(line=self.l_sn2, date=self.d1).delete()
        swap = wf.create_swap(self.u_staff, self.roster, self.emp_sn, self.emp_sn2, self.d1, self.d1)
        wf.partner_answer(self.u_staff2, swap, True)
        wf.decide_swap(self.u_hn, swap, True)
        a = Assignment.objects.get(line=self.l_sn, date=self.d1)
        self.assertEqual((a.code, a.locked), ("R", True))
        generate(self.roster, mode="rebuild", time_limit=10)
        self.assertEqual(Assignment.objects.get(line=self.l_sn, date=self.d1).code, "R")
        self.assertEqual(Assignment.objects.get(line=self.l_sn2, date=self.d1).code, "D")

    def test_swap_blocked_if_roster_changed(self):
        swap = wf.create_swap(self.u_staff, self.roster, self.emp_sn, self.emp_sn2, self.d1, self.d1)
        wf.partner_answer(self.u_staff2, swap, True)
        services.set_cell(self.l_sn2, self.d1, "DN", services.code_map(self.org))
        with self.assertRaises(wf.WorkflowError):
            wf.decide_swap(self.u_hn, swap, True)

    def test_cannot_give_away_a_day_off(self):
        with self.assertRaises(wf.WorkflowError):
            wf.create_swap(self.u_staff, self.roster, self.emp_sn, self.emp_sn2, self.d2, self.d2)


class SchedulerTests(FutureTestCase):
    def test_generates_valid_roster(self):
        # 6 staff nurses, 3 aids; need 2 nurses day+night and 1 aid day+night
        for i in range(4):
            e = Employee.objects.create(org=self.org, staff_no=100 + i, name_en=f"Extra {i}")
            RosterLine.objects.create(roster=self.roster, section=self.sec_sn, employee=e)
        for i in range(3):
            e = Employee.objects.create(org=self.org, staff_no=200 + i, name_en=f"Aid {i}")
            RosterLine.objects.create(roster=self.roster, section=self.sec_na, employee=e)
        for role, m in (("nurses", 2), ("aids", 1)):
            for shift in ("day", "night"):
                CoverageRule.objects.create(unit=self.er, role=role, shift=shift, minimum=m)
        rules = get_rules(self.er)
        rules.allowed_codes = "D,N,DN"
        rules.save()
        cmap = services.code_map(self.org)
        services.set_cell(self.l_sn, self.d1, "N", cmap)  # locked by hand
        LeaveRequest.objects.create(org=self.org, employee=self.emp_sn2, unit=self.er, start_date=self.d1,
                                    end_date=self.d2, code="AL", status="approved")
        rep = generate(self.roster, mode="rebuild", time_limit=20)
        self.assertIn(rep["status"], ("OPTIMAL", "FEASIBLE"))
        self.assertEqual(rep["shortfalls"], [])
        self.assertEqual(roster_coverage(self.roster)["shortfalls"], [])
        self.assertEqual(Assignment.objects.get(line=self.l_sn, date=self.d1).code, "N")
        self.assertEqual(Assignment.objects.get(line=self.l_sn2, date=self.d2).code, "AL")
        # hard rules: rest after night, day off after DN, max 3 consecutive working days
        for line in self.roster.lines.exclude(section__level=Level.HEAD_NURSE):
            cells = {a.date: cmap.get(a.code) for a in line.assignments.all()}
            run = 0
            for d in self.period.days:
                c, p = cells.get(d), cells.get(d - dt.timedelta(days=1))
                work = bool(c and (c.is_day or c.is_night))
                run = run + 1 if work else 0
                self.assertLessEqual(run, 3, line.name)
                if p and p.is_night and c:
                    self.assertFalse(c.is_day, f"{line.name} day after night {d}")
                if p and p.is_day and p.is_night:
                    self.assertFalse(work, f"{line.name} works after DN {d}")
                p2 = cells.get(d - dt.timedelta(days=2))
                if p2 and p2.is_day and p2.is_night:
                    self.assertFalse(work, f"{line.name} works two days after DN {d}")
        # head nurse: M on exactly every Sunday–Thursday (none on leave here)
        hn = {a.date: a.code for a in self.l_hn.assignments.all()}
        self.assertEqual(set(hn.values()), {"M"})
        self.assertEqual(set(hn), {d for d in self.period.days if d.weekday() in (6, 0, 1, 2, 3)})

    def test_reports_shortage_when_not_enough_staff(self):
        CoverageRule.objects.create(unit=self.er, role="nurses", shift="night", minimum=5)
        rep = generate(self.roster, mode="rebuild", time_limit=10, dry_run=True)
        self.assertTrue(rep["shortfalls"])

    def test_generate_view_permissions(self):
        self.client.force_login(self.u_cn)
        self.assertEqual(self.client.post(reverse("roster_generate", args=[self.roster.pk])).status_code, 403)
        self.client.force_login(self.u_hn)
        r = self.client.post(reverse("roster_generate", args=[self.roster.pk]), {"mode": "fill"})
        self.assertEqual(r.status_code, 302)
        self.assertContains(self.client.get(reverse("roster", args=[self.roster.pk])), "Auto-schedule result")


class AttendanceAndPagesTests(FutureTestCase):
    def test_attendance_and_absence_report(self):
        cmap = services.code_map(self.org)
        services.set_cell(self.l_sn, self.d1, "DN", cmap)
        services.set_cell(self.l_na, self.d1, "N", cmap)
        services.set_cell(self.l_sn2, self.d2, "SL", cmap)
        self.client.force_login(self.u_cn)  # charge nurse may mark attendance in own unit
        url = reverse("attendance") + f"?date={self.d1}&shift=night"
        self.assertContains(self.client.get(url), "Nurse One")
        self.client.post(url, {f"st_{self.l_sn.pk}": "sick", f"st_{self.l_na.pk}": "late", f"late_{self.l_na.pk}": "20"})
        self.assertEqual(Attendance.objects.count(), 2)
        rep = absence_report(self.org, [self.er], self.period.start_date, self.period.end_date)
        er = rep["rows"][0]
        self.assertEqual(er["shifts"]["night"]["sick"], 1)
        self.assertEqual(er["shifts"]["night"]["late"], 1)
        self.assertEqual(er["shifts"]["night"]["scheduled"], 2)
        self.assertEqual(er["shifts"]["night"]["rate"], 50.0)
        self.assertEqual(er["planned"]["SL"], 1)
        self.assertEqual(er["late_minutes"], 20)
        self.client.force_login(self.u_staff)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_every_page_renders_for_every_role(self):
        pages = ["home", "my_requests", "approvals", "manpower_dashboard", "attendance", "absence", "dashboard",
                 "allocation", "my_schedule"]
        allowed = {
            "admin": set(pages) - {"my_requests"},
            "don": set(pages) - {"my_requests"},
            "hn": set(pages),
            "cn": set(pages) - {"approvals"},
            "staff": {"home", "my_requests", "my_schedule", "dashboard"},
        }
        users = {"admin": self.u_admin, "don": self.u_don, "hn": self.u_hn, "cn": self.u_cn, "staff": self.u_staff}
        for who, user in users.items():
            self.client.force_login(user)
            for p in pages:
                r = self.client.get(reverse(p))
                if p in allowed[who]:
                    self.assertIn(r.status_code, (200, 302), f"{who} {p}")
                else:
                    self.assertIn(r.status_code, (302, 403), f"{who} {p}")
        self.client.force_login(self.u_hn)
        self.assertEqual(self.client.get(reverse("roster_rules", args=[self.roster.pk])).status_code, 200)
        r = self.client.post(reverse("roster_rules", args=[self.roster.pk]),
                             {"min_nurses_day": "2", "wk_nurses_day": "1", "allowed": ["D", "N"],
                              "max_consecutive_work_days": "4", "rest_after_night": "on", "head_nurse_code": "M"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(CoverageRule.objects.get(unit=self.er, role="nurses", shift="day", weekday=None).minimum, 2)
        self.assertEqual(CoverageRule.objects.get(unit=self.er, role="nurses", shift="day", weekday=4).minimum, 1)
        self.assertEqual(get_rules(self.er).allowed_codes, "D,N")
        self.client.force_login(self.u_cn)
        self.assertEqual(self.client.post(reverse("roster_rules", args=[self.roster.pk]), {}).status_code, 403)


class LoginLockTests(TestCase):
    def test_lock_after_five_failures(self):
        from django.core.cache import cache
        cache.clear()
        get_user_model().objects.create_user("u1", password="right-pass-123!")
        for _ in range(5):
            self.client.post(reverse("login"), {"username": "u1", "password": "wrong"})
        r = self.client.post(reverse("login"), {"username": "u1", "password": "right-pass-123!"})
        self.assertContains(r, "Too many failed attempts")
        cache.clear()
        r = self.client.post(reverse("login"), {"username": "u1", "password": "right-pass-123!"})
        self.assertEqual(r.status_code, 302)

    def test_changing_address_does_not_allow_more_guesses(self):
        from django.core.cache import cache
        cache.clear()
        get_user_model().objects.create_user("u1", password="right-pass-123!")
        for i in range(20):
            self.client.post(reverse("login"), {"username": "u1", "password": "wrong"}, HTTP_X_REAL_IP=f"10.0.0.{i}")
        r = self.client.post(reverse("login"), {"username": "u1", "password": "right-pass-123!"},
                             HTTP_X_REAL_IP="10.0.1.1")
        self.assertContains(r, "Too many failed attempts")
        cache.clear()

    def test_admin_sign_in_goes_through_locking_login(self):
        r = self.client.get("/admin/login/")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith(reverse("login")))


class PrepareTestCommandTests(RosterTestCase):
    def test_prepare_test_runs_twice(self):
        from io import StringIO
        from django.core.management import call_command
        for i in range(4):
            e = Employee.objects.create(org=self.org, staff_no=300 + i, name_en=f"SN {i}")
            RosterLine.objects.create(roster=self.roster, section=self.sec_sn, employee=e)
        logs = []
        for _ in range(2):
            out = StringIO()
            call_command("prepare_test", stdout=out)
            self.assertIn("Password for every test login", out.getvalue())
            logs.append(out.getvalue()[:200])
        self.assertEqual(SwapRequest.objects.count(), 1, logs)
        test_roster = SwapRequest.objects.get().roster
        self.assertNotEqual(test_roster.period, self.period)  # never the real (current) month
        self.assertIn(f"/roster/{test_roster.pk}/", out.getvalue())
        self.assertEqual(LeaveRequest.objects.count(), 1)


class ExcelUploadTests(RosterTestCase):
    def _file(self):
        import io
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Anything"
        ws.append(["ER schedule — any title"])
        ws.append([])
        start = self.period.start_date
        days = [start + dt.timedelta(days=i) for i in range(10)]
        ws.append(["", "Staff", "Notes", "Emp #"] + [d.day for d in days] + ["Total"])  # day numbers, extra cols
        ws.append(["", "Staff Nurses"])
        ws.append([1, "Nurse One", "x", 2] + ["D", None, "N", "dn", 10, "?", None, None, None, None] + [5])
        ws.append([2, "Brand New", "", 777777] + ["N"] * 10 + [10])
        ws.append(["", "Total day"] + [None, None] + [1, 2, 1, 2, 1, 2, 1, 1, 1, 1])  # counts, not a header
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        buf.name = "x.xlsx"
        return buf, days

    def test_layout_free_upload(self):
        cmap = services.code_map(self.org)
        f, days = self._file()
        services.set_cell(self.l_sn, days[1], "AL", cmap)  # empty in the file → cleared
        services.set_cell(self.l_sn, days[5], "D", cmap)   # "?" in the file → left as it was
        self.client.force_login(self.u_hn)
        r = self.client.post(reverse("roster_upload", args=[self.roster.pk]), {"file": f}, follow=True)
        msgs = [str(m) for m in r.context["messages"]]
        self.assertTrue(any("Added to the roster: Brand New (777777)" in m for m in msgs), msgs)
        got = {a.date: a.code for a in Assignment.objects.filter(line=self.l_sn)}
        self.assertEqual(got, {days[0]: "D", days[2]: "N", days[3]: "DN", days[4]: "10", days[5]: "D"})
        new = RosterLine.objects.get(roster=self.roster, employee__staff_no=777777)
        self.assertEqual(new.section, self.sec_sn)
        self.assertEqual(new.assignments.count(), 10)
        self.assertTrue(new.assignments.first().locked)

    def test_upload_permissions(self):
        f, _ = self._file()
        self.client.force_login(self.u_cn)
        self.assertEqual(self.client.post(reverse("roster_upload", args=[self.roster.pk]), {"file": f}).status_code, 403)


class SchedulerExtraDayTests(FutureTestCase):
    def test_bends_by_one_day_only_to_cover(self):
        RosterLine.objects.filter(roster=self.roster).exclude(pk=self.l_sn.pk).delete()  # one nurse left
        CoverageRule.objects.create(unit=self.er, role="nurses", shift="day", minimum=1)
        rules = get_rules(self.er)
        rules.allowed_codes, rules.max_consecutive_work_days = "D", 2
        rules.save()
        self.l_sn.target_hours = 400  # hours are not the limit here
        self.l_sn.save()
        rep = generate(self.roster, mode="rebuild", time_limit=10)
        self.assertTrue(rep["extra_days"])
        run = longest = 0
        for d in self.period.days:
            run = run + 1 if Assignment.objects.filter(line=self.l_sn, date=d).exists() else 0
            longest = max(longest, run)
        self.assertEqual(longest, 3)  # max 2 + one extra, never more


class SchedulerQualityTests(FutureTestCase):
    def test_interns_no_dn_and_never_alone_and_gender_mix(self):
        from .scheduler import gender_of
        self.assertEqual(gender_of(Section(title="Female Staff Nurses")), "F")
        self.assertEqual(gender_of(Section(title="Male Staff Nurses")), "M")
        self.assertIsNone(gender_of(Section(title="Charge Nurses")))
        male = Section.objects.create(unit=self.er, title="Male Staff Nurses", level=Level.STAFF_NURSE, sort_order=3)
        female = Section.objects.create(unit=self.er, title="Female Staff Nurses", level=Level.STAFF_NURSE, sort_order=4)
        interns = Section.objects.create(unit=self.er, title="Internship", level=Level.INTERN, sort_order=5)
        RosterLine.objects.filter(roster=self.roster, section=self.sec_sn).delete()
        for k, sec in enumerate([male] * 3 + [female] * 3 + [interns] * 2):
            e = Employee.objects.create(org=self.org, staff_no=500 + k, name_en=f"P{k}")
            RosterLine.objects.create(roster=self.roster, section=sec, employee=e)
        CoverageRule.objects.create(unit=self.er, role="nurses", shift="day", minimum=1)
        CoverageRule.objects.create(unit=self.er, role="nurses", shift="night", minimum=1)
        rules = get_rules(self.er)
        rules.allowed_codes = "D,N,DN"
        rules.save()
        rep = generate(self.roster, mode="rebuild", time_limit=20)
        self.assertFalse(Assignment.objects.filter(line__section=interns, code="DN").exists())
        self.assertEqual(rep["quality"].get("intern_alone", 0), 0)
        self.assertEqual(rep["quality"].get("no_male", 0) + rep["quality"].get("no_female", 0), 0)
        self.assertEqual(rep["shortfalls"], [])
