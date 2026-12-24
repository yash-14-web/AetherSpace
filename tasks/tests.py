from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from datetime import timedelta

from accounts.models import User, UserRole, ApprovalStatus
from workspaces.models import Workspace, WorkspaceMembership, WorkspaceRole, MembershipStatus, TemporaryAccessGrant
from .models import Task, TaskActivity, TaskStatus, TaskPriority, Sprint, SprintStatus, CodeReviewRequest, CodeReviewStatus, TaskComment
from .services import (
    generate_unique_task_code, create_task, update_task, change_task_status,
    create_code_review_request, update_code_review_status, attach_bug_to_task, detach_bug_from_task
)
import json
from .forms import TaskForm, CodeReviewRequestForm
from bugs.models import Bug, BugSeverity, BugStatus
from core.templatetags.rich_text import render_rich_text
from django.core.exceptions import PermissionDenied, ValidationError


class TaskManagementTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.password = "StrongPassword123!"

        # Create primary workspace and owner
        self.alice = User.objects.create_user(
            email="alice.tasks@aetherspace.dev",
            password=self.password,
            full_name="Alice Engineer"
        )
        self.workspace = Workspace.objects.create(
            name="Alpha Workspace",
            slug="alpha-workspace",
            owner=self.alice
        )
        self.alice_membership = WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.alice,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )

        # Create a teammate contributor
        self.bob = User.objects.create_user(
            email="bob.tasks@aetherspace.dev",
            password=self.password,
            full_name="Bob Developer"
        )
        self.bob_membership = WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.bob,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE
        )

        # Create another isolated workspace and user
        self.charlie = User.objects.create_user(
            email="charlie.tasks@aetherspace.dev",
            password=self.password,
            full_name="Charlie Intruder"
        )
        self.other_workspace = Workspace.objects.create(
            name="Beta Workspace",
            slug="beta-workspace",
            owner=self.charlie
        )
        self.charlie_membership = WorkspaceMembership.objects.create(
            workspace=self.other_workspace,
            user=self.charlie,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )

    def test_task_code_generation_is_6_digits_and_unique(self):
        """Verify Task IDs are 6 digits and collision safe."""
        code1 = generate_unique_task_code()
        self.assertEqual(len(code1), 6)
        self.assertTrue(code1.isdigit())

        # Create a task with code1
        Task.objects.create(
            task_code=code1,
            workspace=self.workspace,
            reporter=self.alice,
            title="Initial Test Task"
        )

        # Next generated code must not equal existing code
        code2 = generate_unique_task_code()
        self.assertNotEqual(code1, code2)
        self.assertEqual(len(code2), 6)

    def test_create_task_service_and_activity_logging(self):
        """Test task creation creates Task and logs TaskActivity."""
        task = create_task(
            workspace=self.workspace,
            reporter=self.alice,
            title="Implement Sprint Backlog",
            description="Core agile backlog functionality",
            status=TaskStatus.TODO,
            priority=TaskPriority.HIGH,
            assignee=self.bob,
            due_date=timezone.now().date() + timedelta(days=5)
        )

        self.assertIsNotNone(task.id)
        self.assertEqual(len(task.task_code), 6)
        self.assertEqual(task.status, TaskStatus.TODO)
        self.assertEqual(task.priority, TaskPriority.HIGH)
        self.assertEqual(task.assignee, self.bob)

        # Check activities
        activities = task.activities.all()
        self.assertGreaterEqual(activities.count(), 1)
        creation_act = activities.filter(action=TaskActivity.Action.CREATED).first()
        self.assertIsNotNone(creation_act)
        self.assertEqual(creation_act.actor, self.alice)

    def test_status_workflow_progression_and_audit(self):
        """
        Verify workflow progression: To Do -> In Progress -> Code Review -> Testing -> Done.
        """
        task = create_task(
            workspace=self.workspace,
            reporter=self.alice,
            title="Workflow Verification Task"
        )
        self.assertEqual(task.status, TaskStatus.TODO)

        workflow = [
            TaskStatus.IN_PROGRESS,
            TaskStatus.CODE_REVIEW,
            TaskStatus.TESTING,
            TaskStatus.DONE,
        ]

        for next_status in workflow:
            change_task_status(task, self.alice, next_status)
            task.refresh_from_db()
            self.assertEqual(task.status, next_status)

        # Check activities recorded for status changes
        status_activities = task.activities.filter(action=TaskActivity.Action.STATUS_CHANGED)
        self.assertEqual(status_activities.count(), 4)

    def test_workspace_isolation_blocks_non_members(self):
        """
        Charlie is only a member of Beta Workspace.
        Charlie must be denied access (403) to Alpha Workspace tasks.
        """
        self.client.login(email="charlie.tasks@aetherspace.dev", password=self.password)

        # List view
        url = reverse('tasks:task_list', kwargs={'slug': self.workspace.slug})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 403)

        # Kanban view
        board_url = reverse('tasks:task_board', kwargs={'slug': self.workspace.slug})
        response = self.client.get(board_url)
        self.assertEqual(response.status_code, 403)

        # Create view
        create_url = reverse('tasks:task_create', kwargs={'slug': self.workspace.slug})
        response = self.client.get(create_url)
        self.assertEqual(response.status_code, 403)

    def test_unauthenticated_user_redirected_to_login(self):
        """Unauthenticated requests must redirect to login."""
        url = reverse('tasks:task_list', kwargs={'slug': self.workspace.slug})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn('/auth/login/', response.url)

    def test_authorized_member_can_view_and_create_tasks(self):
        """
        Contributor Bob can view the task list, but cannot create a task without permission (403).
        Admin Alice can create a task.
        Bob with an active TemporaryAccessGrant can create a task.
        """
        self.client.login(email="bob.tasks@aetherspace.dev", password=self.password)

        list_url = reverse('tasks:task_list', kwargs={'slug': self.workspace.slug})
        list_resp = self.client.get(list_url)
        self.assertEqual(list_resp.status_code, 200)

        create_url = reverse('tasks:task_create', kwargs={'slug': self.workspace.slug})
        # Contributor is forbidden from creating task
        denied_response = self.client.post(create_url, {
            'title': 'Build Tailwind Navigation Bar',
            'description': 'Mobile responsive navigation rail',
            'status': TaskStatus.TODO,
            'priority': TaskPriority.HIGH,
            'assignee': self.bob.id,
            'due_date': str(timezone.now().date() + timedelta(days=3)),
            'estimated_hours': 4.0,
            'tags': 'UI/UX, Frontend',
            'sprint_ref': 'backlog',
            'subtasks_json': json.dumps([{'title': 'Subtask 1'}])
        })
        self.assertEqual(denied_response.status_code, 403)

        # Alice (Admin) can create a task
        self.client.login(email="alice.tasks@aetherspace.dev", password=self.password)
        admin_response = self.client.post(create_url, {
            'title': 'Build Tailwind Navigation Bar',
            'description': 'Mobile responsive navigation rail',
            'status': TaskStatus.TODO,
            'priority': TaskPriority.HIGH,
            'assignee': self.bob.id,
            'due_date': str(timezone.now().date() + timedelta(days=3)),
            'estimated_hours': 4.0,
            'tags': 'UI/UX, Frontend',
            'sprint_ref': 'backlog',
            'subtasks_json': json.dumps([{'title': 'Initial mock'}])
        })
        self.assertEqual(admin_response.status_code, 302)
        created_task = Task.objects.filter(title='Build Tailwind Navigation Bar').first()
        self.assertIsNotNone(created_task)
        self.assertEqual(created_task.workspace, self.workspace)
        self.assertEqual(created_task.reporter, self.alice)

        # Bob with active TemporaryAccessGrant can create a task
        TemporaryAccessGrant.objects.create(
            user=self.bob,
            workspace=self.workspace,
            action='task.create',
            granted_by=self.alice,
            expires_at=timezone.now() + timezone.timedelta(hours=2),
            reason='Temporary feature task creation'
        )
        self.client.login(email="bob.tasks@aetherspace.dev", password=self.password)
        grant_response = self.client.post(create_url, {
            'title': 'Contributor Task With Grant',
            'description': 'Created via approved temporary grant',
            'status': TaskStatus.TODO,
            'priority': TaskPriority.MEDIUM,
            'assignee': self.bob.id,
            'due_date': str(timezone.now().date() + timedelta(days=1)),
            'estimated_hours': 2.0,
            'tags': 'Feature',
            'sprint_ref': 'backlog',
            'subtasks_json': json.dumps([{'title': 'Grant subtask'}])
        })
        self.assertEqual(grant_response.status_code, 302)
        granted_task = Task.objects.filter(title='Contributor Task With Grant').first()
        self.assertIsNotNone(granted_task)
        self.assertEqual(granted_task.reporter, self.bob)

    def test_task_search_and_filters(self):
        """Test search by 6-digit code, title, status, and priority."""
        t1 = create_task(
            workspace=self.workspace,
            reporter=self.alice,
            title="Setup PostgreSQL Supabase SSL",
            status=TaskStatus.TODO,
            priority=TaskPriority.URGENT,
            assignee=self.alice
        )
        t2 = create_task(
            workspace=self.workspace,
            reporter=self.alice,
            title="Configure Alpine.js Dropdowns",
            status=TaskStatus.DONE,
            priority=TaskPriority.LOW,
            assignee=self.bob
        )

        self.client.login(email="alice.tasks@aetherspace.dev", password=self.password)
        list_url = reverse('tasks:task_list', kwargs={'slug': self.workspace.slug})

        # Search by code
        response = self.client.get(f"{list_url}?q={t1.task_code}")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, t1.title)
        self.assertNotContains(response, t2.title)

        # Filter by status DONE
        response = self.client.get(f"{list_url}?status=DONE")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, t2.title)
        self.assertNotContains(response, t1.title)

        # Filter by priority URGENT
        response = self.client.get(f"{list_url}?priority=URGENT")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, t1.title)
        self.assertNotContains(response, t2.title)

    def test_kanban_board_renders_workflow_columns(self):
        """Kanban board groups tasks into 5 columns."""
        task_todo = create_task(self.workspace, self.alice, "Task for To Do", status=TaskStatus.TODO)
        task_done = create_task(self.workspace, self.alice, "Task for Done", status=TaskStatus.DONE)

        self.client.login(email="alice.tasks@aetherspace.dev", password=self.password)
        board_url = reverse('tasks:task_board', kwargs={'slug': self.workspace.slug})
        response = self.client.get(board_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "To Do")
        self.assertContains(response, "In Progress")
        self.assertContains(response, "Code Review")
        self.assertContains(response, "Testing")
        self.assertContains(response, "Done")
        self.assertContains(response, task_todo.task_code)
        self.assertContains(response, task_done.task_code)

    def test_quick_status_update_endpoint(self):
        """POST to task_status_update successfully transitions task status."""
        task = create_task(self.workspace, self.alice, "Quick Move Task", status=TaskStatus.TODO)
        self.client.login(email="alice.tasks@aetherspace.dev", password=self.password)

        update_url = reverse('tasks:task_status_update', kwargs={
            'slug': self.workspace.slug,
            'task_code': task.task_code
        })

        response = self.client.post(update_url, {'status': TaskStatus.IN_PROGRESS})
        self.assertEqual(response.status_code, 302)
        task.refresh_from_db()
        self.assertEqual(task.status, TaskStatus.IN_PROGRESS)

    def test_my_tasks_view_returns_only_user_assigned_tasks(self):
        """My Tasks should only show tasks assigned to the authenticated user."""
        t_alice = create_task(self.workspace, self.alice, "Alice Task", assignee=self.alice)
        t_bob = create_task(self.workspace, self.alice, "Bob Task", assignee=self.bob)

        self.client.login(email="alice.tasks@aetherspace.dev", password=self.password)
        my_tasks_url = reverse('tasks:my_tasks')
        response = self.client.get(my_tasks_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Alice Task")
        self.assertNotContains(response, "Bob Task")

    def test_my_tasks_view_search_by_code_title_description(self):
        """My Tasks search should filter assigned tasks by title, description, and task code."""
        t1 = create_task(self.workspace, self.alice, "Implement OAuth Login", description="Connect Google provider", assignee=self.alice)
        t2 = create_task(self.workspace, self.alice, "Fix Navbar Padding", description="CSS layout bug", assignee=self.alice)
        # Another user's task with same keyword to verify isolation
        t_bob = create_task(self.workspace, self.alice, "OAuth Token Refresh", description="Bob handling OAuth", assignee=self.bob)

        self.client.login(email="alice.tasks@aetherspace.dev", password=self.password)
        my_tasks_url = reverse('tasks:my_tasks')

        # 1. Search by title
        res_title = self.client.get(my_tasks_url, {'q': 'OAuth'})
        self.assertEqual(res_title.status_code, 200)
        self.assertContains(res_title, "Implement OAuth Login")
        self.assertNotContains(res_title, "Fix Navbar Padding")
        self.assertNotContains(res_title, "Bob handling OAuth")

        # 2. Search by description
        res_desc = self.client.get(my_tasks_url, {'q': 'layout bug'})
        self.assertEqual(res_desc.status_code, 200)
        self.assertContains(res_desc, "Fix Navbar Padding")
        self.assertNotContains(res_desc, "Implement OAuth Login")

        # 3. Search by task code (with and without hash)
        res_code = self.client.get(my_tasks_url, {'q': t1.task_code})
        self.assertEqual(res_code.status_code, 200)
        self.assertContains(res_code, t1.title)
        self.assertNotContains(res_code, t2.title)

        res_hash_code = self.client.get(my_tasks_url, {'q': f"#{t1.task_code}"})
        self.assertEqual(res_hash_code.status_code, 200)
        self.assertContains(res_hash_code, t1.title)
        self.assertNotContains(res_hash_code, t2.title)

    def test_my_tasks_view_search_with_status_filter_and_empty_state(self):
        """My Tasks search respects status filters and shows matching empty state when no results."""
        t1 = create_task(self.workspace, self.alice, "Feature Alpha", assignee=self.alice)
        change_task_status(t1, self.alice, TaskStatus.IN_PROGRESS)

        self.client.login(email="alice.tasks@aetherspace.dev", password=self.password)
        my_tasks_url = reverse('tasks:my_tasks')

        # Matching status and search
        res = self.client.get(my_tasks_url, {'q': 'Alpha', 'status': 'IN_PROGRESS'})
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, "Feature Alpha")

        # Mismatched status and search
        res_mismatch = self.client.get(my_tasks_url, {'q': 'Alpha', 'status': 'DONE'})
        self.assertEqual(res_mismatch.status_code, 200)
        self.assertNotContains(res_mismatch, "Feature Alpha")
        self.assertContains(res_mismatch, "No tasks found matching")

    def test_assignee_validation_cannot_assign_non_workspace_member(self):
        """Form validation prevents assigning a user from outside the workspace."""
        form = TaskForm(
            data={
                'title': 'Invalid Assignee Task',
                'description': 'Valid task description',
                'status': TaskStatus.TODO,
                'priority': TaskPriority.MEDIUM,
                'assignee': self.charlie.id,  # Charlie is in other_workspace
                'sprint_ref': 'backlog',
                'due_date': str(timezone.now().date() + timedelta(days=2)),
                'estimated_hours': 3.0,
                'tags': 'Security',
                'subtasks_json': json.dumps([{'title': 'Subtask 1'}])
            },
            workspace=self.workspace
        )
        self.assertFalse(form.is_valid())
        self.assertIn('assignee', form.errors)

    def test_task_delete_view_rbac_admin_and_manager_allowed(self):
        """
        Workspace Admins and Managers can delete tasks.
        """
        # Create a manager user in this workspace
        manager_user = User.objects.create_user(
            email="manager.tasks@aetherspace.dev",
            password=self.password,
            full_name="Workspace Manager"
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=manager_user,
            role=WorkspaceRole.MANAGER,
            status=MembershipStatus.ACTIVE
        )

        task1 = create_task(self.workspace, self.alice, "Task to be deleted by Admin")
        task2 = create_task(self.workspace, self.alice, "Task to be deleted by Manager")

        # 1. Admin deletes task1
        self.client.login(email="alice.tasks@aetherspace.dev", password=self.password)
        del_url1 = reverse('tasks:task_delete', kwargs={'slug': self.workspace.slug, 'task_code': task1.task_code})
        resp1 = self.client.post(del_url1)
        self.assertEqual(resp1.status_code, 302)
        self.assertFalse(Task.objects.filter(id=task1.id).exists())

        # 2. Manager deletes task2
        self.client.login(email="manager.tasks@aetherspace.dev", password=self.password)
        del_url2 = reverse('tasks:task_delete', kwargs={'slug': self.workspace.slug, 'task_code': task2.task_code})
        resp2 = self.client.post(del_url2)
        self.assertEqual(resp2.status_code, 302)
        self.assertFalse(Task.objects.filter(id=task2.id).exists())

    def test_task_delete_view_rbac_contributor_forbidden(self):
        """
        Contributors MUST be blocked from deleting tasks with 403 Forbidden.
        """
        task = create_task(self.workspace, self.alice, "Protected Task From Contributor")
        self.client.login(email="bob.tasks@aetherspace.dev", password=self.password)

        del_url = reverse('tasks:task_delete', kwargs={'slug': self.workspace.slug, 'task_code': task.task_code})
        # GET confirm page
        resp_get = self.client.get(del_url)
        self.assertEqual(resp_get.status_code, 403)

        # POST delete attempt
        resp_post = self.client.post(del_url)
        self.assertEqual(resp_post.status_code, 403)

        # Ensure task is NOT deleted
        self.assertTrue(Task.objects.filter(id=task.id).exists())

    def test_create_task_with_sprint_tags_and_display_code(self):
        """
        Verify task sprint, tags, and T-XXXXXX display code.
        """
        task = create_task(
            self.workspace,
            self.alice,
            "Sprint Feature Task",
            sprint="Sprint 04",
            tags="Frontend, Auth"
        )
        self.assertEqual(task.sprint, "Sprint 04")
        self.assertEqual(task.tags, "Frontend, Auth")
        self.assertEqual(task.display_code, f"T-{task.task_code}")

    def test_subtask_creation_and_sync(self):
        """Test creating and synchronizing subtasks on a task."""
        from .models import Subtask
        from .services import sync_subtasks

        task = create_task(self.workspace, self.alice, "Task with Subtasks")
        subtasks_data = [
            {'id': 'temp_1', 'title': 'Design Database Schema', 'is_completed': True},
            {'id': 'temp_2', 'title': 'Build API Views', 'is_completed': False},
            {'id': 'temp_3', 'title': 'Write Unit Tests', 'is_completed': False},
        ]
        created = sync_subtasks(task, subtasks_data, actor=self.alice)
        self.assertEqual(len(created), 3)
        self.assertEqual(task.subtask_count, 3)
        self.assertEqual(task.completed_subtask_count, 1)
        self.assertEqual(task.subtask_progress_percentage, 33)

        # Re-sync: update title of first, remove third, add fourth
        updated_data = [
            {'id': str(created[0].id), 'title': 'Design Database Schema (Done)', 'is_completed': True},
            {'id': str(created[1].id), 'title': 'Build API Views', 'is_completed': True},
            {'id': 'temp_4', 'title': 'Deploy to Staging', 'is_completed': False},
        ]
        synced = sync_subtasks(task, updated_data, actor=self.alice)
        self.assertEqual(len(synced), 3)
        self.assertEqual(task.subtask_count, 3)
        self.assertEqual(task.completed_subtask_count, 2)
        self.assertEqual(task.subtask_progress_percentage, 67)
        self.assertFalse(Subtask.objects.filter(title='Write Unit Tests').exists())

    def test_subtask_toggle_service_and_endpoint(self):
        """Test toggling a subtask via service and via AJAX endpoint."""
        import json
        from .services import create_subtask

        task = create_task(self.workspace, self.alice, "Toggle Subtask Task")
        st = create_subtask(task, "Check responsive layout", is_completed=False, actor=self.alice)
        self.assertFalse(st.is_completed)

        self.client.login(email="alice.tasks@aetherspace.dev", password=self.password)
        toggle_url = reverse('tasks:subtask_toggle', kwargs={
            'slug': self.workspace.slug,
            'task_code': task.task_code,
            'subtask_id': st.id
        })
        resp = self.client.post(toggle_url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['success'])
        self.assertTrue(data['is_completed'])
        self.assertEqual(data['completed_count'], 1)

        st.refresh_from_db()
        self.assertTrue(st.is_completed)

    def test_task_create_view_with_subtasks_payload(self):
        """Test that task_create_view persists subtasks submitted as subtasks_json."""
        import json
        self.client.login(email="alice.tasks@aetherspace.dev", password=self.password)

        create_url = reverse('tasks:task_create', kwargs={'slug': self.workspace.slug})
        subtasks_json = json.dumps([
            {'title': 'Write specification doc', 'is_completed': True},
            {'title': 'Review code with peer', 'is_completed': False},
        ])
        post_data = {
            'title': 'Feature: WebRTC Screen Sharing',
            'description': 'Peer to peer video and audio sharing',
            'status': TaskStatus.TODO,
            'priority': TaskPriority.HIGH,
            'assignee': self.alice.id,
            'due_date': str(timezone.now().date() + timedelta(days=5)),
            'estimated_hours': 6.0,
            'tags': 'WebRTC, Video',
            'sprint_ref': 'backlog',
            'subtasks_json': subtasks_json
        }

        resp = self.client.post(create_url, data=post_data)
        self.assertEqual(resp.status_code, 302)

        task = Task.objects.filter(workspace=self.workspace, title='Feature: WebRTC Screen Sharing').first()
        self.assertIsNotNone(task)
        self.assertEqual(task.subtask_count, 2)
        self.assertEqual(task.completed_subtask_count, 1)

    def test_subtask_create_and_delete_ajax_endpoints(self):
        """Test AJAX creation and deletion of subtasks on the task detail page."""
        import json
        self.client.login(email="alice.tasks@aetherspace.dev", password=self.password)
        task = create_task(self.workspace, self.alice, "Detail Subtasks Task")

        create_url = reverse('tasks:subtask_create', kwargs={'slug': self.workspace.slug, 'task_code': task.task_code})
        resp = self.client.post(
            create_url,
            data=json.dumps({'title': 'Inline added subtask'}),
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['success'])
        st_id = data['subtask']['id']
        self.assertEqual(task.subtask_count, 1)

        # Now delete it
        del_url = reverse('tasks:subtask_delete', kwargs={
            'slug': self.workspace.slug,
            'task_code': task.task_code,
            'subtask_id': st_id
        })
        resp_del = self.client.post(del_url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp_del.status_code, 200)
        del_data = resp_del.json()
        self.assertTrue(del_data['success'])
        self.assertEqual(del_data['total_count'], 0)
        self.assertEqual(task.subtask_count, 0)

    def test_subtask_update_ajax_endpoint(self):
        """Test AJAX updating of subtask title on the task detail page."""
        import json
        from .services import create_subtask
        self.client.login(email="alice.tasks@aetherspace.dev", password=self.password)
        task = create_task(self.workspace, self.alice, "Detail Subtasks Edit Task")
        st = create_subtask(task, "Original title", actor=self.alice)

        update_url = reverse('tasks:subtask_update', kwargs={
            'slug': self.workspace.slug,
            'task_code': task.task_code,
            'subtask_id': st.id
        })
        resp = self.client.post(
            update_url,
            data=json.dumps({'title': 'Renamed subtask title'}),
            content_type='application/json',
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['subtask']['title'], 'Renamed subtask title')
        st.refresh_from_db()
        self.assertEqual(st.title, 'Renamed subtask title')


class SprintPlanningUnitTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.password = "StrongPassword123!"

        self.admin = User.objects.create_user(
            email="admin.sprint@aetherspace.dev",
            password=self.password,
            full_name="Admin Sprint"
        )
        self.contributor = User.objects.create_user(
            email="contrib.sprint@aetherspace.dev",
            password=self.password,
            full_name="Contrib Sprint"
        )
        self.workspace = Workspace.objects.create(
            name="Agile Workspace",
            slug="agile-workspace",
            owner=self.admin
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.admin,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.contributor,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE
        )

        self.sprint1 = Sprint.objects.create(
            workspace=self.workspace,
            name="Sprint 1 - Launch Prep",
            goal="Ship MVP",
            status=SprintStatus.PLANNING,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timedelta(days=14)
        )
        self.task1 = create_task(
            workspace=self.workspace,
            reporter=self.admin,
            title="Setup DB Schema",
            sprint="Sprint 1 - Launch Prep",
            sprint_ref=self.sprint1
        )
        self.task_backlog = create_task(
            workspace=self.workspace,
            reporter=self.admin,
            title="Backlog Item",
            sprint="Backlog",
            sprint_ref=None
        )

    def test_sprint_planning_page_loads(self):
        self.client.login(email="admin.sprint@aetherspace.dev", password=self.password)
        url = reverse('tasks:sprint_planning', kwargs={'slug': self.workspace.slug})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Sprint Planning & Agile Iterations")
        self.assertContains(resp, "Sprint 1 - Launch Prep")

    def test_create_sprint_as_admin(self):
        self.client.login(email="admin.sprint@aetherspace.dev", password=self.password)
        url = reverse('tasks:sprint_create', kwargs={'slug': self.workspace.slug})
        resp = self.client.post(url, {
            'name': 'Sprint 2 - User Onboarding',
            'goal': 'Design nice forms',
            'start_date': str(timezone.now().date()),
            'end_date': str(timezone.now().date() + timedelta(days=14))
        })
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(Sprint.objects.filter(name='Sprint 2 - User Onboarding', workspace=self.workspace).exists())

    def test_start_and_complete_sprint(self):
        self.client.login(email="admin.sprint@aetherspace.dev", password=self.password)
        action_url = reverse('tasks:sprint_action', kwargs={'slug': self.workspace.slug, 'sprint_id': self.sprint1.id})

        # 1. Start sprint
        resp_start = self.client.post(action_url, {'action': 'start'})
        self.assertEqual(resp_start.status_code, 302)
        self.sprint1.refresh_from_db()
        self.assertEqual(self.sprint1.status, SprintStatus.ACTIVE)

        # 2. Complete sprint (task1 is incomplete, should move to backlog)
        resp_complete = self.client.post(action_url, {'action': 'complete'})
        self.assertEqual(resp_complete.status_code, 302)
        self.sprint1.refresh_from_db()
        self.assertEqual(self.sprint1.status, SprintStatus.COMPLETED)
        self.task1.refresh_from_db()
        self.assertIsNone(self.task1.sprint_ref)
        self.assertEqual(self.task1.sprint, 'Backlog')

    def test_move_task_between_sprint_and_backlog(self):
        self.client.login(email="admin.sprint@aetherspace.dev", password=self.password)
        move_url = reverse('tasks:sprint_move_task', kwargs={'slug': self.workspace.slug})

        # Move backlog task into sprint1
        resp = self.client.post(move_url, {
            'task_id': str(self.task_backlog.id),
            'target_sprint_id': str(self.sprint1.id)
        })
        self.assertEqual(resp.status_code, 302)
        self.task_backlog.refresh_from_db()
        self.assertEqual(self.task_backlog.sprint_ref, self.sprint1)
        self.assertEqual(self.task_backlog.sprint, self.sprint1.name)

        # Move back to backlog
        resp2 = self.client.post(move_url, {
            'task_id': str(self.task_backlog.id),
            'target_sprint_id': 'backlog'
        })
        self.assertEqual(resp2.status_code, 302)
        self.task_backlog.refresh_from_db()
        self.assertIsNone(self.task_backlog.sprint_ref)
        self.assertEqual(self.task_backlog.sprint, 'Backlog')

    def test_quick_create_task_into_sprint(self):
        self.client.login(email="admin.sprint@aetherspace.dev", password=self.password)
        create_url = reverse('tasks:sprint_quick_create_task', kwargs={'slug': self.workspace.slug})

        resp = self.client.post(create_url, {
            'title': 'New Rapid Task',
            'sprint_id': str(self.sprint1.id),
            'priority': 'HIGH',
            'estimated_hours': '3.5'
        })
        self.assertEqual(resp.status_code, 302)
        created = Task.objects.filter(workspace=self.workspace, title='New Rapid Task').first()
        self.assertIsNotNone(created)
        self.assertEqual(created.sprint_ref, self.sprint1)
        self.assertEqual(created.priority, 'HIGH')
        self.assertEqual(created.estimated_hours, 3.5)
        self.assertTrue(len(created.task_code) == 6)

    def test_edit_sprint_as_admin(self):
        """Verify Admin can edit sprint details including name, goal, dates, and status."""
        self.client.login(email="admin.sprint@aetherspace.dev", password=self.password)
        edit_url = reverse('tasks:sprint_edit', kwargs={'slug': self.workspace.slug, 'sprint_id': self.sprint1.id})

        start = timezone.now().date()
        end = start + timedelta(days=21)
        resp = self.client.post(edit_url, {
            'name': 'Sprint 1 - Renamed & Activated',
            'goal': 'Updated goal deliverables',
            'status': SprintStatus.ACTIVE,
            'start_date': str(start),
            'end_date': str(end)
        })
        self.assertEqual(resp.status_code, 302)
        self.sprint1.refresh_from_db()
        self.assertEqual(self.sprint1.name, 'Sprint 1 - Renamed & Activated')
        self.assertEqual(self.sprint1.goal, 'Updated goal deliverables')
        self.assertEqual(self.sprint1.status, SprintStatus.ACTIVE)
        self.assertEqual(self.sprint1.start_date, start)
        self.assertEqual(self.sprint1.end_date, end)

    def test_edit_sprint_rbac_blocks_contributor(self):
        """Verify Contributor cannot edit sprint details (RBAC enforcement)."""
        self.client.login(email="contrib.sprint@aetherspace.dev", password=self.password)
        edit_url = reverse('tasks:sprint_edit', kwargs={'slug': self.workspace.slug, 'sprint_id': self.sprint1.id})

        resp = self.client.post(edit_url, {
            'name': 'Hacked Sprint Name',
            'goal': 'Should not change'
        })
        self.assertEqual(resp.status_code, 302)
        self.sprint1.refresh_from_db()
        self.assertNotEqual(self.sprint1.name, 'Hacked Sprint Name')

        # Test AJAX version returns 403 JSON
        resp_ajax = self.client.post(edit_url, {'name': 'Hacked Sprint'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp_ajax.status_code, 403)

    def test_cancel_sprint_moves_incomplete_tasks_to_backlog(self):
        """Verify cancelling a sprint moves incomplete tasks to Product Backlog."""
        self.client.login(email="admin.sprint@aetherspace.dev", password=self.password)
        action_url = reverse('tasks:sprint_action', kwargs={'slug': self.workspace.slug, 'sprint_id': self.sprint1.id})

        resp = self.client.post(action_url, {'action': 'cancel'})
        self.assertEqual(resp.status_code, 302)
        self.sprint1.refresh_from_db()
        self.assertEqual(self.sprint1.status, SprintStatus.CANCELLED)

        self.task1.refresh_from_db()
        self.assertIsNone(self.task1.sprint_ref)
        self.assertEqual(self.task1.sprint, 'Backlog')

    def test_delete_sprint_moves_tasks_to_backlog(self):
        """Verify deleting a sprint returns its tasks to Backlog and removes sprint record."""
        self.client.login(email="admin.sprint@aetherspace.dev", password=self.password)
        sprint_id = self.sprint1.id
        action_url = reverse('tasks:sprint_action', kwargs={'slug': self.workspace.slug, 'sprint_id': sprint_id})

        resp = self.client.post(action_url, {'action': 'delete'})
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Sprint.objects.filter(id=sprint_id).exists())

        self.task1.refresh_from_db()
        self.assertIsNone(self.task1.sprint_ref)
        self.assertEqual(self.task1.sprint, 'Backlog')

    def test_sprint_metrics_and_velocity_calculation(self):
        """Verify database-backed metrics: counts, velocity, task breakdowns, progress percentage."""
        # Setup completed sprint with a DONE task
        sprint_completed = Sprint.objects.create(
            workspace=self.workspace,
            name="Sprint 0 - Past",
            status=SprintStatus.COMPLETED
        )
        create_task(
            workspace=self.workspace,
            reporter=self.admin,
            title="Completed Task in Completed Sprint",
            status=TaskStatus.DONE,
            sprint_ref=sprint_completed,
            estimated_hours=5.0
        )

        # Activate sprint1 with 1 DONE and 1 TODO task
        self.sprint1.status = SprintStatus.ACTIVE
        self.sprint1.save()
        self.task1.status = TaskStatus.DONE
        self.task1.estimated_hours = 4.0
        self.task1.save()

        task_in_prog = create_task(
            workspace=self.workspace,
            reporter=self.admin,
            title="In Progress Active Sprint Task",
            status=TaskStatus.IN_PROGRESS,
            sprint_ref=self.sprint1,
            estimated_hours=6.0
        )

        # Check model methods
        breakdown = self.sprint1.task_status_breakdown
        self.assertEqual(breakdown['done'], 1)
        self.assertEqual(breakdown['in_progress'], 1)
        self.assertEqual(breakdown['total'], 2)
        self.assertEqual(self.sprint1.progress_percentage, 50)
        self.assertEqual(self.sprint1.total_estimated_hours, 10.0)

        # Check view context metrics
        self.client.login(email="admin.sprint@aetherspace.dev", password=self.password)
        resp = self.client.get(reverse('tasks:sprint_planning', kwargs={'slug': self.workspace.slug}))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['velocity_count'], 1)
        self.assertEqual(resp.context['sprint_counts']['active'], 1)
        self.assertEqual(resp.context['sprint_counts']['completed'], 1)
        self.assertEqual(resp.context['sprint_counts']['total'], 2)

    def test_workspace_isolation_blocks_outsider(self):
        """Verify users cannot view or manipulate sprints of workspaces they don't belong to."""
        outsider = User.objects.create_user(
            email="outsider.sprint@aetherspace.dev",
            password=self.password,
            full_name="Outsider User"
        )
        self.client.login(email="outsider.sprint@aetherspace.dev", password=self.password)

        # Planning view 403
        resp = self.client.get(reverse('tasks:sprint_planning', kwargs={'slug': self.workspace.slug}))
        self.assertEqual(resp.status_code, 403)

        # Edit sprint 403
        edit_url = reverse('tasks:sprint_edit', kwargs={'slug': self.workspace.slug, 'sprint_id': self.sprint1.id})
        resp_edit = self.client.post(edit_url, {'name': 'Hacker Sprint'})
        self.assertEqual(resp_edit.status_code, 403)

    def test_workspace_dashboard_displays_real_active_sprint(self):
        """Verify Workspace Dashboard dynamically reflects active sprint name and progress."""
        self.sprint1.status = SprintStatus.ACTIVE
        self.sprint1.save()
        self.task1.status = TaskStatus.DONE
        self.task1.save()

        self.client.login(email="admin.sprint@aetherspace.dev", password=self.password)
        resp = self.client.get(reverse('workspaces:workspace_dashboard', kwargs={'slug': self.workspace.slug}))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['active_sprint'], self.sprint1)
        self.assertContains(resp, self.sprint1.name)
        self.assertNotContains(resp, "Sprint 4")


class SprintTaskAlignmentPhase2Tests(TestCase):
    """
    Phase 2 Acceptance Tests: Sprint & Task Architecture Alignment.
    Covers:
      1. Sprint filtering in Task List.
      2. Workspace isolation for sprint filtering and assignment.
      3. Filter combination (Sprint + Status + Priority + Assignee) and pagination parameter preservation.
      4. Task creation with Sprint sets sprint_ref and syncs sprint name.
      5. Task editing preserves, updates, or clears Sprint assignment (to Backlog).
      6. Backlog filtering and display for unassigned/legacy tasks.
      7. Truthful empty states when a sprint filter has zero tasks.
    """
    def setUp(self):
        self.client = Client()
        self.password = "StrongPassword123!"

        self.user = User.objects.create_user(
            email="phase2.lead@aetherspace.dev",
            password=self.password,
            full_name="Phase 2 Lead"
        )
        self.alice = self.user
        self.workspace = Workspace.objects.create(
            name="Phase 2 Workspace",
            slug="phase2-workspace",
            owner=self.user
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.user,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )

        # Other workspace for isolation testing
        self.other_user = User.objects.create_user(
            email="other.phase2@aetherspace.dev",
            password=self.password,
            full_name="Other User"
        )
        self.other_workspace = Workspace.objects.create(
            name="Other Workspace",
            slug="other-workspace",
            owner=self.other_user
        )
        WorkspaceMembership.objects.create(
            workspace=self.other_workspace,
            user=self.other_user,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )

        # Sprints in main workspace
        self.sprint_alpha = Sprint.objects.create(
            workspace=self.workspace,
            name="Sprint Alpha",
            status=SprintStatus.ACTIVE,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timedelta(days=14)
        )
        self.sprint_beta = Sprint.objects.create(
            workspace=self.workspace,
            name="Sprint Beta",
            status=SprintStatus.PLANNING,
            start_date=timezone.now().date() + timedelta(days=15),
            end_date=timezone.now().date() + timedelta(days=28)
        )

        # Sprint in other workspace
        self.other_sprint = Sprint.objects.create(
            workspace=self.other_workspace,
            name="Foreign Sprint",
            status=SprintStatus.ACTIVE
        )

        # Tasks in main workspace
        self.task_alpha = create_task(
            workspace=self.workspace,
            reporter=self.user,
            title="Alpha Task 1",
            status=TaskStatus.TODO,
            priority=TaskPriority.HIGH,
            assignee=self.user,
            sprint_ref=self.sprint_alpha
        )
        self.task_legacy_alpha = create_task(
            workspace=self.workspace,
            reporter=self.user,
            title="Alpha Legacy Task",
            status=TaskStatus.IN_PROGRESS,
            priority=TaskPriority.MEDIUM,
            sprint="Sprint Alpha",
            sprint_ref=None
        )
        self.task_beta = create_task(
            workspace=self.workspace,
            reporter=self.user,
            title="Beta Task 1",
            status=TaskStatus.CODE_REVIEW,
            priority=TaskPriority.LOW,
            sprint_ref=self.sprint_beta
        )
        self.task_backlog = create_task(
            workspace=self.workspace,
            reporter=self.user,
            title="Unassigned Backlog Task",
            status=TaskStatus.TODO,
            priority=TaskPriority.LOW,
            sprint="Backlog",
            sprint_ref=None
        )

        self.client.login(email="phase2.lead@aetherspace.dev", password=self.password)

    def test_sprint_filter_returns_correct_tasks_and_renders_sprints(self):
        """Selecting a Sprint filters tasks correctly and dropdown renders real workspace sprints."""
        url = reverse('tasks:task_list', kwargs={'slug': self.workspace.slug})
        resp = self.client.get(url, {'sprint': str(self.sprint_alpha.id)})
        self.assertEqual(resp.status_code, 200)

        # Should include sprint_alpha tasks (both direct sprint_ref and matching legacy name)
        tasks_in_page = list(resp.context['tasks'])
        self.assertIn(self.task_alpha, tasks_in_page)
        self.assertIn(self.task_legacy_alpha, tasks_in_page)
        self.assertNotIn(self.task_beta, tasks_in_page)
        self.assertNotIn(self.task_backlog, tasks_in_page)

        # Real sprints are present in dropdown, hardcoded Sprint 01/02/03 are not
        self.assertContains(resp, "Sprint Alpha")
        self.assertContains(resp, "Sprint Beta")
        self.assertNotContains(resp, 'value="Sprint 01"')
        self.assertNotContains(resp, 'value="Sprint 02"')
        self.assertNotContains(resp, 'value="Sprint 03"')

    def test_cross_workspace_sprint_isolation(self):
        """Sprints from another workspace cannot be used to filter or assign tasks."""
        # 1. Foreign sprint filter in list view returns empty queryset (isolated)
        url = reverse('tasks:task_list', kwargs={'slug': self.workspace.slug})
        resp = self.client.get(url, {'sprint': str(self.other_sprint.id)})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.context['tasks']), 0)
        self.assertNotContains(resp, "Foreign Sprint")

        # 2. Form validation blocks assigning foreign sprint
        form = TaskForm(
            data={
                'title': 'Hacked Task',
                'description': 'Valid description',
                'status': TaskStatus.TODO,
                'priority': TaskPriority.MEDIUM,
                'assignee': self.alice.id,
                'due_date': str(timezone.now().date() + timedelta(days=1)),
                'estimated_hours': 1.0,
                'tags': 'Security',
                'sprint_ref': str(self.other_sprint.id),
                'subtasks_json': json.dumps([{'title': 'Subtask'}])
            },
            workspace=self.workspace
        )
        self.assertFalse(form.is_valid())
        self.assertIn('sprint_ref', form.errors)

    def test_combined_filters_and_pagination_preservation(self):
        """Other Task List filters work alongside Sprint filter, and pagination preserves query params."""
        url = reverse('tasks:task_list', kwargs={'slug': self.workspace.slug})
        resp = self.client.get(url, {
            'sprint': str(self.sprint_alpha.id),
            'status': TaskStatus.TODO,
            'priority': TaskPriority.HIGH,
            'assignee': 'me'
        })
        self.assertEqual(resp.status_code, 200)
        tasks_in_page = list(resp.context['tasks'])
        self.assertIn(self.task_alpha, tasks_in_page)
        self.assertNotIn(self.task_legacy_alpha, tasks_in_page)  # Not status TODO
        self.assertNotIn(self.task_beta, tasks_in_page)

        self.assertEqual(resp.context['current_sprint'], str(self.sprint_alpha.id))
        self.assertEqual(resp.context['current_status'], TaskStatus.TODO)
        self.assertEqual(resp.context['current_priority'], TaskPriority.HIGH)

    def test_task_create_with_sprint_sets_sprint_ref(self):
        """Task creation with a sprint sets sprint_ref and syncs sprint name."""
        create_url = reverse('tasks:task_create', kwargs={'slug': self.workspace.slug})
        resp = self.client.post(create_url, {
            'title': 'New Feature in Beta',
            'description': 'Feature in sprint beta',
            'status': TaskStatus.TODO,
            'priority': TaskPriority.MEDIUM,
            'assignee': self.alice.id,
            'due_date': str(timezone.now().date() + timedelta(days=7)),
            'estimated_hours': 3.5,
            'tags': 'SprintBeta',
            'sprint_ref': str(self.sprint_beta.id),
            'subtasks_json': json.dumps([{'title': 'Beta step 1'}])
        })
        self.assertEqual(resp.status_code, 302)

        created = Task.objects.filter(title='New Feature in Beta').first()
        self.assertIsNotNone(created)
        self.assertEqual(created.sprint_ref, self.sprint_beta)
        self.assertEqual(created.sprint, self.sprint_beta.name)

    def test_task_create_without_sprint_defaults_to_backlog(self):
        """Task creation without sprint defaults to Backlog with sprint_ref None."""
        create_url = reverse('tasks:task_create', kwargs={'slug': self.workspace.slug})
        resp = self.client.post(create_url, {
            'title': 'Unassigned Future Idea',
            'description': 'Backlog task idea',
            'status': TaskStatus.TODO,
            'priority': TaskPriority.LOW,
            'assignee': self.alice.id,
            'due_date': str(timezone.now().date() + timedelta(days=14)),
            'estimated_hours': 1.0,
            'tags': 'Idea',
            'sprint_ref': 'backlog',
            'subtasks_json': json.dumps([{'title': 'Backlog subtask'}])
        })
        self.assertEqual(resp.status_code, 302)

        created = Task.objects.filter(title='Unassigned Future Idea').first()
        self.assertIsNotNone(created)
        self.assertIsNone(created.sprint_ref)
        self.assertEqual(created.sprint, 'Backlog')

    def test_task_edit_sprint_assignment_and_clearing(self):
        """Task editing updates sprint_ref and clearing sets it to Backlog."""
        edit_url = reverse('tasks:task_edit', kwargs={'slug': self.workspace.slug, 'task_code': self.task_alpha.task_code})

        # 1. Move from sprint_alpha to sprint_beta
        resp = self.client.post(edit_url, {
            'title': self.task_alpha.title,
            'description': self.task_alpha.description or 'Task description',
            'status': self.task_alpha.status,
            'priority': self.task_alpha.priority,
            'assignee': self.alice.id,
            'due_date': str(timezone.now().date() + timedelta(days=7)),
            'estimated_hours': 5.0,
            'tags': 'SprintMove',
            'sprint_ref': str(self.sprint_beta.id),
            'subtasks_json': json.dumps([{'title': 'Subtask 1'}])
        })
        self.assertEqual(resp.status_code, 302)
        self.task_alpha.refresh_from_db()
        self.assertEqual(self.task_alpha.sprint_ref, self.sprint_beta)
        self.assertEqual(self.task_alpha.sprint, self.sprint_beta.name)

        # 2. Clear sprint to Backlog
        resp_clear = self.client.post(edit_url, {
            'title': self.task_alpha.title,
            'description': self.task_alpha.description or 'Task description',
            'status': self.task_alpha.status,
            'priority': self.task_alpha.priority,
            'assignee': self.alice.id,
            'due_date': str(timezone.now().date() + timedelta(days=7)),
            'estimated_hours': 5.0,
            'tags': 'SprintMove',
            'sprint_ref': 'backlog',
            'subtasks_json': json.dumps([{'title': 'Subtask 1'}])
        })
        self.assertEqual(resp_clear.status_code, 302)
        self.task_alpha.refresh_from_db()
        self.assertIsNone(self.task_alpha.sprint_ref)
        self.assertEqual(self.task_alpha.sprint, 'Backlog')

    def test_backlog_filter_behavior(self):
        """Filtering by 'backlog' returns tasks without active sprint."""
        url = reverse('tasks:task_list', kwargs={'slug': self.workspace.slug})
        resp = self.client.get(url, {'sprint': 'backlog'})
        self.assertEqual(resp.status_code, 200)

        tasks_in_page = list(resp.context['tasks'])
        self.assertIn(self.task_backlog, tasks_in_page)
        self.assertNotIn(self.task_alpha, tasks_in_page)
        self.assertNotIn(self.task_beta, tasks_in_page)

    def test_empty_sprint_shows_filter_empty_state(self):
        """An empty sprint filter renders the filter empty state with Clear All Filters."""
        empty_sprint = Sprint.objects.create(
            workspace=self.workspace,
            name="Empty Future Sprint",
            status=SprintStatus.PLANNING
        )
        url = reverse('tasks:task_list', kwargs={'slug': self.workspace.slug})
        resp = self.client.get(url, {'sprint': str(empty_sprint.id)})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.context['tasks']), 0)
        self.assertContains(resp, "No Tasks Match Filters")
        self.assertContains(resp, "Clear All Filters")


class TaskHubEnhancementTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.password = "StrongPassword123!"

        self.alice = User.objects.create_user(
            email="alice.hub@aetherspace.dev",
            password=self.password,
            full_name="Alice Lead"
        )
        self.workspace = Workspace.objects.create(
            name="Hub Workspace",
            slug="hub-workspace",
            owner=self.alice
        )
        self.alice_membership = WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.alice,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )

        self.bob = User.objects.create_user(
            email="bob.hub@aetherspace.dev",
            password=self.password,
            full_name="Bob Engineer"
        )
        self.bob_membership = WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.bob,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE
        )

        self.charlie = User.objects.create_user(
            email="charlie.outsider@aetherspace.dev",
            password=self.password,
            full_name="Charlie Outsider"
        )
        self.other_workspace = Workspace.objects.create(
            name="External Workspace",
            slug="external-workspace",
            owner=self.charlie
        )
        self.charlie_membership = WorkspaceMembership.objects.create(
            workspace=self.other_workspace,
            user=self.charlie,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )

        self.task = create_task(
            workspace=self.workspace,
            reporter=self.alice,
            title="Integrate Markdown & Code Reviews",
            description="### Technical Scope\nEnsure full **Markdown** rendering and *peer reviews*.",
            status=TaskStatus.IN_PROGRESS,
            priority=TaskPriority.HIGH,
            assignee=self.bob,
            due_date=timezone.now().date() + timedelta(days=7),
            tags="Backend, Frontend"
        )

    def test_task_summary_generation(self):
        """Verify task summary data dictionary reads directly from models."""
        summary = self.task.get_summary_data()
        self.assertEqual(summary['task_code'], self.task.task_code)
        self.assertEqual(summary['display_code'], f"T-{self.task.task_code}")
        self.assertEqual(summary['title'], self.task.title)
        self.assertEqual(summary['description'], self.task.description)
        self.assertEqual(summary['status'], TaskStatus.IN_PROGRESS)
        self.assertEqual(summary['priority'], TaskPriority.HIGH)
        self.assertEqual(summary['requester'], self.alice)
        self.assertEqual(summary['assignee'], self.bob)
        self.assertEqual(summary['due_date'], self.task.due_date)
        self.assertIn("Backend", summary['labels'])
        self.assertIn("Frontend", summary['labels'])
        self.assertFalse(summary['has_bugs'])
        self.assertEqual(len(summary['connected_bugs']), 0)

    def test_attached_bug_display_and_no_bug_state(self):
        """Verify attached bugs are displayed and bug section is omitted when no bugs exist."""
        # 1. No bug state
        self.client.login(email="alice.hub@aetherspace.dev", password=self.password)
        detail_url = reverse('tasks:task_detail', kwargs={'slug': self.workspace.slug, 'task_code': self.task.task_code})
        resp = self.client.get(detail_url)
        self.assertEqual(resp.status_code, 200)
        # In the summary card, the bug section should not appear
        self.assertNotContains(resp, "Connected Defects & Bugs (")

        # 2. Attach a bug
        bug = Bug.objects.create(
            bug_code="B-998877",
            workspace=self.workspace,
            title="Syntax error in markdown parser",
            reporter=self.alice,
            assignee=self.bob,
            linked_task=self.task,
            severity="SEV2",
            status="OPEN"
        )
        summary = self.task.get_summary_data()
        self.assertTrue(summary['has_bugs'])
        self.assertEqual(len(summary['connected_bugs']), 1)
        self.assertEqual(summary['connected_bugs'][0]['bug_code'], "B-998877")

        # 3. GET task detail with attached bug
        resp2 = self.client.get(detail_url)
        self.assertEqual(resp2.status_code, 200)
        self.assertContains(resp2, "Linked Defects & Bugs")
        self.assertContains(resp2, "B-998877")
        self.assertContains(resp2, "Syntax error in markdown parser")

    def test_markdown_rendering_and_sanitization(self):
        """Test headings, bold, italic, lists, links, code, quotes, tables, and XSS sanitization."""
        markdown_text = (
            "# Main Heading\n\n"
            "## Sub Heading\n\n"
            "**Bold Text** and *Italic Text*\n\n"
            "- Item 1\n"
            "- Item 2\n\n"
            "[Safe Link](https://aetherspace.dev)\n\n"
            "`inline_code()`\n\n"
            "```python\ndef hello():\n    return 'world'\n```\n\n"
            "> Quote block\n\n"
            "| Column 1 | Column 2 |\n"
            "| --- | --- |\n"
            "| Val 1 | Val 2 |\n"
        )
        rendered = render_rich_text(markdown_text)
        self.assertIn("<h1>Main Heading</h1>", rendered)
        self.assertIn("<h2>Sub Heading</h2>", rendered)
        self.assertIn("<strong>Bold Text</strong>", rendered)
        self.assertIn("<em>Italic Text</em>", rendered)
        self.assertIn("<li>Item 1</li>", rendered)
        self.assertIn("<li>Item 2</li>", rendered)
        self.assertIn('href="https://aetherspace.dev"', rendered)
        self.assertIn("<code>inline_code()</code>", rendered)
        self.assertIn("<pre><code", rendered)
        self.assertIn("<blockquote>", rendered)
        self.assertIn("<table>", rendered)
        self.assertIn("<th>Column 1</th>", rendered)
        self.assertIn("<td>Val 1</td>", rendered)

        # XSS sanitization test
        malicious = (
            "<script>alert('XSS')</script>"
            "<img src=x onerror=alert(1)>"
            "<a href=\"javascript:alert('pwned')\">Click me</a>"
        )
        cleaned = render_rich_text(malicious)
        self.assertNotIn("<script", cleaned.lower())
        self.assertNotIn("</script>", cleaned.lower())
        self.assertNotIn("<img", cleaned.lower())
        self.assertNotIn("onerror", cleaned.lower())
        self.assertNotIn("javascript:", cleaned.lower())

    def test_task_edit_persistence(self):
        """Verify successful edit saves all fields atomically and updates DB."""
        sprint_02 = Sprint.objects.create(
            workspace=self.workspace,
            name='Sprint 02',
            status=SprintStatus.ACTIVE,
            created_by=self.alice,
        )
        self.client.login(email="alice.hub@aetherspace.dev", password=self.password)
        edit_url = reverse('tasks:task_edit', kwargs={'slug': self.workspace.slug, 'task_code': self.task.task_code})
        new_due = str(timezone.now().date() + timedelta(days=10))

        resp = self.client.post(edit_url, {
            'title': 'Completely Updated Task Title',
            'description': 'Updated technical specifications and acceptance criteria.',
            'status': TaskStatus.TESTING,
            'priority': TaskPriority.URGENT,
            'assignee': str(self.bob.id),
            'sprint_ref': str(sprint_02.id),
            'due_date': new_due,
            'tags': 'Release, Critical',
            'estimated_hours': '8.5'
        })
        if resp.status_code != 302:
            form_errors = resp.context['form'].errors if 'form' in resp.context else None
            msg_list = [m.message for m in resp.context.get('messages', [])]
            self.fail(f"Expected 302 redirect but got {resp.status_code}. Form errors: {form_errors}. Messages: {msg_list}")

        self.assertEqual(resp.status_code, 302)

        # Verify values persisted in database
        self.task.refresh_from_db()
        self.assertEqual(self.task.title, 'Completely Updated Task Title')
        self.assertEqual(self.task.description, 'Updated technical specifications and acceptance criteria.')
        self.assertEqual(self.task.status, TaskStatus.TESTING)
        self.assertEqual(self.task.priority, TaskPriority.URGENT)
        self.assertEqual(str(self.task.due_date), new_due)
        self.assertEqual(float(self.task.estimated_hours), 8.5)

    def test_failed_edit_does_not_show_success_and_preserves_input(self):
        """Verify failed validation does not show success message, shows error, and preserves user input."""
        self.client.login(email="alice.hub@aetherspace.dev", password=self.password)
        edit_url = reverse('tasks:task_edit', kwargs={'slug': self.workspace.slug, 'task_code': self.task.task_code})

        # Submit invalid empty title
        resp = self.client.post(edit_url, {
            'title': '',  # invalid
            'description': 'My preserved description input',
            'status': TaskStatus.DONE,
            'priority': TaskPriority.LOW
        })
        self.assertEqual(resp.status_code, 200)

        # Task in DB should not be changed
        self.task.refresh_from_db()
        self.assertNotEqual(self.task.status, TaskStatus.DONE)
        self.assertNotEqual(self.task.title, '')

        # Messages check: success should NOT be shown, error should be shown
        messages = list(resp.context['messages'])
        success_messages = [m for m in messages if m.level_tag == 'success']
        error_messages = [m for m in messages if m.level_tag == 'error']
        self.assertEqual(len(success_messages), 0)
        self.assertGreaterEqual(len(error_messages), 1)

        # Form contains user input preserved
        self.assertEqual(resp.context['form']['description'].value(), 'My preserved description input')

    def test_code_review_creation_and_task_relationship(self):
        """Verify code review request creation, code format, and real relationship to Task."""
        cr = create_code_review_request(
            task=self.task,
            requester=self.alice,
            title="PR #42: Feature Architecture",
            github_pr_url="https://github.com/aetherspace/aetherspace/pull/42",
            description="Please review module boundaries."
        )
        self.assertIsNotNone(cr.id)
        self.assertTrue(cr.review_code.startswith("CR-"))
        self.assertEqual(cr.task, self.task)
        self.assertEqual(cr.requester, self.alice)
        self.assertEqual(cr.status, CodeReviewStatus.REQUESTED)

        # Verify real Django relationship
        self.assertEqual(self.task.code_reviews.count(), 1)
        self.assertEqual(self.task.code_reviews.first(), cr)

        # Verify TaskActivity created
        activity = self.task.activities.filter(new_value=cr.review_code).first()
        self.assertIsNotNone(activity)
        self.assertIn("Created Code Review Request", activity.message)

    def test_code_review_workspace_isolation(self):
        """Verify unauthorized users outside workspace cannot create code review requests."""
        with self.assertRaises(PermissionDenied):
            create_code_review_request(
                task=self.task,
                requester=self.charlie,  # belongs to other_workspace
                title="Malicious PR",
                github_pr_url="https://github.com/aetherspace/aetherspace/pull/99"
            )

    def test_invalid_github_pr_url(self):
        """Verify invalid GitHub PR URLs are rejected."""
        with self.assertRaises(ValidationError):
            create_code_review_request(
                task=self.task,
                requester=self.alice,
                title="Invalid URL test",
                github_pr_url="https://google.com/search?q=pr"
            )

        with self.assertRaises(ValidationError):
            create_code_review_request(
                task=self.task,
                requester=self.alice,
                title="Not a PR URL",
                github_pr_url="https://github.com/aetherspace/aetherspace/issues/42"
            )

    def test_duplicate_code_review_handling(self):
        """Verify duplicate active code review requests on the same PR URL are prevented."""
        create_code_review_request(
            task=self.task,
            requester=self.alice,
            title="Initial Review",
            github_pr_url="https://github.com/aetherspace/aetherspace/pull/55"
        )

        with self.assertRaises(ValidationError):
            create_code_review_request(
                task=self.task,
                requester=self.bob,
                title="Duplicate Review",
                github_pr_url="https://github.com/aetherspace/aetherspace/pull/55"
            )

    def test_code_review_status_transitions_and_permissions(self):
        """Verify valid status transitions and permission checks."""
        cr = create_code_review_request(
            task=self.task,
            requester=self.bob,
            title="Review Workflow",
            github_pr_url="https://github.com/aetherspace/aetherspace/pull/77"
        )
        self.assertEqual(cr.status, CodeReviewStatus.REQUESTED)

        # Requester Bob cannot approve his own review (M2.2 separation of duties)
        with self.assertRaises(PermissionDenied):
            update_code_review_status(cr, actor=self.bob, new_status=CodeReviewStatus.APPROVED)

        # Transition to IN_REVIEW by manager/admin Alice
        update_code_review_status(cr, actor=self.alice, new_status=CodeReviewStatus.IN_REVIEW)
        cr.refresh_from_db()
        self.assertEqual(cr.status, CodeReviewStatus.IN_REVIEW)

        # Transition to CHANGES_REQUESTED
        update_code_review_status(cr, actor=self.alice, new_status=CodeReviewStatus.CHANGES_REQUESTED)
        cr.refresh_from_db()
        self.assertEqual(cr.status, CodeReviewStatus.CHANGES_REQUESTED)

        # Transition to APPROVED
        update_code_review_status(cr, actor=self.alice, new_status=CodeReviewStatus.APPROVED)
        cr.refresh_from_db()
        self.assertEqual(cr.status, CodeReviewStatus.APPROVED)

        # Transition to MERGED
        update_code_review_status(cr, actor=self.alice, new_status=CodeReviewStatus.MERGED)
        cr.refresh_from_db()
        self.assertEqual(cr.status, CodeReviewStatus.MERGED)

        # Charlie (outside workspace) cannot change status
        with self.assertRaises(PermissionDenied):
            update_code_review_status(cr, actor=self.charlie, new_status=CodeReviewStatus.CLOSED)

        # Invalid status rejected
        with self.assertRaises(ValidationError):
            update_code_review_status(cr, actor=self.alice, new_status="NON_EXISTENT_STATUS")

    def test_markdown_preview_endpoint(self):
        """Verify markdown preview POST returns rendered sanitized HTML."""
        self.client.login(email="alice.hub@aetherspace.dev", password=self.password)
        preview_url = reverse('tasks:markdown_preview', kwargs={'slug': self.workspace.slug})
        resp = self.client.post(
            preview_url,
            data=json.dumps({'content': '### Heading 3\n- **Item** with `code`\n<script>alert(1)</script>'}),
            content_type='application/json'
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("html", data)
        self.assertIn("<h3>Heading 3</h3>", data["html"])
        self.assertIn("<strong>Item</strong>", data["html"])
        self.assertNotIn("<script>", data["html"])

    def test_code_review_form_auto_populate_and_view_submission(self):
        """Verify code review form auto-populates Task ID and Title, and submission succeeds."""
        self.client.login(email="alice.hub@aetherspace.dev", password=self.password)
        form = CodeReviewRequestForm(task=self.task, requester=self.alice, workspace=self.workspace)
        self.assertEqual(form.fields['task_code_display'].initial, self.task.display_code)
        self.assertEqual(form.fields['task_title_display'].initial, self.task.title)
        self.assertEqual(form.fields['title'].initial, f"Code Review: {self.task.title}")

        create_url = reverse('tasks:code_review_create', kwargs={'slug': self.workspace.slug, 'task_code': self.task.task_code})
        resp = self.client.post(create_url, {
            'title': f"Review for #{self.task.task_code}",
            'github_pr_url': "https://github.com/aetherspace/aetherspace/pull/101",
            'reviewer': str(self.bob.id),
            'description': "Automated review submission via Task Hub"
        })
        self.assertEqual(resp.status_code, 302)

        cr = CodeReviewRequest.objects.filter(github_pr_url="https://github.com/aetherspace/aetherspace/pull/101").first()
        self.assertIsNotNone(cr)
        self.assertEqual(cr.task, self.task)
        self.assertEqual(cr.requester, self.alice)
        self.assertEqual(cr.reviewer, self.bob)
        self.assertEqual(cr.status, CodeReviewStatus.REQUESTED)

    def test_code_review_status_update_view(self):
        """Verify code review status update view updates status and redirects."""
        cr = create_code_review_request(
            task=self.task,
            requester=self.alice,
            title="Initial PR",
            github_pr_url="https://github.com/aetherspace/aetherspace/pull/102"
        )
        self.client.login(email="alice.hub@aetherspace.dev", password=self.password)
        update_url = reverse('tasks:code_review_status_update', kwargs={
            'slug': self.workspace.slug,
            'review_id': cr.id
        })
        resp = self.client.post(update_url, {'status': CodeReviewStatus.IN_REVIEW})
        self.assertEqual(resp.status_code, 302)
        cr.refresh_from_db()
        self.assertEqual(cr.status, CodeReviewStatus.IN_REVIEW)


class TaskHubCommentsActivityCodeReviewTests(TestCase):
    """
    Comprehensive tests for Task Hub: Comments, Activity & Code Review Enhancement.
    Covers the 20 acceptance tests required by the specification.
    """
    def setUp(self):
        self.client = Client()
        self.password = "AetherSecret123!"

        # Create Workspace Alpha and users
        self.owner = User.objects.create_user(
            email="yaswanth@aetherspace.dev",
            password=self.password,
            full_name="Yaswanth Owner"
        )
        self.workspace = Workspace.objects.create(
            name="AetherSpace Core",
            slug="aetherspace-core",
            owner=self.owner
        )
        self.owner_membership = WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.owner,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )

        self.developer = User.objects.create_user(
            email="rahul@aetherspace.dev",
            password=self.password,
            full_name="Rahul Developer"
        )
        self.dev_membership = WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.developer,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE
        )

        # Isolated Workspace Beta and user
        self.outsider = User.objects.create_user(
            email="outsider@external.dev",
            password=self.password,
            full_name="External Hacker"
        )
        self.other_workspace = Workspace.objects.create(
            name="External Team",
            slug="external-team",
            owner=self.outsider
        )
        self.outsider_membership = WorkspaceMembership.objects.create(
            workspace=self.other_workspace,
            user=self.outsider,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )

    def test_01_task_creation_creates_one_summary_comment(self):
        """1. Verify task creation creates exactly one initial structured summary comment in COMMENTS."""
        task = create_task(
            workspace=self.workspace,
            reporter=self.owner,
            title="Implement User Authentication",
            description="Build secure login flow",
            status=TaskStatus.TODO,
            priority=TaskPriority.HIGH,
            assignee=self.developer
        )
        comments = task.comments.all()
        self.assertEqual(comments.count(), 1)
        comment = comments.first()
        self.assertTrue(comment.is_system)
        self.assertEqual(comment.comment_type, TaskComment.CommentType.SYSTEM)
        self.assertEqual(comment.system_event_type, TaskComment.SystemEventType.TASK_CREATED)

    def test_02_summary_comment_contains_real_task_data(self):
        """2. Verify summary comment contains real data from the actual Task model."""
        task = create_task(
            workspace=self.workspace,
            reporter=self.owner,
            title="Implement User Authentication",
            description="Detailed specifications for login authentication.",
            status=TaskStatus.TODO,
            priority=TaskPriority.HIGH,
            assignee=self.developer
        )
        comment = task.comments.filter(system_event_type=TaskComment.SystemEventType.TASK_CREATED).first()
        self.assertIsNotNone(comment)
        self.assertEqual(comment.metadata.get('task_code'), task.task_code)
        self.assertEqual(comment.metadata.get('title'), "Implement User Authentication")
        self.assertEqual(comment.metadata.get('priority'), task.get_priority_display())
        self.assertEqual(comment.metadata.get('status'), task.get_status_display())
        self.assertEqual(comment.metadata.get('requester'), self.owner.full_name or self.owner.email)
        self.assertEqual(comment.metadata.get('assignee'), self.developer.full_name or self.developer.email)
        self.assertEqual(comment.metadata.get('description'), "Detailed specifications for login authentication.")

    def test_03_bug_attachment_creates_system_comment(self):
        """3. Verify bug attachment generates a real system comment with bug details."""
        task = create_task(
            workspace=self.workspace,
            reporter=self.owner,
            title="Task with bug attach"
        )
        bug = Bug.objects.create(
            workspace=self.workspace,
            reporter=self.owner,
            title="Login session expires unexpectedly",
            severity=BugSeverity.SEV2,
            status=BugStatus.OPEN
        )

        attach_bug_to_task(task=task, bug=bug, actor=self.owner)

        system_comment = task.comments.filter(system_event_type=TaskComment.SystemEventType.BUG_ATTACHED).first()
        self.assertIsNotNone(system_comment)
        self.assertTrue(system_comment.is_system)
        self.assertEqual(system_comment.bug, bug)
        self.assertEqual(system_comment.metadata.get('bug_code'), bug.bug_code)
        self.assertEqual(system_comment.metadata.get('title'), bug.title)
        self.assertEqual(system_comment.metadata.get('severity'), bug.get_severity_display())
        self.assertEqual(system_comment.metadata.get('status'), bug.get_status_display())

    def test_04_bug_attachment_creates_activity_event(self):
        """4. Verify bug attachment creates a compact chronological Activity event."""
        task = create_task(workspace=self.workspace, reporter=self.owner, title="Bug Activity Task")
        bug = Bug.objects.create(
            workspace=self.workspace,
            reporter=self.owner,
            title="Memory leak in worker",
            severity=BugSeverity.SEV1,
            status=BugStatus.OPEN
        )

        attach_bug_to_task(task=task, bug=bug, actor=self.developer)

        act = task.activities.filter(action=TaskActivity.Action.BUG_LINKED).first()
        self.assertIsNotNone(act)
        self.assertEqual(act.actor, self.developer)
        self.assertIn(bug.bug_code, act.message)

    def test_05_bug_detachment_creates_comment_and_activity(self):
        """5. Verify bug detachment creates both a system comment and an Activity event."""
        task = create_task(workspace=self.workspace, reporter=self.owner, title="Detachable Bug Task")
        bug = Bug.objects.create(
            workspace=self.workspace,
            reporter=self.owner,
            title="Spurious warning in console",
            severity=BugSeverity.SEV3,
            status=BugStatus.OPEN
        )
        attach_bug_to_task(task=task, bug=bug, actor=self.owner)

        detach_bug_from_task(task=task, bug=bug, actor=self.developer)
        bug.refresh_from_db()
        self.assertIsNone(bug.linked_task)

        # Check comment
        detach_comment = task.comments.filter(system_event_type=TaskComment.SystemEventType.BUG_DETACHED).first()
        self.assertIsNotNone(detach_comment)
        self.assertEqual(detach_comment.metadata.get('bug_code'), bug.bug_code)

        # Check activity
        detach_act = task.activities.filter(action=TaskActivity.Action.BUG_UNLINKED).first()
        self.assertIsNotNone(detach_act)
        self.assertEqual(detach_act.actor, self.developer)
        self.assertIn(bug.bug_code, detach_act.message)

    def test_06_code_review_not_automatically_created(self):
        """6. Verify Code Review is OPTIONAL and NOT automatically created on task creation."""
        task = create_task(workspace=self.workspace, reporter=self.owner, title="Simple Task No Review")
        self.assertEqual(task.code_reviews.count(), 0)

    def test_07_user_can_explicitly_raise_code_review_when_permitted(self):
        """7. Verify permitted workspace member can explicitly raise a Code Review."""
        task = create_task(workspace=self.workspace, reporter=self.owner, title="Auth Flow")
        cr = create_code_review_request(
            task=task,
            requester=self.developer,
            reviewer=self.owner,
            title="PR Review for Auth Flow",
            github_pr_url="https://github.com/aetherspace/aetherspace/pull/201",
            description="Please check token expiry."
        )
        self.assertIsNotNone(cr.id)
        self.assertTrue(cr.review_code.startswith("CR-"))
        self.assertEqual(cr.status, CodeReviewStatus.REQUESTED)
        self.assertEqual(cr.reviewer, self.owner)
        self.assertEqual(cr.requester, self.developer)

    def test_08_code_review_connects_to_correct_task(self):
        """8. Verify Code Review connects to the correct Task model."""
        task = create_task(workspace=self.workspace, reporter=self.owner, title="Task Relationship Check")
        cr = create_code_review_request(
            task=task,
            requester=self.developer,
            title="Relationship Review",
            github_pr_url="https://github.com/aetherspace/aetherspace/pull/202"
        )
        self.assertEqual(cr.task, task)
        self.assertIn(cr, task.code_reviews.all())

    def test_09_code_review_creates_task_comment(self):
        """9. Verify Code Review creation automatically posts a structured system comment in Task comments."""
        task = create_task(workspace=self.workspace, reporter=self.owner, title="CR Comment Test")
        cr = create_code_review_request(
            task=task,
            requester=self.owner,
            reviewer=self.developer,
            title="CR Structured Comment",
            github_pr_url="https://github.com/aetherspace/aetherspace/pull/203"
        )

        cr_comment = task.comments.filter(system_event_type=TaskComment.SystemEventType.CODE_REVIEW_REQUESTED).first()
        self.assertIsNotNone(cr_comment)
        self.assertTrue(cr_comment.is_system)
        self.assertEqual(cr_comment.code_review, cr)
        self.assertEqual(cr_comment.metadata.get('review_code'), cr.review_code)
        self.assertEqual(cr_comment.metadata.get('requester'), self.owner.full_name or self.owner.email)
        self.assertEqual(cr_comment.metadata.get('reviewer'), self.developer.full_name or self.developer.email)

    def test_10_reviewer_can_provide_feedback_through_task_comments(self):
        """10. Verify reviewer can provide feedback through Task comments linked to the code review."""
        task = create_task(workspace=self.workspace, reporter=self.owner, title="Review Feedback Task")
        cr = create_code_review_request(
            task=task,
            requester=self.owner,
            reviewer=self.developer,
            title="Review for Tokens",
            github_pr_url="https://github.com/aetherspace/aetherspace/pull/204"
        )

        self.client.login(email="rahul@aetherspace.dev", password=self.password)
        comment_url = reverse('tasks:task_comment_add', kwargs={'slug': self.workspace.slug, 'task_code': task.task_code})
        resp = self.client.post(comment_url, {
            'content': 'Please update authentication validation.\n- Add token check\n- Expire session',
            'code_review_id': cr.id
        })
        self.assertEqual(resp.status_code, 302)

        user_comment = task.comments.filter(author=self.developer, code_review=cr).first()
        self.assertIsNotNone(user_comment)
        self.assertFalse(user_comment.is_system)
        self.assertEqual(user_comment.code_review, cr)
        self.assertIn("Add token check", user_comment.content)

    def test_11_code_review_status_changes_create_comment_and_activity(self):
        """11. Verify Code Review status changes create both system comment and Activity event."""
        task = create_task(workspace=self.workspace, reporter=self.owner, title="Status Transition Task")
        cr = create_code_review_request(
            task=task,
            requester=self.owner,
            reviewer=self.developer,
            title="Review Status Test",
            github_pr_url="https://github.com/aetherspace/aetherspace/pull/205"
        )

        update_code_review_status(cr, actor=self.developer, new_status=CodeReviewStatus.CHANGES_REQUESTED)

        # Verify system comment
        status_comment = task.comments.filter(system_event_type=TaskComment.SystemEventType.CODE_REVIEW_STATUS_CHANGED).first()
        self.assertIsNotNone(status_comment)
        self.assertEqual(status_comment.metadata.get('old_status'), "Requested")
        self.assertEqual(status_comment.metadata.get('new_status'), "Changes Requested")
        self.assertEqual(status_comment.metadata.get('changed_by'), self.developer.full_name or self.developer.email)

        # Verify activity
        status_act = task.activities.filter(action=TaskActivity.Action.STATUS_CHANGED, new_value="Changes Requested").first()
        self.assertIsNotNone(status_act)
        self.assertEqual(status_act.actor, self.developer)

    def test_12_markdown_rendering_works(self):
        """12. Verify Markdown formatting (headings, lists, code, bold, italic) renders correctly."""
        raw_markdown = """### Architecture Review
- **Bold item**
- *Italic item*
`inline_code()`

```python
def authenticate():
    return True
```
"""
        rendered = render_rich_text(raw_markdown)
        self.assertIn("<h3>Architecture Review</h3>", rendered)
        self.assertIn("<strong>Bold item</strong>", rendered)
        self.assertIn("<em>Italic item</em>", rendered)
        self.assertIn("<code>inline_code()</code>", rendered)
        self.assertIn("<pre>", rendered)

    def test_13_markdown_sanitization_prevents_xss(self):
        """13. Verify Markdown sanitization strips dangerous tags/attributes to prevent XSS."""
        malicious = """Hello <script>alert('pwned')</script> world!
<img src="x" onerror="alert('xss')">
<a href="javascript:alert(1)">Click me</a>
"""
        sanitized = render_rich_text(malicious)
        self.assertNotIn("<script>", sanitized)
        self.assertNotIn("</script>", sanitized)
        self.assertNotIn("onerror", sanitized)
        self.assertNotIn("javascript:", sanitized)

    def test_14_unauthorized_users_cannot_create_code_reviews(self):
        """14. Verify unauthorized users outside workspace cannot create Code Reviews."""
        task = create_task(workspace=self.workspace, reporter=self.owner, title="Secure CR Task")
        with self.assertRaises(PermissionDenied):
            create_code_review_request(
                task=task,
                requester=self.outsider,
                title="Unauthorized PR",
                github_pr_url="https://github.com/aetherspace/aetherspace/pull/206"
            )

    def test_15_cross_workspace_code_review_access_blocked(self):
        """15. Verify cross-workspace Code Review access via view is blocked."""
        task = create_task(workspace=self.workspace, reporter=self.owner, title="Cross Workspace Task")
        self.client.login(email="outsider@external.dev", password=self.password)
        create_url = reverse('tasks:code_review_create', kwargs={'slug': self.workspace.slug, 'task_code': task.task_code})
        resp = self.client.post(create_url, {
            'title': 'Hacker PR',
            'github_pr_url': 'https://github.com/aetherspace/aetherspace/pull/207'
        })
        self.assertEqual(resp.status_code, 403)

    def test_16_invalid_github_pr_url_rejected(self):
        """16. Verify invalid GitHub PR URLs are rejected."""
        task = create_task(workspace=self.workspace, reporter=self.owner, title="URL Validation Task")
        with self.assertRaises(ValidationError):
            create_code_review_request(
                task=task,
                requester=self.owner,
                title="Non GitHub PR",
                github_pr_url="https://notgithub.com/repo/pull/1"
            )

        with self.assertRaises(ValidationError):
            create_code_review_request(
                task=task,
                requester=self.owner,
                title="Issues URL not PR",
                github_pr_url="https://github.com/owner/repo/issues/10"
            )

    def test_17_failed_task_update_does_not_show_success(self):
        """17. Verify failed Task update (e.g. invalid status) raises error and does not mutate state."""
        task = create_task(workspace=self.workspace, reporter=self.owner, title="Task Failure Check")
        initial_status = task.status
        with self.assertRaises((ValidationError, ValueError)):
            change_task_status(task, actor=self.owner, new_status="INVALID_STATUS")
        task.refresh_from_db()
        self.assertEqual(task.status, initial_status)

    def test_18_failed_comment_operation_does_not_show_success(self):
        """18. Verify failed Comment operation (e.g. editing system comment or blank content) fails safely."""
        task = create_task(workspace=self.workspace, reporter=self.owner, title="Comment Safety Task")
        system_comment = task.comments.first()
        self.assertTrue(system_comment.is_system)

        # Attempt to edit system comment via view
        self.client.login(email="yaswanth@aetherspace.dev", password=self.password)
        edit_url = reverse('tasks:task_comment_edit', kwargs={
            'slug': self.workspace.slug,
            'task_code': task.task_code,
            'comment_id': system_comment.id
        })
        resp = self.client.post(edit_url, {'content': 'Hacked content'})
        self.assertEqual(resp.status_code, 403)

        # Blank content submission rejected
        add_url = reverse('tasks:task_comment_add', kwargs={'slug': self.workspace.slug, 'task_code': task.task_code})
        resp = self.client.post(add_url, {'content': '   '})
        # Handled safely without creating an empty comment
        self.assertEqual(task.comments.filter(comment_type=TaskComment.CommentType.USER).count(), 0)

    def test_19_failed_code_review_operation_does_not_show_success(self):
        """19. Verify failed Code Review submission (e.g. invalid form) does not create record."""
        task = create_task(workspace=self.workspace, reporter=self.owner, title="Failed CR Task")
        self.client.login(email="yaswanth@aetherspace.dev", password=self.password)
        create_url = reverse('tasks:code_review_create', kwargs={'slug': self.workspace.slug, 'task_code': task.task_code})
        resp = self.client.post(create_url, {
            'title': '',  # Title is required
            'github_pr_url': 'invalid-url'
        })
        self.assertEqual(task.code_reviews.count(), 0)

    def test_20_duplicate_code_review_handling_works(self):
        """20. Verify duplicate active Code Review requests on the same PR URL are prevented."""
        task = create_task(workspace=self.workspace, reporter=self.owner, title="Duplicate CR Task")
        create_code_review_request(
            task=task,
            requester=self.owner,
            title="First Review",
            github_pr_url="https://github.com/aetherspace/aetherspace/pull/220"
        )
        with self.assertRaises(ValidationError):
            create_code_review_request(
                task=task,
                requester=self.developer,
                title="Second Review Same PR",
                github_pr_url="https://github.com/aetherspace/aetherspace/pull/220"
            )


