import re
from datetime import date
from unittest.mock import patch
from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied

from workspaces.models import (
    Workspace, WorkspaceMembership, WorkspaceRole, MembershipStatus, WorkspaceModule
)
from tasks.models import Task, TaskStatus
from .models import (
    Bug, BugActivity, BugComment, BugStatus, BugPriority,
    BugSeverity, BugEnvironment
)
from .services import generate_unique_bug_code, create_bug, update_bug, change_bug_status
from .forms import BugForm

User = get_user_model()


class BugTrackingTests(TestCase):
    """
    Comprehensive test suite covering Phase 6 Bug Tracking module:
    - B-###### 6-digit ID generation & collision safety
    - Bug creation, editing, status transitions
    - Granular activity audit logging
    - Multi-tenant workspace isolation
    - Strict RBAC deletion permissions
    - Filtering & search
    - Comments discussion
    - My Bugs cross-workspace view
    - Bug Dashboard metrics
    """

    def setUp(self):
        self.client = Client()

        # Admin user
        self.admin_user = User.objects.create_user(
            email='admin@aetherspace.dev',
            password='AdminPassword123!',
            full_name='Admin User'
        )

        # Manager user
        self.manager_user = User.objects.create_user(
            email='manager@aetherspace.dev',
            password='ManagerPassword123!',
            full_name='Manager User'
        )

        # Contributor user
        self.contributor_user = User.objects.create_user(
            email='contributor@aetherspace.dev',
            password='ContributorPassword123!',
            full_name='Contributor User'
        )

        # Outsider user (belongs to no workspace)
        self.outsider_user = User.objects.create_user(
            email='outsider@aetherspace.dev',
            password='OutsiderPassword123!',
            full_name='Outsider User'
        )

        # Workspace 1
        self.workspace1 = Workspace.objects.create(
            name='Alpha Project',
            slug='alpha-project',
            owner=self.admin_user
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace1,
            user=self.admin_user,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace1,
            user=self.manager_user,
            role=WorkspaceRole.MANAGER,
            status=MembershipStatus.ACTIVE
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace1,
            user=self.contributor_user,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE
        )

        # Workspace 2 (for isolation testing)
        self.workspace2 = Workspace.objects.create(
            name='Beta Project',
            slug='beta-project',
            owner=self.admin_user
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace2,
            user=self.admin_user,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )

        # Workspace 1 Modules
        self.module_auth = WorkspaceModule.objects.create(
            workspace=self.workspace1,
            name='Authentication',
            description='User login, registration, sessions'
        )
        self.module_files = WorkspaceModule.objects.create(
            workspace=self.workspace1,
            name='Files',
            description='Storage and media assets'
        )
        self.module_ui = WorkspaceModule.objects.create(
            workspace=self.workspace1,
            name='UI/UX',
            description='Design and responsiveness'
        )
        self.module_settings = WorkspaceModule.objects.create(
            workspace=self.workspace1,
            name='Settings',
            description='Project configurations'
        )

        # Workspace 2 Module
        self.module_w2 = WorkspaceModule.objects.create(
            workspace=self.workspace2,
            name='Billing',
            description='Invoicing and payment processing'
        )

    # 1. Bug ID Format & Collision Safety
    def test_bug_id_format(self):
        code = generate_unique_bug_code()
        self.assertTrue(re.match(r'^B-[0-9]{6}$', code), f"Invalid format: {code}")

    def test_bug_id_collision_safety(self):
        # Create an existing bug with known code 'B-123456'
        Bug.objects.create(
            workspace=self.workspace1,
            reporter=self.admin_user,
            title='Collision Seed Defect',
            bug_code='B-123456'
        )

        # Mock secrets.randbelow so it first returns 23456 (generating 'B-123456' which exists)
        # then returns 23457 (generating 'B-123457' which does NOT exist)
        with patch('secrets.randbelow') as mock_rand:
            mock_rand.side_effect = [23456, 23457]
            generated_code = generate_unique_bug_code()
            # Must detect collision with existing bug, skip it, and return the next unique candidate
            self.assertEqual(generated_code, 'B-123457')
            self.assertEqual(mock_rand.call_count, 2)

    # 2. Service Creation & Activity Log
    def test_create_bug_service(self):
        bug = create_bug(
            workspace=self.workspace1,
            reporter=self.admin_user,
            title='Staging 500 error on checkout',
            description='Server throws 500 error during checkout payment.',
            steps_to_reproduce='1. Add item\n2. Click Checkout',
            expected_result='Order confirmed',
            actual_result='500 Server Error',
            status=BugStatus.OPEN,
            priority=BugPriority.CRITICAL,
            severity=BugSeverity.SEV1,
            module=self.module_auth,
            assignee=self.contributor_user
        )

        self.assertTrue(re.match(r'^B-[0-9]{6}$', bug.bug_code))
        self.assertEqual(bug.status, BugStatus.OPEN)
        self.assertEqual(bug.priority, BugPriority.CRITICAL)
        self.assertEqual(bug.severity, BugSeverity.SEV1)
        self.assertEqual(bug.module, self.module_auth)
        self.assertEqual(bug.assignee, self.contributor_user)

        # Verify initial activities
        activities = bug.activities.all()
        self.assertTrue(activities.filter(action=BugActivity.Action.CREATED).exists())
        self.assertTrue(activities.filter(action=BugActivity.Action.ASSIGNED).exists())

    # 3. Update Bug & Granular Audit Log
    def test_update_bug_service(self):
        bug = create_bug(
            workspace=self.workspace1,
            reporter=self.admin_user,
            title='Initial Title',
            status=BugStatus.OPEN,
            priority=BugPriority.MEDIUM
        )

        update_bug(
            bug=bug,
            actor=self.manager_user,
            title='Updated Title',
            status=BugStatus.IN_PROGRESS,
            priority=BugPriority.HIGH,
            assignee=self.contributor_user
        )

        bug.refresh_from_db()
        self.assertEqual(bug.title, 'Updated Title')
        self.assertEqual(bug.status, BugStatus.IN_PROGRESS)
        self.assertEqual(bug.priority, BugPriority.HIGH)
        self.assertEqual(bug.assignee, self.contributor_user)

        # Verify activity logs
        self.assertTrue(bug.activities.filter(action=BugActivity.Action.STATUS_CHANGED).exists())
        self.assertTrue(bug.activities.filter(action=BugActivity.Action.PRIORITY_CHANGED).exists())
        self.assertTrue(bug.activities.filter(action=BugActivity.Action.ASSIGNED).exists())

    # 4. Status Transition
    def test_change_bug_status_service(self):
        bug = create_bug(
            workspace=self.workspace1,
            reporter=self.admin_user,
            title='Test status flow'
        )

        change_bug_status(bug, BugStatus.RESOLVED, self.manager_user)
        bug.refresh_from_db()
        self.assertEqual(bug.status, BugStatus.RESOLVED)

        status_activity = bug.activities.filter(action=BugActivity.Action.STATUS_CHANGED).first()
        self.assertIsNotNone(status_activity)
        self.assertIn('Resolved', status_activity.message)

    # 5. Authentication Enforcement
    def test_unauthenticated_access_redirects(self):
        # Accessing bug views without logging in must redirect to auth
        resp = self.client.get(reverse('bugs:bug_list', kwargs={'slug': self.workspace1.slug}))
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/auth/login/', resp.url)

        resp = self.client.get(reverse('bugs:my_bugs'))
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/auth/login/', resp.url)

    # 6. Workspace Isolation
    def test_workspace_isolation(self):
        # Bug belongs to Workspace 2
        bug_w2 = create_bug(
            workspace=self.workspace2,
            reporter=self.admin_user,
            title='Secret bug in Workspace 2'
        )

        # Contributor belongs only to Workspace 1
        self.client.force_login(self.contributor_user)

        # Cannot access Workspace 2 bug list (403 or redirect)
        resp = self.client.get(reverse('bugs:bug_list', kwargs={'slug': self.workspace2.slug}))
        self.assertEqual(resp.status_code, 403)

        # Cannot access Workspace 2 bug detail
        resp = self.client.get(reverse('bugs:bug_detail', kwargs={'slug': self.workspace2.slug, 'bug_code': bug_w2.bug_code}))
        self.assertEqual(resp.status_code, 403)

    # 7. Bug Creation View (POST)
    def test_bug_create_view(self):
        from tasks.models import Sprint, SprintStatus
        Sprint.objects.create(
            workspace=self.workspace1,
            name='Sprint 02',
            status=SprintStatus.ACTIVE,
            created_by=self.admin_user,
        )
        self.client.force_login(self.admin_user)
        url = reverse('bugs:bug_create', kwargs={'slug': self.workspace1.slug})

        post_data = {
            'title': 'Memory leak on file upload',
            'description': 'Repeated uploads cause container RAM spikes.',
            'steps_to_reproduce': '1. Upload 10 files\n2. Observe RAM',
            'expected_result': 'RAM reclaimed',
            'actual_result': 'OOM crash',
            'module': str(self.module_files.id),
            'priority': BugPriority.HIGH,
            'severity': BugSeverity.SEV2,
            'environment': BugEnvironment.STAGING,
            'status': BugStatus.OPEN,
            'sprint': 'Sprint 02',
            'labels': 'backend, memory',
        }

        resp = self.client.post(url, data=post_data)
        self.assertEqual(resp.status_code, 302)

        bug = Bug.objects.filter(workspace=self.workspace1, title='Memory leak on file upload').first()
        self.assertIsNotNone(bug)
        self.assertTrue(re.match(r'^B-[0-9]{6}$', bug.bug_code))
        self.assertEqual(bug.priority, BugPriority.HIGH)
        self.assertEqual(bug.module, self.module_files)

    # 8. RBAC Deletion Permissions
    def test_rbac_delete_permissions(self):
        bug = create_bug(
            workspace=self.workspace1,
            reporter=self.admin_user,
            title='Defect to test deletion'
        )
        delete_url = reverse('bugs:bug_delete', kwargs={'slug': self.workspace1.slug, 'bug_code': bug.bug_code})

        # Contributor attempts deletion -> 403 Forbidden
        self.client.force_login(self.contributor_user)
        resp = self.client.post(delete_url)
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(Bug.objects.filter(id=bug.id).exists())

        # Manager attempts deletion -> Allowed
        self.client.force_login(self.manager_user)
        resp = self.client.post(delete_url)
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(Bug.objects.filter(id=bug.id).exists())

    # 9. Filtering and Search
    def test_bug_filtering(self):
        self.client.force_login(self.admin_user)
        b1 = create_bug(
            workspace=self.workspace1,
            reporter=self.admin_user,
            title='UI alignment issue on navbar',
            status=BugStatus.OPEN,
            priority=BugPriority.LOW,
            module=self.module_ui
        )
        b2 = create_bug(
            workspace=self.workspace1,
            reporter=self.admin_user,
            title='Database connection pool timeout',
            status=BugStatus.RESOLVED,
            priority=BugPriority.CRITICAL,
            module=self.module_settings
        )

        list_url = reverse('bugs:bug_list', kwargs={'slug': self.workspace1.slug})

        # Filter by status=OPEN
        resp = self.client.get(list_url + '?status=OPEN')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, b1.bug_code)
        self.assertNotContains(resp, b2.bug_code)

        # Filter by priority=CRITICAL
        resp = self.client.get(list_url + '?priority=CRITICAL')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, b2.bug_code)
        self.assertNotContains(resp, b1.bug_code)

        # Filter by module name
        resp = self.client.get(list_url + f'?module={self.module_ui.name}')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, b1.bug_code)
        self.assertNotContains(resp, b2.bug_code)

        # Search query by text
        resp = self.client.get(list_url + '?q=alignment')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, b1.bug_code)
        self.assertNotContains(resp, b2.bug_code)

    # 10. Comments Thread
    def test_bug_comments(self):
        bug = create_bug(
            workspace=self.workspace1,
            reporter=self.admin_user,
            title='Bug for comment testing'
        )

        self.client.force_login(self.contributor_user)
        comment_url = reverse('bugs:bug_comment_add', kwargs={'slug': self.workspace1.slug, 'bug_code': bug.bug_code})

        resp = self.client.post(comment_url, {'content': 'I investigated the stack trace.'})
        self.assertEqual(resp.status_code, 302)

        comment = bug.comments.first()
        self.assertIsNotNone(comment)
        self.assertEqual(comment.author, self.contributor_user)
        self.assertEqual(comment.content, 'I investigated the stack trace.')

        # Activity was logged
        self.assertTrue(bug.activities.filter(action=BugActivity.Action.COMMENTED).exists())

        # Author can edit the comment
        edit_url = reverse('bugs:bug_comment_edit', kwargs={
            'slug': self.workspace1.slug,
            'bug_code': bug.bug_code,
            'comment_id': comment.id
        })
        edit_resp = self.client.post(edit_url, {'content': '**I Saw the Issues I will soon fixed as soon as possible **'})
        self.assertEqual(edit_resp.status_code, 302)
        comment.refresh_from_db()
        self.assertEqual(comment.content, '**I Saw the Issues I will soon fixed as soon as possible **')

        # Bug detail view renders the comment as strong tag without raw asterisks
        detail_url = reverse('bugs:bug_detail', kwargs={'slug': self.workspace1.slug, 'bug_code': bug.bug_code})
        detail_resp = self.client.get(detail_url + '?tab=comments')
        self.assertEqual(detail_resp.status_code, 200)
        self.assertContains(detail_resp, '<strong>I Saw the Issues I will soon fixed as soon as possible</strong>')

        # Another normal contributor cannot edit this comment
        other_user = User.objects.create_user(
            email='other_contrib@example.com',
            password='Password123!',
            full_name='Other Contributor'
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace1,
            user=other_user,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE
        )
        self.client.force_login(other_user)
        unauth_resp = self.client.post(edit_url, {'content': 'Malicious overwrite'})
        self.assertEqual(unauth_resp.status_code, 403)

    # 11. My Bugs View
    def test_my_bugs_view(self):
        self.client.force_login(self.contributor_user)

        b_assigned = create_bug(
            workspace=self.workspace1,
            reporter=self.admin_user,
            title='Assigned to contributor',
            assignee=self.contributor_user
        )
        b_reported = create_bug(
            workspace=self.workspace1,
            reporter=self.contributor_user,
            title='Reported by contributor',
            assignee=self.admin_user
        )

        my_bugs_url = reverse('bugs:my_bugs')

        # Assigned tab
        resp = self.client.get(my_bugs_url + '?tab=assigned')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, b_assigned.bug_code)
        self.assertNotContains(resp, b_reported.bug_code)

        # Reported tab
        from notifications.models import Notification
        Notification.objects.filter(recipient=self.contributor_user).delete()
        resp = self.client.get(my_bugs_url + '?tab=reported')
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, b_reported.bug_code)
        self.assertNotContains(resp, b_assigned.bug_code)

    # 12. Bug Dashboard View
    def test_bug_dashboard_view(self):
        self.client.force_login(self.admin_user)
        b = create_bug(
            workspace=self.workspace1,
            reporter=self.admin_user,
            title='Critical DB issue',
            status=BugStatus.OPEN,
            priority=BugPriority.CRITICAL
        )

        dash_url = reverse('bugs:bug_dashboard', kwargs={'slug': self.workspace1.slug})
        resp = self.client.get(dash_url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'Bug Dashboard')
        self.assertContains(resp, b.bug_code)
        self.assertEqual(resp.context['total_bugs'], 1)
        self.assertEqual(resp.context['open_count'], 1)

    # 13. Cross-Workspace Module Isolation & Validation
    def test_cross_workspace_module_validation(self):
        from django.core.exceptions import ValidationError
        # Attempt to attach workspace2's module to a bug in workspace1
        bug = Bug(
            workspace=self.workspace1,
            reporter=self.admin_user,
            title='Mismatched workspace bug',
            module=self.module_w2
        )
        with self.assertRaises(ValidationError):
            bug.full_clean()

    # 14. Workspace Module Management RBAC (Admin/Manager vs Contributor)
    def test_workspace_module_management_rbac(self):
        # Contributor cannot create a module
        self.client.force_login(self.contributor_user)
        create_url = reverse('workspaces:module_create', kwargs={'slug': self.workspace1.slug})
        resp = self.client.post(create_url, {'name': 'Analytics', 'description': 'Metrics subsystem'})
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(WorkspaceModule.objects.filter(workspace=self.workspace1, name='Analytics').exists())

        # Contributor cannot edit a module
        edit_url = reverse('workspaces:module_edit', kwargs={'slug': self.workspace1.slug, 'module_id': self.module_auth.id})
        resp = self.client.post(edit_url, {'name': 'Hacked Auth', 'description': 'Malicious update'})
        self.assertEqual(resp.status_code, 403)

        # Contributor cannot delete a module
        delete_url = reverse('workspaces:module_delete', kwargs={'slug': self.workspace1.slug, 'module_id': self.module_auth.id})
        resp = self.client.post(delete_url)
        self.assertEqual(resp.status_code, 403)
        self.assertTrue(WorkspaceModule.objects.filter(id=self.module_auth.id).exists())

        # Manager can create a module
        self.client.force_login(self.manager_user)
        resp = self.client.post(create_url, {'name': 'Analytics', 'description': 'Metrics subsystem', 'is_active': True})
        self.assertEqual(resp.status_code, 302)
        new_mod = WorkspaceModule.objects.filter(workspace=self.workspace1, name='Analytics').first()
        self.assertIsNotNone(new_mod)

        # Manager can edit a module
        edit_url = reverse('workspaces:module_edit', kwargs={'slug': self.workspace1.slug, 'module_id': new_mod.id})
        resp = self.client.post(edit_url, {'name': 'Advanced Analytics', 'description': 'Updated scope', 'is_active': True})
        self.assertEqual(resp.status_code, 302)
        new_mod.refresh_from_db()
        self.assertEqual(new_mod.name, 'Advanced Analytics')

        # Manager can delete a module
        delete_url = reverse('workspaces:module_delete', kwargs={'slug': self.workspace1.slug, 'module_id': new_mod.id})
        resp = self.client.post(delete_url)
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(WorkspaceModule.objects.filter(id=new_mod.id).exists())

    # 15. Workspace Module Deletion Safety (SET_NULL on bugs)
    def test_workspace_module_deletion_safety(self):
        # Create a module to delete
        temp_module = WorkspaceModule.objects.create(
            workspace=self.workspace1,
            name='Temporary Feature'
        )
        bug = create_bug(
            workspace=self.workspace1,
            reporter=self.admin_user,
            title='Bug in temporary feature',
            module=temp_module
        )
        self.assertEqual(bug.module, temp_module)

        # Delete module via manager
        self.client.force_login(self.manager_user)
        delete_url = reverse('workspaces:module_delete', kwargs={'slug': self.workspace1.slug, 'module_id': temp_module.id})
        resp = self.client.post(delete_url)
        self.assertEqual(resp.status_code, 302)

        # Module is deleted, but Bug still exists with module=None
        self.assertFalse(WorkspaceModule.objects.filter(id=temp_module.id).exists())
        bug.refresh_from_db()
        self.assertIsNone(bug.module)
        self.assertEqual(bug.title, 'Bug in temporary feature')

    # 16. Bug and Task Interlinking
    def test_bug_linked_task_creation_and_activity(self):
        task = Task.objects.create(
            workspace=self.workspace1,
            task_code='619347',
            title='Implement User Authentication Page',
            status=TaskStatus.IN_PROGRESS
        )

        bug = create_bug(
            workspace=self.workspace1,
            reporter=self.admin_user,
            title='Authentication token expiration fails',
            linked_task=task
        )

        self.assertEqual(bug.linked_task, task)
        # Check reverse relation on task
        self.assertIn(bug, task.bugs.all())

        # Check linked task activity was logged
        activity = bug.activities.filter(action=BugActivity.Action.UPDATED).first()
        self.assertIsNotNone(activity)
        self.assertIn('619347', activity.message)

    def test_bug_linked_task_cross_workspace_validation(self):
        from django.core.exceptions import ValidationError
        # Task in Workspace 2
        w2_task = Task.objects.create(
            workspace=self.workspace2,
            task_code='888999',
            title='Billing integration in W2'
        )

        # Attempt to link W2 task to a bug in W1
        bug = Bug(
            workspace=self.workspace1,
            reporter=self.admin_user,
            title='Mismatched workspace defect',
            linked_task=w2_task
        )
        with self.assertRaises(ValidationError):
            bug.full_clean()

    def test_bug_linked_task_views_integration(self):
        self.client.force_login(self.admin_user)
        task = Task.objects.create(
            workspace=self.workspace1,
            task_code='102938',
            title='Design Settings Modal'
        )

        # 1. Pre-population in bug create form
        create_url = reverse('bugs:bug_create', kwargs={'slug': self.workspace1.slug})
        resp = self.client.get(f"{create_url}?linked_task={task.id}")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, '102938')

        # 2. Submit bug with linked task
        post_data = {
            'title': 'Modal backdrop does not close',
            'description': 'Clicking outside does nothing',
            'priority': BugPriority.MEDIUM,
            'severity': BugSeverity.SEV3,
            'environment': BugEnvironment.DEVELOPMENT,
            'status': BugStatus.OPEN,
            'linked_task': str(task.id)
        }
        resp = self.client.post(create_url, data=post_data)
        self.assertEqual(resp.status_code, 302)

        created_bug = Bug.objects.filter(workspace=self.workspace1, title='Modal backdrop does not close').first()
        self.assertIsNotNone(created_bug)
        self.assertEqual(created_bug.linked_task, task)

        # 3. Bug detail view renders linked task
        detail_url = reverse('bugs:bug_detail', kwargs={'slug': self.workspace1.slug, 'bug_code': created_bug.bug_code})
        resp = self.client.get(detail_url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, task.task_code)
        self.assertContains(resp, task.title)

        # 4. Task detail view renders linked defect
        task_url = reverse('tasks:task_detail', kwargs={'slug': self.workspace1.slug, 'task_code': task.task_code})
        resp = self.client.get(task_url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, created_bug.bug_code)
        self.assertContains(resp, created_bug.title)


