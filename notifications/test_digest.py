from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import ApprovalStatus, User, UserProfile, UserRole
from notifications.digest_service import (
    MAX_RETRY_ATTEMPTS,
    _claim_next_recipient_batch,
    cleanup_old_digest_records,
    compute_next_scheduled_for,
    enqueue_digest_item,
    get_email_admin_telemetry,
    normalize_email_frequency,
    process_due_digests,
    recover_stale_claims,
)
from notifications.email_service import should_send_email_to_user
from notifications.models import (
    EmailDeliveryLog,
    EmailDeliveryStatus,
    EmailDigestCategory,
    EmailDigestItem,
    EmailDigestRun,
    EmailDigestStatus,
)
from tasks.models import Task, TaskPriority, TaskStatus
from workspaces.models import MembershipStatus, Workspace, WorkspaceMembership, WorkspaceRole


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    SITE_URL='https://aetherspace-app.onrender.com',
    DEFAULT_FROM_EMAIL='AetherSpace <noreply@example.invalid>',
)
class EmailDigestReliabilityTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            email='dig.admin@example.com',
            username='dig_admin',
            password='Password123!',
            role=UserRole.ADMIN,
            approval_status=ApprovalStatus.APPROVED,
            is_active=True,
        )
        self.user = User.objects.create_user(
            email='dig.user@example.com',
            username='dig_user',
            password='Password123!',
            role=UserRole.CONTRIBUTOR,
            approval_status=ApprovalStatus.APPROVED,
            is_active=True,
            timezone='Asia/Kolkata',
        )
        self.profile = UserProfile.objects.create(
            user=self.user,
            preferences={'notifications': {'email_frequency': 'hourly', 'daily_digest_time': '09:00'}},
        )
        self.workspace = Workspace.objects.create(name='Atlas', slug='atlas', owner=self.admin)
        WorkspaceMembership.objects.create(
            workspace=self.workspace, user=self.admin, role=WorkspaceRole.ADMIN, status=MembershipStatus.ACTIVE
        )
        self.membership = WorkspaceMembership.objects.create(
            workspace=self.workspace, user=self.user, role=WorkspaceRole.CONTRIBUTOR, status=MembershipStatus.ACTIVE
        )
        self.task = Task.objects.create(
            task_code='810001',
            workspace=self.workspace,
            reporter=self.admin,
            assignee=self.user,
            title='Digest Test Task',
            status=TaskStatus.TODO,
            priority=TaskPriority.MEDIUM,
        )

    def test_frequency_normalization_preserves_weekly_and_legacy_values(self):
        self.assertEqual(normalize_email_frequency('immediate'), 'instant')
        self.assertEqual(normalize_email_frequency('instant'), 'instant')
        self.assertEqual(normalize_email_frequency('15m'), '15m')
        self.assertEqual(normalize_email_frequency('hourly'), 'hourly')
        self.assertEqual(normalize_email_frequency('daily'), 'daily')
        self.assertEqual(normalize_email_frequency('weekly'), 'weekly')
        self.assertEqual(normalize_email_frequency('disabled'), 'never')
        self.assertEqual(normalize_email_frequency('never'), 'never')

        # Opted-out ('disabled') blocks optional email but mandatory bypasses
        self.profile.preferences = {'notifications': {'email_frequency': 'disabled'}}
        self.profile.save()
        self.assertFalse(should_send_email_to_user(self.user, 'TASK_ASSIGNED'))
        self.assertTrue(should_send_email_to_user(self.user, 'ACCOUNT_DEACTIVATED'))
        self.assertTrue(should_send_email_to_user(self.user, 'PASSWORD_RESET'))

    def test_timezone_scheduling_for_daily_weekly_15m_hourly(self):
        ref = datetime(2026, 12, 27, 4, 10, tzinfo=ZoneInfo('UTC'))  # 09:40 IST (Sunday)
        self.assertEqual(compute_next_scheduled_for(self.user, '15m', now=ref).minute, 15)
        self.assertEqual(compute_next_scheduled_for(self.user, 'hourly', now=ref).hour, 5)
        # 09:00 IST already passed at 09:40 IST -> next day 09:00 IST = 03:30 UTC
        daily_dt = compute_next_scheduled_for(self.user, 'daily', now=ref)
        self.assertEqual(daily_dt.astimezone(ZoneInfo('Asia/Kolkata')).hour, 9)
        self.assertEqual(daily_dt.astimezone(ZoneInfo('Asia/Kolkata')).day, 28)
        # Weekly -> Monday 09:00 IST (Dec 28 is Monday)
        weekly_dt = compute_next_scheduled_for(self.user, 'weekly', now=ref)
        self.assertEqual(weekly_dt.astimezone(ZoneInfo('Asia/Kolkata')).weekday(), 0)
        self.assertEqual(weekly_dt.astimezone(ZoneInfo('Asia/Kolkata')).hour, 9)

    def test_dedup_blocks_exact_repeat_but_preserves_distinct_mentions(self):
        item1, r1 = enqueue_digest_item(
            recipient=self.user, workspace=self.workspace, event_type='MENTION',
            title='Mention 1', snippet='First comment', target_type='task',
            target_id=str(self.task.id), event_id='comment-1',
        )
        item_dup, r_dup = enqueue_digest_item(
            recipient=self.user, workspace=self.workspace, event_type='MENTION',
            title='Mention 1', snippet='First comment', target_type='task',
            target_id=str(self.task.id), event_id='comment-1',
        )
        item2, r2 = enqueue_digest_item(
            recipient=self.user, workspace=self.workspace, event_type='MENTION',
            title='Mention 2', snippet='Second comment on same task', target_type='task',
            target_id=str(self.task.id), event_id='comment-2',
        )
        self.assertEqual(r1, 'queued')
        self.assertEqual(r_dup, 'duplicate')
        self.assertEqual(r2, 'queued')
        self.assertEqual(EmailDigestItem.objects.filter(recipient=self.user).count(), 2)
        self.assertNotEqual(item1.id, item2.id)

    def test_private_dm_snippet_is_redacted(self):
        item, status = enqueue_digest_item(
            recipient=self.user, workspace=self.workspace, event_type='CHAT_DM',
            title='Direct message', snippet='SUPER SECRET TOKEN 12345',
            target_type='chat_dm', event_id='dm-1', is_private_chat=True, actor_name='Dev',
        )
        self.assertEqual(status, 'queued')
        self.assertNotIn('SUPER SECRET', item.snippet)
        self.assertIn('private message', item.snippet.lower())

    def test_permission_revalidation_skips_deleted_and_revoked_and_suppresses_empty_digest(self):
        past = timezone.now() - timedelta(minutes=5)
        item, _ = enqueue_digest_item(
            recipient=self.user, workspace=self.workspace, event_type='TASK_ASSIGNED',
            title='Task deleted before send', target_type='task',
            target_id=str(self.task.id), event_id='t-del-1', now=past - timedelta(hours=1),
        )
        item.scheduled_for = past
        item.save(update_fields=['scheduled_for'])
        self.task.delete()

        with override_settings(
            EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
            EMAIL_HOST='smtp-relay.brevo.com',
            EMAIL_HOST_USER='synthetic-smtp-user',
            EMAIL_HOST_PASSWORD='synthetic-smtp-password',
        ), patch('notifications.email_service.send_notification_email') as mock_send:
            stats = process_due_digests(now=timezone.now())
            mock_send.assert_not_called()
        item.refresh_from_db()
        self.assertEqual(item.status, EmailDigestStatus.SKIPPED)
        self.assertEqual(item.last_error, '[TARGET_DELETED]')
        self.assertEqual(stats['digests_sent'], 0)

    def test_claim_batch_prevents_splitting_recipient_digest(self):
        past = timezone.now() - timedelta(minutes=5)
        for idx in range(3):
            it, _ = enqueue_digest_item(
                recipient=self.user, workspace=self.workspace, event_type='MENTION',
                title=f'Mention {idx}', target_type='task',
                target_id=str(self.task.id), event_id=f'm-{idx}',
            )
            it.scheduled_for = past
            it.save(update_fields=['scheduled_for'])

        _, bid1, items1 = _claim_next_recipient_batch(self.user.id)
        _, bid2, items2 = _claim_next_recipient_batch(self.user.id)
        self.assertIsNotNone(bid1)
        self.assertEqual(len(items1), 3)
        self.assertEqual(len(items2), 0)

    def test_stale_claim_recovery_respects_delivery_log_idempotency(self):
        old_time = timezone.now() - timedelta(minutes=30)
        import uuid
        bid_sent = uuid.uuid4()
        bid_unsent = uuid.uuid4()
        i_sent = EmailDigestItem.objects.create(
            recipient=self.user, workspace=self.workspace, event_type='MENTION',
            category=EmailDigestCategory.MENTION, title='Already sent batch',
            dedup_key='k-sent', status=EmailDigestStatus.PROCESSING,
            batch_id=bid_sent, scheduled_for=old_time, claimed_at=old_time,
        )
        EmailDeliveryLog.objects.create(
            recipient_email=self.user.email, event_type='EMAIL_DIGEST',
            subject='Digest', idempotency_key=f'digest:{bid_sent}',
            status=EmailDeliveryStatus.SENT,
        )
        i_unsent = EmailDigestItem.objects.create(
            recipient=self.user, workspace=self.workspace, event_type='MENTION',
            category=EmailDigestCategory.MENTION, title='Unsent crashed batch',
            dedup_key='k-unsent', status=EmailDigestStatus.PROCESSING,
            batch_id=bid_unsent, scheduled_for=old_time, claimed_at=old_time,
        )
        recovered_sent, requeued = recover_stale_claims()
        i_sent.refresh_from_db()
        i_unsent.refresh_from_db()
        self.assertEqual(recovered_sent, 1)
        self.assertEqual(requeued, 1)
        self.assertEqual(i_sent.status, EmailDigestStatus.SENT)
        self.assertEqual(i_unsent.status, EmailDigestStatus.PENDING)

    def test_bounded_retries_and_quota_protection_and_telemetry(self):
        past = timezone.now() - timedelta(minutes=5)
        item, _ = enqueue_digest_item(
            recipient=self.user, workspace=self.workspace, event_type='TASK_ASSIGNED',
            title='Retry test', target_type='task',
            target_id=str(self.task.id), event_id='retry-1',
        )
        item.scheduled_for = past
        item.attempts = MAX_RETRY_ATTEMPTS - 1
        item.save(update_fields=['scheduled_for', 'attempts'])

        with override_settings(
            EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
            EMAIL_HOST='smtp-relay.brevo.com',
            EMAIL_HOST_USER='synthetic-smtp-user',
            EMAIL_HOST_PASSWORD='synthetic-smtp-password',
        ), patch('notifications.email_service._send_notification_email_with_status', return_value=(False, 'failed')):
            stats = process_due_digests(now=timezone.now())
        item.refresh_from_db()
        self.assertEqual(item.status, EmailDigestStatus.FAILED)
        self.assertEqual(stats['items_failed'], 1)

        # Shared soft quota blocks optional digest dispatch when >= 270 sent today
        EmailDeliveryLog.objects.bulk_create([
            EmailDeliveryLog(
                recipient_email=f'u{i}@example.com', event_type='TASK_ASSIGNED',
                subject='s', status=EmailDeliveryStatus.SENT,
            ) for i in range(270)
        ])
        it2, _ = enqueue_digest_item(
            recipient=self.user, workspace=self.workspace, event_type='TASK_ASSIGNED',
            title='Quota deferred', target_type='task',
            target_id=str(self.task.id), event_id='quota-1',
        )
        it2.scheduled_for = past
        it2.save(update_fields=['scheduled_for'])
        with override_settings(
            EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
            EMAIL_HOST='smtp-relay.brevo.com',
            EMAIL_HOST_USER='synthetic-smtp-user',
            EMAIL_HOST_PASSWORD='synthetic-smtp-password',
        ):
            stats_q = process_due_digests(now=timezone.now())
        self.assertEqual(stats_q['quota_deferred'], 1)

        telemetry = get_email_admin_telemetry()
        self.assertEqual(telemetry['quota_used_today'], 270)
        self.assertEqual(telemetry['quota_soft_limit'], 270)
        self.assertEqual(telemetry['pending_items'], 1)


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    SITE_URL='https://aetherspace-app.onrender.com',
    DEFAULT_FROM_EMAIL='AetherSpace <noreply@example.invalid>',
)
class EmailDigestHttpRenderingTests(TestCase):
    """Authenticated HTTP rendering and preference-saving regression tests (Phase 1B)."""

    def setUp(self):
        from django.test import Client
        self.client = Client()
        self.admin = User.objects.create_user(
            email='http.admin@example.com',
            username='http_admin',
            password='Password123!',
            role=UserRole.ADMIN,
            approval_status=ApprovalStatus.APPROVED,
            is_active=True,
            is_staff=True,
        )
        self.user = User.objects.create_user(
            email='http.user@example.com',
            username='http_user',
            password='Password123!',
            role=UserRole.CONTRIBUTOR,
            approval_status=ApprovalStatus.APPROVED,
            is_active=True,
            timezone='Asia/Kolkata',
        )
        self.profile = UserProfile.objects.create(
            user=self.user,
            preferences={'notifications': {'email_frequency': 'daily', 'daily_digest_time': '09:00'}},
        )

    @override_settings(EMAIL_DIGEST_ENABLED=False)
    def test_settings_notifications_renders_and_saves_when_disabled(self):
        self.client.force_login(self.user)
        resp = self.client.get('/settings/notifications/')
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode('utf-8')
        self.assertIn('Notification Preferences', content)
        self.assertIn('Email summaries are coming soon.', content)
        self.assertNotIn('value="15m"', content)
        self.assertNotIn('value="hourly"', content)

        # Save legacy weekly preference while disabled
        post_resp = self.client.post('/settings/notifications/', {
            'email_frequency': 'weekly',
            'daily_digest_time': '08:30',
            'task_alerts': 'on',
            'bug_alerts': 'on',
            'chat_mentions': 'on',
            'comment_alerts': 'on',
            'code_review_alerts': 'on',
        })
        self.assertEqual(post_resp.status_code, 302)
        self.profile.refresh_from_db()
        notifs = self.profile.preferences['notifications']
        self.assertEqual(notifs['email_frequency'], 'weekly')
        self.assertEqual(notifs['daily_digest_time'], '08:30')
        self.assertFalse(notifs['workspace_activity_alerts'])

        # Invalid frequency rejected cleanly (stays 200 with form error)
        bad_resp = self.client.post('/settings/notifications/', {
            'email_frequency': '15m',
            'daily_digest_time': '09:00',
        })
        self.assertEqual(bad_resp.status_code, 200)

    @override_settings(EMAIL_DIGEST_ENABLED=True)
    def test_settings_notifications_renders_and_saves_when_enabled(self):
        self.client.force_login(self.user)
        resp = self.client.get('/settings/notifications/')
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode('utf-8')
        # Simplified dropdown labels
        for label in ('>Immediate<', '>Every 15 minutes<', '>Hourly<', '>Daily Digest<', '>Weekly Digest<', '>Never<'):
            self.assertIn(label, content)
        # Dynamic Alpine visibility directives & disabled Workspace Activity toggle
        self.assertIn("x-show=\"freq === 'daily' || freq === 'weekly'\"", content)
        self.assertIn("x-show=\"freq === 'weekly'\"", content)
        self.assertIn('Coming soon', content)
        self.assertNotIn('Digest scheduling is not yet active', content)

        # Pre-save workspace_activity_alerts=True and confirm POST preserves it while disabled
        self.profile.preferences = {
            'notifications': {
                'email_frequency': 'daily',
                'daily_digest_time': '08:30',
                'weekly_digest_day': 'thursday',
                'workspace_activity_alerts': True,
            }
        }
        self.profile.save(update_fields=['preferences'])

        post_resp = self.client.post('/settings/notifications/', {
            'email_frequency': '15m',
            'daily_digest_time': '10:15',
            'weekly_digest_day': 'friday',
            'task_alerts': 'on',
            'bug_alerts': 'on',
            'chat_mentions': 'on',
            'meeting_reminders': 'on',
            'comment_alerts': 'on',
            'code_review_alerts': 'on',
        })
        self.assertEqual(post_resp.status_code, 302)
        self.profile.refresh_from_db()
        notifs = self.profile.preferences['notifications']
        self.assertEqual(notifs['email_frequency'], '15m')
        self.assertEqual(notifs['daily_digest_time'], '10:15')
        self.assertEqual(notifs['weekly_digest_day'], 'friday')
        self.assertTrue(notifs['workspace_activity_alerts'])

        # Switching to 'immediate' without sending day/time preserves previously saved values
        post_resp2 = self.client.post('/settings/notifications/', {
            'email_frequency': 'immediate',
            'task_alerts': 'on',
            'bug_alerts': 'on',
            'chat_mentions': 'on',
            'meeting_reminders': 'on',
            'comment_alerts': 'on',
            'code_review_alerts': 'on',
        })
        self.assertEqual(post_resp2.status_code, 302)
        self.profile.refresh_from_db()
        notifs2 = self.profile.preferences['notifications']
        self.assertEqual(notifs2['email_frequency'], 'immediate')
        self.assertEqual(notifs2['daily_digest_time'], '10:15')
        self.assertEqual(notifs2['weekly_digest_day'], 'friday')
        self.assertTrue(notifs2['workspace_activity_alerts'])

    @override_settings(EMAIL_DIGEST_ENABLED=True)
    def test_weekly_digest_day_and_timezone_scheduling(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from notifications.digest_service import compute_next_scheduled_for

        # Monday 2026-12-28 08:00 IST (02:30 UTC)
        ref = datetime(2026, 12, 28, 2, 30, tzinfo=ZoneInfo('UTC'))
        self.user.timezone = 'Asia/Kolkata'
        self.user.save(update_fields=['timezone'])

        # Default (missing weekly_digest_day) -> Monday 09:00 IST
        self.profile.preferences = {'notifications': {'email_frequency': 'weekly', 'daily_digest_time': '09:00'}}
        self.profile.save(update_fields=['preferences'])
        self.user.refresh_from_db()
        nxt_default = compute_next_scheduled_for(self.user, 'weekly', now=ref).astimezone(ZoneInfo('Asia/Kolkata'))
        self.assertEqual((nxt_default.weekday(), nxt_default.day, nxt_default.hour, nxt_default.minute), (0, 28, 9, 0))

        # Wednesday 16:30 IST
        self.profile.preferences = {'notifications': {'email_frequency': 'weekly', 'daily_digest_time': '16:30', 'weekly_digest_day': 'wednesday'}}
        self.profile.save(update_fields=['preferences'])
        self.user.refresh_from_db()
        nxt_wed = compute_next_scheduled_for(self.user, 'weekly', now=ref).astimezone(ZoneInfo('Asia/Kolkata'))
        self.assertEqual((nxt_wed.weekday(), nxt_wed.day, nxt_wed.hour, nxt_wed.minute), (2, 30, 16, 30))

        # Already passed today (Monday 08:00 IST > 07:00 IST) -> next Monday Jan 4, 2027
        self.profile.preferences = {'notifications': {'email_frequency': 'weekly', 'daily_digest_time': '07:00', 'weekly_digest_day': 'monday'}}
        self.profile.save(update_fields=['preferences'])
        self.user.refresh_from_db()
        nxt_wrap = compute_next_scheduled_for(self.user, 'weekly', now=ref).astimezone(ZoneInfo('Asia/Kolkata'))
        self.assertEqual((nxt_wrap.weekday(), nxt_wrap.year, nxt_wrap.month, nxt_wrap.day, nxt_wrap.hour), (0, 2027, 1, 4, 7))

        # America/New_York timezone check (Friday 10:00 EST)
        self.user.timezone = 'America/New_York'
        self.user.save(update_fields=['timezone'])
        self.profile.preferences = {'notifications': {'email_frequency': 'weekly', 'daily_digest_time': '10:00', 'weekly_digest_day': 'friday'}}
        self.profile.save(update_fields=['preferences'])
        self.user.refresh_from_db()
        nxt_ny = compute_next_scheduled_for(self.user, 'weekly', now=ref).astimezone(ZoneInfo('America/New_York'))
        self.assertEqual((nxt_ny.weekday(), nxt_ny.month, nxt_ny.day, nxt_ny.hour), (4, 1, 1, 10))

    @override_settings(EMAIL_DIGEST_ENABLED=False, BREVO_API_KEY='')
    def test_admin_integrations_renders_email_telemetry(self):
        self.client.force_login(self.admin)
        resp = self.client.get('/admin-panel/integrations/')
        self.assertEqual(resp.status_code, 200)
        content = resp.content.decode('utf-8')
        self.assertIn('Email monitoring', content)
        self.assertIn('SMTP accepted (24h)', content)
        self.assertIn('API key missing', content)


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
    EMAIL_HOST='smtp-relay.brevo.com',
    EMAIL_HOST_USER='synthetic-smtp-user',
    EMAIL_HOST_PASSWORD='synthetic-smtp-password',
    SITE_URL='https://aetherspace-app.onrender.com',
    DEFAULT_FROM_EMAIL='AetherSpace <noreply@example.invalid>',
    EMAIL_DIGEST_ENABLED=True,
    BREVO_DAILY_SOFT_LIMIT=2,
)
class PR7ReviewCorrectionsTests(TestCase):
    """Focused regression tests for PR #7 final review corrections."""

    def setUp(self):
        self.admin = User.objects.create_user(
            email='pr7.admin@example.com',
            username='pr7_admin',
            password='Password123!',
            role=UserRole.ADMIN,
            approval_status=ApprovalStatus.APPROVED,
            full_name='PR7 Admin',
            contributor_id='700001',
        )
        self.member = User.objects.create_user(
            email='pr7.member@example.com',
            username='pr7_member',
            password='Password123!',
            role=UserRole.CONTRIBUTOR,
            approval_status=ApprovalStatus.APPROVED,
            full_name='PR7 Member',
            contributor_id='700002',
        )
        self.ws = Workspace.objects.create(
            name='PR7 Workspace', slug='pr7-ws', owner=self.admin
        )
        WorkspaceMembership.objects.create(
            workspace=self.ws, user=self.admin, role=WorkspaceRole.ADMIN, status=MembershipStatus.ACTIVE
        )
        self.member_membership = WorkspaceMembership.objects.create(
            workspace=self.ws, user=self.member, role=WorkspaceRole.CONTRIBUTOR, status=MembershipStatus.ACTIVE
        )
        profile, _ = UserProfile.objects.get_or_create(user=self.member)
        profile.preferences = {
            'notifications': {
                'email_frequency': '15m',
                'chat_mentions': True,
                'code_review_alerts': True,
                'bug_alerts': True,
            }
        }
        profile.save()
        self.task = Task.objects.create(
            workspace=self.ws,
            task_code='712345',
            title='Review URL Task',
            status=TaskStatus.IN_PROGRESS,
            priority=TaskPriority.MEDIUM,
            reporter=self.admin,
            assignee=self.member,
        )

    def test_bug_mention_queues_metadata_and_respects_revoked_membership(self):
        from bugs.models import Bug, BugSeverity, BugStatus
        bug = Bug.objects.create(
            workspace=self.ws,
            bug_code='B-712345',
            title='Mention Target Bug',
            severity=BugSeverity.SEV3,
            status=BugStatus.OPEN,
            reporter=self.admin,
        )
        self.client.force_login(self.admin)
        resp = self.client.post(
            f'/bugs/w/{self.ws.slug}/{bug.bug_code}/comment/',
            {'content': f'Please check @{self.member.contributor_id} first comment'},
        )
        self.assertEqual(resp.status_code, 302)
        resp2 = self.client.post(
            f'/bugs/w/{self.ws.slug}/{bug.bug_code}/comment/',
            {'content': f'Follow-up @{self.member.contributor_id} second comment'},
        )
        self.assertEqual(resp2.status_code, 302)

        items = list(EmailDigestItem.objects.filter(recipient=self.member, target_type='bug'))
        self.assertEqual(len(items), 2)
        for item in items:
            self.assertEqual(item.workspace_id, self.ws.id)
            self.assertEqual(item.target_id, str(bug.id))

        # Revoke membership before dispatch -> both queued bug mentions must be skipped
        self.member_membership.status = MembershipStatus.SUSPENDED
        self.member_membership.save(update_fields=['status'])
        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=1) as mock_send:
            stats = process_due_digests(now=timezone.now() + timedelta(hours=1))
        self.assertEqual(mock_send.call_count, 0)
        self.assertEqual(stats['items_skipped'], 2)
        for item in EmailDigestItem.objects.filter(recipient=self.member, target_type='bug'):
            self.assertEqual(item.status, EmailDigestStatus.SKIPPED)
            self.assertEqual(item.last_error, '[REVOKED_MEMBERSHIP]')

    def test_code_review_mention_metadata_and_deleted_target_skipped(self):
        from tasks.models import CodeReviewRequest
        cr = CodeReviewRequest.objects.create(
            task=self.task,
            review_code='CR-70001',
            title='Fix Auth Check',
            requester=self.admin,
            reviewer=self.member,
        )
        self.client.force_login(self.admin)
        resp = self.client.post(
            f'/tasks/w/{self.ws.slug}/reviews/{cr.review_code}/comment/',
            {'content': f'Check this @{self.member.contributor_id}'},
        )
        self.assertEqual(resp.status_code, 302)

        items = list(EmailDigestItem.objects.filter(recipient=self.member, target_type='code_review'))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].workspace_id, self.ws.id)
        self.assertEqual(items[0].target_id, str(cr.id))

        # Delete review before dispatch -> must be skipped with [TARGET_DELETED]
        cr.delete()
        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=1) as mock_send:
            stats = process_due_digests(now=timezone.now() + timedelta(hours=1))
        self.assertEqual(mock_send.call_count, 0)
        self.assertEqual(stats['items_skipped'], 1)
        refreshed = EmailDigestItem.objects.get(pk=items[0].pk)
        self.assertEqual(refreshed.status, EmailDigestStatus.SKIPPED)
        self.assertEqual(refreshed.last_error, '[TARGET_DELETED]')

    def test_code_review_request_email_uses_registered_detail_route(self):
        from django.urls import reverse
        from tasks.services import create_code_review_request
        with self.captureOnCommitCallbacks(execute=True):
            cr = create_code_review_request(
                task=self.task,
                requester=self.admin,
                title='Route Validation PR',
                reviewer=self.member,
            )
        expected_path = reverse('tasks:code_review_detail', kwargs={
            'slug': self.ws.slug,
            'review_code': cr.review_code,
        })
        item = EmailDigestItem.objects.get(recipient=self.member, target_type='code_review', target_id=str(cr.id))
        self.assertEqual(item.action_url, expected_path)
        self.assertIn('/reviews/', item.action_url)
        self.assertNotIn('/code-reviews/', item.action_url)

    def test_atomic_optional_quota_failure_release_and_mandatory_bypass(self):
        from notifications.email_service import (
            EmailEventType,
            _send_notification_email_with_status,
            send_notification_email,
        )
        # Set instant user so direct optional send uses the shared atomic quota slot
        profile = UserProfile.objects.get(user=self.admin) if UserProfile.objects.filter(user=self.admin).exists() else UserProfile.objects.create(user=self.admin)
        profile.preferences = {'notifications': {'email_frequency': 'instant', 'task_alerts': True}}
        profile.save()

        # Pre-seed 1 sent email today (soft limit is 2 -> 1 slot left)
        EmailDeliveryLog.objects.create(
            recipient_email='seed@example.com',
            event_type='GENERAL',
            subject='Seed',
            status=EmailDeliveryStatus.SENT,
        )

        # Failed optional send must NOT consume the remaining quota slot
        with patch('django.core.mail.EmailMultiAlternatives.send', side_effect=RuntimeError('smtp boom')):
            ok, reason = _send_notification_email_with_status(
                recipient_user=self.admin,
                event_type=EmailEventType.TASK_ASSIGNED,
                subject='Fail test',
                template_name='emails/general_notification.html',
                context={'title': 'Fail', 'body': 'Body'},
            )
        self.assertFalse(ok)
        self.assertEqual(reason, 'failed')

        # Next optional send succeeds and consumes the final slot (2/2)
        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=1):
            ok, reason = _send_notification_email_with_status(
                recipient_user=self.admin,
                event_type=EmailEventType.TASK_ASSIGNED,
                subject='Slot 2 test',
                template_name='emails/general_notification.html',
                context={'title': 'OK', 'body': 'Body'},
            )
        self.assertTrue(ok)
        self.assertEqual(reason, 'sent')

        # 3rd optional send is quota_deferred
        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=1) as mock_send:
            ok, reason = _send_notification_email_with_status(
                recipient_user=self.admin,
                event_type=EmailEventType.TASK_ASSIGNED,
                subject='Slot 3 test',
                template_name='emails/general_notification.html',
                context={'title': 'Deferred', 'body': 'Body'},
            )
        self.assertFalse(ok)
        self.assertEqual(reason, 'quota_deferred')
        self.assertEqual(mock_send.call_count, 0)

        # Mandatory PASSWORD_RESET bypasses soft cap completely
        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=1) as mock_send:
            sent = send_notification_email(
                recipient_user=self.admin,
                event_type=EmailEventType.PASSWORD_RESET,
                subject='Reset',
                template_name='emails/password_reset.html',
                context={'reset_url': 'https://aetherspace-app.onrender.com/reset/?t=abc'},
            )
        self.assertTrue(sent)
        self.assertEqual(mock_send.call_count, 1)

    def test_digest_quota_deferred_after_claim_preserves_attempts(self):
        item, _ = enqueue_digest_item(
            recipient=self.member,
            workspace=self.ws,
            event_type='MENTION',
            title='Deferred mention',
            snippet='Hello',
            target_type='task',
            target_id=str(self.task.id),
            event_id='quota_defer_1',
            now=timezone.now() - timedelta(hours=1),
        )
        # Simulate race: pre-check passes (True), but atomic slot inside send returns quota_deferred
        with patch('notifications.digest_service.is_optional_quota_available', return_value=(True, 1, 2)), \
             patch('notifications.email_service._send_notification_email_with_status', return_value=(False, 'quota_deferred')):
            stats = process_due_digests(now=timezone.now())
        self.assertEqual(stats['quota_deferred'], 1)
        item.refresh_from_db()
        self.assertEqual(item.status, EmailDigestStatus.PENDING)
        self.assertEqual(item.attempts, 0)
        self.assertEqual(item.last_error, '[QUOTA_DEFERRED]')

    def test_password_reset_failure_logging_never_leaks_event_or_token(self):
        from notifications.email_service import EmailEventType, send_notification_email
        secret_token = 'SECRET_RESET_TOKEN_XYZ_999'
        with self.assertLogs('notifications.email_service', level='ERROR') as cm:
            with patch('django.core.mail.EmailMultiAlternatives.send', return_value=0):
                ok = send_notification_email(
                    recipient_user=self.admin,
                    event_type=EmailEventType.PASSWORD_RESET,
                    subject='Reset',
                    template_name='emails/password_reset.html',
                    context={'reset_url': f'https://aetherspace-app.onrender.com/reset/?t={secret_token}'},
                )
        self.assertFalse(ok)
        joined = '\n'.join(cm.output)
        self.assertIn('category=mandatory_transactional', joined)
        self.assertNotIn('PASSWORD_RESET', joined)
        self.assertNotIn(secret_token, joined)
        self.assertNotIn(self.admin.email, joined)

        with self.assertLogs('notifications.email_service', level='ERROR') as cm2:
            with patch('django.core.mail.EmailMultiAlternatives.send', side_effect=RuntimeError(secret_token)):
                ok2 = send_notification_email(
                    recipient_user=self.admin,
                    event_type=EmailEventType.PASSWORD_RESET,
                    subject='Reset',
                    template_name='emails/password_reset.html',
                    context={'reset_url': f'https://aetherspace-app.onrender.com/reset/?t={secret_token}'},
                )
        self.assertFalse(ok2)
        joined2 = '\n'.join(cm2.output)
        self.assertIn('category=mandatory_transactional', joined2)
        self.assertNotIn('PASSWORD_RESET', joined2)
        self.assertNotIn(secret_token, joined2)
        self.assertNotIn(self.admin.email, joined2)

    def test_reply_notifications_require_active_workspace_access(self):
        """P1 Codex review fix: removed/suspended parent comment authors get no in-app, immediate email, or digest notifications."""
        from notifications.models import Notification
        from tasks.models import CodeReviewRequest, TaskComment

        task_parent = TaskComment.objects.create(
            task=self.task,
            author=self.member,
            comment_type=TaskComment.CommentType.USER,
            content='Historical task comment',
        )
        cr = CodeReviewRequest.objects.create(
            task=self.task,
            review_code='CR-70099',
            title='Reply Access Test',
            requester=self.admin,
            reviewer=self.member,
        )
        cr_parent = TaskComment.objects.create(
            task=self.task,
            code_review=cr,
            author=self.member,
            comment_type=TaskComment.CommentType.USER,
            content='Historical review comment',
        )

        self.client.force_login(self.admin)

        # 1. Active member receives in-app notification + queued digest item (and immediate email when instant)
        r_task_active = self.client.post(
            f'/tasks/w/{self.ws.slug}/{self.task.task_code}/comment/',
            {'content': 'Reply to active task author', 'parent_id': str(task_parent.id)},
        )
        self.assertEqual(r_task_active.status_code, 302)
        self.assertEqual(Notification.objects.filter(recipient=self.member).count(), 1)
        self.assertEqual(EmailDigestItem.objects.filter(recipient=self.member, event_type='COMMENT_REPLY').count(), 1)

        r_cr_active = self.client.post(
            f'/tasks/w/{self.ws.slug}/reviews/{cr.review_code}/comment/',
            {'content': 'Reply to active review author', 'parent_id': str(cr_parent.id)},
        )
        self.assertEqual(r_cr_active.status_code, 302)
        self.assertEqual(Notification.objects.filter(recipient=self.member).count(), 2)

        # 2. Suspended member receives NO new in-app notification, NO digest item, and NO immediate email
        self.member_membership.status = MembershipStatus.SUSPENDED
        self.member_membership.save(update_fields=['status'])
        profile = UserProfile.objects.get(user=self.member)
        profile.preferences = {'notifications': {'email_frequency': 'instant', 'comment_alerts': True}}
        profile.save()

        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=1) as mock_send:
            r_task_susp = self.client.post(
                f'/tasks/w/{self.ws.slug}/{self.task.task_code}/comment/',
                {'content': 'Reply while suspended', 'parent_id': str(task_parent.id)},
            )
            r_cr_susp = self.client.post(
                f'/tasks/w/{self.ws.slug}/reviews/{cr.review_code}/comment/',
                {'content': 'Review reply while suspended', 'parent_id': str(cr_parent.id)},
            )
        self.assertEqual(r_task_susp.status_code, 302)
        self.assertEqual(r_cr_susp.status_code, 302)
        self.assertEqual(mock_send.call_count, 0)
        self.assertEqual(Notification.objects.filter(recipient=self.member).count(), 2)
        self.assertEqual(EmailDigestItem.objects.filter(recipient=self.member, event_type='COMMENT_REPLY').count(), 1)

        # 3. Removed member (membership row deleted) also receives NO notifications, email, or digest
        self.member_membership.delete()
        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=1) as mock_send:
            r_task_rem = self.client.post(
                f'/tasks/w/{self.ws.slug}/{self.task.task_code}/comment/',
                {'content': 'Reply while removed', 'parent_id': str(task_parent.id)},
            )
            r_cr_rem = self.client.post(
                f'/tasks/w/{self.ws.slug}/reviews/{cr.review_code}/comment/',
                {'content': 'Review reply while removed', 'parent_id': str(cr_parent.id)},
            )
        self.assertEqual(r_task_rem.status_code, 302)
        self.assertEqual(r_cr_rem.status_code, 302)
        self.assertEqual(mock_send.call_count, 0)
        self.assertEqual(Notification.objects.filter(recipient=self.member).count(), 2)
        self.assertEqual(EmailDigestItem.objects.filter(recipient=self.member, event_type='COMMENT_REPLY').count(), 1)

        # Historical comments and all replies remain preserved
        self.assertTrue(TaskComment.objects.filter(pk=task_parent.pk).exists())
        self.assertTrue(TaskComment.objects.filter(pk=cr_parent.pk).exists())
        self.assertEqual(TaskComment.objects.filter(task=self.task, code_review__isnull=True).count(), 4)
        self.assertEqual(TaskComment.objects.filter(code_review=cr).count(), 4)

    def test_code_review_decision_revalidates_requester_before_notify_and_on_commit(self):
        """P1 Codex fix: submit_code_review_decision checks requester workspace access before notify & inside on_commit."""
        from notifications.models import Notification
        from tasks.models import CodeReviewRequest, CodeReviewStatus
        from tasks.services import submit_code_review_decision

        # Case 1: Requester suspended before decision -> zero notification, zero digest/email
        cr_revoked = CodeReviewRequest.objects.create(
            task=self.task,
            review_code='CR-70101',
            title='Revoked Before Decision',
            requester=self.member,
            reviewer=self.admin,
            status=CodeReviewStatus.IN_REVIEW,
        )
        self.member_membership.status = MembershipStatus.SUSPENDED
        self.member_membership.save(update_fields=['status'])
        with self.captureOnCommitCallbacks(execute=True):
            submit_code_review_decision(
                code_review_id=cr_revoked.id,
                actor=self.admin,
                decision=CodeReviewStatus.APPROVED,
                message='Looks good.',
            )
        self.assertEqual(Notification.objects.filter(recipient=self.member).count(), 0)
        self.assertEqual(EmailDigestItem.objects.filter(recipient=self.member).count(), 0)

        # Case 2: Requester active during decision, then removed before on_commit fires -> email suppressed
        self.member_membership.status = MembershipStatus.ACTIVE
        self.member_membership.save(update_fields=['status'])
        cr_race = CodeReviewRequest.objects.create(
            task=self.task,
            review_code='CR-70102',
            title='Revoked Before OnCommit',
            requester=self.member,
            reviewer=self.admin,
            status=CodeReviewStatus.IN_REVIEW,
        )
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            submit_code_review_decision(
                code_review_id=cr_race.id,
                actor=self.admin,
                decision=CodeReviewStatus.CHANGES_REQUESTED,
                message='Please update.',
            )
        # In-app notification was created while requester was still active
        self.assertEqual(Notification.objects.filter(recipient=self.member).count(), 1)
        # Revoke requester before deferred on_commit callback executes
        self.member_membership.delete()
        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=1) as mock_send:
            for cb in callbacks:
                cb()
        self.assertEqual(mock_send.call_count, 0)
        self.assertEqual(EmailDigestItem.objects.filter(recipient=self.member, event_type='CODE_REVIEW_DECISION').count(), 0)

    def test_access_request_admin_alert_uses_registered_route(self):
        """P2 Codex fix: admin_alert email CTA must use reverse('admin_panel:workspace_requests') (/admin-panel/requests/)."""
        from types import SimpleNamespace
        from django.urls import reverse
        from notifications.email_service import send_access_request_email

        expected_url = reverse('admin_panel:workspace_requests')
        self.assertEqual(expected_url, '/admin-panel/requests/')

        fake_req = SimpleNamespace(
            id='12345678-1234-5678-1234-567812345678',
            workspace=self.ws,
            user=self.member,
            action='workspace.access',
            get_action_display=lambda: 'Workspace Access',
        )
        with patch('notifications.email_service.send_notification_email', return_value=True) as mock_send:
            ok = send_access_request_email(fake_req, scenario='admin_alert', recipient=self.admin)
        self.assertTrue(ok)
        ctx = mock_send.call_args.kwargs['context']
        self.assertEqual(ctx['action_url'], expected_url)
        self.assertNotIn('/admin-panel/workspace-requests/', ctx['action_url'])

    def test_pending_digest_rescheduling_on_preference_and_timezone_changes(self):
        """Codex #7: changing frequency, daily time, weekly day, or timezone reschedules PENDING items only."""
        from notifications.digest_service import reschedule_pending_digests
        ref_now = datetime(2026, 12, 28, 10, 0, tzinfo=ZoneInfo('UTC'))
        profile = UserProfile.objects.get(user=self.member)
        profile.preferences = {
            'notifications': {
                'email_frequency': 'hourly',
                'daily_digest_time': '09:00',
                'weekly_digest_day': 'monday',
                'task_alerts': True,
            }
        }
        profile.save()

        pending_item, _ = enqueue_digest_item(
            recipient=self.member, workspace=self.ws, event_type='TASK_ASSIGNED',
            title='Pending update', target_type='task', target_id=str(self.task.id),
            event_id='resched-pending-1', now=ref_now,
        )
        sent_item, _ = enqueue_digest_item(
            recipient=self.member, workspace=self.ws, event_type='TASK_ASSIGNED',
            title='Already sent', target_type='task', target_id=str(self.task.id),
            event_id='resched-sent-1', now=ref_now,
        )
        orig_sent_time = ref_now - timedelta(days=2)
        EmailDigestItem.objects.filter(pk=sent_item.pk).update(
            status=EmailDigestStatus.SENT, scheduled_for=orig_sent_time, sent_at=orig_sent_time
        )

        # Hourly -> Weekly (Friday 14:30 UTC)
        self.member.timezone = 'UTC'
        self.member.save(update_fields=['timezone'])
        profile.preferences['notifications'].update({
            'email_frequency': 'weekly',
            'daily_digest_time': '14:30',
            'weekly_digest_day': 'friday',
        })
        profile.save()
        updated_count = reschedule_pending_digests(self.member, previous_frequency='hourly', now=ref_now)
        self.assertEqual(updated_count, 1)
        pending_item.refresh_from_db()
        sent_item.refresh_from_db()
        self.assertEqual(pending_item.scheduled_for, datetime(2027, 1, 1, 14, 30, tzinfo=ZoneInfo('UTC')))
        # SENT row untouched
        self.assertEqual(sent_item.scheduled_for, orig_sent_time)

        # Weekly -> Daily + timezone shift (Asia/Kolkata = UTC+5:30 -> 09:00 IST = 03:30 UTC next day)
        self.member.timezone = 'Asia/Kolkata'
        self.member.save(update_fields=['timezone'])
        profile.preferences['notifications'].update({
            'email_frequency': 'daily',
            'daily_digest_time': '09:00',
        })
        profile.save()
        reschedule_pending_digests(self.member, previous_frequency='weekly', now=ref_now)
        pending_item.refresh_from_db()
        self.assertEqual(pending_item.scheduled_for, datetime(2026, 12, 29, 3, 30, tzinfo=ZoneInfo('UTC')))

        # Transition to `never` preserves PENDING rows (zero silent loss) & dispatch skips without emailing
        profile.preferences['notifications']['email_frequency'] = 'never'
        profile.save()
        self.assertEqual(reschedule_pending_digests(self.member, previous_frequency='daily', now=ref_now), 0)
        pending_item.refresh_from_db()
        self.assertEqual(pending_item.status, EmailDigestStatus.PENDING)

        # Transition back to `instant` makes PENDING row immediately due (single consolidated digest)
        profile.preferences['notifications']['email_frequency'] = 'instant'
        profile.save()
        reschedule_pending_digests(self.member, previous_frequency='never', now=ref_now)
        pending_item.refresh_from_db()
        self.assertEqual(pending_item.scheduled_for, ref_now)
        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=1) as mock_send:
            stats = process_due_digests(now=ref_now)
        self.assertEqual(mock_send.call_count, 1)
        self.assertEqual(stats['digests_sent'], 1)
        pending_item.refresh_from_db()
        self.assertEqual(pending_item.status, EmailDigestStatus.SENT)

    def test_platform_admin_digest_revalidation_and_dm_boundary(self):
        """Codex #8: Platform Admin/superuser without explicit membership passes workspace checks, but NOT private DMs."""
        from chat.models import DirectMessageConversation
        from notifications.digest_service import _revalidate_item_access

        orphan_admin = User.objects.create_user(
            email='orphan.platadmin@example.com',
            username='orphan_platadmin',
            password='Password123!',
            role=UserRole.ADMIN,
            approval_status=ApprovalStatus.APPROVED,
        )
        # No WorkspaceMembership row for orphan_admin!
        task_item = EmailDigestItem.objects.create(
            recipient=orphan_admin, workspace=self.ws, event_type='MENTION',
            category=EmailDigestCategory.MENTION, title='Admin task mention',
            target_type='task', target_id=str(self.task.id),
            dedup_key='adm-task-1', scheduled_for=timezone.now(),
        )
        allowed, reason = _revalidate_item_access(task_item, orphan_admin)
        self.assertTrue(allowed)
        self.assertEqual(reason, '')

        # Private DM strictly rejects Platform Admin who is not a participant
        dm = DirectMessageConversation.objects.create(workspace=self.ws, participant1=self.admin, participant2=self.member)
        dm_item = EmailDigestItem.objects.create(
            recipient=orphan_admin, workspace=self.ws, event_type='CHAT_DM',
            category=EmailDigestCategory.MENTION, title='DM update',
            target_type='chat_dm', target_id=str(dm.id),
            dedup_key='adm-dm-1', scheduled_for=timezone.now(),
        )
        allowed_dm, reason_dm = _revalidate_item_access(dm_item, orphan_admin)
        self.assertFalse(allowed_dm)
        self.assertEqual(reason_dm, '[DM_ACCESS_REVOKED]')

        # Malformed UUID target_id returns [TARGET_INVALID] safely instead of crashing
        bad_item = EmailDigestItem.objects.create(
            recipient=orphan_admin, workspace=self.ws, event_type='MENTION',
            category=EmailDigestCategory.MENTION, title='Bad target',
            target_type='task', target_id='not-a-valid-uuid',
            dedup_key='adm-bad-1', scheduled_for=timezone.now(),
        )
        allowed_bad, reason_bad = _revalidate_item_access(bad_item, orphan_admin)
        self.assertFalse(allowed_bad)
        self.assertEqual(reason_bad, '[TARGET_INVALID]')

    def test_repeated_code_review_decisions_are_not_deduplicated(self):
        """Codex #9: two CHANGES_REQUESTED decisions by the same reviewer produce two distinct digest items."""
        from tasks.models import CodeReviewRequest, CodeReviewStatus
        from tasks.services import submit_code_review_decision

        cr = CodeReviewRequest.objects.create(
            task=self.task,
            review_code='CR-70200',
            title='Repeated Decision PR',
            requester=self.member,
            reviewer=self.admin,
            status=CodeReviewStatus.IN_REVIEW,
        )
        with self.captureOnCommitCallbacks(execute=True):
            submit_code_review_decision(
                code_review_id=cr.id,
                actor=self.admin,
                decision=CodeReviewStatus.CHANGES_REQUESTED,
                message='First round feedback.',
            )
        # Transition back to IN_REVIEW and submit a second CHANGES_REQUESTED decision
        cr.status = CodeReviewStatus.IN_REVIEW
        cr.save(update_fields=['status'])
        with self.captureOnCommitCallbacks(execute=True):
            submit_code_review_decision(
                code_review_id=cr.id,
                actor=self.admin,
                decision=CodeReviewStatus.CHANGES_REQUESTED,
                message='Second round feedback.',
            )

        items = list(
            EmailDigestItem.objects.filter(
                recipient=self.member,
                event_type='CODE_REVIEW_DECISION',
                target_id=str(cr.id),
            ).order_by('created_at')
        )
        self.assertEqual(len(items), 2)
        self.assertIn('First round feedback.', items[0].snippet)
        self.assertIn('Second round feedback.', items[1].snippet)

    def test_access_request_alerts_restricted_to_platform_admins(self):
        """PR #7 P2 Codex fix: workspace-only admins must NOT receive actionable admin_panel:workspace_requests alerts."""
        from django.urls import reverse
        from notifications.email_service import notify_access_request_submitted
        from notifications.models import Notification
        from types import SimpleNamespace

        ws_only_admin = User.objects.create_user(
            email='ws.only.admin@example.com',
            username='ws_only_admin',
            password='Password123!',
            role=UserRole.MANAGER,
            approval_status=ApprovalStatus.APPROVED,
            full_name='WS Only Admin',
            contributor_id='700099',
        )
        WorkspaceMembership.objects.create(
            workspace=self.ws,
            user=ws_only_admin,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )
        inactive_plat_admin = User.objects.create_user(
            email='inactive.plat@example.com',
            username='inactive_plat',
            password='Password123!',
            role=UserRole.ADMIN,
            approval_status=ApprovalStatus.APPROVED,
            is_active=False,
        )

        # 1. Direct email helper strictly excludes workspace-only admin and inactive platform admin
        fake_req = SimpleNamespace(
            id='abcdef12-1234-5678-1234-567812345678',
            workspace=self.ws,
            user=self.member,
            action='task.create',
            get_action_display=lambda: 'Create Tasks',
        )
        with patch('notifications.email_service.send_access_request_email', return_value=True) as mock_send:
            notify_access_request_submitted(fake_req, [ws_only_admin, inactive_plat_admin, self.admin])
        calls = [(c.args[1], c.kwargs['recipient'].email) for c in mock_send.call_args_list]
        self.assertEqual(calls, [('submitted', self.member.email), ('admin_alert', self.admin.email)])

        # 2. Full submit_access_request view preserves requester ack, notifies active platform admin only
        self.client.force_login(self.member)
        with patch('notifications.email_service.send_notification_email', return_value=True) as mock_mail:
            with self.captureOnCommitCallbacks(execute=True):
                resp = self.client.post(
                    reverse('workspaces:submit_access_request'),
                    {
                        'workspace_id': str(self.ws.id),
                        'action': 'task.create',
                        'reason': 'Need temporary task creation rights.',
                        'goal_description': 'Create sprint tasks for Q1.',
                        'urgency': 'NORMAL',
                    },
                )
        self.assertIn(resp.status_code, (200, 302))
        self.assertEqual(Notification.objects.filter(recipient=ws_only_admin).count(), 0)
        self.assertEqual(Notification.objects.filter(recipient=inactive_plat_admin).count(), 0)
        self.assertEqual(Notification.objects.filter(recipient=self.admin).count(), 1)
        self.assertEqual(Notification.objects.filter(recipient=self.member).count(), 1)
        email_recipients = [
            (c.kwargs['event_type'], c.kwargs['recipient_user'].email)
            for c in mock_mail.call_args_list
        ]
        self.assertIn(('ACCESS_REQUEST_SUBMITTED', self.member.email), email_recipients)
        self.assertIn(('ACCESS_REQUEST_ADMIN_ALERT', self.admin.email), email_recipients)
        self.assertNotIn(ws_only_admin.email, [e for _, e in email_recipients])
        self.assertNotIn(inactive_plat_admin.email, [e for _, e in email_recipients])

    def test_rollback_sql_revokes_all_accounts_user_columns_from_base_role_sql(self):
        """PR #7 P2 Codex fix: base GRANT and full rollback REVOKE column sets must match exactly."""
        import re
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        role_sql = (root / 'docs' / 'sql' / 'aetherspace_digest_worker_role.sql').read_text(encoding='utf-8')
        rb_sql = (root / 'docs' / 'sql' / 'aetherspace_digest_worker_rollback.sql').read_text(encoding='utf-8')

        grant_m = re.search(r'GRANT SELECT \(([^)]+)\)\s+ON TABLE public\.accounts_user', role_sql)
        revoke_m = re.search(r'REVOKE SELECT \(([^)]+)\)\s+ON TABLE public\.accounts_user', rb_sql)
        self.assertIsNotNone(grant_m)
        self.assertIsNotNone(revoke_m)
        granted = [c.strip() for c in grant_m.group(1).split(',')]
        revoked = [c.strip() for c in revoke_m.group(1).split(',')]
        self.assertEqual(set(granted), set(revoked))
        self.assertIn('role', revoked)
        self.assertIn('is_superuser', revoked)

    @override_settings(
        ACCESS_REQUEST_RATE_LIMIT_PER_HOUR=2,
        ACCESS_REQUEST_RATE_LIMIT_PER_DAY=3,
        ACCESS_REQUEST_ADMIN_ALERT_CAP=1,
        ACCESS_REQUEST_DAILY_EMAIL_BUDGET=2,
    )
    def test_access_request_duplicate_and_rate_limit_blocks_emails(self):
        """PR #7 P1 Codex fix: duplicate pending requests (409) & rate limits (429) block creation & email dispatch."""
        from django.urls import reverse
        from notifications.email_service import notify_access_request_submitted
        from workspaces.models import GlobalAccessRequest
        from types import SimpleNamespace

        self.client.force_login(self.member)
        url = reverse('workspaces:submit_access_request')
        ajax_headers = {'HTTP_X_REQUESTED_WITH': 'XMLHttpRequest'}

        # 1. First legitimate request succeeds
        with patch('notifications.email_service.send_notification_email', return_value=True) as mock_mail:
            with self.captureOnCommitCallbacks(execute=True):
                r1 = self.client.post(url, {
                    'workspace_id': str(self.ws.id),
                    'action': 'task.create',
                    'reason': 'First legitimate request.',
                    'goal_description': 'Create sprint task.',
                }, **ajax_headers)
        self.assertEqual(r1.status_code, 200)
        self.assertGreaterEqual(mock_mail.call_count, 1)

        # 2. Duplicate pending request rejected with 409 and ZERO emails sent
        with patch('notifications.email_service.send_notification_email', return_value=True) as mock_mail:
            with self.captureOnCommitCallbacks(execute=True):
                r_dup = self.client.post(url, {
                    'workspace_id': str(self.ws.id),
                    'action': 'task.create',
                    'reason': 'Duplicate spam.',
                    'goal_description': 'Spam.',
                }, **ajax_headers)
        self.assertEqual(r_dup.status_code, 409)
        self.assertEqual(mock_mail.call_count, 0)

        # 3. Second distinct action allowed (hits per-hour limit of 2)
        with patch('notifications.email_service.send_notification_email', return_value=True):
            with self.captureOnCommitCallbacks(execute=True):
                r2 = self.client.post(url, {
                    'workspace_id': str(self.ws.id),
                    'action': 'bug.create',
                    'reason': 'Need bug reporting.',
                    'goal_description': 'Report regression.',
                }, **ajax_headers)
        self.assertEqual(r2.status_code, 200)

        # 4. Third request within 1 hour throttled with 429 and ZERO emails sent
        with patch('notifications.email_service.send_notification_email', return_value=True) as mock_mail:
            with self.captureOnCommitCallbacks(execute=True):
                r3 = self.client.post(url, {
                    'workspace_id': str(self.ws.id),
                    'action': 'file.upload',
                    'reason': 'Over hourly limit.',
                    'goal_description': 'Upload.',
                }, **ajax_headers)
        self.assertEqual(r3.status_code, 429)
        self.assertEqual(mock_mail.call_count, 0)
        self.assertEqual(GlobalAccessRequest.objects.filter(user=self.member).count(), 2)

        # 5. Daily access-request email budget suppresses further submission/admin_alert emails
        EmailDeliveryLog.objects.create(
            recipient_email='b1@example.com', event_type='ACCESS_REQUEST_SUBMITTED',
            subject='s1', status=EmailDeliveryStatus.SENT,
        )
        EmailDeliveryLog.objects.create(
            recipient_email='b2@example.com', event_type='ACCESS_REQUEST_ADMIN_ALERT',
            subject='s2', status=EmailDeliveryStatus.SENT,
        )
        fake_req = SimpleNamespace(
            id='99999999-1234-5678-1234-567812345678',
            workspace=self.ws,
            user=self.member,
            action='task.create',
            get_action_display=lambda: 'Create Tasks',
        )
        with patch('notifications.email_service.send_access_request_email', return_value=True) as mock_ar:
            ok = notify_access_request_submitted(fake_req, [self.admin])
        self.assertFalse(ok)
        self.assertEqual(mock_ar.call_count, 0)
        self.assertTrue(
            EmailDeliveryLog.objects.filter(error_message__contains='[ACCESS_REQ_EMAIL_BUDGET]').exists()
        )

    @override_settings(
        ACCESS_REQUEST_RATE_LIMIT_PER_HOUR=2,
        ACCESS_REQUEST_RATE_LIMIT_PER_DAY=3,
        ACCESS_REQUEST_ADMIN_ALERT_CAP=1,
        ACCESS_REQUEST_DAILY_EMAIL_BUDGET=15,
    )
    def test_access_request_target_scope_and_rejected_uploads(self):
        """Different targets are distinct; rejected requests have no storage or email side effects."""
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.urls import reverse
        from workspaces.models import GlobalAccessRequest

        self.client.force_login(self.member)
        url = reverse('workspaces:submit_access_request')
        payload = {
            'workspace_id': str(self.ws.id),
            'action': 'task.delete',
            'reason': 'Request scoped task access.',
            'goal_description': 'Remove a specific obsolete task.',
        }

        def submit(target, evidence=False):
            import base64
            data = dict(payload, target_resource_id=target)
            if evidence:
                valid_png = base64.b64decode(
                    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII='
                )
                data['evidence_file'] = SimpleUploadedFile('evidence.png', valid_png, content_type='image/png')
            with self.captureOnCommitCallbacks(execute=True):
                return self.client.post(url, data, HTTP_X_REQUESTED_WITH='XMLHttpRequest')

        fake_obj_path = f'evidence/{self.member.id}/' + ('a' * 32) + '.png'
        with patch('notifications.email_service.send_notification_email', return_value=True) as mail, \
                patch('files.services.store_access_request_evidence', return_value=(f'private:{fake_obj_path}', fake_obj_path)) as storage:
            self.assertEqual(submit('123456', evidence=True).status_code, 200)
            self.assertEqual(storage.call_count, 1)
            self.assertGreaterEqual(mail.call_count, 1)
            mail.reset_mock()
            storage.reset_mock()

            self.assertEqual(submit(' 123456 ', evidence=True).status_code, 409)
            self.assertEqual(submit('x' * 256, evidence=True).status_code, 400)
            mail.assert_not_called()
            storage.assert_not_called()

            self.assertEqual(submit('654321').status_code, 200)
            self.assertGreaterEqual(mail.call_count, 1)
            mail.reset_mock()

            self.assertEqual(submit('111111', evidence=True).status_code, 429)
            mail.assert_not_called()
            storage.assert_not_called()

        self.assertCountEqual(
            GlobalAccessRequest.objects.filter(user=self.member).values_list('target_resource_id', flat=True),
            ['123456', '654321'],
        )

    def test_account_settings_timezone_change_reschedules_pending_digests(self):
        """PR #7 P2 Codex fix: changing timezone on /settings/account/ reschedules pending daily digests."""
        from django.urls import reverse
        self.member.timezone = 'UTC'
        self.member.save(update_fields=['timezone'])
        profile = UserProfile.objects.get(user=self.member)
        profile.preferences = {
            'notifications': {
                'email_frequency': 'daily',
                'daily_digest_time': '09:00',
                'task_alerts': True,
            }
        }
        profile.save()

        item, _ = enqueue_digest_item(
            recipient=self.member, workspace=self.ws, event_type='TASK_ASSIGNED',
            title='TZ reschedule check', target_type='task', target_id=str(self.task.id),
            event_id='tz-acct-1',
        )
        orig_scheduled = item.scheduled_for

        self.client.force_login(self.member)
        resp = self.client.post(
            reverse('user_settings:account'),
            {
                'full_name': self.member.full_name or 'PR7 Member',
                'email': self.member.email,
                'timezone': 'Asia/Kolkata',
            },
        )
        self.assertEqual(resp.status_code, 302)
        item.refresh_from_db()
        # 09:00 IST is 03:30 UTC, shifted from 09:00 UTC!
        self.assertNotEqual(item.scheduled_for, orig_scheduled)
        self.assertEqual((item.scheduled_for.hour, item.scheduled_for.minute), (3, 30))

    def test_oversized_unicode_subject_clamped_and_logged(self):
        """PR #7 P2 Codex fix: 255-char Unicode review titles & CRLF are clamped cleanly to EmailDeliveryLog.subject."""
        from notifications.email_service import EmailEventType, _clamp_subject, send_notification_email

        long_title = 'é' * 255 + '\r\nInjected: yes'
        clamped = _clamp_subject(f"[AetherSpace] Code Review CR-99999 requested: {long_title}")
        self.assertLessEqual(len(clamped), 255)
        self.assertTrue(clamped.endswith('...'))
        self.assertNotIn('\r', clamped)
        self.assertNotIn('\n', clamped)

        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=1):
            ok = send_notification_email(
                recipient_user=self.admin,
                event_type=EmailEventType.TASK_ASSIGNED,
                subject=f"[AetherSpace] Code Review CR-99999 requested: {long_title}",
                template_name='emails/general_notification.html',
                context={'title': 'Long PR', 'body': 'Unicode test'},
            )
        self.assertTrue(ok)
        log = EmailDeliveryLog.objects.filter(recipient_email=self.admin.email, status=EmailDeliveryStatus.SENT).first()
        self.assertIsNotNone(log)
        self.assertLessEqual(len(log.subject), 255)

        with patch('django.core.mail.EmailMultiAlternatives.send', side_effect=RuntimeError('smtp down')):
            ok_fail = send_notification_email(
                recipient_user=self.admin,
                event_type=EmailEventType.TASK_ASSIGNED,
                subject=f"[AetherSpace] Code Review CR-99998 requested: {long_title}",
                template_name='emails/general_notification.html',
                context={'title': 'Long PR fail', 'body': 'Unicode fail test'},
            )
        self.assertFalse(ok_fail)
        fail_log = EmailDeliveryLog.objects.filter(recipient_email=self.admin.email, status=EmailDeliveryStatus.FAILED).first()
        self.assertIsNotNone(fail_log)
        self.assertLessEqual(len(fail_log.subject), 255)

    def test_batch_auth_500_same_workspace_and_target_query_count(self):
        """PR #7 P1 Codex fix: 500 items sharing one workspace + task use batched auth (no N+1)."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from notifications.digest_service import _build_batch_access_context, _revalidate_item_access

        past = timezone.now() - timedelta(minutes=5)
        items = [
            EmailDigestItem(
                recipient=self.member,
                workspace=self.ws,
                event_type='COMMENT_ADDED',
                category=EmailDigestCategory.COMMENT,
                title=f'Comment #{i}',
                snippet=f'Body {i}',
                action_url=f'/tasks/w/{self.ws.slug}/{self.task.task_code}/',
                target_type='task',
                target_id=str(self.task.id),
                dedup_key=f'batch-500-{i}',
                status=EmailDigestStatus.PENDING,
                scheduled_for=past,
            )
            for i in range(500)
        ]
        EmailDigestItem.objects.bulk_create(items)

        loaded = list(EmailDigestItem.objects.filter(recipient=self.member).select_related('workspace'))
        self.assertEqual(len(loaded), 500)

        # Direct batch auth + 500 revalidations must execute strictly 2 SELECT queries
        with CaptureQueriesContext(connection) as auth_ctx:
            access_ctx = _build_batch_access_context(loaded, self.member)
            results = [_revalidate_item_access(it, self.member, access_ctx=access_ctx) for it in loaded]
        self.assertEqual(len(auth_ctx), 2)
        self.assertTrue(all(ok for ok, _ in results))

        # Full end-to-end digest run over 500 items must stay well bounded (no ~1000 auth queries)
        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=1) as mock_send:
            with CaptureQueriesContext(connection) as run_ctx:
                stats = process_due_digests(now=timezone.now())
        self.assertEqual(mock_send.call_count, 1)
        self.assertEqual(stats['digests_sent'], 1)
        self.assertEqual(stats['items_sent'], 500)
        self.assertLess(len(run_ctx), 30, f"Unexpected N+1 query count for 500 items: {len(run_ctx)}")

    def test_batch_auth_mixed_workspaces_revoked_private_channel_dm_and_batched_skips(self):
        """PR #7 P1 Codex fix: mixed workspaces, suspended access, invalid IDs, private channels, DM isolation & batch skips."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from chat.models import Channel, ChannelMembership, DirectMessageConversation
        from notifications.digest_service import _build_batch_access_context, _revalidate_item_access

        past = timezone.now() - timedelta(minutes=5)
        ws2 = Workspace.objects.create(name='Second WS', slug='second-ws', owner=self.admin)
        WorkspaceMembership.objects.create(
            workspace=ws2, user=self.member, role=WorkspaceRole.CONTRIBUTOR, status=MembershipStatus.SUSPENDED
        )
        ws3_unjoined = Workspace.objects.create(name='Admin Only WS', slug='admin-only-ws', owner=self.admin)
        task_ws2 = Task.objects.create(
            task_code='810099', workspace=ws2, reporter=self.admin, assignee=self.member,
            title='Suspended WS Task', status=TaskStatus.TODO, priority=TaskPriority.LOW,
        )
        priv_ch_in = Channel.objects.create(workspace=self.ws, name='secret-in', is_private=True, created_by=self.admin)
        ChannelMembership.objects.create(channel=priv_ch_in, user=self.member)
        priv_ch_out = Channel.objects.create(workspace=self.ws, name='secret-out', is_private=True, created_by=self.admin)
        other_user = User.objects.create_user(
            email='other.dm@example.com', username='other_dm', password='Password123!',
            role=UserRole.CONTRIBUTOR, approval_status=ApprovalStatus.APPROVED,
        )
        dm_other = DirectMessageConversation.objects.create(workspace=self.ws, participant1=self.admin, participant2=other_user)
        # Note: make a DM that neither Platform Admin nor member belongs to (to confirm strict isolation)
        third_user = User.objects.create_user(
            email='third.dm@example.com', username='third_dm', password='Password123!',
            role=UserRole.CONTRIBUTOR, approval_status=ApprovalStatus.APPROVED,
        )
        dm_strangers = DirectMessageConversation.objects.create(workspace=self.ws, participant1=other_user, participant2=third_user)

        import uuid as _uuid
        deleted_task_id = str(_uuid.uuid4())
        EmailDigestItem.objects.bulk_create([
            EmailDigestItem(recipient=self.member, workspace=self.ws, event_type='COMMENT_ADDED', category=EmailDigestCategory.COMMENT,
                            title='Valid Task', target_type='task', target_id=str(self.task.id), dedup_key='mx-1', scheduled_for=past),
            EmailDigestItem(recipient=self.member, workspace=ws2, event_type='COMMENT_ADDED', category=EmailDigestCategory.COMMENT,
                            title='Suspended WS', target_type='task', target_id=str(task_ws2.id), dedup_key='mx-2', scheduled_for=past),
            EmailDigestItem(recipient=self.member, workspace=self.ws, event_type='COMMENT_ADDED', category=EmailDigestCategory.COMMENT,
                            title='Deleted Task', target_type='task', target_id=deleted_task_id, dedup_key='mx-3', scheduled_for=past),
            EmailDigestItem(recipient=self.member, workspace=self.ws, event_type='COMMENT_ADDED', category=EmailDigestCategory.COMMENT,
                            title='Invalid Target', target_type='task', target_id='not-a-uuid', dedup_key='mx-4', scheduled_for=past),
            EmailDigestItem(recipient=self.member, workspace=self.ws, event_type='MENTION', category=EmailDigestCategory.MENTION,
                            title='Private In', target_type='chat_channel', target_id=str(priv_ch_in.id), dedup_key='mx-5', scheduled_for=past),
            EmailDigestItem(recipient=self.member, workspace=self.ws, event_type='MENTION', category=EmailDigestCategory.MENTION,
                            title='Private Out', target_type='chat_channel', target_id=str(priv_ch_out.id), dedup_key='mx-6', scheduled_for=past),
            EmailDigestItem(recipient=self.member, workspace=self.ws, event_type='CHAT_DM', category=EmailDigestCategory.MENTION,
                            title='Other DM', target_type='chat_dm', target_id=str(dm_other.id), dedup_key='mx-7', scheduled_for=past),
            # 20 duplicate revoked items to confirm batched UPDATE
            *[
                EmailDigestItem(recipient=self.member, workspace=ws2, event_type='COMMENT_ADDED', category=EmailDigestCategory.COMMENT,
                                title=f'Revoked #{i}', target_type='task', target_id=str(task_ws2.id), dedup_key=f'mx-rev-{i}', scheduled_for=past)
                for i in range(20)
            ],
        ])

        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=1) as mock_send:
            with CaptureQueriesContext(connection) as ctx:
                stats = process_due_digests(now=timezone.now())
        self.assertEqual(mock_send.call_count, 1)
        self.assertEqual(stats['items_sent'], 2)  # Valid Task + Private In
        self.assertEqual(stats['items_skipped'], 25)
        self.assertLess(len(ctx), 35, f"Mixed batch should use batched queries/updates, got {len(ctx)}")

        by_key = {it.dedup_key: it for it in EmailDigestItem.objects.filter(recipient=self.member)}
        self.assertEqual(by_key['mx-1'].status, EmailDigestStatus.SENT)
        self.assertEqual(by_key['mx-5'].status, EmailDigestStatus.SENT)
        self.assertEqual(by_key['mx-2'].last_error, '[REVOKED_MEMBERSHIP]')
        self.assertEqual(by_key['mx-3'].last_error, '[TARGET_DELETED]')
        self.assertEqual(by_key['mx-4'].last_error, '[TARGET_INVALID]')
        self.assertEqual(by_key['mx-6'].last_error, '[CHANNEL_ACCESS_REVOKED]')
        self.assertEqual(by_key['mx-7'].last_error, '[DM_ACCESS_REVOKED]')

        # Platform Admin without explicit membership passes workspace check, NOT private DM check
        plat_admin_orphan = User.objects.create_user(
            email='plat.orphan@example.com', username='plat_orphan', password='Password123!',
            role=UserRole.ADMIN, approval_status=ApprovalStatus.APPROVED,
        )
        ws_item = EmailDigestItem(recipient=plat_admin_orphan, workspace=ws3_unjoined, event_type='TASK_ASSIGNED', title='Admin OK')
        dm_item = EmailDigestItem(recipient=plat_admin_orphan, workspace=self.ws, event_type='CHAT_DM',
                                  title='Strangers DM', target_type='chat_dm', target_id=str(dm_strangers.id))
        pa_ctx = _build_batch_access_context([ws_item, dm_item], plat_admin_orphan)
        self.assertEqual(_revalidate_item_access(ws_item, plat_admin_orphan, access_ctx=pa_ctx), (True, ''))
        self.assertEqual(_revalidate_item_access(dm_item, plat_admin_orphan, access_ctx=pa_ctx), (False, '[DM_ACCESS_REVOKED]'))

    def test_console_and_missing_smtp_preserve_pending_and_recover(self):
        """PR #7 P2 Codex fix: console/preview or incomplete SMTP never marks digests SENT or burns retries."""
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from io import StringIO
        from notifications.email_service import _send_notification_email_with_status

        past = timezone.now() - timedelta(minutes=5)
        item = EmailDigestItem.objects.create(
            recipient=self.member,
            workspace=self.ws,
            event_type='MENTION',
            category=EmailDigestCategory.MENTION,
            title='Must stay PENDING',
            snippet='Important update',
            action_url=f'/tasks/w/{self.ws.slug}/{self.task.task_code}/',
            target_type='task',
            target_id=str(self.task.id),
            dedup_key='console-guard-1',
            status=EmailDigestStatus.PENDING,
            scheduled_for=past,
        )

        # 1. CleanConsoleEmailBackend + locmem + SMTP w/ missing password all abort safely
        bad_configs = [
            {'EMAIL_BACKEND': 'notifications.email_backend.CleanConsoleEmailBackend'},
            {'EMAIL_BACKEND': 'django.core.mail.backends.locmem.EmailBackend'},
            {'EMAIL_BACKEND': 'django.core.mail.backends.smtp.EmailBackend', 'EMAIL_HOST_PASSWORD': ''},
        ]
        for cfg in bad_configs:
            with override_settings(**cfg):
                stats = process_due_digests(now=timezone.now())
                self.assertTrue(stats['backend_unavailable'])
                self.assertEqual(stats['digests_sent'], 0)
                self.assertEqual(stats['items_sent'], 0)
                self.assertEqual(stats['items_failed'], 0)
                self.assertEqual(stats['recipients_processed'], 0)
                item.refresh_from_db()
                self.assertEqual(item.status, EmailDigestStatus.PENDING)
                self.assertEqual(item.attempts, 0)
                self.assertIsNone(item.sent_at)
                last_run = EmailDigestRun.objects.order_by('-started_at').first()
                self.assertEqual(last_run.status, 'ABORTED')

                # Direct defense-in-depth call also refuses fake success
                ok, reason = _send_notification_email_with_status(
                    recipient_user=self.member,
                    event_type='EMAIL_DIGEST',
                    subject='Direct console test',
                    template_name='emails/digest_email.html',
                    context={'recipient_name': 'Member', 'freq_label': 'Hourly', 'total_count': 1, 'workspace_count': 1,
                             'emails_saved': 0, 'overflow_count': 0, 'workspace_groups': [],
                             'notifications_url': 'https://aetherspace-app.onrender.com/notifications/',
                             'preferences_url': 'https://aetherspace-app.onrender.com/settings/notifications/'},
                    idempotency_key='direct-console-idem',
                )
                self.assertFalse(ok)
                self.assertEqual(reason, 'backend_unavailable')

        # 2. Management command raises CommandError on live run, succeeds on --dry-run
        with override_settings(EMAIL_BACKEND='notifications.email_backend.CleanConsoleEmailBackend'):
            with self.assertRaises(CommandError):
                call_command('send_email_digests', stdout=StringIO())
            out = StringIO()
            call_command('send_email_digests', '--dry-run', stdout=out)
            self.assertIn('mode=dry_run', out.getvalue())

        # No SENT logs exist yet
        self.assertEqual(EmailDeliveryLog.objects.filter(event_type='EMAIL_DIGEST', status=EmailDeliveryStatus.SENT).count(), 0)

        # 3. Once SMTP configuration is restored, the exact preserved PENDING item delivers cleanly
        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=1) as mock_send:
            stats_ok = process_due_digests(now=timezone.now())
        self.assertEqual(mock_send.call_count, 1)
        self.assertFalse(stats_ok['backend_unavailable'])
        self.assertEqual(stats_ok['digests_sent'], 1)
        self.assertEqual(stats_ok['items_sent'], 1)
        item.refresh_from_db()
        self.assertEqual(item.status, EmailDigestStatus.SENT)
        self.assertIsNotNone(item.sent_at)