class TaskSecurityXSSHardeningTests(TestCase):
    """
    Security regression tests for Batch 1: Reflected XSS remediation in tasks.
    Ensures invalid status values are rejected with generic responses and never reflected.
    """
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            email="security.tester@aetherspace.dev",
            password="StrongPassword123!",
            full_name="Security Tester"
        )
        self.workspace = Workspace.objects.create(
            name="Security Workspace",
            slug="security-workspace",
            owner=self.user
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.user,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )
        self.task = create_task(
            workspace=self.workspace,
            reporter=self.user,
            title="XSS Security Verification Task",
            status=TaskStatus.TODO
        )
        self.client.force_login(self.user)
        self.status_url = reverse('tasks:task_status_update', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })

    def test_reflected_xss_payload_not_reflected_standard_post(self):
        """Verify script payload in status parameter is not reflected in standard HTTP response."""
        payload = "<script>alert(1)</script>"
        response = self.client.post(self.status_url, {'status': payload})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn(payload.encode(), response.content)
        self.assertNotIn(b"<script>", response.content)
        self.assertEqual(response.content.decode(), "Invalid task status.")

    def test_reflected_xss_payload_not_reflected_ajax_post(self):
        """Verify script payload in status parameter is not reflected in AJAX/JSON response."""
        payload = '"><img src=x onerror=alert(1)>'
        response = self.client.post(
            self.status_url,
            {'status': payload},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(response.status_code, 400)
        self.assertNotIn(payload.encode(), response.content)
        self.assertNotIn(b"<img", response.content)
        data = response.json()
        self.assertFalse(data.get('success'))
        self.assertEqual(data.get('message'), "Invalid task status.")

    def test_valid_task_status_update_succeeds(self):
        """Verify legitimate task status updates continue to function correctly."""
        response = self.client.post(
            self.status_url,
            {'status': TaskStatus.IN_PROGRESS},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(response.status_code, 200)
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TaskStatus.IN_PROGRESS)


class TaskMentionReDoSSecurityTests(TestCase):
    """
    Security regression tests for Batch 3 in tasks: ReDoS-hardened mention parsing in comments.
    Verifies @[Name](CID) and @CID parsing creates notifications without polynomial backtracking.
    """
    def setUp(self):
        self.client = Client()
        self.owner = User.objects.create_user(
            email="task.mention.owner@aetherspace.dev",
            password="StrongPassword123!",
            full_name="Task Owner",
            contributor_id="11111A",
            approval_status="APPROVED"
        )
        self.contributor = User.objects.create_user(
            email="task.mention.dev@aetherspace.dev",
            password="StrongPassword123!",
            full_name="Dev Member",
            contributor_id="22222B",
            approval_status="APPROVED"
        )
        self.workspace = Workspace.objects.create(
            name="Task Mention Workspace",
            slug="task-mention-ws",
            owner=self.owner
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.owner,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.contributor,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE
        )
        self.task = create_task(
            workspace=self.workspace,
            reporter=self.owner,
            title="Task with mentions",
            status=TaskStatus.TODO
        )
        self.client.force_login(self.owner)
        self.comment_url = reverse('tasks:task_comment_add', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })

    def test_task_comment_normal_and_display_mentions_create_notifications(self):
        from notifications.models import Notification
        # Comment with @[Dev Member](22222B)
        self.client.post(self.comment_url, {'content': 'Please review @[Dev Member](22222B)'})
        self.assertTrue(Notification.objects.filter(recipient=self.contributor).exists())

        # Comment with @22222B
        Notification.objects.all().delete()
        self.client.post(self.comment_url, {'content': 'Hey @22222B! Can you test this?'})
        self.assertTrue(Notification.objects.filter(recipient=self.contributor).exists())

    def test_task_comment_adversarial_redos_payload_completes_instantly(self):
        import time
        from notifications.models import Notification
        evil_comment = '@[' * 20000 + 'Normal comment text'
        start = time.perf_counter()
        resp = self.client.post(self.comment_url, {'content': evil_comment})
        elapsed = time.perf_counter() - start
        self.assertEqual(resp.status_code, 302)
        # Must execute in under 500ms
        self.assertLess(elapsed, 0.5, f"Task comment parsing took too long: {elapsed:.3f}s")


