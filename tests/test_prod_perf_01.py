from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import ApprovalStatus, UserProfile, UserRole
from bugs.models import Bug, BugPriority, BugSeverity, BugStatus
from core.models import ModuleStatus
from tasks.models import Subtask, Task, TaskPriority, TaskStatus
from timetracking.models import TimeEntry, TimerStatus
from workspaces.models import MembershipStatus, Workspace, WorkspaceMembership, WorkspaceRole

User = get_user_model()


class ProdPerf01QueryCountRegressionTests(TestCase):
    """
    Persistent O(1) SQL query-count & functional parity regression tests for PROD-PERF-01 (F4-F7).
    Protects admin_dashboard, team_page, task_board, bug_list, and timesheet from N+1 regressions.
    """

    def setUp(self):
        for key in ("meetings", "chat", "calendars", "files", "tasks", "bugs", "notifications", "timetracking"):
            ModuleStatus.objects.update_or_create(
                module_key=key,
                defaults={"name": key.title(), "status": ModuleStatus.STATUS_AVAILABLE},
            )
        self.admin = User.objects.create_user(
            email="perfreg.admin@aetherspace.dev",
            username="perfreg_admin",
            password="Password123!",
            full_name="Perf Reg Admin",
            role=UserRole.ADMIN,
            approval_status=ApprovalStatus.APPROVED,
            is_active=True,
            is_superuser=True,
            is_staff=True,
        )
        self.mgr = User.objects.create_user(
            email="perfreg.mgr@aetherspace.dev",
            username="perfreg_mgr",
            password="Password123!",
            full_name="Perf Reg Manager",
            role=UserRole.MANAGER,
            approval_status=ApprovalStatus.APPROVED,
            is_active=True,
        )
        self.contrib = User.objects.create_user(
            email="perfreg.contrib@aetherspace.dev",
            username="perfreg_contrib",
            password="Password123!",
            full_name="Perf Reg Contributor",
            role=UserRole.CONTRIBUTOR,
            approval_status=ApprovalStatus.APPROVED,
            is_active=True,
        )
        for u in (self.admin, self.mgr, self.contrib):
            UserProfile.objects.get_or_create(user=u)

        self.ws = Workspace.objects.create(name="PerfReg WS", slug="perfreg-ws", owner=self.admin)
        self.ws_other = Workspace.objects.create(name="Other WS", slug="perfreg-other", owner=self.admin)
        self.m_admin = WorkspaceMembership.objects.create(
            workspace=self.ws, user=self.admin, role=WorkspaceRole.ADMIN, status=MembershipStatus.ACTIVE
        )
        self.m_mgr = WorkspaceMembership.objects.create(
            workspace=self.ws, user=self.mgr, role=WorkspaceRole.MANAGER,
            status=MembershipStatus.ACTIVE, reporting_to=self.m_admin,
        )
        WorkspaceMembership.objects.create(
            workspace=self.ws, user=self.contrib, role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE, reporting_to=self.m_mgr,
        )
        WorkspaceMembership.objects.create(
            workspace=self.ws_other, user=self.admin, role=WorkspaceRole.ADMIN, status=MembershipStatus.ACTIVE
        )

        now = timezone.now()
        today = timezone.localdate()
        self.task = Task.objects.create(
            task_code="680001", workspace=self.ws, title="Main Task",
            reporter=self.admin, assignee=self.mgr, status=TaskStatus.IN_PROGRESS, priority=TaskPriority.HIGH,
        )
        Subtask.objects.create(task=self.task, title="Done sub", is_completed=True)
        Subtask.objects.create(task=self.task, title="Open sub", is_completed=False)
        Task.objects.create(
            task_code="680002", workspace=self.ws_other, title="Isolated Task",
            reporter=self.admin, assignee=self.admin, status=TaskStatus.TODO,
        )
        Bug.objects.create(
            bug_code="B-680001", workspace=self.ws, title="Open Bug",
            reporter=self.admin, assignee=self.admin, status=BugStatus.OPEN,
            priority=BugPriority.CRITICAL, severity=BugSeverity.SEV1,
        )
        Bug.objects.create(
            bug_code="B-680002", workspace=self.ws, title="Resolved Bug",
            reporter=self.admin, assignee=self.contrib, status=BugStatus.RESOLVED,
            priority=BugPriority.LOW, severity=BugSeverity.SEV3,
        )
        Bug.objects.create(
            bug_code="B-680003", workspace=self.ws_other, title="Other WS Bug",
            reporter=self.admin, assignee=self.admin, status=BugStatus.OPEN,
        )
        TimeEntry.objects.create(
            workspace=self.ws, user=self.admin, task=self.task,
            started_at=now - timedelta(hours=1), ended_at=now, duration_seconds=3600,
            status=TimerStatus.COMPLETED, work_date=today,
        )
        TimeEntry.objects.create(
            workspace=self.ws, user=self.contrib, task=self.task,
            started_at=now - timedelta(minutes=30), ended_at=now, duration_seconds=1800,
            status=TimerStatus.COMPLETED, work_date=None,
        )

    def _query_count(self, client, url):
        client.get(url)  # Warm caches
        with CaptureQueriesContext(connection) as ctx:
            resp = client.get(url)
        self.assertEqual(resp.status_code, 200)
        return len(ctx), resp

    def test_five_optimized_routes_stay_constant_o1_when_scaling_records(self):
        """Adding 10 users, 20 tasks/subtasks, 10 bugs, and 10 time entries must not add SQL queries."""
        c = Client()
        c.force_login(self.admin)
        routes = {
            "admin_dashboard": reverse("admin_panel:dashboard"),
            "team_page": reverse("workspaces:team", kwargs={"slug": self.ws.slug}),
            "task_board": reverse("tasks:task_board", kwargs={"slug": self.ws.slug}),
            "bug_list": reverse("bugs:bug_list", kwargs={"slug": self.ws.slug}),
            "timesheet": reverse("timetracking:workspace_timesheet", kwargs={"slug": self.ws.slug}),
        }
        ceilings = {
            "admin_dashboard": 28,
            "team_page": 18,
            "task_board": 17,
            "bug_list": 19,
            "timesheet": 32,
        }

        small_counts = {}
        for name, url in routes.items():
            q, _ = self._query_count(c, url)
            self.assertLessEqual(q, ceilings[name], f"{name} exceeded ceiling: {q} > {ceilings[name]}")
            small_counts[name] = q

        now = timezone.now()
        today = timezone.localdate()
        for i in range(10):
            u = User.objects.create_user(
                email=f"perfreg.u{i}@aetherspace.dev",
                username=f"perfreg_u{i}",
                password="Password123!",
                full_name=f"Perf Scale {i}",
                role=UserRole.CONTRIBUTOR,
                approval_status=ApprovalStatus.APPROVED,
                is_active=True,
            )
            UserProfile.objects.get_or_create(user=u)
            WorkspaceMembership.objects.create(
                workspace=self.ws, user=u, role=WorkspaceRole.CONTRIBUTOR,
                status=MembershipStatus.ACTIVE, reporting_to=self.m_mgr,
            )
            for j in range(2):
                t = Task.objects.create(
                    task_code=f"{681000 + i * 2 + j}", workspace=self.ws,
                    title=f"Scale Task {i}-{j}", reporter=self.admin, assignee=u, status=TaskStatus.TODO,
                )
                Subtask.objects.create(task=t, title="Sub A", is_completed=True)
                Subtask.objects.create(task=t, title="Sub B", is_completed=False)
            Bug.objects.create(
                bug_code=f"B-{682000 + i}", workspace=self.ws,
                title=f"Scale Bug {i}", reporter=self.admin, assignee=u, status=BugStatus.OPEN,
            )
            TimeEntry.objects.create(
                workspace=self.ws, user=u, task=self.task,
                started_at=now - timedelta(hours=1), ended_at=now, duration_seconds=1800,
                status=TimerStatus.COMPLETED, work_date=today,
            )

        for name, url in routes.items():
            q, _ = self._query_count(c, url)
            self.assertEqual(
                q, small_counts[name],
                f"{name} regressed from O(1): 3u={small_counts[name]} queries vs 13u={q} queries",
            )

    def test_functional_parity_isolation_rbac_and_empty_states(self):
        """Optimized counts preserve workspace isolation, RBAC, subtask counts, hierarchy, and empty states."""
        c_admin = Client()
        c_admin.force_login(self.admin)
        c_contrib = Client()
        c_contrib.force_login(self.contrib)

        # RBAC: contributor denied on admin_dashboard and sees only own entries on timesheet
        self.assertEqual(c_contrib.get(reverse("admin_panel:dashboard")).status_code, 403)
        ts_contrib = c_contrib.get(reverse("timetracking:workspace_timesheet", kwargs={"slug": self.ws.slug}))
        self.assertEqual(ts_contrib.status_code, 200)
        self.assertEqual(
            {e.user_id for e in ts_contrib.context["logs_page"].object_list},
            {self.contrib.id},
        )
        # work_date=None falls back cleanly to started_at__date in weekly overview
        self.assertEqual(ts_contrib.context["week_overview_total_secs"], 1800)

        # Bug list counts & filtering isolate ws_other
        bl = c_admin.get(reverse("bugs:bug_list", kwargs={"slug": self.ws.slug}))
        self.assertEqual(bl.context["status_counts"]["all"], 2)
        self.assertEqual(bl.context["status_counts"]["open"], 1)
        self.assertEqual(bl.context["status_counts"]["resolved"], 1)
        self.assertEqual(bl.context["status_counts"]["my_bugs"], 1)
        bl_f = c_admin.get(reverse("bugs:bug_list", kwargs={"slug": self.ws.slug}) + "?severity=SEV1")
        self.assertEqual(bl_f.context["total_filtered"], 1)
        self.assertEqual(bl_f.context["status_counts"]["all"], 2)

        # Task board subtask annotations isolate ws_other
        tb = c_admin.get(reverse("tasks:task_board", kwargs={"slug": self.ws.slug}))
        tasks_map = {t.task_code: t for col in tb.context["columns"] for t in col["tasks"]}
        self.assertIn("680001", tasks_map)
        self.assertNotIn("680002", tasks_map)
        self.assertEqual(tasks_map["680001"].board_subtask_count, 2)
        self.assertEqual(tasks_map["680001"].board_completed_subtask_count, 1)

        # Team hierarchy matches direct reports
        tm = c_admin.get(reverse("workspaces:team", kwargs={"slug": self.ws.slug}))
        self.assertEqual(tm.context["hierarchy_levels_count"], 3)
        self.assertEqual(tm.context["reports_mapped_count"], 2)
        for m in tm.context["members"]:
            self.assertEqual(
                m.direct_reports_count,
                m.direct_reports.filter(status=MembershipStatus.ACTIVE).count(),
            )

        # Empty-state workspace renders HTTP 200 with zeroed counts
        empty_ws = Workspace.objects.create(name="Empty Perf", slug="empty-perf", owner=self.admin)
        WorkspaceMembership.objects.create(
            workspace=empty_ws, user=self.admin, role=WorkspaceRole.ADMIN, status=MembershipStatus.ACTIVE
        )
        self.assertEqual(c_admin.get(reverse("tasks:task_board", kwargs={"slug": empty_ws.slug})).context["total_tasks"], 0)
        self.assertEqual(c_admin.get(reverse("bugs:bug_list", kwargs={"slug": empty_ws.slug})).context["total_filtered"], 0)
        self.assertEqual(
            c_admin.get(reverse("timetracking:workspace_timesheet", kwargs={"slug": empty_ws.slug})).context["today_hours_formatted"],
            "0h 0m",
        )