class BugMentionReDoSSecurityTests(TestCase):
    """
    Security regression tests for Batch 3 in bugs: ReDoS-hardened mention parsing in comments.
    Verifies @[Name](CID) and @CID parsing creates notifications without polynomial backtracking.
    """
    def setUp(self):
        self.client = Client()
        self.owner = User.objects.create_user(
            email="bug.mention.owner@aetherspace.dev",
            password="StrongPassword123!",
            full_name="Bug Owner",
            contributor_id="33333A",
            approval_status="APPROVED"
        )
        self.contributor = User.objects.create_user(
            email="bug.mention.dev@aetherspace.dev",
            password="StrongPassword123!",
            full_name="Bug Dev Member",
            contributor_id="44444B",
            approval_status="APPROVED"
        )
        self.workspace = Workspace.objects.create(
            name="Bug Mention Workspace",
            slug="bug-mention-ws",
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
        self.bug = create_bug(
            workspace=self.workspace,
            reporter=self.owner,
            title="Defect with mention support",
            description="Bug description",
            priority=BugPriority.HIGH,
            severity=BugSeverity.SEV2,
            environment=BugEnvironment.STAGING
        )
        self.client.force_login(self.owner)
        self.comment_url = reverse('bugs:bug_comment_add', kwargs={
            'slug': self.workspace.slug,
            'bug_code': self.bug.bug_code
        })

    def test_bug_comment_normal_and_display_mentions_create_notifications(self):
        from notifications.models import Notification
        # Comment with @[Bug Dev Member](44444B)
        self.client.post(self.comment_url, {'content': 'Please review @[Bug Dev Member](44444B)'})
        self.assertTrue(Notification.objects.filter(recipient=self.contributor).exists())

        # Comment with @44444B
        Notification.objects.all().delete()
        self.client.post(self.comment_url, {'content': 'Hey @44444B! Can you triage this?'})
        self.assertTrue(Notification.objects.filter(recipient=self.contributor).exists())

    def test_bug_comment_adversarial_redos_payload_completes_instantly(self):
        import time
        from notifications.models import Notification
        evil_comment = '@[' * 20000 + 'Normal bug comment text'
        start = time.perf_counter()
        resp = self.client.post(self.comment_url, {'content': evil_comment})
        elapsed = time.perf_counter() - start
        self.assertEqual(resp.status_code, 302)
        # Must execute in under 500ms
        self.assertLess(elapsed, 0.5, f"Bug comment parsing took too long: {elapsed:.3f}s")


class BugDashboardAndUIRemediationPhase3Tests(TestCase):
    """
    Phase 3 Remediation Regression Tests:
    1. Bug Dashboard donut chart: accurate server-side calculation for all 4 statuses
       and zero-data safety.
    2. Kanban board: non-misleading subtitle reflecting card-menu status changes.
    3. Bug Severity vs Priority: distinct visual badge styling for SEV1-SEV4.
    """

    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            email='remediation@aetherspace.dev',
            password='Password123!',
            full_name='Remediation Engineer'
        )
        self.workspace = Workspace.objects.create(
            name='Remediation Workspace',
            slug='remediation-ws',
            owner=self.user
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.user,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )
        self.client.force_login(self.user)

    def test_bug_dashboard_zero_bugs_safe_handling(self):
        url = reverse('bugs:bug_dashboard', kwargs={'slug': self.workspace.slug})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

        # Context asserts
        self.assertEqual(response.context['total_bugs'], 0)
        self.assertEqual(response.context['chart_segments'], [])
        for key in ['open', 'in_progress', 'resolved', 'closed']:
            self.assertEqual(response.context['status_breakdown'][key]['count'], 0)
            self.assertEqual(response.context['status_breakdown'][key]['pct'], 0.0)

        # HTML asserts: zero bugs rendered cleanly, no NaN% or template syntax error
        content = response.content.decode('utf-8')
        self.assertContains(response, '<span class="text-2xl font-black text-slate-900 dark:text-zinc-100 font-mono">0</span>', html=False)
        self.assertNotIn('NaN%', content)

    def test_bug_dashboard_all_four_statuses_donut_segments(self):
        # Create 1 Open, 1 In Progress, 1 Resolved, 1 Closed (25% each)
        create_bug(
            workspace=self.workspace,
            reporter=self.user,
            title="Open bug",
            priority=BugPriority.HIGH,
            severity=BugSeverity.SEV1,
            status=BugStatus.OPEN
        )
        create_bug(
            workspace=self.workspace,
            reporter=self.user,
            title="In progress bug",
            priority=BugPriority.MEDIUM,
            severity=BugSeverity.SEV2,
            status=BugStatus.IN_PROGRESS
        )
        create_bug(
            workspace=self.workspace,
            reporter=self.user,
            title="Resolved bug",
            priority=BugPriority.LOW,
            severity=BugSeverity.SEV3,
            status=BugStatus.RESOLVED
        )
        create_bug(
            workspace=self.workspace,
            reporter=self.user,
            title="Closed bug",
            priority=BugPriority.LOW,
            severity=BugSeverity.SEV4,
            status=BugStatus.CLOSED
        )

        url = reverse('bugs:bug_dashboard', kwargs={'slug': self.workspace.slug})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

        self.assertEqual(response.context['total_bugs'], 4)
        chart_segments = response.context['chart_segments']
        self.assertEqual(len(chart_segments), 4)

        expected_segments = [
            {'key': 'open', 'color': '#ef4444', 'dasharray': '25.00 100', 'dashoffset': '-0.00'},
            {'key': 'in_progress', 'color': '#3b82f6', 'dasharray': '25.00 100', 'dashoffset': '-25.00'},
            {'key': 'resolved', 'color': '#10b981', 'dasharray': '25.00 100', 'dashoffset': '-50.00'},
            {'key': 'closed', 'color': '#a855f7', 'dasharray': '25.00 100', 'dashoffset': '-75.00'},
        ]

        for actual, expected in zip(chart_segments, expected_segments):
            self.assertEqual(actual['key'], expected['key'])
            self.assertEqual(actual['color'], expected['color'])
            self.assertEqual(actual['dasharray'], expected['dasharray'])
            self.assertEqual(actual['dashoffset'], expected['dashoffset'])

        content = response.content.decode('utf-8')
        # Check rendered SVG circles
        self.assertIn('stroke="#ef4444"', content)
        self.assertIn('stroke="#3b82f6"', content)
        self.assertIn('stroke="#10b981"', content)
        self.assertIn('stroke="#a855f7"', content)
        self.assertIn('stroke-dasharray="25.00 100"', content)
        self.assertIn('stroke-dashoffset="-75.00"', content)
        # Verify no stroke-linecap="round" on chart circle segments causing overlap distortion
        circle_lines = [line for line in content.splitlines() if 'cx="18"' in line and 'r="15.915"' in line]
        for circle_line in circle_lines:
            self.assertNotIn('stroke-linecap="round"', circle_line)

    def test_kanban_board_subtitle_is_accurate(self):
        url = reverse('tasks:task_board', kwargs={'slug': self.workspace.slug})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode('utf-8')
        self.assertIn("Track workflow stages and update task status via the card menu.", content)
        self.assertNotIn("Drag and drop tasks to update status.", content)

    def test_bug_list_and_detail_severity_badges_distinction(self):
        bug1 = create_bug(
            workspace=self.workspace,
            reporter=self.user,
            title="Critical Sev1 Bug",
            priority=BugPriority.HIGH,
            severity=BugSeverity.SEV1,
            status=BugStatus.OPEN
        )
        bug4 = create_bug(
            workspace=self.workspace,
            reporter=self.user,
            title="Minor Sev4 Bug",
            priority=BugPriority.LOW,
            severity=BugSeverity.SEV4,
            status=BugStatus.OPEN
        )

        # 1. Bug list view
        list_url = reverse('bugs:bug_list', kwargs={'slug': self.workspace.slug})
        list_resp = self.client.get(list_url)
        self.assertEqual(list_resp.status_code, 200)
        list_content = list_resp.content.decode('utf-8')

        # Severity badges rendered with angular monospace styling
        self.assertIn("SEV-1", list_content)
        self.assertIn("border-red-500/30", list_content)
        self.assertIn("SEV-4", list_content)
        self.assertIn("border-slate-500/30", list_content)

        # 2. Bug detail view
        detail_url = reverse('bugs:bug_detail', kwargs={
            'slug': self.workspace.slug,
            'bug_code': bug1.bug_code
        })
        detail_resp = self.client.get(detail_url)
        self.assertEqual(detail_resp.status_code, 200)
        detail_content = detail_resp.content.decode('utf-8')

        # Distinct severity badge on detail page
        self.assertIn("border border-red-500/30", detail_content)
        self.assertIn("text-red-600 dark:text-red-400", detail_content)