class KanbanDragAndDropPhase4Tests(TestCase):
    """
    Phase 4 Acceptance & Regression Tests: Kanban Drag-and-Drop Implementation.
    Covers:
      1. Template renders draggable attributes, drop target event listeners, and feedback elements.
      2. Asynchronous AJAX status updates (X-Requested-With: XMLHttpRequest) succeed with JSON.
      3. Rejection of invalid status with 400 JSON and status preservation.
      4. Workspace isolation and authorization enforcement (403 for non-members).
      5. Full traversal across all 5 Kanban stages (TODO -> IN_PROGRESS -> CODE_REVIEW -> TESTING -> DONE).
      6. Preserving traditional card-menu form POST submissions and redirect behavior.
      7. Activity audit logging on drag-and-drop status transitions.
    """

    def setUp(self):
        self.client = Client()
        self.password = "StrongPassword123!"

        # Main workspace user & admin
        self.user = User.objects.create_user(
            email="kanban.lead@aetherspace.dev",
            password=self.password,
            full_name="Kanban Lead"
        )
        self.workspace = Workspace.objects.create(
            name="Kanban Test Workspace",
            slug="kanban-test-ws",
            owner=self.user
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.user,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )

        # Other workspace user for isolation testing
        self.outsider = User.objects.create_user(
            email="kanban.outsider@aetherspace.dev",
            password=self.password,
            full_name="Kanban Outsider"
        )
        self.other_workspace = Workspace.objects.create(
            name="Other Isolated WS",
            slug="other-isolated-ws",
            owner=self.outsider
        )
        WorkspaceMembership.objects.create(
            workspace=self.other_workspace,
            user=self.outsider,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )

        # Create sample task in main workspace
        self.task = create_task(
            workspace=self.workspace,
            reporter=self.user,
            title="Drag and Drop Feature Card",
            status=TaskStatus.TODO,
            priority=TaskPriority.HIGH
        )

        self.client.login(email=self.user.email, password=self.password)

    def test_kanban_board_template_has_drag_and_drop_capabilities(self):
        """Kanban board renders draggable cards, column drop zones, CSRF token, and Alpine component."""
        url = reverse('tasks:task_board', kwargs={'slug': self.workspace.slug})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode('utf-8')

        # 1. Alpine Kanban component initialized
        self.assertIn('x-data="aetherKanban()"', content)
        self.assertIn('id="kanban-csrf-token"', content)

        # 2. Card has draggable="true", cursor cues, and drag event listeners
        self.assertIn('draggable="true"', content)
        self.assertIn('handleDragStart', content)
        self.assertIn('handleDragEnd', content)
        self.assertIn(f'data-task-code="{self.task.task_code}"', content)
        self.assertIn('data-card-status="TODO"', content)
        self.assertIn('cursor-grab', content)

        # 3. Columns have drop zone event listeners
        self.assertIn('handleDragOver', content)
        self.assertIn('handleDrop', content)
        self.assertIn('handleDragLeave', content)
        self.assertIn('id="column-cards-TODO"', content)
        self.assertIn('id="column-cards-IN_PROGRESS"', content)
        self.assertIn('id="column-cards-CODE_REVIEW"', content)
        self.assertIn('id="column-cards-TESTING"', content)
        self.assertIn('id="column-cards-DONE"', content)

        # 4. Error/Success feedback alert elements present
        self.assertIn('x-show="errorMessage"', content)
        self.assertIn('x-show="successMessage"', content)

        # 5. Non-misleading subtitle preserved
        self.assertIn("Track workflow stages and update task status via the card menu.", content)

    def test_drag_and_drop_ajax_status_update_success(self):
        """Asynchronous status update via drag-and-drop succeeds and logs activity."""
        url = reverse('tasks:task_status_update', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })

        resp = self.client.post(
            url,
            {'status': TaskStatus.IN_PROGRESS},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(resp.status_code, 200)

        data = resp.json()
        self.assertTrue(data['success'])
        self.assertEqual(data['task_code'], self.task.task_code)
        self.assertEqual(data['new_status'], TaskStatus.IN_PROGRESS)
        self.assertEqual(data['new_status_display'], 'In Progress')

        # Database updated
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TaskStatus.IN_PROGRESS)

        # Activity log record created
        activity = TaskActivity.objects.filter(
            task=self.task,
            action=TaskActivity.Action.STATUS_CHANGED
        ).first()
        self.assertIsNotNone(activity)
        self.assertEqual(activity.new_value, 'In Progress')
        self.assertEqual(activity.actor, self.user)

    def test_drag_and_drop_ajax_all_five_column_transitions(self):
        """Card can be moved through all 5 workflow stages: TODO -> IN_PROGRESS -> CODE_REVIEW -> TESTING -> DONE."""
        url = reverse('tasks:task_status_update', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })

        sequence = [
            (TaskStatus.IN_PROGRESS, 'In Progress'),
            (TaskStatus.CODE_REVIEW, 'Code Review'),
            (TaskStatus.TESTING, 'Testing'),
            (TaskStatus.DONE, 'Done'),
            (TaskStatus.TODO, 'To Do')
        ]

        for target_status, display_name in sequence:
            resp = self.client.post(
                url,
                {'status': target_status},
                HTTP_X_REQUESTED_WITH='XMLHttpRequest'
            )
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertTrue(data['success'])
            self.assertEqual(data['new_status'], target_status)
            self.assertEqual(data['new_status_display'], display_name)

            self.task.refresh_from_db()
            self.assertEqual(self.task.status, target_status)

    def test_drag_and_drop_ajax_invalid_status_rejected(self):
        """Submitting an invalid status via drag-and-drop returns 400 JSON and does not change status."""
        url = reverse('tasks:task_status_update', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })

        resp = self.client.post(
            url,
            {'status': 'MALICIOUS_OR_INVALID_STATUS'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(resp.status_code, 400)

        data = resp.json()
        self.assertFalse(data['success'])
        self.assertIn('Invalid task status', data['message'])

        # Task remains in original status
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TaskStatus.TODO)

    def test_drag_and_drop_cross_workspace_isolation_forbidden(self):
        """User from another workspace cannot update a task's status (403 Forbidden)."""
        self.client.login(email=self.outsider.email, password=self.password)

        url = reverse('tasks:task_status_update', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })

        resp = self.client.post(
            url,
            {'status': TaskStatus.DONE},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(resp.status_code, 403)

        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TaskStatus.TODO)

    def test_existing_card_menu_post_still_works_and_redirects(self):
        """Standard form POST (used by keyboard/card menu) still succeeds and redirects."""
        url = reverse('tasks:task_status_update', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })

        resp = self.client.post(url, {'status': TaskStatus.DONE})
        self.assertEqual(resp.status_code, 302)

        self.task.refresh_from_db()
        self.assertEqual(self.task.status, TaskStatus.DONE)

    def test_drag_and_drop_ajax_validation_error_returns_400_clean_message(self):
        """Expected ValidationError from change_task_status returns 400 with clean message without leaking stack traces."""
        from unittest.mock import patch
        url = reverse('tasks:task_status_update', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })

        with patch('tasks.views.change_task_status', side_effect=ValidationError("Cannot move blocked task.")):
            resp = self.client.post(
                url,
                {'status': TaskStatus.IN_PROGRESS},
                HTTP_X_REQUESTED_WITH='XMLHttpRequest'
            )
            self.assertEqual(resp.status_code, 400)
            data = resp.json()
            self.assertFalse(data['success'])
            self.assertEqual(data['message'], "Cannot move blocked task.")

    def test_drag_and_drop_ajax_unexpected_server_error_returns_500_generic_message(self):
        """Unexpected internal server error returns generic 500 JSON without leaking database details or tracebacks."""
        from unittest.mock import patch
        url = reverse('tasks:task_status_update', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })

        sensitive_sql_error = "FATAL: relation 'tasks_task' does not exist; secret_db_token=xyz123"
        with patch('tasks.views.change_task_status', side_effect=RuntimeError(sensitive_sql_error)):
            resp = self.client.post(
                url,
                {'status': TaskStatus.IN_PROGRESS},
                HTTP_X_REQUESTED_WITH='XMLHttpRequest'
            )
            self.assertEqual(resp.status_code, 500)
            data = resp.json()
            self.assertFalse(data['success'])
            self.assertEqual(data['message'], "An unexpected error occurred while updating task status.")
            # Verify sensitive database details and secrets are not leaked
            self.assertNotIn("tasks_task", resp.content.decode())
            self.assertNotIn("secret_db_token", resp.content.decode())
            self.assertNotIn("xyz123", resp.content.decode())
            self.assertNotIn("Traceback", resp.content.decode())

    def test_standard_post_unexpected_server_error_safe_redirect(self):
        """Standard form POST encountering unexpected server error redirects safely without leaking exception details."""
        from unittest.mock import patch
        url = reverse('tasks:task_status_update', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })

        sensitive_db_error = "Internal DB connection dropped; table secret_credentials"
        with patch('tasks.views.change_task_status', side_effect=RuntimeError(sensitive_db_error)):
            resp = self.client.post(url, {'status': TaskStatus.DONE})
            self.assertEqual(resp.status_code, 302)
            self.assertIn(f"/tasks/w/{self.workspace.slug}/{self.task.task_code}/", resp.url)
            # Verify sensitive details are not leaked in redirect URL
            self.assertNotIn("secret_credentials", resp.url)
            # Verify safe message added
            messages = list(resp.wsgi_request._messages)
            self.assertTrue(any("An unexpected error occurred while updating task status." in m.message for m in messages))
            self.assertFalse(any("secret_credentials" in m.message for m in messages))

    def test_backlog_option_rendered_in_card_menu(self):
        """Card in a workflow stage renders Backlog option in its menu, while Backlog card does not redundantly show Backlog."""
        sprint = Sprint.objects.create(workspace=self.workspace, name="Sprint 1", status=SprintStatus.ACTIVE)
        todo_task = create_task(
            workspace=self.workspace,
            reporter=self.user,
            title="Sprinted Task in To Do",
            status=TaskStatus.TODO,
            sprint="Sprint 1",
            sprint_ref=sprint
        )

        backlog_task = create_task(
            workspace=self.workspace,
            reporter=self.user,
            title="Unassigned Backlog Task",
            status=TaskStatus.TODO,
            sprint="Backlog",
            sprint_ref=None
        )

        url = reverse('tasks:task_board', kwargs={'slug': self.workspace.slug})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode('utf-8')

        # The To Do card menu renders the Backlog move option
        self.assertIn(f'action="/tasks/w/{self.workspace.slug}/{todo_task.task_code}/status/"', content)
        self.assertIn('value="BACKLOG"', content)

        # In context columns:
        columns_dict = {col['status']: col['tasks'] for col in resp.context['columns']}
        self.assertIn(backlog_task, columns_dict['BACKLOG'])
        self.assertNotIn(todo_task, columns_dict['BACKLOG'])
        self.assertIn(todo_task, columns_dict[TaskStatus.TODO])
        self.assertNotIn(backlog_task, columns_dict[TaskStatus.TODO])

    def test_moving_todo_task_to_backlog_clears_sprint_fk_and_sets_legacy_field(self):
        """Moving a task to Backlog clears sprint_ref, sets sprint='Backlog', sets status=TODO, and creates activity log."""
        sprint = Sprint.objects.create(workspace=self.workspace, name="Sprint Beta", status=SprintStatus.ACTIVE)
        task = create_task(
            workspace=self.workspace,
            reporter=self.user,
            title="Active Task to Backlog",
            status=TaskStatus.IN_PROGRESS,
            sprint="Sprint Beta",
            sprint_ref=sprint
        )

        url = reverse('tasks:task_status_update', kwargs={
            'slug': self.workspace.slug,
            'task_code': task.task_code
        })

        resp = self.client.post(url, {'status': 'BACKLOG', 'next': f'/tasks/w/{self.workspace.slug}/board/'})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, f'/tasks/w/{self.workspace.slug}/board/')

        task.refresh_from_db()
        self.assertIsNone(task.sprint_ref)
        self.assertEqual(task.sprint, 'Backlog')
        self.assertEqual(task.status, TaskStatus.TODO)
        self.assertEqual(task.sprint_display, 'Backlog')

        activity = TaskActivity.objects.filter(task=task, new_value='Backlog').first()
        self.assertIsNotNone(activity)
        self.assertIn("Moved task to Backlog", activity.message)

    def test_moving_backlog_task_to_workflow_stage_preserves_status_and_sprint(self):
        """Moving a backlog task to a workflow stage (e.g. IN_PROGRESS) updates status without fabricating a sprint."""
        task = create_task(
            workspace=self.workspace,
            reporter=self.user,
            title="Unscheduled Feature",
            status=TaskStatus.TODO,
            sprint="Backlog",
            sprint_ref=None
        )

        url = reverse('tasks:task_status_update', kwargs={
            'slug': self.workspace.slug,
            'task_code': task.task_code
        })

        resp = self.client.post(
            url,
            {'status': TaskStatus.IN_PROGRESS},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(resp.status_code, 200)

        task.refresh_from_db()
        self.assertEqual(task.status, TaskStatus.IN_PROGRESS)
        # Sprint remains unsprinted
        self.assertIsNone(task.sprint_ref)
        self.assertEqual(task.sprint, 'Backlog')

    def test_moving_backlog_task_to_todo_assigns_active_sprint(self):
        """Moving a backlog task to To Do assigns it to the workspace's active sprint."""
        active_sprint = Sprint.objects.create(workspace=self.workspace, name="Sprint 10", status=SprintStatus.ACTIVE)
        task = create_task(
            workspace=self.workspace,
            reporter=self.user,
            title="Task Pulled from Backlog",
            status=TaskStatus.TODO,
            sprint="Backlog",
            sprint_ref=None
        )

        url = reverse('tasks:task_status_update', kwargs={
            'slug': self.workspace.slug,
            'task_code': task.task_code
        })

        resp = self.client.post(
            url,
            {'status': TaskStatus.TODO},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(resp.status_code, 200)

        task.refresh_from_db()
        self.assertEqual(task.status, TaskStatus.TODO)
        self.assertEqual(task.sprint_ref, active_sprint)
        self.assertEqual(task.sprint, active_sprint.name)
        self.assertEqual(task.sprint_display, active_sprint.name)

    def test_named_sprint_tasks_appear_only_in_appropriate_column_and_no_duplicates(self):
        """Backlog and To Do partition tasks cleanly without duplication or tasks disappearing."""
        sprint = Sprint.objects.create(workspace=self.workspace, name="Sprint 1", status=SprintStatus.ACTIVE)
        t_backlog = create_task(self.workspace, self.user, "Backlog Item", status=TaskStatus.TODO, sprint="Backlog", sprint_ref=None)
        t_todo = create_task(self.workspace, self.user, "Sprint Item Todo", status=TaskStatus.TODO, sprint="Sprint 1", sprint_ref=sprint)
        t_prog = create_task(self.workspace, self.user, "In Progress Item", status=TaskStatus.IN_PROGRESS, sprint="Sprint 1", sprint_ref=sprint)
        t_done = create_task(self.workspace, self.user, "Done Item", status=TaskStatus.DONE, sprint="Sprint 1", sprint_ref=sprint)

        url = reverse('tasks:task_board', kwargs={'slug': self.workspace.slug})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)

        cols = {col['status']: col['tasks'] for col in resp.context['columns']}

        # Backlog contains ONLY Backlog Item
        self.assertIn(t_backlog, cols['BACKLOG'])
        self.assertNotIn(t_todo, cols['BACKLOG'])
        self.assertNotIn(t_prog, cols['BACKLOG'])
        self.assertNotIn(t_done, cols['BACKLOG'])

        # To Do contains ONLY Sprint Item Todo
        self.assertIn(t_todo, cols[TaskStatus.TODO])
        self.assertNotIn(t_backlog, cols[TaskStatus.TODO])

        # Zero duplicates between any columns
        all_column_tasks = [t for col in resp.context['columns'] for t in col['tasks']]
        task_ids = [t.id for t in all_column_tasks]
        self.assertEqual(len(task_ids), len(set(task_ids)), "A task appears in multiple columns!")


class TaskDetailT24DataIntegrityTests(TestCase):
    """
    Focused regression test suite covering T2.4 R1 Owner's Manual findings:
      1. Bug attach/detach redirects to ?tab=defects.
      2. Attachment upload supports validated external document links (Google Docs, Figma, Notion).
      3. Invalid external document URLs are rejected with user-friendly errors.
      4. Task creation generates clean event comments without raw description dumps.
      5. Task detail template renders authentic persisted data: no fake '+2' watchers,
         no fake '+124 additions' / '-32 deletions', and authentic reporter and tag display.
    """

    def setUp(self):
        self.client = Client()
        self.password = "Secur3Passw0rd!"

        self.user = User.objects.create_user(
            email="t24.lead@aetherspace.dev",
            password=self.password,
            full_name="T24 Tech Lead"
        )
        self.workspace = Workspace.objects.create(
            name="T24 Verification Workspace",
            slug="t24-verification-ws",
            owner=self.user
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.user,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )

        self.task = create_task(
            workspace=self.workspace,
            reporter=self.user,
            title="T2.4 Task Detail Integrity Task",
            description="Detailed specifications for task detail redesign",
            status=TaskStatus.TODO,
            priority=TaskPriority.HIGH,
            tags="frontend,ui,aetherspace"
        )

        self.client.login(email=self.user.email, password=self.password)

    def test_bug_attach_and_detach_redirect_to_defects_tab(self):
        """Attaching and detaching bugs redirects user directly to ?tab=defects."""
        from bugs.models import BugSeverity, BugStatus
        from bugs.services import create_bug

        bug = create_bug(
            workspace=self.workspace,
            reporter=self.user,
            title="Sample Defect to Link",
            severity=BugSeverity.SEV2,
            status=BugStatus.OPEN
        )

        # 1. Attach bug
        attach_url = reverse('tasks:task_bug_attach', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })
        resp = self.client.post(attach_url, {'bug_code': bug.bug_code})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.url.endswith('?tab=defects'))

        # Verify bug is linked in DB
        bug.refresh_from_db()
        self.assertEqual(bug.linked_task, self.task)

        # 2. Detach bug
        detach_url = reverse('tasks:task_bug_detach', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code,
            'bug_code': bug.bug_code
        })
        resp2 = self.client.post(detach_url)
        self.assertEqual(resp2.status_code, 302)
        self.assertTrue(resp2.url.endswith('?tab=defects'))

        # Verify bug is detached in DB
        bug.refresh_from_db()
        self.assertIsNone(bug.linked_task)

    def test_external_document_link_attachment_creation(self):
        """Attaching an external document link creates StoredFile with URL_LINK category and links to task."""
        from files.models import StoredFile, FileCategory
        from tasks.models import TaskAttachment

        upload_url = reverse('tasks:task_attachment_upload', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })

        external_doc_url = "https://docs.google.com/document/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms/edit"
        resp = self.client.post(upload_url, {
            'attachment_type': 'link',
            'external_url': external_doc_url,
            'name': 'Sprint 4 PRD Spec'
        })

        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.url.endswith('?tab=attachments'))

        # Verify StoredFile created
        sf = StoredFile.objects.filter(workspace=self.workspace, external_url=external_doc_url).first()
        self.assertIsNotNone(sf)
        self.assertTrue(sf.is_external_link)
        self.assertEqual(sf.category, FileCategory.URL_LINK)
        self.assertEqual(sf.name, 'Sprint 4 PRD Spec')

        # Verify TaskAttachment created
        self.assertTrue(TaskAttachment.objects.filter(task=self.task, file=sf).exists())

    def test_invalid_external_url_rejected(self):
        """Supplying an invalid or unsafe document URL fails validation with a clear error message."""
        from files.models import StoredFile

        upload_url = reverse('tasks:task_attachment_upload', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })

        resp = self.client.post(upload_url, {
            'attachment_type': 'link',
            'external_url': 'javascript:alert("XSS")',
            'name': 'Malicious Link'
        })

        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.url.endswith('?tab=attachments'))

        # Verify no file created
        self.assertFalse(StoredFile.objects.filter(name='Malicious Link').exists())

        # Verify error message present
        messages = list(resp.wsgi_request._messages)
        self.assertTrue(any("Invalid document URL" in m.message or "scheme" in m.message.lower() for m in messages))

    def test_task_created_system_comment_format(self):
        """Creating a task generates a clean system event comment without dumping raw task description."""
        task = create_task(
            workspace=self.workspace,
            reporter=self.user,
            title="Clean Event Comment Task",
            description="# Heading\n\n- Detailed list item 1\n- Detailed list item 2\n\n```code block```",
            status=TaskStatus.TODO
        )

        comment = task.comments.filter(comment_type=TaskComment.CommentType.SYSTEM).first()
        self.assertIsNotNone(comment)
        # Content should be a concise summary line, not the full markdown description
        self.assertIn(f"Task #{task.task_code} created by", comment.content)
        self.assertNotIn("Detailed list item 1", comment.content)
        self.assertNotIn("```code block```", comment.content)

    def test_task_detail_page_integrity_and_no_fabricated_metrics(self):
        """Task detail page renders authentic values: no fake '+2' watcher indicators, no mock additions/deletions."""
        url = reverse('tasks:task_detail', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })

        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode('utf-8')

        # 1. No fabricated watchers or +2 badge
        self.assertNotIn('Followers (Watchers)', content)

        # 2. Real reporter is rendered
        self.assertIn('Reporter', content)
        self.assertIn(self.user.full_name, content)

        # 3. No fake code review additions/deletions pills
        self.assertNotIn('+124 additions', content)
        self.assertNotIn('-32 deletions', content)

        # 4. Tags from task_summary are rendered
        self.assertIn('frontend', content)
        self.assertIn('ui', content)
        self.assertIn('aetherspace', content)