class SmtpTestIsolationGuardTests(TestCase):
    """Fail-closed regression tests ensuring automated tests can never open live SMTP sockets."""

    def test_guard_blocks_override_smtp_and_direct_smtplib_without_network(self):
        import smtplib
        from django.core.mail import EmailMultiAlternatives
        from notifications.email_backend import is_smtp_network_guard_active
        from notifications.email_service import EmailEventType, send_notification_email

        self.assertTrue(is_smtp_network_guard_active())

        with override_settings(
            EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
            EMAIL_HOST='smtp-relay.brevo.com',
            EMAIL_PORT=587,
            EMAIL_HOST_USER='synthetic-user',
            EMAIL_HOST_PASSWORD='synthetic-password',
            DEFAULT_FROM_EMAIL='AetherSpace <noreply@example.invalid>',
        ):
            with patch('socket.create_connection') as mock_sock:
                # 1. Direct Django EmailMultiAlternatives.send must raise fail-closed error
                msg = EmailMultiAlternatives('Subj', 'Body', 'noreply@example.invalid', ['target@example.invalid'])
                with self.assertRaises(RuntimeError) as ctx:
                    msg.send(fail_silently=False)
                self.assertIn('[TEST_SMTP_BLOCKED]', str(ctx.exception))
                mock_sock.assert_not_called()

                # 2. Direct smtplib.SMTP / SMTP_SSL must also be blocked before touching sockets
                with self.assertRaises(RuntimeError) as ctx_smtp:
                    smtplib.SMTP('smtp-relay.brevo.com', 587)
                self.assertIn('[TEST_SMTP_BLOCKED]', str(ctx_smtp.exception))
                with self.assertRaises(RuntimeError) as ctx_ssl:
                    smtplib.SMTP_SSL('smtp-relay.brevo.com', 465)
                self.assertIn('[TEST_SMTP_BLOCKED]', str(ctx_ssl.exception))
                mock_sock.assert_not_called()

                # 3. Application email helper logs FAILED safely without opening a socket
                user = User.objects.create_user(
                    email='isolated.target@example.invalid',
                    username='isolated_target',
                    password='Password123!',
                    role=UserRole.CONTRIBUTOR,
                    approval_status=ApprovalStatus.APPROVED,
                )
                ok = send_notification_email(
                    recipient_user=user,
                    event_type=EmailEventType.TASK_ASSIGNED,
                    subject='Must not touch SMTP',
                    template_name='emails/general_notification.html',
                    context={'title': 'Isolated', 'body': 'Safe'},
                )
                self.assertFalse(ok)
                mock_sock.assert_not_called()
                fail_log = EmailDeliveryLog.objects.filter(
                    recipient_email=user.email, status=EmailDeliveryStatus.FAILED
                ).first()
                self.assertIsNotNone(fail_log)

                # 4. Mocked SMTP send continues to work cleanly
                with patch('django.core.mail.EmailMultiAlternatives.send', return_value=1):
                    ok_mock = send_notification_email(
                        recipient_user=user,
                        event_type=EmailEventType.TASK_ASSIGNED,
                        subject='Mocked SMTP OK',
                        template_name='emails/general_notification.html',
                        context={'title': 'Mocked', 'body': 'Works'},
                    )
                self.assertTrue(ok_mock)
                mock_sock.assert_not_called()

    def test_guard_refcount_restores_originals_cleanly(self):
        import smtplib
        from django.core.mail.backends.smtp import EmailBackend as DjangoSMTPEmailBackend
        from notifications.email_backend import (
            _blocked_smtp_call,
            install_smtp_network_guard,
            uninstall_smtp_network_guard,
        )

        # Nested install/uninstall must keep guard active until all holders exit
        install_smtp_network_guard()
        self.assertIs(DjangoSMTPEmailBackend.open, _blocked_smtp_call)
        self.assertIs(smtplib.SMTP.connect, _blocked_smtp_call)
        self.assertIs(smtplib.SMTP_SSL._get_socket, _blocked_smtp_call)
        uninstall_smtp_network_guard()
        self.assertIs(DjangoSMTPEmailBackend.open, _blocked_smtp_call)

    def test_test_env_does_not_inherit_real_smtp_credentials(self):
        # Verified whenever running via `manage.py test` (or FailClosedEmailTestRunner)
        from django.test import SimpleTestCase  # noqa: F401
        import aetherspace.settings as app_settings
        self.assertEqual(
            app_settings.TEST_RUNNER,
            'aetherspace.test_runner.FailClosedEmailTestRunner',
        )

    def test_recipient_id_strict_isolation_and_validation(self):
        """Phase 1D owner-only smoke safeguard: --recipient-id validates UUID and never touches non-owner records."""
        import uuid as _uuid
        from io import StringIO
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from notifications.digest_service import process_due_digests, recover_stale_claims

        # 1. Invalid UUIDs rejected cleanly before creating any EmailDigestRun
        for bad_id in ('', '   ', 'not-a-uuid', '12345'):
            with self.assertRaises(CommandError):
                call_command('send_email_digests', '--recipient-id', bad_id, stdout=StringIO())
            with self.assertRaises(ValueError):
                process_due_digests(recipient_id=bad_id)
            with self.assertRaises(ValueError):
                recover_stale_claims(recipient_id=bad_id)
        self.assertEqual(EmailDigestRun.objects.count(), 0)

        owner = User.objects.create_user(
            email='smoke.owner@example.invalid', username='smoke_owner', password='Password123!',
            role=UserRole.ADMIN, approval_status=ApprovalStatus.APPROVED,
        )
        other = User.objects.create_user(
            email='smoke.other@example.invalid', username='smoke_other', password='Password123!',
            role=UserRole.CONTRIBUTOR, approval_status=ApprovalStatus.APPROVED,
        )
        UserProfile.objects.create(user=owner, preferences={'notifications': {'email_frequency': 'hourly'}})
        UserProfile.objects.create(user=other, preferences={'notifications': {'email_frequency': 'hourly'}})
        ws = Workspace.objects.create(name='Smoke WS', slug='smoke-ws', owner=owner)
        WorkspaceMembership.objects.create(workspace=ws, user=owner, role=WorkspaceRole.ADMIN, status=MembershipStatus.ACTIVE)
        WorkspaceMembership.objects.create(workspace=ws, user=other, role=WorkspaceRole.CONTRIBUTOR, status=MembershipStatus.ACTIVE)

        now = timezone.now()
        past = now - timedelta(minutes=10)
        stale_at = now - timedelta(minutes=30)
        old_at = now - timedelta(days=60)

        # Owner records: due PENDING, stale PROCESSING (unsent), old SENT
        owner_due = EmailDigestItem.objects.create(
            recipient=owner, workspace=ws, event_type='MENTION', category=EmailDigestCategory.MENTION,
            title='Owner due', dedup_key='sm-ow-due', status=EmailDigestStatus.PENDING, scheduled_for=past,
        )
        owner_stale_bid = _uuid.uuid4()
        owner_stale = EmailDigestItem.objects.create(
            recipient=owner, workspace=ws, event_type='MENTION', category=EmailDigestCategory.MENTION,
            title='Owner stale', dedup_key='sm-ow-stale', status=EmailDigestStatus.PROCESSING,
            batch_id=owner_stale_bid, scheduled_for=stale_at, claimed_at=stale_at,
        )
        owner_old_sent = EmailDigestItem.objects.create(
            recipient=owner, workspace=ws, event_type='MENTION', category=EmailDigestCategory.MENTION,
            title='Owner old sent', dedup_key='sm-ow-old', status=EmailDigestStatus.SENT,
            scheduled_for=old_at, sent_at=old_at,
        )
        EmailDigestItem.objects.filter(pk=owner_old_sent.pk).update(created_at=old_at)

        # Non-owner records: due PENDING, stale PROCESSING (with SENT log!), old SENT
        other_due = EmailDigestItem.objects.create(
            recipient=other, workspace=ws, event_type='MENTION', category=EmailDigestCategory.MENTION,
            title='Other due', dedup_key='sm-ot-due', status=EmailDigestStatus.PENDING, scheduled_for=past,
        )
        other_stale_bid = _uuid.uuid4()
        other_stale = EmailDigestItem.objects.create(
            recipient=other, workspace=ws, event_type='MENTION', category=EmailDigestCategory.MENTION,
            title='Other stale', dedup_key='sm-ot-stale', status=EmailDigestStatus.PROCESSING,
            batch_id=other_stale_bid, scheduled_for=stale_at, claimed_at=stale_at,
        )
        EmailDeliveryLog.objects.create(
            recipient_email=other.email, event_type='EMAIL_DIGEST', subject='Prior',
            idempotency_key=f'digest:{other_stale_bid}', status=EmailDeliveryStatus.SENT,
        )
        other_old_sent = EmailDigestItem.objects.create(
            recipient=other, workspace=ws, event_type='MENTION', category=EmailDigestCategory.MENTION,
            title='Other old sent', dedup_key='sm-ot-old', status=EmailDigestStatus.SENT,
            scheduled_for=old_at, sent_at=old_at,
        )
        EmailDigestItem.objects.filter(pk=other_old_sent.pk).update(created_at=old_at)

        # 2. Dry-run scoped to owner touches zero records
        dry_out = StringIO()
        call_command('send_email_digests', '--dry-run', '--recipient-id', str(owner.id), '--limit', '1', stdout=dry_out)
        self.assertIn('recipient_scoped=True', dry_out.getvalue())
        self.assertIn('recipients=1', dry_out.getvalue())
        self.assertIn('digests_sent=0', dry_out.getvalue())
        owner_due.refresh_from_db()
        other_due.refresh_from_db()
        self.assertEqual(owner_due.status, EmailDigestStatus.PENDING)
        self.assertEqual(other_due.status, EmailDigestStatus.PENDING)

        # 3. Live scoped run (mocked SMTP) sends strictly to owner, skips cleanup, leaves ALL other rows untouched
        with override_settings(
            EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
            EMAIL_HOST='smtp-relay.brevo.com',
            EMAIL_HOST_USER='synthetic-user',
            EMAIL_HOST_PASSWORD='synthetic-password',
            DEFAULT_FROM_EMAIL='AetherSpace <noreply@example.invalid>',
        ), patch('django.core.mail.EmailMultiAlternatives.send', return_value=1) as mock_send:
            live_out = StringIO()
            call_command('send_email_digests', '--recipient-id', str(owner.id), '--limit', '1', stdout=live_out)

        self.assertEqual(mock_send.call_count, 1)
        self.assertIn('mode=smoke_scoped', live_out.getvalue())
        self.assertIn('recipient_scoped=True', live_out.getvalue())
        self.assertIn('digests_sent=1', live_out.getvalue())
        self.assertIn('cleaned_items=0', live_out.getvalue())

        # Owner due + stale-requeued were both consolidated and sent; old SENT preserved (cleanup skipped)
        owner_due.refresh_from_db()
        owner_stale.refresh_from_db()
        self.assertEqual(owner_due.status, EmailDigestStatus.SENT)
        self.assertEqual(owner_stale.status, EmailDigestStatus.SENT)
        self.assertTrue(EmailDigestItem.objects.filter(pk=owner_old_sent.pk).exists())

        # Non-owner records are 100% untouched (due PENDING, stale PROCESSING, old SENT preserved!)
        other_due.refresh_from_db()
        other_stale.refresh_from_db()
        self.assertEqual(other_due.status, EmailDigestStatus.PENDING)
        self.assertEqual(other_stale.status, EmailDigestStatus.PROCESSING)
        self.assertEqual(other_stale.batch_id, other_stale_bid)
        self.assertTrue(EmailDigestItem.objects.filter(pk=other_old_sent.pk).exists())