class BugFormAndUIRefinementTests(TestCase):
    """
    Test suite for Phase 2 Bug Management refinements:
    - Underline widget styling and expected classes/attributes
    - Required field validation (severity, environment, title)
    - Rejection of whitespace-only reproduction steps
    - Successful valid bug submission
    - Selected-assignee preservation on invalid create and edit submissions
    - Server-side active workspace membership validation for submitted assignees
    - Inline field-error rendering in the template
    - Linked-task preselection and cross-workspace rejection
    - Task Hub defect attachment integration
    """

    def setUp(self):
        self.client = Client()
        self.admin_user = User.objects.create_user(
            email='admin_refine@aetherspace.dev',
            password='AdminPassword123!',
            full_name='Admin Refine User'
        )
        self.assignee_user = User.objects.create_user(
            email='assignee_refine@aetherspace.dev',
            password='AssigneePassword123!',
            full_name='Assignee Refine User'
        )
        self.outsider_user = User.objects.create_user(
            email='outsider_refine@aetherspace.dev',
            password='OutsiderPassword123!',
            full_name='Outsider User'
        )

        self.workspace = Workspace.objects.create(
            name='Refined Project',
            slug='refined-project',
            owner=self.admin_user
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.admin_user,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.assignee_user,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE
        )

        # Second workspace for tenant isolation
        self.workspace_other = Workspace.objects.create(
            name='Other Project',
            slug='other-project',
            owner=self.admin_user
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace_other,
            user=self.admin_user,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE
        )

        self.module = WorkspaceModule.objects.create(
            workspace=self.workspace,
            name='Core Engine'
        )
        self.task = Task.objects.create(
            workspace=self.workspace,
            task_code='849201',
            title='Core Engine Optimization'
        )
        self.task_other = Task.objects.create(
            workspace=self.workspace_other,
            task_code='999111',
            title='Other Workspace Task'
        )

    def test_bug_form_underline_widget_styling(self):
        """Verify BugForm widgets output the approved borderless underline styling."""
        form = BugForm(workspace=self.workspace)
        title_classes = form.fields['title'].widget.attrs.get('class', '')
        self.assertIn('border-0', title_classes)
        self.assertIn('border-b', title_classes)
        self.assertIn('bg-transparent', title_classes)
        self.assertIn('focus:border-blue-600', title_classes)

        severity_classes = form.fields['severity'].widget.attrs.get('class', '')
        self.assertIn('border-0', severity_classes)
        self.assertIn('border-b', severity_classes)
        self.assertIn('bg-transparent', severity_classes)
        self.assertIn('cursor-pointer', severity_classes)

        env_classes = form.fields['environment'].widget.attrs.get('class', '')
        self.assertIn('border-0', env_classes)
        self.assertIn('border-b', env_classes)
        self.assertIn('bg-transparent', env_classes)

    def test_bug_form_missing_or_invalid_severity(self):
        """Severity is required and must be a valid supported choice."""
        # Missing severity
        form_missing = BugForm(data={
            'title': 'Memory Leak',
            'severity': '',
            'environment': BugEnvironment.STAGING,
            'priority': BugPriority.MEDIUM,
            'status': BugStatus.OPEN,
        }, workspace=self.workspace)
        self.assertFalse(form_missing.is_valid())
        self.assertIn('severity', form_missing.errors)

        # Invalid choice
        form_invalid = BugForm(data={
            'title': 'Memory Leak',
            'severity': 'SEV999',
            'environment': BugEnvironment.STAGING,
            'priority': BugPriority.MEDIUM,
            'status': BugStatus.OPEN,
        }, workspace=self.workspace)
        self.assertFalse(form_invalid.is_valid())
        self.assertIn('severity', form_invalid.errors)

    def test_bug_form_missing_or_whitespace_environment(self):
        """Environment is required and cannot be empty or whitespace only."""
        form_empty = BugForm(data={
            'title': 'Memory Leak',
            'severity': BugSeverity.SEV2,
            'environment': '',
            'priority': BugPriority.MEDIUM,
            'status': BugStatus.OPEN,
        }, workspace=self.workspace)
        self.assertFalse(form_empty.is_valid())
        self.assertIn('environment', form_empty.errors)

        form_ws = BugForm(data={
            'title': 'Memory Leak',
            'severity': BugSeverity.SEV2,
            'environment': '   ',
            'priority': BugPriority.MEDIUM,
            'status': BugStatus.OPEN,
        }, workspace=self.workspace)
        self.assertFalse(form_ws.is_valid())
        self.assertIn('environment', form_ws.errors)

    def test_bug_form_missing_or_whitespace_title(self):
        """Title is required and cannot be whitespace only or shorter than 3 chars."""
        form_empty = BugForm(data={
            'title': '   ',
            'severity': BugSeverity.SEV2,
            'environment': BugEnvironment.STAGING,
            'priority': BugPriority.MEDIUM,
            'status': BugStatus.OPEN,
        }, workspace=self.workspace)
        self.assertFalse(form_empty.is_valid())
        self.assertIn('title', form_empty.errors)

    def test_bug_form_whitespace_only_reproduction_steps(self):
        """Reproduction steps cannot be whitespace-only when submitted."""
        form = BugForm(data={
            'title': 'Memory Leak',
            'severity': BugSeverity.SEV2,
            'environment': BugEnvironment.STAGING,
            'priority': BugPriority.MEDIUM,
            'status': BugStatus.OPEN,
            'steps_to_reproduce': '   \n\t   '
        }, workspace=self.workspace)
        self.assertFalse(form.is_valid())
        self.assertIn('steps_to_reproduce', form.errors)

    def test_bug_form_successful_valid_submission(self):
        """Valid form with all required and optional attributes passes validation."""
        from tasks.models import Sprint, SprintStatus
        Sprint.objects.create(
            workspace=self.workspace,
            name='Sprint 02',
            status=SprintStatus.ACTIVE,
            created_by=self.admin_user,
        )
        form = BugForm(data={
            'title': 'WebSocket disconnect on network drop',
            'severity': BugSeverity.SEV2,
            'priority': BugPriority.HIGH,
            'environment': BugEnvironment.PRODUCTION,
            'status': BugStatus.OPEN,
            'steps_to_reproduce': '1. Kill network\n2. Reconnect',
            'expected_result': 'Reconnection successful',
            'actual_result': 'Socket hung',
            'module': str(self.module.id),
            'linked_task': str(self.task.id),
            'assignee': str(self.assignee_user.id),
            'sprint': 'Sprint 02',
            'labels': 'backend, network'
        }, workspace=self.workspace)
        self.assertTrue(form.is_valid(), form.errors)

    def test_bug_create_view_preserves_assignee_on_invalid_submission(self):
        """When form validation fails on create, selected assignee is preserved in context and output."""
        self.client.force_login(self.admin_user)
        create_url = reverse('bugs:bug_create', kwargs={'slug': self.workspace.slug})

        # Submit invalid payload with missing title but valid assignee
        resp = self.client.post(create_url, data={
            'title': '',  # Invalid: empty
            'severity': BugSeverity.SEV2,
            'environment': BugEnvironment.STAGING,
            'assignee': str(self.assignee_user.id)
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['assignee_user'], self.assignee_user)
        self.assertEqual(resp.context['selected_assignee_id'], str(self.assignee_user.id))
        content = resp.content.decode('utf-8')
        self.assertIn(self.assignee_user.full_name, content)

    def test_bug_create_view_rejects_cross_workspace_assignee(self):
        """Assignee outside the active workspace is rejected server-side."""
        self.client.force_login(self.admin_user)
        create_url = reverse('bugs:bug_create', kwargs={'slug': self.workspace.slug})

        resp = self.client.post(create_url, data={
            'title': '',
            'severity': BugSeverity.SEV2,
            'environment': BugEnvironment.STAGING,
            'assignee': str(self.outsider_user.id)
        })
        self.assertEqual(resp.status_code, 200)
        # Server-side validation must not bind outsider
        self.assertIsNone(resp.context['assignee_user'])
        self.assertEqual(resp.context['selected_assignee_id'], '')

    def test_bug_edit_view_preserves_reassigned_user_on_error(self):
        """When editing a bug and validation fails, the newly chosen assignee is preserved."""
        bug = create_bug(
            workspace=self.workspace,
            reporter=self.admin_user,
            title='Initial Bug',
            severity=BugSeverity.SEV3,
            environment=BugEnvironment.STAGING,
            assignee=None
        )
        self.client.force_login(self.admin_user)
        edit_url = reverse('bugs:bug_edit', kwargs={'slug': self.workspace.slug, 'bug_code': bug.bug_code})

        resp = self.client.post(edit_url, data={
            'title': '',  # invalid
            'severity': BugSeverity.SEV2,
            'environment': BugEnvironment.PRODUCTION,
            'assignee': str(self.assignee_user.id)
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['assignee_user'], self.assignee_user)

    def test_bug_form_inline_error_rendering(self):
        """Form validation failures render inline red error messages beneath underline inputs without cards."""
        self.client.force_login(self.admin_user)
        create_url = reverse('bugs:bug_create', kwargs={'slug': self.workspace.slug})

        resp = self.client.post(create_url, data={
            'title': '   ',
            'severity': BugSeverity.SEV2,
            'environment': BugEnvironment.STAGING,
            'priority': BugPriority.MEDIUM,
            'status': BugStatus.OPEN,
        })
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode('utf-8')

        # No legacy aether-card enclosure
        self.assertNotIn('aether-card p-6', content)
        # Inline error message
        self.assertIn('text-rose-500 font-medium', content)
        self.assertIn('Bug title is required and cannot be whitespace only.', content)

    def test_bug_create_rejects_cross_workspace_linked_task(self):
        """Linking a task belonging to another workspace raises validation error."""
        form = BugForm(data={
            'title': 'Cross workspace defect',
            'severity': BugSeverity.SEV3,
            'environment': BugEnvironment.STAGING,
            'linked_task': str(self.task_other.id)
        }, workspace=self.workspace)
        self.assertFalse(form.is_valid())
        self.assertIn('linked_task', form.errors)

    def test_task_hub_bug_attachment_and_detachment(self):
        """Task Hub Defect linkage attaches and detaches defects via Task views."""
        bug = create_bug(
            workspace=self.workspace,
            reporter=self.admin_user,
            title='Defect on task hub',
            severity=BugSeverity.SEV2,
            environment=BugEnvironment.STAGING
        )
        self.client.force_login(self.admin_user)

        # 1. Attach bug to task
        attach_url = reverse('tasks:task_bug_attach', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code
        })
        resp = self.client.post(attach_url, data={'bug_id': str(bug.id)})
        self.assertEqual(resp.status_code, 302)
        bug.refresh_from_db()
        self.assertEqual(bug.linked_task, self.task)

        # 2. Detach bug from task
        detach_url = reverse('tasks:task_bug_detach', kwargs={
            'slug': self.workspace.slug,
            'task_code': self.task.task_code,
            'bug_code': bug.bug_code
        })
        resp_detach = self.client.post(detach_url)
        self.assertEqual(resp_detach.status_code, 302)
        bug.refresh_from_db()
        self.assertIsNone(bug.linked_task)

    def test_reporter_selector_renders_as_searchable_selector(self):
        """Reporter field renders via people_search_select.html, not as a native select dropdown."""
        self.client.force_login(self.admin_user)
        create_url = reverse('bugs:bug_create', kwargs={'slug': self.workspace.slug})
        resp = self.client.get(create_url)
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode('utf-8')

        # Hidden input for form submission
        self.assertIn('name="reporter"', content)
        # Search input placeholder from people_search_select
        self.assertIn('Search by Contributor ID, name, or email...', content)
        # Verify no native select element for reporter
        self.assertNotIn('<select name="reporter"', content)
        self.assertNotIn('<select id="id_reporter"', content)

        # Also test on edit view
        bug = create_bug(
            workspace=self.workspace,
            reporter=self.assignee_user,
            title='Test Bug for Edit Reporter',
            severity=BugSeverity.SEV3,
            environment=BugEnvironment.STAGING
        )
        edit_url = reverse('bugs:bug_edit', kwargs={'slug': self.workspace.slug, 'bug_code': bug.bug_code})
        resp_edit = self.client.get(edit_url)
        self.assertEqual(resp_edit.status_code, 200)
        content_edit = resp_edit.content.decode('utf-8')
        self.assertIn('name="reporter"', content_edit)
        self.assertNotIn('<select name="reporter"', content_edit)
        self.assertIn(self.assignee_user.full_name, content_edit)

    def test_reporter_default_behavior_on_create(self):
        """On bug creation GET, request.user defaults as reporter; submitting without change saves request.user."""
        self.client.force_login(self.admin_user)
        create_url = reverse('bugs:bug_create', kwargs={'slug': self.workspace.slug})
        resp = self.client.get(create_url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['reporter_user'], self.admin_user)
        self.assertEqual(resp.context['selected_reporter_id'], str(self.admin_user.id))
        content = resp.content.decode('utf-8')
        self.assertIn(self.admin_user.full_name, content)

        # Submit valid bug with default reporter
        post_resp = self.client.post(create_url, data={
            'title': 'Default Reporter Bug',
            'severity': BugSeverity.SEV2,
            'environment': BugEnvironment.STAGING,
            'priority': BugPriority.MEDIUM,
            'status': BugStatus.OPEN,
            'reporter': str(self.admin_user.id)
        })
        self.assertEqual(post_resp.status_code, 302)
        created_bug = Bug.objects.filter(workspace=self.workspace, title='Default Reporter Bug').first()
        self.assertIsNotNone(created_bug)
        self.assertEqual(created_bug.reporter, self.admin_user)

    def test_valid_active_workspace_member_selected_as_reporter(self):
        """A valid active workspace member can be selected as reporter on creation and edit."""
        self.client.force_login(self.admin_user)
        create_url = reverse('bugs:bug_create', kwargs={'slug': self.workspace.slug})

        # Submit with assignee_user as the reporter
        resp = self.client.post(create_url, data={
            'title': 'Defect Reported By Colleague',
            'severity': BugSeverity.SEV1,
            'environment': BugEnvironment.PRODUCTION,
            'priority': BugPriority.CRITICAL,
            'status': BugStatus.OPEN,
            'reporter': str(self.assignee_user.id)
        })
        self.assertEqual(resp.status_code, 302)
        created_bug = Bug.objects.filter(workspace=self.workspace, title='Defect Reported By Colleague').first()
        self.assertIsNotNone(created_bug)
        self.assertEqual(created_bug.reporter, self.assignee_user)

        # Now edit the bug to change reporter back to admin_user
        edit_url = reverse('bugs:bug_edit', kwargs={'slug': self.workspace.slug, 'bug_code': created_bug.bug_code})
        edit_resp = self.client.post(edit_url, data={
            'title': 'Defect Reported By Colleague (Updated)',
            'severity': BugSeverity.SEV1,
            'environment': BugEnvironment.PRODUCTION,
            'priority': BugPriority.CRITICAL,
            'status': BugStatus.OPEN,
            'reporter': str(self.admin_user.id)
        })
        self.assertEqual(edit_resp.status_code, 302)
        created_bug.refresh_from_db()
        self.assertEqual(created_bug.reporter, self.admin_user)

    def test_invalid_or_cross_workspace_reporter_rejected(self):
        """Cross-workspace or non-member reporter submission is rejected server-side."""
        self.client.force_login(self.admin_user)
        create_url = reverse('bugs:bug_create', kwargs={'slug': self.workspace.slug})

        resp = self.client.post(create_url, data={
            'title': 'Defect With Rogue Reporter',
            'severity': BugSeverity.SEV3,
            'environment': BugEnvironment.DEVELOPMENT,
            'priority': BugPriority.LOW,
            'status': BugStatus.OPEN,
            'reporter': str(self.outsider_user.id)
        })
        self.assertEqual(resp.status_code, 200)
        self.assertIn('reporter', resp.context['form'].errors)
        self.assertIsNone(resp.context['reporter_user'])
        self.assertEqual(resp.context['selected_reporter_id'], '')
        self.assertFalse(Bug.objects.filter(workspace=self.workspace, title='Defect With Rogue Reporter').exists())

    def test_selected_valid_reporter_retained_on_validation_failure(self):
        """When form validation fails, selected valid reporter is preserved in context and UI."""
        self.client.force_login(self.admin_user)
        create_url = reverse('bugs:bug_create', kwargs={'slug': self.workspace.slug})

        # Submit invalid payload with missing title but valid reporter
        resp = self.client.post(create_url, data={
            'title': '',  # invalid
            'severity': BugSeverity.SEV2,
            'environment': BugEnvironment.STAGING,
            'priority': BugPriority.MEDIUM,
            'status': BugStatus.OPEN,
            'reporter': str(self.assignee_user.id)
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['reporter_user'], self.assignee_user)
        self.assertEqual(resp.context['selected_reporter_id'], str(self.assignee_user.id))
        content = resp.content.decode('utf-8')
        self.assertIn(self.assignee_user.full_name, content)

        # Also test on edit view
        bug = create_bug(
            workspace=self.workspace,
            reporter=self.admin_user,
            title='Existing Bug for Reporter Retain',
            severity=BugSeverity.SEV2,
            environment=BugEnvironment.STAGING
        )
        edit_url = reverse('bugs:bug_edit', kwargs={'slug': self.workspace.slug, 'bug_code': bug.bug_code})
        edit_resp = self.client.post(edit_url, data={
            'title': '',  # invalid
            'severity': BugSeverity.SEV2,
            'environment': BugEnvironment.STAGING,
            'priority': BugPriority.MEDIUM,
            'status': BugStatus.OPEN,
            'reporter': str(self.assignee_user.id)
        })
        self.assertEqual(edit_resp.status_code, 200)
        self.assertEqual(edit_resp.context['reporter_user'], self.assignee_user)
        edit_content = edit_resp.content.decode('utf-8')
        self.assertIn(self.assignee_user.full_name, edit_content)

    def test_reporter_and_assignee_selectors_coexist_independently(self):
        """Both assignee and reporter people selectors function concurrently without interference."""
        self.client.force_login(self.admin_user)
        create_url = reverse('bugs:bug_create', kwargs={'slug': self.workspace.slug})

        resp = self.client.post(create_url, data={
            'title': 'Dual People Picker Bug',
            'severity': BugSeverity.SEV2,
            'environment': BugEnvironment.STAGING,
            'priority': BugPriority.HIGH,
            'status': BugStatus.OPEN,
            'assignee': str(self.assignee_user.id),
            'reporter': str(self.admin_user.id)
        })
        self.assertEqual(resp.status_code, 302)
        bug = Bug.objects.filter(workspace=self.workspace, title='Dual People Picker Bug').first()
        self.assertIsNotNone(bug)
        self.assertEqual(bug.assignee, self.assignee_user)
        self.assertEqual(bug.reporter, self.admin_user)

    def test_contributor_edit_rbac_restrictions(self):
        """BUG-01: Contributors can edit only bugs they reported or are assigned to."""
        # Other user's bug
        other_user = User.objects.create_user(
            email='other@aetherspace.dev',
            password='OtherPassword123!',
            full_name='Other Member'
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=other_user,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE
        )

        unrelated_bug = create_bug(
            workspace=self.workspace,
            reporter=other_user,
            assignee=other_user,
            title='Unrelated Defect',
            severity=BugSeverity.SEV3,
            environment=BugEnvironment.STAGING
        )

        # Login as contributor (self.assignee_user is CONTRIBUTOR)
        self.client.force_login(self.assignee_user)
        edit_url = reverse('bugs:bug_edit', kwargs={'slug': self.workspace.slug, 'bug_code': unrelated_bug.bug_code})

        # Contributor should be denied GET and POST
        get_resp = self.client.get(edit_url)
        self.assertEqual(get_resp.status_code, 403)

        post_resp = self.client.post(edit_url, data={'title': 'Hacked Title'})
        self.assertEqual(post_resp.status_code, 403)

        # But contributor CAN edit bugs they reported
        reported_bug = create_bug(
            workspace=self.workspace,
            reporter=self.assignee_user,
            title='My Reported Defect',
            severity=BugSeverity.SEV3,
            environment=BugEnvironment.STAGING
        )
        reported_url = reverse('bugs:bug_edit', kwargs={'slug': self.workspace.slug, 'bug_code': reported_bug.bug_code})
        reported_resp = self.client.get(reported_url)
        self.assertEqual(reported_resp.status_code, 200)

        # Admin CAN edit any bug
        self.client.force_login(self.admin_user)
        admin_resp = self.client.get(edit_url)
        self.assertEqual(admin_resp.status_code, 200)

    def test_bug_default_sprint_is_backlog_empty_string(self):
        """BUG-03: Newly raised bugs default to empty sprint string for Sprint Backlog visibility."""
        bug = create_bug(
            workspace=self.workspace,
            reporter=self.admin_user,
            title='Backlog Visibility Defect',
            severity=BugSeverity.SEV3,
            environment=BugEnvironment.STAGING
        )
        self.assertEqual(bug.sprint, '')

    def test_attachment_upload_dangerous_extension_rejected(self):
        """BUG-04: Malicious/executable extensions are safely rejected."""
        self.client.force_login(self.admin_user)
        bug = create_bug(
            workspace=self.workspace,
            reporter=self.admin_user,
            title='Attachment Test Bug',
            severity=BugSeverity.SEV3,
            environment=BugEnvironment.STAGING
        )
        upload_url = reverse('bugs:bug_attachment_upload', kwargs={'slug': self.workspace.slug, 'bug_code': bug.bug_code})

        from django.core.files.uploadedfile import SimpleUploadedFile
        fake_exe = SimpleUploadedFile("malware.exe", b"MZexecutabledata", content_type="application/octet-stream")

        resp = self.client.post(upload_url, {'file': fake_exe}, follow=True)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(bug.attachments.count(), 0)


class BUGEST01BugEstimationTests(TestCase):
    """Focused regression tests for BUG-EST-01 bug estimation and sprint capacity sync."""

    def setUp(self):
        self.admin = User.objects.create_user(
            email='bugest.admin@example.com',
            username='bugest_admin',
            password='Password123!',
            full_name='BugEst Admin',
            role='ADMIN',
            is_verified=True,
            approval_status='APPROVED',
        )
        self.workspace = Workspace.objects.create(
            name='Estimation Workspace',
            slug='estimation-ws',
            owner=self.admin,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.admin,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )

    def test_bug_form_optional_and_fractional_validation(self):
        from decimal import Decimal
        from bugs.forms import BugForm

        # Blank estimate stays None (optional)
        blank_form = BugForm(
            data={
                'title': 'Optional Effort Defect',
                'priority': BugPriority.MEDIUM,
                'severity': BugSeverity.SEV3,
                'environment': BugEnvironment.STAGING,
                'status': BugStatus.OPEN,
                'estimated_hours': '',
            },
            workspace=self.workspace,
        )
        self.assertTrue(blank_form.is_valid(), blank_form.errors)
        self.assertIsNone(blank_form.cleaned_data['estimated_hours'])

        # Fractional hours (0.25h increments) and explicit 0.00 allowed
        frac_form = BugForm(
            data={
                'title': 'Fractional Effort Defect',
                'priority': BugPriority.HIGH,
                'severity': BugSeverity.SEV2,
                'environment': BugEnvironment.PRODUCTION,
                'status': BugStatus.OPEN,
                'estimated_hours': '2.75',
            },
            workspace=self.workspace,
        )
        self.assertTrue(frac_form.is_valid(), frac_form.errors)
        self.assertEqual(frac_form.cleaned_data['estimated_hours'], Decimal('2.75'))

        zero_form = BugForm(
            data={
                'title': 'Zero Effort Defect',
                'priority': BugPriority.LOW,
                'severity': BugSeverity.SEV4,
                'environment': BugEnvironment.STAGING,
                'status': BugStatus.OPEN,
                'estimated_hours': '0',
            },
            workspace=self.workspace,
        )
        self.assertTrue(zero_form.is_valid(), zero_form.errors)
        self.assertEqual(zero_form.cleaned_data['estimated_hours'], Decimal('0'))

        # Negative and overflow values rejected
        for bad_val in ('-0.5', '-2', '1000.00'):
            bad_form = BugForm(
                data={
                    'title': 'Invalid Effort Defect',
                    'priority': BugPriority.MEDIUM,
                    'severity': BugSeverity.SEV3,
                    'environment': BugEnvironment.STAGING,
                    'status': BugStatus.OPEN,
                    'estimated_hours': bad_val,
                },
                workspace=self.workspace,
            )
            self.assertFalse(bad_form.is_valid())
            self.assertIn('estimated_hours', bad_form.errors)

    def test_bug_edit_audit_and_time_logged_separation(self):
        from decimal import Decimal
        from django.utils import timezone
        from bugs.services import update_bug
        from timetracking.models import TimeEntry, TimeEntryType

        bug = create_bug(
            workspace=self.workspace,
            reporter=self.admin,
            title='Audited Effort Bug',
            severity=BugSeverity.SEV2,
            environment=BugEnvironment.STAGING,
            sprint='Backlog',
            estimated_hours=Decimal('3.50'),
        )
        # Actual logged time via TimeEntry [Bug: B-######] tag does NOT alter estimated_hours
        TimeEntry.objects.create(
            workspace=self.workspace,
            user=self.admin,
            description=f"[Bug: {bug.bug_code}] Investigated token cache",
            duration_seconds=5400,  # 1.5h
            entry_type=TimeEntryType.MANUAL,
            started_at=timezone.now(),
        )
        bug.refresh_from_db()
        self.assertEqual(bug.estimated_hours, Decimal('3.50'))
        self.assertEqual(bug.total_logged_seconds, 5400)

        self.client.force_login(self.admin)
        detail_resp = self.client.get(reverse('bugs:bug_detail', kwargs={'slug': self.workspace.slug, 'bug_code': bug.bug_code}))
        self.assertEqual(detail_resp.status_code, 200)
        self.assertEqual(detail_resp.context['time_stats']['estimated_display'], '3.5h')
        self.assertEqual(detail_resp.context['time_stats']['logged_display'], '1.5h')
        self.assertEqual(detail_resp.context['time_stats']['remaining_display'], '2h')

        # Updating and clearing back to None creates BugActivity entries without losing logged time
        update_bug(bug, self.admin, estimated_hours=Decimal('5.00'))
        self.assertTrue(bug.activities.filter(message__icontains="Estimated effort updated").exists())
        update_bug(bug, self.admin, estimated_hours=None)
        bug.refresh_from_db()
        self.assertIsNone(bug.estimated_hours)
        self.assertEqual(bug.total_logged_seconds, 5400)

    def test_sprint_planning_and_backlog_sync_combined_effort_and_unestimated(self):
        from decimal import Decimal
        from tasks.models import Sprint, SprintStatus, Task, TaskPriority, TaskStatus

        sprint = Sprint.objects.create(
            workspace=self.workspace,
            name='Sprint 04',
            status=SprintStatus.ACTIVE,
            created_by=self.admin,
        )
        Task.objects.create(
            workspace=self.workspace,
            task_code='619101',
            title='Done Task 4h',
            status=TaskStatus.DONE,
            priority=TaskPriority.HIGH,
            sprint_ref=sprint,
            sprint=sprint.name,
            estimated_hours=Decimal('4.00'),
        )
        Task.objects.create(
            workspace=self.workspace,
            task_code='619102',
            title='Unestimated Task',
            status=TaskStatus.TODO,
            priority=TaskPriority.MEDIUM,
            sprint_ref=sprint,
            sprint=sprint.name,
            estimated_hours=None,
        )
        Task.objects.create(
            workspace=self.workspace,
            task_code='619103',
            title='Backlog Task 3h',
            status=TaskStatus.TODO,
            priority=TaskPriority.MEDIUM,
            sprint='Backlog',
            estimated_hours=Decimal('3.00'),
        )

        # Sprint bugs: 1 resolved (2.5h), 1 open estimated 0.0h (still estimated!), 1 unestimated (None)
        create_bug(
            workspace=self.workspace,
            reporter=self.admin,
            title='Resolved Sprint Bug',
            status=BugStatus.RESOLVED,
            sprint=sprint.name,
            estimated_hours=Decimal('2.50'),
        )
        create_bug(
            workspace=self.workspace,
            reporter=self.admin,
            title='Zero Est Sprint Bug',
            status=BugStatus.OPEN,
            sprint=sprint.name,
            estimated_hours=Decimal('0.00'),
        )
        create_bug(
            workspace=self.workspace,
            reporter=self.admin,
            title='Unestimated Sprint Bug',
            status=BugStatus.IN_PROGRESS,
            sprint=sprint.name,
            estimated_hours=None,
        )
        # Backlog bug with estimate 1.5h + historical bug unestimated
        create_bug(
            workspace=self.workspace,
            reporter=self.admin,
            title='Backlog Est Bug',
            status=BugStatus.OPEN,
            sprint='Backlog',
            estimated_hours=Decimal('1.50'),
        )

        self.assertEqual(sprint.total_estimated_hours, Decimal('6.50'))
        self.assertEqual(sprint.completed_estimated_hours, Decimal('6.50'))

        self.client.force_login(self.admin)
        resp = self.client.get(reverse('tasks:sprint_planning', kwargs={'slug': self.workspace.slug}) + f'?sprint={sprint.id}')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context['committed_hours'], Decimal('6.50'))
        self.assertEqual(resp.context['completed_hours'], Decimal('6.50'))
        self.assertEqual(resp.context['remaining_hours'], Decimal('0.00'))
        self.assertEqual(resp.context['unestimated_task_count'], 1)
        self.assertEqual(resp.context['unestimated_bug_count'], 1)
        self.assertEqual(resp.context['unestimated_items_count'], 2)
        self.assertEqual(resp.context['completed_items_count'], 2)
        self.assertEqual(resp.context['remaining_items_count'], 3)
        self.assertEqual(resp.context['backlog_estimated_hours'], Decimal('4.50'))
        self.assertContains(resp, '2.5h')
        self.assertContains(resp, '1 tasks · 1 bugs (--)')