class TaskThreadedCommentsAndReactionsTests(TestCase):
    """
    Validates zero-migration threaded comments and reactions:
    - Metadata-based parent_id storage
    - Strict task/workspace parent validation
    - Reaction toggles in metadata
    - Permission enforcement
    """

    def setUp(self):
        self.owner = User.objects.create_user(
            email='owner@threaded.io',
            username='threaded_owner',
            full_name='Threaded Owner',
            role=UserRole.ADMIN,
            approval_status=ApprovalStatus.APPROVED
        )
        self.dev = User.objects.create_user(
            email='dev@threaded.io',
            username='threaded_dev',
            full_name='Threaded Dev',
            role=UserRole.CONTRIBUTOR,
            approval_status=ApprovalStatus.APPROVED
        )
        self.workspace = Workspace.objects.create(
            name='Threaded Workspace',
            slug='threaded-workspace',
            owner=self.owner
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.owner,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.dev,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE,
            functional_role='Full Stack Developer'
        )
        self.task = create_task(
            workspace=self.workspace,
            reporter=self.owner,
            assignee=self.dev,
            title='Threaded Task Discussion'
        )
        self.client.force_login(self.dev)

    def test_post_top_level_comment(self):
        url = reverse('tasks:task_comment_add', kwargs={'slug': self.workspace.slug, 'task_code': self.task.task_code})
        resp = self.client.post(url, {'content': 'Top-level feedback @threaded_owner'})
        self.assertEqual(resp.status_code, 302)
        
        comment = TaskComment.objects.filter(task=self.task, author=self.dev).first()
        self.assertIsNotNone(comment)
        self.assertEqual(comment.content, 'Top-level feedback @threaded_owner')
        self.assertFalse(comment.is_reply)
        self.assertIsNone(comment.parent_id)

    def test_post_threaded_reply_zero_migration(self):
        # 1. Create parent comment
        parent = TaskComment.objects.create(
            task=self.task,
            author=self.owner,
            content='Initial architecture feedback'
        )
        
        # 2. Reply to parent
        url = reverse('tasks:task_comment_add', kwargs={'slug': self.workspace.slug, 'task_code': self.task.task_code})
        resp = self.client.post(url, {
            'content': 'Looks good, I will apply this.',
            'parent_id': str(parent.id)
        })
        self.assertEqual(resp.status_code, 302)

        reply = TaskComment.objects.filter(task=self.task, author=self.dev).first()
        self.assertIsNotNone(reply)
        self.assertTrue(reply.is_reply)
        self.assertEqual(reply.parent_id, str(parent.id))
        self.assertEqual(reply.metadata.get('parent_id'), str(parent.id))

    def test_cross_task_parent_rejected(self):
        other_task = create_task(
            workspace=self.workspace,
            reporter=self.owner,
            title='Unrelated Task'
        )
        foreign_comment = TaskComment.objects.create(
            task=other_task,
            author=self.owner,
            content='Foreign comment'
        )

        url = reverse('tasks:task_comment_add', kwargs={'slug': self.workspace.slug, 'task_code': self.task.task_code})
        resp = self.client.post(url, {
            'content': 'Trying to reply to foreign comment',
            'parent_id': str(foreign_comment.id)
        })
        self.assertEqual(resp.status_code, 302)

        # Strictly verify no comment was created for cross-task parent
        comment = TaskComment.objects.filter(task=self.task, author=self.dev).first()
        self.assertIsNone(comment)

        # Verify AJAX request returns HTTP 400 error status
        ajax_resp = self.client.post(
            url,
            {
                'content': 'Trying to reply to foreign comment via ajax',
                'parent_id': str(foreign_comment.id)
            },
            HTTP_X_REQUESTED_WITH='XMLHttpRequest'
        )
        self.assertEqual(ajax_resp.status_code, 400)

    def test_comment_reaction_toggle(self):
        comment = TaskComment.objects.create(
            task=self.task,
            author=self.owner,
            content='Awesome work!'
        )
        react_url = reverse('tasks:task_comment_react', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code,
            'comment_id': comment.id
        })

        # 1. React thumbs_up
        resp = self.client.post(react_url, {'reaction': 'thumbs_up'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['status'], 'success')
        self.assertEqual(data['count'], 1)
        self.assertTrue(data['has_reacted'])

        comment.refresh_from_db()
        self.assertEqual(comment.thumbs_up_count, 1)

        # 2. Toggle off
        resp2 = self.client.post(react_url, {'reaction': 'thumbs_up'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp2.status_code, 200)
        data2 = resp2.json()
        self.assertEqual(data2['count'], 0)
        self.assertFalse(data2['has_reacted'])

        comment.refresh_from_db()
        self.assertEqual(comment.thumbs_up_count, 0)

    def test_reviewer_fallback_neutral(self):
        """Fix B: Ensure TaskComment.event_reviewer returns neutral 'Unassigned' fallback."""
        sys_comment = TaskComment.objects.create(
            task=self.task,
            author=self.owner,
            comment_type=TaskComment.CommentType.SYSTEM,
            system_event_type=TaskComment.SystemEventType.CODE_REVIEW_REQUESTED,
            content="Code review requested without explicit reviewer",
            metadata={'review_code': 'CR-101010'}
        )
        self.assertEqual(sys_comment.event_reviewer, "Unassigned")

    def test_comment_and_activity_atomic_rollback(self):
        """Fix A: Verify atomic rollback if TaskActivity creation fails during comment addition."""
        from unittest.mock import patch
        url = reverse('tasks:task_comment_add', kwargs={'slug': self.workspace.slug, 'task_code': self.task.task_code})
        initial_comment_count = TaskComment.objects.filter(task=self.task).count()

        with patch('tasks.models.TaskActivity.objects.create', side_effect=RuntimeError("Simulated Activity failure")):
            resp = self.client.post(url, {'content': 'This comment should rollback'})
            self.assertEqual(resp.status_code, 500)

        # Verify comment was rolled back and not persisted
        self.assertEqual(TaskComment.objects.filter(task=self.task).count(), initial_comment_count)

    def test_single_backlog_activity(self):
        """Fix C: Moving task to Backlog produces exactly one STATUS_CHANGED activity."""
        self.client.force_login(self.owner)
        self.task.status = TaskStatus.IN_PROGRESS
        self.task.sprint = 'Sprint 01'
        self.task.save()
        initial_activity_count = self.task.activities.count()

        status_url = reverse('tasks:task_status_update', kwargs={'slug': self.workspace.slug, 'task_code': self.task.task_code})
        resp = self.client.post(status_url, {'status': 'BACKLOG'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp.status_code, 200)

        # Confirm exactly 1 status-change activity was generated by the transition
        new_activities = self.task.activities.count() - initial_activity_count
        self.assertEqual(new_activities, 1)

    def test_task_field_change_auditing(self):
        """Phase 2: update_task audits title, description, estimated_hours, and tags changes."""
        from tasks.services import update_task
        from tasks.models import TaskActivity
        initial_activity_count = self.task.activities.count()

        # Update all 4 fields
        update_task(
            task=self.task,
            actor=self.owner,
            title="Refined Task Title",
            description="Detailed specifications for implementation",
            estimated_hours=6.5,
            tags="Backend, Security"
        )
        activities = list(self.task.activities.order_by('-created_at')[:4])
        self.assertEqual(len(activities), 4)

        # Check messages and deltas
        messages = [a.message for a in activities]
        self.assertTrue(any("Updated task title to 'Refined Task Title'" in m for m in messages))
        self.assertTrue(any("Updated task description" in m for m in messages))
        self.assertTrue(any("Updated estimated hours" in m for m in messages))
        self.assertTrue(any("Updated tags to 'Backend, Security'" in m for m in messages))

        # Re-save with same values: no new activity created
        count_before = self.task.activities.count()
        update_task(
            task=self.task,
            actor=self.owner,
            title="Refined Task Title",
            description="Detailed specifications for implementation",
            estimated_hours=6.5,
            tags="Backend, Security"
        )
        self.assertEqual(self.task.activities.count(), count_before)

    def test_batch_subtask_sync_auditing(self):
        """Phase 2: sync_subtasks audits creation, title edit, toggle, and deletion."""
        from tasks.services import sync_subtasks
        from tasks.models import Subtask

        # 1. Batch creation
        subtasks_data = [
            {'id': 'temp_1', 'title': 'Subtask Alpha', 'is_completed': False},
            {'id': 'temp_2', 'title': 'Subtask Beta', 'is_completed': False},
        ]
        created = sync_subtasks(self.task, subtasks_data, actor=self.owner)
        self.assertEqual(len(created), 2)
        add_acts = self.task.activities.filter(message__startswith="Added subtask:")
        self.assertEqual(add_acts.count(), 2)

        # 2. Batch update (rename Alpha, complete Beta, add Gamma, delete none)
        st1_id = str(created[0].id)
        st2_id = str(created[1].id)
        sync_subtasks(self.task, [
            {'id': st1_id, 'title': 'Subtask Alpha (Renamed)', 'is_completed': False},
            {'id': st2_id, 'title': 'Subtask Beta', 'is_completed': True},
            {'id': 'temp_3', 'title': 'Subtask Gamma', 'is_completed': False},
        ], actor=self.owner)

        rename_act = self.task.activities.filter(message="Updated subtask: 'Subtask Alpha (Renamed)'").first()
        self.assertIsNotNone(rename_act)
        self.assertEqual(rename_act.old_value, "Subtask Alpha")
        self.assertEqual(rename_act.new_value, "Subtask Alpha (Renamed)")

        toggle_act = self.task.activities.filter(message="Marked subtask 'Subtask Beta' as completed.").first()
        self.assertIsNotNone(toggle_act)
        self.assertEqual(toggle_act.old_value, "False")
        self.assertEqual(toggle_act.new_value, "True")

        # 3. Batch deletion (drop Gamma)
        sync_subtasks(self.task, [
            {'id': st1_id, 'title': 'Subtask Alpha (Renamed)', 'is_completed': False},
            {'id': st2_id, 'title': 'Subtask Beta', 'is_completed': True},
        ], actor=self.owner)
        del_act = self.task.activities.filter(message="Deleted subtask: 'Subtask Gamma'").first()
        self.assertIsNotNone(del_act)
        self.assertEqual(del_act.old_value, "Subtask Gamma")

    def test_inline_subtask_title_edit_auditing(self):
        """Phase 2: subtask_update_view captures old and new title, skips logging if unchanged."""
        from tasks.models import Subtask
        st = Subtask.objects.create(task=self.task, title="Initial Title", order=0)
        url = reverse('tasks:subtask_update', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code,
            'subtask_id': st.id
        })

        # Edit title
        resp = self.client.post(url, {'title': 'Updated Title'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp.status_code, 200)
        st.refresh_from_db()
        self.assertEqual(st.title, 'Updated Title')

        act = self.task.activities.filter(message="Updated subtask: 'Updated Title'").first()
        self.assertIsNotNone(act)
        self.assertEqual(act.old_value, "Initial Title")
        self.assertEqual(act.new_value, "Updated Title")

        # Post same title: no new activity
        count_before = self.task.activities.count()
        resp2 = self.client.post(url, {'title': 'Updated Title'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(self.task.activities.count(), count_before)

    def test_comment_edit_auditing(self):
        """Phase 3: Comment edit tracks metadata edit_history, audits TaskActivity, and skips identical content."""
        from tasks.models import TaskActivity
        comment = TaskComment.objects.create(
            task=self.task,
            author=self.dev,
            content="Original draft content"
        )
        url = reverse('tasks:task_comment_edit', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code,
            'comment_id': comment.id
        })

        # 1. Edit content
        resp = self.client.post(url, {'content': 'Revised polished content'})
        self.assertEqual(resp.status_code, 302)

        comment.refresh_from_db()
        self.assertEqual(comment.content, 'Revised polished content')
        self.assertTrue(comment.is_edited)
        history = comment.metadata.get('edit_history', [])
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]['previous_content'], 'Original draft content')
        self.assertEqual(history[0]['edited_by'], str(self.dev.id))

        act = self.task.activities.filter(action=TaskActivity.Action.COMMENTED, new_value__contains="Revised").first()
        self.assertIsNotNone(act)
        self.assertIn("Edited comment", act.message)

        # 2. Resubmit identical content: no new activity and no edit_history growth
        act_count_before = self.task.activities.count()
        resp2 = self.client.post(url, {'content': 'Revised polished content'})
        self.assertEqual(resp2.status_code, 302)
        comment.refresh_from_db()
        self.assertEqual(len(comment.metadata.get('edit_history', [])), 1)
        self.assertEqual(self.task.activities.count(), act_count_before)

        # 3. System comments cannot be edited
        sys_comment = TaskComment.objects.create(
            task=self.task,
            author=self.owner,
            comment_type=TaskComment.CommentType.SYSTEM,
            content="System audit note"
        )
        sys_url = reverse('tasks:task_comment_edit', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code,
            'comment_id': sys_comment.id
        })
        sys_resp = self.client.post(sys_url, {'content': 'Hacked content'})
        self.assertEqual(sys_resp.status_code, 403)

    def test_leaf_comment_delete_auditing(self):
        """Phase 3: Leaf comment deletion hard-deletes the row while auditing in TaskActivity."""
        from tasks.models import TaskActivity
        comment = TaskComment.objects.create(
            task=self.task,
            author=self.dev,
            content="Spam comment to be removed"
        )
        url = reverse('tasks:task_comment_delete', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code,
            'comment_id': comment.id
        })

        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 302)

        # Row hard-deleted because no replies
        self.assertFalse(TaskComment.objects.filter(id=comment.id).exists())

        # TaskActivity recorded
        act = self.task.activities.filter(action=TaskActivity.Action.COMMENTED, new_value="[Deleted]").first()
        self.assertIsNotNone(act)
        self.assertIn('Deleted comment', act.message)

    def test_parent_comment_delete_soft_tombstone(self):
        """Phase 3: Parent comment with replies is soft-tombstoned to preserve thread hierarchy."""
        from tasks.models import TaskActivity
        parent = TaskComment.objects.create(
            task=self.task,
            author=self.owner,
            content="Foundational architecture proposal"
        )
        reply = TaskComment.objects.create(
            task=self.task,
            author=self.dev,
            content="I agree with this proposal.",
            metadata={'parent_id': str(parent.id)}
        )

        delete_url = reverse('tasks:task_comment_delete', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code,
            'comment_id': parent.id
        })

        # Owner deletes parent comment
        self.client.force_login(self.owner)
        resp = self.client.post(delete_url)
        self.assertEqual(resp.status_code, 302)

        # Parent comment row is preserved (tombstone)
        parent.refresh_from_db()
        self.assertEqual(parent.content, "[This comment has been deleted]")
        self.assertTrue(parent.metadata.get('is_deleted'))
        self.assertEqual(parent.metadata.get('deleted_by'), str(self.owner.id))

        # Reply remains linked and intact
        reply.refresh_from_db()
        self.assertEqual(reply.metadata.get('parent_id'), str(parent.id))
        self.assertEqual(reply.content, "I agree with this proposal.")

        # TaskActivity recorded
        act = self.task.activities.filter(action=TaskActivity.Action.COMMENTED, new_value="[Deleted]").first()
        self.assertIsNotNone(act)

        # Attempting to reply to tombstoned parent is rejected
        add_url = reverse('tasks:task_comment_add', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })
        resp_reply = self.client.post(add_url, {
            'content': 'Replying to deleted comment',
            'parent_id': str(parent.id)
        })
        self.assertEqual(resp_reply.status_code, 302)
        # Verify no new reply created
        self.assertEqual(TaskComment.objects.filter(task=self.task, content='Replying to deleted comment').count(), 0)

        # Attempting to edit tombstoned comment is rejected (403)
        edit_url = reverse('tasks:task_comment_edit', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code,
            'comment_id': parent.id
        })
        resp_edit = self.client.post(edit_url, {'content': 'Reviving comment'})
        self.assertEqual(resp_edit.status_code, 403)

        # Attempting to react to tombstoned comment is rejected (403)
        react_url = reverse('tasks:task_comment_react', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code,
            'comment_id': parent.id
        })
        resp_react = self.client.post(react_url, {'reaction': 'thumbs_up'})
        self.assertEqual(resp_react.status_code, 403)

    def test_task_status_change_system_comment(self):
        """Phase 4: Meaningful task status changes create paired TaskActivity and TaskComment(SYSTEM)."""
        from tasks.services import change_task_status
        from tasks.models import TaskActivity
        
        # 1. Change from TODO to IN_PROGRESS
        change_task_status(self.task, self.owner, TaskStatus.IN_PROGRESS)
        
        act = self.task.activities.filter(action=TaskActivity.Action.STATUS_CHANGED).last()
        self.assertIsNotNone(act)
        self.assertEqual(act.old_value, "To Do")
        self.assertEqual(act.new_value, "In Progress")
        
        comment = self.task.comments.filter(system_event_type='TASK_STATUS_CHANGED').last()
        self.assertIsNotNone(comment)
        self.assertTrue(comment.is_system)
        self.assertEqual(comment.content, "Threaded Owner changed the task status from To Do to In Progress.")
        self.assertEqual(comment.metadata.get('old_status'), "To Do")
        self.assertEqual(comment.metadata.get('new_status'), "In Progress")
        self.assertEqual(comment.metadata.get('actor'), "Threaded Owner")
        
        # 2. Change from IN_PROGRESS to DONE
        change_task_status(self.task, self.owner, TaskStatus.DONE)
        comment_done = self.task.comments.filter(system_event_type='TASK_STATUS_CHANGED').last()
        self.assertEqual(comment_done.content, "Threaded Owner changed the task status from In Progress to Done.")
        self.assertEqual(comment_done.metadata.get('old_status'), "In Progress")
        self.assertEqual(comment_done.metadata.get('new_status'), "Done")

    def test_task_status_unchanged_skips_comment(self):
        """Phase 4: Status update with unchanged value generates 0 activities and 0 comments."""
        from tasks.services import update_task
        comments_before = self.task.comments.count()
        activities_before = self.task.activities.count()
        
        update_task(self.task, self.owner, status=self.task.status)
        
        self.assertEqual(self.task.comments.count(), comments_before)
        self.assertEqual(self.task.activities.count(), activities_before)

    def test_backlog_transition_system_comment(self):
        """Phase 4: Moving task to Backlog creates single activity and single system comment."""
        self.client.force_login(self.owner)
        self.task.status = TaskStatus.IN_PROGRESS
        self.task.sprint = 'Sprint 01'
        self.task.save()
        
        initial_activity_count = self.task.activities.count()
        initial_comment_count = self.task.comments.count()
        
        status_url = reverse('tasks:task_status_update', kwargs={'slug': self.workspace.slug, 'task_code': self.task.task_code})
        resp = self.client.post(status_url, {'status': 'BACKLOG'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp.status_code, 200)
        
        # Verify single activity and single comment created
        self.assertEqual(self.task.activities.count() - initial_activity_count, 1)
        self.assertEqual(self.task.comments.count() - initial_comment_count, 1)
        
        act = self.task.activities.filter(action=TaskActivity.Action.STATUS_CHANGED).last()
        self.assertEqual(act.message, "Moved task to Backlog.")
        
        comment = self.task.comments.filter(system_event_type='TASK_STATUS_CHANGED').last()
        self.assertIsNotNone(comment)
        self.assertTrue(comment.is_system)
        self.assertIn("moved the task to Backlog.", comment.content)
        self.assertEqual(comment.metadata.get('new_status'), "Backlog")
        
        # Resubmitting BACKLOG on task already in Backlog generates no new event
        act_count2 = self.task.activities.count()
        comment_count2 = self.task.comments.count()
        resp2 = self.client.post(status_url, {'status': 'BACKLOG'}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(self.task.activities.count(), act_count2)
        self.assertEqual(self.task.comments.count(), comment_count2)



class TaskHubDefectsAndActivityTests(TestCase):
    """
    Focused tests for Task Hub: Defects & Bugs and Activity & History Tabs.
    Covers:
      1. TaskActivity category classification, icon types, headlines, and snippets.
      2. Task detail view context enrichment (activity_counts, activity_hidden_count, date grouping).
      3. Defects tab rendering (Link bug form, compact row layout, bug badges, Open Bug, Detach).
      4. Activity tab rendering (category pills, search, chronological timeline stream, hover card attributes, progressive disclosure).
      5. Workspace isolation and permission enforcement on bug attachment and detachment.
    """
    def setUp(self):
        self.client = Client()
        self.password = "StrongPassword123!"

        self.user = User.objects.create_user(
            email="tester.lead@aetherspace.dev",
            password=self.password,
            full_name="Tester Lead"
        )
        self.workspace = Workspace.objects.create(
            name="Testing Workspace",
            slug="testing-workspace",
            owner=self.user
        )
        self.membership = WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.user,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )
        self.task = create_task(
            workspace=self.workspace,
            reporter=self.user,
            title="Defects and Activity Test Task",
            description="Testing compact layout and timeline stream"
        )
        self.client.login(email=self.user.email, password=self.password)

    def test_task_activity_properties_and_parsing(self):
        """Verify TaskActivity properties parse categories, headlines, and snippets correctly."""
        # Status change
        act_status = TaskActivity.objects.create(
            task=self.task,
            actor=self.user,
            action=TaskActivity.Action.STATUS_CHANGED,
            message="Changed status from 'Testing' to 'To Do'"
        )
        self.assertEqual(act_status.event_category, 'status')
        self.assertEqual(act_status.icon_type, 'status')
        self.assertEqual(act_status.event_headline, 'Changed status')
        self.assertEqual(act_status.event_snippet, 'Testing → To Do')

        # Subtask completed
        act_sub_c = TaskActivity.objects.create(
            task=self.task,
            actor=self.user,
            action=TaskActivity.Action.UPDATED,
            message="Marked subtask 'Design header component' as completed."
        )
        self.assertEqual(act_sub_c.event_category, 'subtask')
        self.assertEqual(act_sub_c.icon_type, 'subtask_completed')
        self.assertEqual(act_sub_c.event_headline, 'Marked subtask as completed')
        self.assertEqual(act_sub_c.event_snippet, 'Design header component')

        # Subtask reopened
        act_sub_r = TaskActivity.objects.create(
            task=self.task,
            actor=self.user,
            action=TaskActivity.Action.UPDATED,
            message="Marked subtask 'Design header component' as reopened."
        )
        self.assertEqual(act_sub_r.event_category, 'subtask')
        self.assertEqual(act_sub_r.icon_type, 'subtask_reopened')
        self.assertEqual(act_sub_r.event_headline, 'Marked subtask as reopened')
        self.assertEqual(act_sub_r.event_snippet, 'Design header component')

        # Bug linked
        act_bug = TaskActivity.objects.create(
            task=self.task,
            actor=self.user,
            action=TaskActivity.Action.BUG_LINKED,
            message="🐛 B-363855 attached to task by Tester Lead"
        )
        self.assertEqual(act_bug.event_category, 'bug')
        self.assertEqual(act_bug.icon_type, 'bug')
        self.assertEqual(act_bug.event_headline, 'Added a linked bug')
        self.assertEqual(act_bug.event_snippet, 'B-363855')

    def test_defects_and_activity_tabs_render_success(self):
        """Verify ?tab=defects and ?tab=activity return 200 with enriched context and correct markup."""
        from bugs.services import create_bug

        # Create an available bug and a linked bug
        bug_linked = create_bug(
            workspace=self.workspace,
            reporter=self.user,
            title="UI layout issues in dashboard",
            description="Cards overlapping on smaller screens",
            severity=BugSeverity.SEV3,
            status=BugStatus.RESOLVED,
            linked_task=self.task
        )
        bug_unlinked = create_bug(
            workspace=self.workspace,
            reporter=self.user,
            title="Another bug in workspace",
            severity=BugSeverity.SEV2,
            status=BugStatus.OPEN
        )

        detail_url = reverse('tasks:task_detail', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })

        # 1. Defects tab
        resp_defects = self.client.get(f"{detail_url}?tab=defects")
        self.assertEqual(resp_defects.status_code, 200)
        self.assertIn('related_bugs', resp_defects.context)
        self.assertIn('available_bugs', resp_defects.context)
        self.assertContains(resp_defects, bug_linked.bug_code)
        self.assertContains(resp_defects, "Link an existing bug")
        self.assertContains(resp_defects, "Open Bug")
        self.assertContains(resp_defects, "Detach")
        self.assertContains(resp_defects, "No other linked bugs")
        self.assertContains(resp_defects, "Search bugs by code or title...")
        self.assertContains(resp_defects, "Copy Bug ID")
        self.assertContains(resp_defects, "Copy Bug Link")

        # 2. Activity tab
        resp_activity = self.client.get(f"{detail_url}?tab=activity")
        self.assertEqual(resp_activity.status_code, 200)
        self.assertIn('activity_counts', resp_activity.context)
        self.assertIn('activity_hidden_count', resp_activity.context)
        self.assertContains(resp_activity, "All events")
        self.assertContains(resp_activity, "Status changes")
        self.assertContains(resp_activity, "data-user-hover")
        self.assertContains(resp_activity, "pl-12")

    def test_bug_attach_with_normalized_code_variations(self):
        """Verify bug attach works with uppercase B-XXXXXX, lowercase b-XXXXXX, and digits-only XXXXXX."""
        from bugs.services import create_bug
        bug_to_attach = create_bug(
            workspace=self.workspace,
            reporter=self.user,
            title="Searchable Bug Candidate",
            severity=BugSeverity.SEV3,
            status=BugStatus.OPEN
        )
        attach_url = reverse('tasks:task_bug_attach', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })

        # 1. Attach with digits only (e.g. "363855" instead of "B-363855")
        digits_only = bug_to_attach.bug_code.replace('B-', '')
        resp = self.client.post(attach_url, {'bug_code': digits_only})
        self.assertEqual(resp.status_code, 302)
        bug_to_attach.refresh_from_db()
        self.assertEqual(bug_to_attach.linked_task_id, self.task.id)

        # Detach for next test
        detach_url = reverse('tasks:task_bug_detach', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code,
            'bug_code': bug_to_attach.bug_code
        })
        self.client.post(detach_url)
        bug_to_attach.refresh_from_db()
        self.assertIsNone(bug_to_attach.linked_task)

        # 2. Attach with lowercase code (e.g. "b-363855")
        resp2 = self.client.post(attach_url, {'bug_code': bug_to_attach.bug_code.lower()})
        self.assertEqual(resp2.status_code, 302)
        bug_to_attach.refresh_from_db()
        self.assertEqual(bug_to_attach.linked_task_id, self.task.id)

        # Detach for next test
        self.client.post(detach_url)
        bug_to_attach.refresh_from_db()
        self.assertIsNone(bug_to_attach.linked_task)

        # 3. Attach with composite string "B-XXXXXX — Title"
        composite_input = f"{bug_to_attach.bug_code} — {bug_to_attach.title}"
        resp3 = self.client.post(attach_url, {'bug_code': composite_input})
        self.assertEqual(resp3.status_code, 302)
        bug_to_attach.refresh_from_db()
        self.assertEqual(bug_to_attach.linked_task_id, self.task.id)

    def test_activity_tab_avatar_canonical_component_rendering(self):
        """Verify avatars in timeline use canonical component and do not render broken img src."""
        # Create user with preset avatar
        self.user.avatar = "preset:teal"
        self.user.save(update_fields=['avatar'])

        # Create activity
        TaskActivity.objects.create(
            task=self.task,
            actor=self.user,
            action=TaskActivity.Action.COMMENTED,
            message="Test comment with preset avatar"
        )

        detail_url = reverse('tasks:task_detail', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })
        resp = self.client.get(f"{detail_url}?tab=activity")
        self.assertEqual(resp.status_code, 200)
        # Should not contain broken empty img src
        self.assertNotContains(resp, '<img src=""')
        # Should contain user initials
        initials = (self.user.full_name or self.user.username)[:2].upper()
        self.assertContains(resp, initials)

    def test_activity_filter_categorization_and_counts(self):
        """Verify all activity categories are accurately classified and counted without cross-contamination."""
        # 1. Code review activities (request, status change, decision)
        act_cr_req = TaskActivity.objects.create(
            task=self.task, actor=self.user, action=TaskActivity.Action.UPDATED,
            message="Created Code Review Request CR-619347 with reviewer Alice (PR: https://github.com/org/repo/pull/1)"
        )
        act_cr_status = TaskActivity.objects.create(
            task=self.task, actor=self.user, action=TaskActivity.Action.STATUS_CHANGED,
            message="🔵 Code Review CR-619347 status changed: In Review → Approved by Bob"
        )
        act_cr_dec = TaskActivity.objects.create(
            task=self.task, actor=self.user, action=TaskActivity.Action.STATUS_CHANGED,
            message="Code review CR-619347 decided as 'Approved' by Bob. Message: Looks good! (Review: /cr/...)"
        )
        self.assertEqual(act_cr_req.event_category, 'review')
        self.assertEqual(act_cr_status.event_category, 'review')
        self.assertEqual(act_cr_dec.event_category, 'review')

        # 2. Tag update containing 'bug' must NOT be classified as bug
        act_tag = TaskActivity.objects.create(
            task=self.task, actor=self.user, action=TaskActivity.Action.UPDATED,
            message="Updated tags to 'backend, bug'"
        )
        self.assertEqual(act_tag.event_category, 'update')
        self.assertNotEqual(act_tag.event_category, 'bug')

        # 3. Bug linking must be classified as bug
        act_bug = TaskActivity.objects.create(
            task=self.task, actor=self.user, action=TaskActivity.Action.BUG_LINKED,
            message="🐛 B-882316 attached to task by Alice"
        )
        self.assertEqual(act_bug.event_category, 'bug')

        # 4. Status change
        act_status = TaskActivity.objects.create(
            task=self.task, actor=self.user, action=TaskActivity.Action.STATUS_CHANGED,
            message="Changed status from 'To Do' to 'In Progress'"
        )
        self.assertEqual(act_status.event_category, 'status')

        # 5. Sprint moves
        act_sprint = TaskActivity.objects.create(
            task=self.task, actor=self.user, action=TaskActivity.Action.UPDATED,
            message="Moved task to sprint 'Sprint 2'"
        )
        self.assertEqual(act_sprint.event_category, 'sprint')

        # 6. Attachment
        act_att = TaskActivity.objects.create(
            task=self.task, actor=self.user, action=TaskActivity.Action.UPDATED,
            message="Attached file 'spec.pdf' (2.1 MB)"
        )
        self.assertEqual(act_att.event_category, 'attachment')

        # 7. Verify counts in view response
        detail_url = reverse('tasks:task_detail', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })
        resp = self.client.get(f"{detail_url}?tab=activity")
        self.assertEqual(resp.status_code, 200)
        counts = resp.context['activity_counts']

        # Code review count must include all 3 CR events
        self.assertGreaterEqual(counts['review'], 3)
        # Status count must not include CR status events
        self.assertEqual(counts['status'], 1)
        # Bug count must not include tag update
        self.assertEqual(counts['bug'], 1)
        self.assertGreaterEqual(counts['sprint'], 1)
        self.assertGreaterEqual(counts['attachment'], 1)
        self.assertGreaterEqual(counts['update'], 1)

        # Template must render all filters and More dropdown options
        self.assertContains(resp, "All events")
        self.assertContains(resp, "Status changes")
        self.assertContains(resp, "Comments")
        self.assertContains(resp, "Assignments")
        self.assertContains(resp, "Subtasks")
        self.assertContains(resp, "Code Reviews")
        self.assertContains(resp, "Sprint Moves")
        self.assertContains(resp, "Field Updates")
        self.assertContains(resp, "visibleCount")


class TaskFormsAndCodeReviewRefinementTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.password = "StrongPassword123!"

        self.alice = User.objects.create_user(
            email="alice.refine@aetherspace.dev",
            password=self.password,
            full_name="Alice Architect"
        )
        self.workspace = Workspace.objects.create(
            name="Refine Workspace",
            slug="refine-workspace",
            owner=self.alice
        )
        self.alice_membership = WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.alice,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )

        self.bob = User.objects.create_user(
            email="bob.refine@aetherspace.dev",
            password=self.password,
            full_name="Bob Reviewer"
        )
        self.bob_membership = WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.bob,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE
        )

        self.outsider = User.objects.create_user(
            email="outsider.refine@aetherspace.dev",
            password=self.password,
            full_name="Outsider User"
        )

        self.sprint_1 = Sprint.objects.create(
            workspace=self.workspace,
            name="Sprint 01",
            status=SprintStatus.ACTIVE,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timedelta(days=14)
        )

        self.task = create_task(
            workspace=self.workspace,
            reporter=self.alice,
            assignee=self.bob,
            title="Refinement Base Task",
            description="Initial task description for code review tests.",
            status=TaskStatus.IN_PROGRESS,
            priority=TaskPriority.HIGH,
            due_date=timezone.now().date() + timedelta(days=7),
            estimated_hours=5.0,
            tags="frontend, auth",
            sprint=self.sprint_1.name,
            sprint_ref=self.sprint_1
        )

    def test_task_form_all_ten_required_fields_validation(self):
        """Verify all 9 required fields on TaskForm produce field-specific errors while subtasks remain optional."""
        form = TaskForm(data={}, workspace=self.workspace)
        self.assertFalse(form.is_valid())
        required_fields = [
            'title', 'description', 'assignee', 'status', 'sprint_ref',
            'priority', 'due_date', 'estimated_hours', 'tags'
        ]
        for field in required_fields:
            self.assertIn(field, form.errors, f"Expected '{field}' to be in form errors")
        self.assertNotIn('subtasks_json', form.errors)

    def test_task_form_sprint_ref_backlog_choice_accepted(self):
        """Verify choosing 'backlog' for sprint_ref is valid and maps to 'Backlog' sprint with sprint_ref=None."""
        payload = {
            'title': 'Backlog Task',
            'description': 'A task in backlog',
            'assignee': str(self.bob.id),
            'status': TaskStatus.TODO,
            'sprint_ref': 'backlog',
            'priority': TaskPriority.MEDIUM,
            'due_date': str(timezone.now().date() + timedelta(days=5)),
            'estimated_hours': '4.0',
            'tags': 'core, backlog',
            'subtasks_json': json.dumps([{'title': 'Subtask 1', 'done': False}])
        }
        form = TaskForm(data=payload, workspace=self.workspace)
        self.assertTrue(form.is_valid(), f"Form errors: {form.errors}")
        self.assertEqual(form.cleaned_data['sprint'], 'Backlog')
        self.assertIsNone(form.cleaned_data['sprint_ref'])

    def test_task_form_sprint_ref_active_sprint_accepted(self):
        """Verify choosing an active sprint UUID maps to Sprint instance and sprint name."""
        payload = {
            'title': 'Active Sprint Task',
            'description': 'A task in sprint 1',
            'assignee': str(self.bob.id),
            'status': TaskStatus.IN_PROGRESS,
            'sprint_ref': str(self.sprint_1.id),
            'priority': TaskPriority.HIGH,
            'due_date': str(timezone.now().date() + timedelta(days=5)),
            'estimated_hours': '6.5',
            'tags': 'sprint, urgent',
            'subtasks_json': json.dumps([{'title': 'Sprint Subtask', 'done': False}])
        }
        form = TaskForm(data=payload, workspace=self.workspace)
        self.assertTrue(form.is_valid(), f"Form errors: {form.errors}")
        self.assertEqual(form.cleaned_data['sprint'], self.sprint_1.name)
        self.assertEqual(form.cleaned_data['sprint_ref'], self.sprint_1)

    def test_task_form_negative_estimated_hours_rejected(self):
        """Verify negative estimated_hours values are rejected."""
        payload = {
            'title': 'Negative Hours Task',
            'description': 'Testing negative hours',
            'assignee': str(self.bob.id),
            'status': TaskStatus.TODO,
            'sprint_ref': 'backlog',
            'priority': TaskPriority.LOW,
            'due_date': str(timezone.now().date() + timedelta(days=3)),
            'estimated_hours': '-2.5',
            'tags': 'bug',
            'subtasks_json': json.dumps([{'title': 'Valid Subtask', 'done': False}])
        }
        form = TaskForm(data=payload, workspace=self.workspace)
        self.assertFalse(form.is_valid())
        self.assertIn('estimated_hours', form.errors)

    def test_task_form_subtasks_validation_empty_or_whitespace_rejected(self):
        """Owner-approved policy: subtasks are optional; whitespace-only subtask entries are ignored cleanly."""
        payload = {
            'title': 'Optional Subtask Task',
            'description': 'Testing optional subtasks',
            'assignee': str(self.bob.id),
            'status': TaskStatus.TODO,
            'sprint_ref': 'backlog',
            'priority': TaskPriority.LOW,
            'due_date': str(timezone.now().date() + timedelta(days=3)),
            'estimated_hours': '2.0',
            'tags': 'subtasks',
            'subtasks_json': json.dumps([{'title': '   ', 'done': False}])
        }
        form = TaskForm(data=payload, workspace=self.workspace)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsInstance(json.loads(form.cleaned_data.get('subtasks_json', '[]')), list)

    def test_task_form_assignee_must_be_workspace_member(self):
        """Verify non-workspace user cannot be set as assignee."""
        payload = {
            'title': 'Invalid Assignee Task',
            'description': 'Testing non-member assignee',
            'assignee': str(self.outsider.id),
            'status': TaskStatus.TODO,
            'sprint_ref': 'backlog',
            'priority': TaskPriority.LOW,
            'due_date': str(timezone.now().date() + timedelta(days=3)),
            'estimated_hours': '2.0',
            'tags': 'security',
            'subtasks_json': json.dumps([{'title': 'Valid Subtask', 'done': False}])
        }
        form = TaskForm(data=payload, workspace=self.workspace)
        self.assertFalse(form.is_valid())
        self.assertIn('assignee', form.errors)

    def test_task_create_view_validation_failure_preserves_input_and_subtasks(self):
        """Verify task_create_view on invalid POST preserves user input, assignee, and subtasks."""
        self.client.login(email="alice.refine@aetherspace.dev", password=self.password)
        create_url = reverse('tasks:task_create', kwargs={'slug': self.workspace.slug})
        submitted_subtasks = json.dumps([
            {'title': 'Preserved Subtask 1', 'done': True},
            {'title': 'Preserved Subtask 2', 'done': False}
        ])

        initial_count = Task.objects.filter(workspace=self.workspace).count()
        resp = self.client.post(create_url, {
            'title': '',  # missing required title
            'description': 'Detailed specifications that should not be wiped.',
            'assignee': str(self.bob.id),
            'status': TaskStatus.IN_PROGRESS,
            'sprint_ref': 'backlog',
            'priority': TaskPriority.URGENT,
            'due_date': str(timezone.now().date() + timedelta(days=10)),
            'estimated_hours': '12.0',
            'tags': 'preserved, critical',
            'subtasks_json': submitted_subtasks
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Task.objects.filter(workspace=self.workspace).count(), initial_count)

        form = resp.context['form']
        self.assertIn('title', form.errors)
        self.assertEqual(form['description'].value(), 'Detailed specifications that should not be wiped.')
        self.assertEqual(form['tags'].value(), 'preserved, critical')
        self.assertEqual(resp.context['assignee_user'], self.bob)
        self.assertEqual(resp.context['existing_subtasks_json'], submitted_subtasks)

    def test_task_edit_view_validation_failure_preserves_input(self):
        """Verify task_edit_view on invalid POST preserves user input and does not alter DB record."""
        self.client.login(email="alice.refine@aetherspace.dev", password=self.password)
        edit_url = reverse('tasks:task_edit', kwargs={'slug': self.workspace.slug, 'task_code': self.task.task_code})
        submitted_subtasks = json.dumps([{'title': 'Edited Subtask', 'done': False}])

        resp = self.client.post(edit_url, {
            'title': '',  # blank title fails
            'description': 'Newly typed description that must be preserved.',
            'assignee': str(self.alice.id),
            'status': TaskStatus.DONE,
            'sprint_ref': 'backlog',
            'priority': TaskPriority.LOW,
            'due_date': str(timezone.now().date() + timedelta(days=1)),
            'estimated_hours': '1.0',
            'tags': 'edit-preserve',
            'subtasks_json': submitted_subtasks
        })
        self.assertEqual(resp.status_code, 200)

        self.task.refresh_from_db()
        self.assertNotEqual(self.task.title, '')
        self.assertEqual(self.task.title, "Refinement Base Task")

        form = resp.context['form']
        self.assertIn('title', form.errors)
        self.assertEqual(form['description'].value(), 'Newly typed description that must be preserved.')
        self.assertEqual(resp.context['assignee_user'], self.alice)
        self.assertEqual(resp.context['existing_subtasks_json'], submitted_subtasks)

    def test_code_review_form_all_required_fields_validation(self):
        """Verify all fields on CodeReviewRequestForm are required and auto-populated display fields."""
        form = CodeReviewRequestForm(task=self.task, requester=self.alice, workspace=self.workspace)
        self.assertEqual(form.fields['task_code_display'].initial, self.task.display_code)
        self.assertEqual(form.fields['task_title_display'].initial, self.task.title)
        self.assertEqual(form.fields['title'].initial, f"Code Review: {self.task.title}")

        # Empty submit
        invalid_form = CodeReviewRequestForm(
            data={},
            task=self.task,
            requester=self.alice,
            workspace=self.workspace
        )
        self.assertFalse(invalid_form.is_valid())
        for field in ['title', 'github_pr_url', 'reviewer', 'description']:
            self.assertIn(field, invalid_form.errors, f"Expected '{field}' in CodeReviewRequestForm errors")

    def test_code_review_form_github_pr_url_validation(self):
        """Verify valid and invalid GitHub PR URLs in CodeReviewRequestForm."""
        invalid_urls = [
            'not-a-url',
            'ftp://github.com/org/repo/pull/1',
            'https://gitlab.com/org/repo/-/merge_requests/1',
            'https://github.com/org/repo/issues/42'
        ]
        for url in invalid_urls:
            form = CodeReviewRequestForm(
                data={
                    'title': 'PR Review',
                    'github_pr_url': url,
                    'reviewer': str(self.bob.id),
                    'description': 'Valid notes'
                },
                task=self.task,
                requester=self.alice,
                workspace=self.workspace
            )
            self.assertFalse(form.is_valid(), f"Expected url '{url}' to be rejected")
            self.assertIn('github_pr_url', form.errors)

        valid_url = "https://github.com/aetherspace/aetherspace/pull/42"
        valid_form = CodeReviewRequestForm(
            data={
                'title': 'PR Review',
                'github_pr_url': valid_url,
                'reviewer': str(self.bob.id),
                'description': 'Valid notes'
            },
            task=self.task,
            requester=self.alice,
            workspace=self.workspace
        )
        self.assertTrue(valid_form.is_valid(), f"Form errors: {valid_form.errors}")

    def test_code_review_form_duplicate_active_pr_url_rejected(self):
        """Verify duplicate active code review requests on the same PR URL are rejected."""
        pr_url = "https://github.com/aetherspace/aetherspace/pull/88"
        create_code_review_request(
            task=self.task,
            requester=self.alice,
            title="Initial PR",
            github_pr_url=pr_url,
            reviewer=self.bob,
            description="First review notes"
        )

        dup_form = CodeReviewRequestForm(
            data={
                'title': 'Duplicate PR',
                'github_pr_url': pr_url,
                'reviewer': str(self.bob.id),
                'description': 'Second review notes'
            },
            task=self.task,
            requester=self.alice,
            workspace=self.workspace
        )
        self.assertFalse(dup_form.is_valid())
        self.assertIn('github_pr_url', dup_form.errors)

    def test_code_review_form_reviewer_eligibility_and_isolation(self):
        """Verify non-workspace member is rejected as reviewer."""
        form = CodeReviewRequestForm(
            data={
                'title': 'Review for outsider',
                'github_pr_url': 'https://github.com/aetherspace/aetherspace/pull/99',
                'reviewer': str(self.outsider.id),
                'description': 'Review instructions'
            },
            task=self.task,
            requester=self.alice,
            workspace=self.workspace
        )
        self.assertFalse(form.is_valid())
        self.assertIn('reviewer', form.errors)

    def test_code_review_create_view_validation_failure_preserves_modal_and_data(self):
        """Verify code_review_create_view on failure re-renders task_detail with modal open and preserved input."""
        self.client.login(email="alice.refine@aetherspace.dev", password=self.password)
        create_url = reverse('tasks:code_review_create', kwargs={'slug': self.workspace.slug, 'task_code': self.task.task_code})

        initial_count = CodeReviewRequest.objects.filter(task=self.task).count()
        resp = self.client.post(create_url, {
            'title': 'Preserved Review Title',
            'github_pr_url': 'invalid-not-github-pr',
            'reviewer': str(self.bob.id),
            'description': 'Important reviewer instructions to preserve.'
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(CodeReviewRequest.objects.filter(task=self.task).count(), initial_count)

        self.assertTrue(resp.context.get('show_cr_modal_initial'))
        cr_form = resp.context.get('code_review_form')
        self.assertIsNotNone(cr_form)
        self.assertIn('github_pr_url', cr_form.errors)
        self.assertEqual(cr_form['title'].value(), 'Preserved Review Title')
        self.assertEqual(cr_form['description'].value(), 'Important reviewer instructions to preserve.')
        self.assertEqual(resp.context.get('cr_reviewer_user'), self.bob)


class SprintPlanningImplementationVerificationTests(TestCase):
    def setUp(self):
        from bugs.models import Bug, BugActivity, BugStatus, BugPriority, BugSeverity
        self.password = "AetherSecret123!"
        self.admin = User.objects.create_user(
            email="admin.impl@aetherspace.dev",
            password=self.password,
            full_name="Admin Implementation"
        )
        self.contrib = User.objects.create_user(
            email="contrib.impl@aetherspace.dev",
            password=self.password,
            full_name="Contrib Implementation"
        )
        self.workspace = Workspace.objects.create(
            name="Agile Sprint Workspace",
            slug="agile-sprint-ws",
            owner=self.admin
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.admin,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.contrib,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE
        )
        self.sprint = Sprint.objects.create(
            workspace=self.workspace,
            name="Sprint 04 - Production Readiness",
            status=SprintStatus.ACTIVE,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timedelta(days=14),
            created_by=self.admin
        )

    def test_option_b_bug_backlog_inclusion_and_sprint_01_exclusion(self):
        """Bugs with sprint='Backlog' or blank appear in backlog; 'Sprint 01' bugs are strictly excluded."""
        from bugs.models import Bug
        bug_backlog = Bug.objects.create(
            workspace=self.workspace,
            bug_code="B-100001",
            title="Backlog Bug Explicit",
            sprint="Backlog"
        )
        bug_blank = Bug.objects.create(
            workspace=self.workspace,
            bug_code="B-100002",
            title="Backlog Bug Blank",
            sprint=""
        )
        bug_sprint1 = Bug.objects.create(
            workspace=self.workspace,
            bug_code="B-100003",
            title="Legacy Sprint 1 Bug",
            sprint="Sprint 01"
        )

        self.client.login(email="admin.impl@aetherspace.dev", password=self.password)
        resp = self.client.get(reverse('tasks:sprint_planning', kwargs={'slug': self.workspace.slug}))
        self.assertEqual(resp.status_code, 200)

        backlog_bugs = resp.context['backlog_bugs']
        backlog_bug_codes = [b.bug_code for b in backlog_bugs]
        self.assertIn("B-100001", backlog_bug_codes)
        self.assertIn("B-100002", backlog_bug_codes)
        self.assertNotIn("B-100003", backlog_bug_codes)

    def test_option_a_effort_summaries(self):
        """Truthful effort calculations: committed, completed, remaining, unestimated count."""
        t1 = create_task(self.workspace, self.admin, "Task 1", status=TaskStatus.DONE, sprint=self.sprint.name, sprint_ref=self.sprint, estimated_hours=4.0)
        t2 = create_task(self.workspace, self.admin, "Task 2", status=TaskStatus.IN_PROGRESS, sprint=self.sprint.name, sprint_ref=self.sprint, estimated_hours=6.5)
        t3 = create_task(self.workspace, self.admin, "Task 3 Unestimated", status=TaskStatus.TODO, sprint=self.sprint.name, sprint_ref=self.sprint, estimated_hours=None)

        self.client.login(email="admin.impl@aetherspace.dev", password=self.password)
        resp = self.client.get(reverse('tasks:sprint_planning', kwargs={'slug': self.workspace.slug}) + f"?sprint={self.sprint.id}")
        self.assertEqual(resp.status_code, 200)

        self.assertEqual(resp.context['committed_hours'], 10.5)
        self.assertEqual(resp.context['completed_hours'], 4.0)
        self.assertEqual(resp.context['remaining_hours'], 6.5)
        self.assertEqual(resp.context['unestimated_task_count'], 1)
        self.assertEqual(resp.context['total_task_count'], 3)
        self.assertEqual(resp.context['completed_task_count'], 1)

    def test_sprint_move_server_side_authorization_contributor_rejected(self):
        """Contributors cannot move tasks or bugs between backlog and sprint (returns 403)."""
        t = create_task(self.workspace, self.admin, "Task Backlog", status=TaskStatus.TODO, sprint="Backlog", sprint_ref=None)
        self.client.login(email="contrib.impl@aetherspace.dev", password=self.password)
        move_url = reverse('tasks:sprint_move_task', kwargs={'slug': self.workspace.slug})

        # AJAX request
        resp = self.client.post(move_url, {'task_id': str(t.id), 'target_sprint_id': str(self.sprint.id)}, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(resp.status_code, 403)

    def test_sprint_move_task_records_task_activity(self):
        """Moving task to sprint and returning to backlog creates TaskActivity records."""
        t = create_task(self.workspace, self.admin, "Task Moving", status=TaskStatus.TODO, sprint="Backlog", sprint_ref=None)
        self.client.login(email="admin.impl@aetherspace.dev", password=self.password)
        move_url = reverse('tasks:sprint_move_task', kwargs={'slug': self.workspace.slug})

        # Move to sprint
        resp = self.client.post(move_url, {'task_id': str(t.id), 'target_sprint_id': str(self.sprint.id)})
        self.assertEqual(resp.status_code, 302)
        t.refresh_from_db()
        self.assertEqual(t.sprint_ref, self.sprint)
        self.assertEqual(t.sprint, self.sprint.name)

        act = TaskActivity.objects.filter(task=t, action=TaskActivity.Action.UPDATED).order_by('-created_at').first()
        self.assertIsNotNone(act)
        self.assertEqual(act.actor, self.admin)
        self.assertEqual(act.new_value, self.sprint.name)

        # Move back to backlog
        resp2 = self.client.post(move_url, {'task_id': str(t.id), 'target_sprint_id': 'backlog'})
        self.assertEqual(resp2.status_code, 302)
        t.refresh_from_db()
        self.assertIsNone(t.sprint_ref)
        self.assertEqual(t.sprint, 'Backlog')

        act2 = TaskActivity.objects.filter(task=t, action=TaskActivity.Action.UPDATED).order_by('-created_at').first()
        self.assertEqual(act2.new_value, 'Backlog')

    def test_sprint_move_bug_option_b_and_activity(self):
        """Moving bug to sprint updates sprint text and records BugActivity."""
        from bugs.models import Bug, BugActivity
        bug = Bug.objects.create(
            workspace=self.workspace,
            bug_code="B-100099",
            title="Bug to Move",
            sprint="Backlog"
        )
        self.client.login(email="admin.impl@aetherspace.dev", password=self.password)
        move_url = reverse('tasks:sprint_move_task', kwargs={'slug': self.workspace.slug})

        # Move bug to sprint
        resp = self.client.post(move_url, {'bug_id': str(bug.id), 'target_sprint_id': str(self.sprint.id)})
        self.assertEqual(resp.status_code, 302)
        bug.refresh_from_db()
        self.assertEqual(bug.sprint, self.sprint.name)

        bug_act = BugActivity.objects.filter(bug=bug, action=BugActivity.Action.UPDATED).first()
        self.assertIsNotNone(bug_act)
        self.assertEqual(bug_act.actor, self.admin)
        self.assertEqual(bug_act.new_value, self.sprint.name)

        # Move bug back to backlog
        resp2 = self.client.post(move_url, {'bug_id': str(bug.id), 'target_sprint_id': 'backlog'})
        self.assertEqual(resp2.status_code, 302)
        bug.refresh_from_db()
        self.assertEqual(bug.sprint, 'Backlog')

    def test_done_tasks_cannot_be_moved_back_to_backlog(self):
        """Tasks with status=DONE cannot be returned to Product Backlog."""
        t_done = create_task(self.workspace, self.admin, "Completed Task", status=TaskStatus.DONE, sprint=self.sprint.name, sprint_ref=self.sprint)
        self.client.login(email="admin.impl@aetherspace.dev", password=self.password)
        move_url = reverse('tasks:sprint_move_task', kwargs={'slug': self.workspace.slug})

        resp = self.client.post(move_url, {'task_id': str(t_done.id), 'target_sprint_id': 'backlog'})
        self.assertEqual(resp.status_code, 302)
        t_done.refresh_from_db()
        self.assertEqual(t_done.sprint_ref, self.sprint)

    def test_assignee_initials_rendering_and_no_question_marks(self):
        """Assigned items calculate real initials (e.g. 'AI'); unassigned items render clean state without '??"."""
        t_assigned = create_task(self.workspace, self.admin, "Assigned Task", status=TaskStatus.TODO, sprint=self.sprint.name, sprint_ref=self.sprint, assignee=self.admin)
        t_unassigned = create_task(self.workspace, self.admin, "Unassigned Task", status=TaskStatus.TODO, sprint=self.sprint.name, sprint_ref=self.sprint, assignee=None)

        self.client.login(email="admin.impl@aetherspace.dev", password=self.password)
        resp = self.client.get(reverse('tasks:sprint_planning', kwargs={'slug': self.workspace.slug}) + f"?sprint={self.sprint.id}")
        self.assertEqual(resp.status_code, 200)

        # Check that assigned task has computed initials 'AI'
        sprint_tasks = resp.context['sprint_tasks']
        assigned_in_ctx = next(t for t in sprint_tasks if t.id == t_assigned.id)
        self.assertEqual(assigned_in_ctx.assignee_initials, "AI")

        # Check rendered HTML
        content = resp.content.decode('utf-8')
        self.assertIn("AI", content)
        self.assertNotIn("??", content)
        self.assertIn("Unassigned", content)

    def test_sprint_create_and_edit_date_validation_and_redirects(self):
        """Sprint create/edit validates dates and preserves sprint query parameters."""
        self.client.login(email="admin.impl@aetherspace.dev", password=self.password)
        create_url = reverse('tasks:sprint_create', kwargs={'slug': self.workspace.slug})

        # 1. Invalid dates: end_date earlier than start_date
        now = timezone.now().date()
        resp_invalid = self.client.post(create_url, {
            'name': 'Invalid Date Sprint',
            'goal': 'Testing dates',
            'start_date': str(now),
            'end_date': str(now - timedelta(days=5))
        })
        self.assertEqual(resp_invalid.status_code, 302)
        self.assertFalse(Sprint.objects.filter(name='Invalid Date Sprint').exists())

        # 2. Valid create: redirects with ?sprint=<new_sprint_id>
        resp_valid = self.client.post(create_url, {
            'name': 'Sprint 05 Valid',
            'goal': 'Valid cycle',
            'start_date': str(now),
            'end_date': str(now + timedelta(days=14))
        })
        self.assertEqual(resp_valid.status_code, 302)
        new_sprint = Sprint.objects.get(name='Sprint 05 Valid')
        self.assertIn(f"?sprint={new_sprint.id}", resp_valid.url)

        # 3. Edit sprint preserves ?sprint=<sprint_id>
        edit_url = reverse('tasks:sprint_edit', kwargs={'slug': self.workspace.slug, 'sprint_id': new_sprint.id})
        resp_edit = self.client.post(edit_url, {
            'name': 'Sprint 05 Renamed',
            'goal': 'Updated goal',
            'start_date': str(now),
            'end_date': str(now + timedelta(days=21))
        })
        self.assertEqual(resp_edit.status_code, 302)
        self.assertIn(f"?sprint={new_sprint.id}", resp_edit.url)
        new_sprint.refresh_from_db()
        self.assertEqual(new_sprint.name, 'Sprint 05 Renamed')

        # 4. Move to backlog with current_sprint_id preserves ?sprint=<current_sprint_id>
        t = create_task(self.workspace, self.admin, "Task in Sprint 5", status=TaskStatus.TODO, sprint=new_sprint.name, sprint_ref=new_sprint)
        move_url = reverse('tasks:sprint_move_task', kwargs={'slug': self.workspace.slug})
        resp_move = self.client.post(move_url, {
            'task_id': str(t.id),
            'target_sprint_id': 'backlog',
            'current_sprint_id': str(new_sprint.id)
        })
        self.assertEqual(resp_move.status_code, 302)
        self.assertIn(f"?sprint={new_sprint.id}", resp_move.url)


class SprintPlanningEmergencyFixTests(TestCase):
    def setUp(self):
        from bugs.models import Bug, BugStatus, BugPriority
        self.password = "AetherSecret123!"
        self.admin = User.objects.create_user(
            email="admin.emergency@aetherspace.dev",
            password=self.password,
            full_name="Emergency Admin"
        )
        self.workspace = Workspace.objects.create(
            name="Emergency Sprint Workspace",
            slug="emergency-sprint-ws",
            owner=self.admin
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.admin,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )
        self.active_sprint = Sprint.objects.create(
            workspace=self.workspace,
            name="Sprint Active 01",
            status=SprintStatus.ACTIVE,
            start_date=timezone.now().date(),
            end_date=timezone.now().date() + timedelta(days=14),
            created_by=self.admin
        )
        self.client.login(email=self.admin.email, password=self.password)

    def test_move_task_from_active_sprint_to_backlog_shows_in_backlog(self):
        """Moving task from active sprint to backlog sets status=TODO and displays in backlog list."""
        task = create_task(
            self.workspace,
            self.admin,
            "Critical Sprint Task",
            status=TaskStatus.IN_PROGRESS,
            sprint=self.active_sprint.name,
            sprint_ref=self.active_sprint
        )

        move_url = reverse('tasks:sprint_move_task', kwargs={'slug': self.workspace.slug})
        resp = self.client.post(move_url, {
            'task_id': str(task.id),
            'target_sprint_id': 'backlog',
            'current_sprint_id': str(self.active_sprint.id)
        })
        self.assertEqual(resp.status_code, 302)

        task.refresh_from_db()
        self.assertIsNone(task.sprint_ref)
        self.assertEqual(task.sprint, 'Backlog')

        # Check sprint planning page renders the task in backlog_tasks
        plan_url = reverse('tasks:sprint_planning', kwargs={'slug': self.workspace.slug}) + f"?sprint={self.active_sprint.id}"
        plan_resp = self.client.get(plan_url)
        self.assertEqual(plan_resp.status_code, 200)

        backlog_tasks = plan_resp.context['backlog_tasks']
        self.assertTrue(any(t.id == task.id for t in backlog_tasks))
        self.assertContains(plan_resp, f"#{task.task_code}")
        self.assertContains(plan_resp, "Critical Sprint Task")

    def test_move_task_by_task_code_to_backlog(self):
        """Moving a task using task_code instead of UUID works gracefully."""
        task = create_task(
            self.workspace,
            self.admin,
            "Task by Code",
            status=TaskStatus.TODO,
            sprint=self.active_sprint.name,
            sprint_ref=self.active_sprint
        )

        move_url = reverse('tasks:sprint_move_task', kwargs={'slug': self.workspace.slug})
        resp = self.client.post(move_url, {
            'task_id': task.task_code,
            'target_sprint_id': 'backlog'
        })
        self.assertEqual(resp.status_code, 302)
        task.refresh_from_db()
        self.assertIsNone(task.sprint_ref)
        self.assertEqual(task.sprint, 'Backlog')

    def test_backlog_search_all_code_formats_and_title(self):
        """Search correctly matches numeric codes, prefixed codes (#, T-), bug codes (B-), and titles."""
        from bugs.models import Bug
        t1 = create_task(self.workspace, self.admin, "Alpha Pipeline Architecture", status=TaskStatus.TODO)
        t1.sprint_ref = None
        t1.sprint = 'Backlog'
        t1.save()

        b1 = Bug.objects.create(
            workspace=self.workspace,
            bug_code="B-771122",
            title="Database Connection Pool Exhaustion",
            sprint="Backlog"
        )

        plan_url = reverse('tasks:sprint_planning', kwargs={'slug': self.workspace.slug})

        # 1. Search with exact task_code
        r1 = self.client.get(f"{plan_url}?q={t1.task_code}")
        self.assertIn(t1, r1.context['backlog_tasks'])

        # 2. Search with # prefix
        r2 = self.client.get(f"{plan_url}?q=%23{t1.task_code}")
        self.assertIn(t1, r2.context['backlog_tasks'])

        # 3. Search with T- prefix
        r3 = self.client.get(f"{plan_url}?q=T-{t1.task_code}")
        self.assertIn(t1, r3.context['backlog_tasks'])

        # 4. Search with lowercase t- prefix
        r4 = self.client.get(f"{plan_url}?q=t-{t1.task_code}")
        self.assertIn(t1, r4.context['backlog_tasks'])

        # 5. Search with title keyword
        r5 = self.client.get(f"{plan_url}?q=Pipeline")
        self.assertIn(t1, r5.context['backlog_tasks'])

        # 6. Bug search with full code
        r6 = self.client.get(f"{plan_url}?q=B-771122")
        self.assertIn(b1, r6.context['backlog_bugs'])

        # 7. Bug search with numeric only
        r7 = self.client.get(f"{plan_url}?q=771122")
        self.assertIn(b1, r7.context['backlog_bugs'])

    def test_sprint_planning_template_renders_clean_script_and_controls(self):
        """Template renders safe JSON script tag, Alpine controller, Search button, and controls."""
        plan_url = reverse('tasks:sprint_planning', kwargs={'slug': self.workspace.slug})
        resp = self.client.get(plan_url)
        self.assertEqual(resp.status_code, 200)

        html = resp.content.decode('utf-8')
        # Check safe script tag for members data
        self.assertIn('id="sprint-members-data"', html)
        self.assertIn('type="application/json"', html)

        # Check clean x-data call without broken quotes
        self.assertIn('x-data="sprintPlanningPage(', html)
        self.assertNotIn('membersData: {', html)

        # Check action buttons and methods
        self.assertIn('openCreateSprintModal()', html)
        self.assertIn('openAddFromBacklogModal()', html)
        self.assertIn('Create Sprint', html)
        self.assertIn('Add from Backlog', html)

        # Check search button
        self.assertIn('type="submit"', html)
        self.assertIn('Search', html)









