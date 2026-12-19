from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.models import ApprovalStatus, UserRole
from admin_panel.models import AuditLog
from core.models import (
    SupportActivity,
    SupportCategory,
    SupportInternalNote,
    SupportPriority,
    SupportRequest,
    SupportResponse,
    SupportStatus,
)
from notifications.models import EmailDeliveryLog, EmailDeliveryStatus
from workspaces.models import MembershipStatus, Workspace, WorkspaceMembership, WorkspaceRole

User = get_user_model()


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class PublicPagesAndSupportSystemTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.password = 'SecurePass123!'

        self.admin_user = User.objects.create_user(
            email='platform.admin@example.com',
            password=self.password,
            full_name='Platform Admin',
            role=UserRole.ADMIN,
            approval_status=ApprovalStatus.APPROVED,
            is_verified=True,
            is_staff=True,
        )
        self.contributor = User.objects.create_user(
            email='contrib.one@example.com',
            password=self.password,
            full_name='Contributor One',
            role=UserRole.CONTRIBUTOR,
            approval_status=ApprovalStatus.APPROVED,
            is_verified=True,
        )
        self.other_contributor = User.objects.create_user(
            email='contrib.two@example.com',
            password=self.password,
            full_name='Contributor Two',
            role=UserRole.CONTRIBUTOR,
            approval_status=ApprovalStatus.APPROVED,
            is_verified=True,
        )

    def test_public_pages_and_navigation_integration(self):
        landing_resp = self.client.get(reverse('core:landing'))
        self.assertEqual(landing_resp.status_code, 200)
        self.assertContains(landing_resp, reverse('core:contact'))
        self.assertContains(landing_resp, reverse('core:privacy'))
        self.assertContains(landing_resp, reverse('core:terms'))
        self.assertContains(landing_resp, 'MIT License')
        self.assertNotContains(landing_resp, 'data-proposed=')

        privacy_resp = self.client.get(reverse('core:privacy'))
        self.assertEqual(privacy_resp.status_code, 200)
        self.assertContains(privacy_resp, 'Yaswanth Munagoti')
        self.assertContains(privacy_resp, 'December 31, 2026')
        self.assertContains(privacy_resp, '.xlsx')

        terms_resp = self.client.get(reverse('core:terms'))
        self.assertEqual(terms_resp.status_code, 200)
        self.assertContains(terms_resp, 'Copyright (c) 2026 Yaswanth Munagoti')

        about_resp = self.client.get(reverse('core:about'))
        self.assertEqual(about_resp.status_code, 200)
        self.assertContains(about_resp, 'MIT License')
        self.assertContains(about_resp, reverse('core:contact'))

        login_resp = self.client.get(reverse('accounts:login'))
        self.assertEqual(login_resp.status_code, 200)
        self.assertNotContains(login_resp, 'admin@aetherspace.dev')
        self.assertContains(login_resp, reverse('core:contact'))

        reg_resp = self.client.get(reverse('accounts:register'))
        self.assertEqual(reg_resp.status_code, 200)
        self.assertNotContains(reg_resp, 'yaswanth', html=False)
        self.assertContains(reg_resp, reverse('core:terms'))
        self.assertContains(reg_resp, reverse('core:privacy'))

        err_resp = self.client.get(reverse('core:test_404'))
        self.assertEqual(err_resp.status_code, 404)
        self.assertContains(err_resp, reverse('core:contact'), status_code=404)

    def test_guest_support_submission_and_emails(self):
        mail.outbox.clear()
        resp = self.client.post(reverse('core:contact'), {
            'full_name': 'Locked Out Guest',
            'email': 'guest.user@example.com',
            'contributor_id': '',
            'category': SupportCategory.ACCOUNT_LOGIN,
            'subject': 'Pending approval question',
            'description': 'I registered yesterday and want to verify my account approval queue.',
        }, follow=True)
        self.assertEqual(resp.status_code, 200)

        ticket = SupportRequest.objects.get(email='guest.user@example.com')
        self.assertTrue(ticket.ticket_code.startswith('SUP-'))
        self.assertIsNone(ticket.requester)
        self.assertContains(resp, ticket.ticket_code)

        # Should send 1 confirmation to guest + 1 admin alert to platform admin
        self.assertEqual(len(mail.outbox), 2)
        recipients = {msg.to[0] for msg in mail.outbox}
        self.assertIn('guest.user@example.com', recipients)
        self.assertIn(self.admin_user.email, recipients)
        self.assertTrue(EmailDeliveryLog.objects.filter(
            recipient_email='guest.user@example.com',
            status=EmailDeliveryStatus.SENT,
        ).exists())

    def test_authenticated_submission_binds_account_identity(self):
        self.client.force_login(self.contributor)
        resp = self.client.post(reverse('core:contact'), {
            'full_name': 'Spoof Attempt',
            'email': 'spoof@example.com',
            'contributor_id': '99999C',
            'category': SupportCategory.PLATFORM_ISSUE,
            'subject': 'Sidebar layout glitch on narrow viewport',
            'description': 'Sidebar collapses prematurely when switching between two workspaces.',
        }, follow=True)
        self.assertEqual(resp.status_code, 200)
        ticket = SupportRequest.objects.get(requester=self.contributor)
        self.assertEqual(ticket.email, self.contributor.email)
        self.assertEqual(ticket.contributor_id, self.contributor.contributor_id)

    def test_honeypot_duplicate_and_rate_limit_protection(self):
        # 1. Honeypot
        spam_resp = self.client.post(reverse('core:contact'), {
            'full_name': 'Bot User',
            'email': 'bot@example.com',
            'category': SupportCategory.GENERAL_FEEDBACK,
            'subject': 'Buy links fast',
            'description': 'Automated spam message content long enough to pass min length.',
            'website': 'https://spam.example.com',
        })
        self.assertEqual(spam_resp.status_code, 400)
        self.assertEqual(SupportRequest.objects.count(), 0)

        # 2. Duplicate within 5 minutes
        payload = {
            'full_name': 'Normal User',
            'email': 'normal@example.com',
            'category': SupportCategory.PLATFORM_ISSUE,
            'subject': 'Duplicate submission subject',
            'description': 'First submission description explaining an issue clearly.',
        }
        first = self.client.post(reverse('core:contact'), payload)
        self.assertEqual(first.status_code, 302)
        dup = self.client.post(reverse('core:contact'), payload)
        self.assertEqual(dup.status_code, 400)
        self.assertEqual(SupportRequest.objects.count(), 1)

        # 3. IP rate limit (>= 5 within 15 minutes -> 429)
        for i in range(4):
            r = self.client.post(reverse('core:contact'), {
                'full_name': 'Normal User',
                'email': f'user{i}@example.com',
                'category': SupportCategory.GENERAL_FEEDBACK,
                'subject': f'Subject item number {i}',
                'description': 'Detailed valid support description text for testing rate limits.',
            })
            self.assertEqual(r.status_code, 302)

        blocked = self.client.post(reverse('core:contact'), {
            'full_name': 'Normal User',
            'email': 'user_over@example.com',
            'category': SupportCategory.GENERAL_FEEDBACK,
            'subject': 'Sixth rapid request',
            'description': 'Detailed valid support description text that exceeds rate threshold.',
        })
        self.assertEqual(blocked.status_code, 429)

    def test_email_failure_does_not_lose_support_request(self):
        with patch('django.core.mail.EmailMultiAlternatives.send', side_effect=RuntimeError("SMTP unreachable")):
            resp = self.client.post(reverse('core:contact'), {
                'full_name': 'Resilient Requester',
                'email': 'resilient@example.com',
                'category': SupportCategory.TECHNICAL_SUPPORT if hasattr(SupportCategory, 'TECHNICAL_SUPPORT') else SupportCategory.PLATFORM_ISSUE,
                'subject': 'Request saved despite SMTP failure',
                'description': 'Support request must persist even if SMTP fails temporarily.',
            })
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(SupportRequest.objects.filter(email='resilient@example.com').exists())
        self.assertTrue(EmailDeliveryLog.objects.filter(
            recipient_email='resilient@example.com',
            status=EmailDeliveryStatus.FAILED,
        ).exists())

    def test_requester_isolation_and_private_note_secrecy(self):
        ticket_b = SupportRequest.objects.create(
            ticket_code='SUP-0088',
            requester=self.other_contributor,
            full_name=self.other_contributor.full_name,
            email=self.other_contributor.email,
            contributor_id=self.other_contributor.contributor_id,
            category=SupportCategory.SECURITY_PRIVACY,
            subject='Other user private security question',
            description='Confidential security context only for contributor two.',
            priority=SupportPriority.CRITICAL,
        )
        SupportInternalNote.objects.create(
            support_request=ticket_b,
            author=self.admin_user,
            note='TOP_SECRET_INTERNAL_ADMIN_NOTE',
        )

        # Unauthenticated blocked
        anon_resp = self.client.get(reverse('core:my_support_requests'))
        self.assertEqual(anon_resp.status_code, 302)

        # User A cannot inspect User B's SUP-0088
        self.client.force_login(self.contributor)
        resp = self.client.get(reverse('core:my_support_requests') + '?ticket=SUP-0088')
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'SUP-0088')
        self.assertNotContains(resp, 'Other user private security question')
        self.assertNotContains(resp, 'TOP_SECRET_INTERNAL_ADMIN_NOTE')

        # Even on User A's own ticket, private admin notes never appear
        ticket_a = SupportRequest.objects.create(
            ticket_code='SUP-0089',
            requester=self.contributor,
            full_name=self.contributor.full_name,
            email=self.contributor.email,
            contributor_id=self.contributor.contributor_id,
            category=SupportCategory.PLATFORM_ISSUE,
            subject='My visible ticket',
            description='Details from contributor one.',
        )
        SupportInternalNote.objects.create(
            support_request=ticket_a,
            author=self.admin_user,
            note='PRIVATE_NOTE_MUST_NOT_LEAK',
        )
        SupportResponse.objects.create(
            support_request=ticket_a,
            author=self.admin_user,
            author_label='AetherSpace Administration',
            message='Public reply visible to requester.',
        )
        own_resp = self.client.get(reverse('core:my_support_requests') + '?ticket=SUP-0089')
        self.assertContains(own_resp, 'My visible ticket')
        self.assertContains(own_resp, 'Public reply visible to requester.')
        self.assertNotContains(own_resp, 'PRIVATE_NOTE_MUST_NOT_LEAK')

    def test_admin_support_console_rbac_private_notes_and_github_validation(self):
        ticket = SupportRequest.objects.create(
            ticket_code='SUP-0091',
            requester=self.contributor,
            full_name=self.contributor.full_name,
            email=self.contributor.email,
            contributor_id=self.contributor.contributor_id,
            category=SupportCategory.PLATFORM_ISSUE,
            subject='Defect needing admin triage',
            description='Observed reproducible defect in dashboard filter.',
        )

        # Non-admin denied (403)
        self.client.force_login(self.contributor)
        self.assertEqual(self.client.get(reverse('admin_panel:support_requests')).status_code, 403)
        self.assertEqual(
            self.client.get(reverse('admin_panel:support_request_detail', kwargs={'ticket_code': 'SUP-0091'})).status_code,
            403,
        )

        # Platform Admin authorized
        self.client.force_login(self.admin_user)
        queue_resp = self.client.get(reverse('admin_panel:support_requests'))
        self.assertEqual(queue_resp.status_code, 200)
        self.assertContains(queue_resp, 'SUP-0091')

        # Invalid non-GitHub URL rejected
        bad_url_resp = self.client.post(
            reverse('admin_panel:support_request_detail', kwargs={'ticket_code': 'SUP-0091'}),
            {
                'status': SupportStatus.OPEN,
                'priority': SupportPriority.MEDIUM,
                'github_issue_url': 'https://evil-github.com/phish',
            },
        )
        self.assertEqual(bad_url_resp.status_code, 200)
        self.assertContains(bad_url_resp, 'github.com')

        # Private note ONLY -> must NOT send email to requester!
        mail.outbox.clear()
        priv_resp = self.client.post(
            reverse('admin_panel:support_request_detail', kwargs={'ticket_code': 'SUP-0091'}),
            {
                'status': SupportStatus.OPEN,
                'priority': SupportPriority.HIGH,
                'private_note': 'Internal investigation note — do not email user.',
            },
            follow=True,
        )
        self.assertEqual(priv_resp.status_code, 200)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(ticket.internal_notes.count(), 1)

        # Public reply + Resolved + manual GitHub Issue URL -> emails requester without leaking private note
        mail.outbox.clear()
        resolve_resp = self.client.post(
            reverse('admin_panel:support_request_detail', kwargs={'ticket_code': 'SUP-0091'}),
            {
                'status': SupportStatus.RESOLVED,
                'priority': SupportPriority.HIGH,
                'github_issue_url': 'https://github.com/yash-14-web/AetherSpace/issues/142',
                'public_response': 'Fixed the dashboard filter issue and deployed to staging.',
                'resolution_summary': 'Filter state bug resolved.',
            },
            follow=True,
        )
        self.assertEqual(resolve_resp.status_code, 200)
        ticket.refresh_from_db()
        self.assertEqual(ticket.status, SupportStatus.RESOLVED)
        self.assertEqual(ticket.github_issue_url, 'https://github.com/yash-14-web/AetherSpace/issues/142')
        self.assertEqual(len(mail.outbox), 2)
        for msg in mail.outbox:
            self.assertNotIn('Internal investigation note', msg.body)
        self.assertTrue(AuditLog.objects.filter(action='SUPPORT_REQUEST_UPDATED', target_id='SUP-0091').exists())
        self.assertGreaterEqual(SupportActivity.objects.filter(support_request=ticket).count(), 3)

    def test_requester_followup_reply_sidebar_link_and_idor_guard(self):
        # 1. Verify Support icon appears in authenticated sidebar rail
        self.client.force_login(self.contributor)
        my_req_page = self.client.get(reverse('core:my_support_requests'))
        self.assertEqual(my_req_page.status_code, 200)
        self.assertContains(my_req_page, 'Support &amp; Help (My Support Requests)')

        # 2. Verify follow-up on RESOLVED ticket reopens it to OPEN and alerts all admins
        second_admin = User.objects.create_user(
            email='second.admin@example.com',
            password=self.password,
            full_name='Second Admin',
            role=UserRole.ADMIN,
            approval_status=ApprovalStatus.APPROVED,
            is_verified=True,
        )
        own_ticket = SupportRequest.objects.create(
            ticket_code='SUP-0095',
            requester=self.contributor,
            full_name=self.contributor.full_name,
            email=self.contributor.email,
            contributor_id=self.contributor.contributor_id,
            category=SupportCategory.PLATFORM_ISSUE,
            status=SupportStatus.RESOLVED,
            subject='Resolved ticket needing follow-up',
            description='Initial description.',
        )
        mail.outbox.clear()
        followup_resp = self.client.post(
            reverse('core:my_support_requests') + '?ticket=SUP-0095',
            {'ticket_code': 'SUP-0095', 'message': 'Still noticing the layout issue on Safari mobile.'},
            follow=True,
        )
        self.assertEqual(followup_resp.status_code, 200)
        own_ticket.refresh_from_db()
        self.assertEqual(own_ticket.status, SupportStatus.OPEN)
        self.assertEqual(own_ticket.responses.count(), 1)
        admin_recipients = {msg.to[0] for msg in mail.outbox}
        self.assertIn(self.admin_user.email, admin_recipients)
        self.assertIn(second_admin.email, admin_recipients)

        # 3. Verify CLOSED ticket rejects new replies
        own_ticket.status = SupportStatus.CLOSED
        own_ticket.save(update_fields=['status'])
        closed_resp = self.client.post(
            reverse('core:my_support_requests') + '?ticket=SUP-0095',
            {'ticket_code': 'SUP-0095', 'message': 'Trying to reply after closed.'},
        )
        self.assertContains(closed_resp, 'Closed requests cannot accept new replies')

        # 4. Verify IDOR reply blocked (404) when targeting another user's ticket
        other_ticket = SupportRequest.objects.create(
            ticket_code='SUP-0096',
            requester=self.other_contributor,
            full_name=self.other_contributor.full_name,
            email=self.other_contributor.email,
            category=SupportCategory.GENERAL_FEEDBACK,
            subject='Not yours',
            description='Another user ticket.',
        )
        idor_resp = self.client.post(
            reverse('core:my_support_requests'),
            {'ticket_code': other_ticket.ticket_code, 'message': 'Unauthorized hijack reply'},
        )
        self.assertEqual(idor_resp.status_code, 404)
        self.assertEqual(other_ticket.responses.count(), 0)

    def test_workspace_scoped_support_routes_alerts_only_to_target_workspace_admins(self):
        alpha_admin = User.objects.create_user(
            email='alpha.admin@example.com',
            password=self.password,
            full_name='Alpha Admin',
            role=UserRole.MANAGER,
            approval_status=ApprovalStatus.APPROVED,
            is_verified=True,
        )
        beta_admin = User.objects.create_user(
            email='beta.admin@example.com',
            password=self.password,
            full_name='Beta Admin',
            role=UserRole.ADMIN,
            approval_status=ApprovalStatus.APPROVED,
            is_verified=True,
        )
        ws_alpha = Workspace.objects.create(name='Project Alpha', owner=alpha_admin)
        ws_beta = Workspace.objects.create(name='Project Beta', owner=beta_admin)

        WorkspaceMembership.objects.create(
            workspace=ws_alpha, user=alpha_admin, role=WorkspaceRole.ADMIN, status=MembershipStatus.ACTIVE
        )
        WorkspaceMembership.objects.create(
            workspace=ws_alpha, user=self.contributor, role=WorkspaceRole.CONTRIBUTOR, status=MembershipStatus.ACTIVE
        )
        WorkspaceMembership.objects.create(
            workspace=ws_beta, user=beta_admin, role=WorkspaceRole.ADMIN, status=MembershipStatus.ACTIVE
        )

        # 1. Guest page must NEVER expose internal workspace names and must reject tampered workspace IDs
        guest_get = self.client.get(reverse('core:contact'))
        self.assertNotContains(guest_get, 'Project Alpha')
        self.assertNotContains(guest_get, 'Project Beta')
        tamper_post = self.client.post(reverse('core:contact'), {
            'full_name': 'Anon Tester',
            'email': 'anon.tamper@example.com',
            'workspace': str(ws_alpha.pk),
            'category': SupportCategory.WORKSPACE_ACCESS,
            'subject': 'Tampered workspace test',
            'description': 'Attempting to attach a private workspace anonymously.',
        })
        self.assertEqual(tamper_post.status_code, 400)
        self.assertFalse(SupportRequest.objects.filter(email='anon.tamper@example.com').exists())

        # 2. Contributor sees ONLY Project Alpha (not Beta) and cannot select Project Beta
        self.client.force_login(self.contributor)
        contact_get = self.client.get(reverse('core:contact') + f'?workspace={ws_alpha.slug}')
        self.assertContains(contact_get, 'Project Alpha')
        self.assertNotContains(contact_get, 'Project Beta')

        cross_ws_post = self.client.post(reverse('core:contact'), {
            'workspace': str(ws_beta.pk),
            'category': SupportCategory.WORKSPACE_ACCESS,
            'subject': 'Cross workspace injection attempt',
            'description': 'Should fail form validation for non-member.',
        })
        self.assertEqual(cross_ws_post.status_code, 400)
        self.assertFalse(SupportRequest.objects.filter(subject='Cross workspace injection attempt').exists())

        # 3. Valid Project Alpha submission notifies ONLY alpha_admin (+ requester confirmation), NOT beta_admin or self.admin_user
        mail.outbox.clear()
        ok_post = self.client.post(reverse('core:contact'), {
            'workspace': str(ws_alpha.pk),
            'category': SupportCategory.PLATFORM_ISSUE,
            'subject': 'Alpha workspace deploy issue',
            'description': 'Seeing an issue isolated to Project Alpha tasks board.',
        }, follow=True)
        self.assertEqual(ok_post.status_code, 200)
        self.assertContains(ok_post, 'Project Alpha')

        alpha_ticket = SupportRequest.objects.get(subject='Alpha workspace deploy issue')
        self.assertEqual(alpha_ticket.workspace_id, ws_alpha.id)

        recipients = {msg.to[0] for msg in mail.outbox}
        self.assertIn(self.contributor.email, recipients)
        self.assertIn(alpha_admin.email, recipients)
        self.assertNotIn(beta_admin.email, recipients)
        self.assertNotIn(self.admin_user.email, recipients)

        # Workspace-only admin receives direct workspace support link instead of /admin-panel/
        alpha_alert = next(m for m in mail.outbox if m.to[0] == alpha_admin.email)
        self.assertIn(f'/workspaces/w/{ws_alpha.slug}/support/{alpha_ticket.ticket_code}/', alpha_alert.body)

        # 4. Follow-up reply on Project Alpha ticket also alerts ONLY alpha_admin
        mail.outbox.clear()
        self.client.post(
            reverse('core:my_support_requests') + f'?ticket={alpha_ticket.ticket_code}',
            {'ticket_code': alpha_ticket.ticket_code, 'message': 'Added reproduction details for Alpha.'},
            follow=True,
        )
        followup_recipients = {msg.to[0] for msg in mail.outbox}
        self.assertEqual(followup_recipients, {alpha_admin.email})

        # 5. Contributor denied (403) on workspace support queue; alpha_admin allowed & isolated from Beta
        self.assertEqual(
            self.client.get(reverse('workspaces:support_requests', kwargs={'slug': ws_alpha.slug})).status_code,
            403,
        )
        self.client.force_login(alpha_admin)
        ws_detail_resp = self.client.get(
            reverse('workspaces:support_request_detail', kwargs={'slug': ws_alpha.slug, 'ticket_code': alpha_ticket.ticket_code})
        )
        self.assertEqual(ws_detail_resp.status_code, 200)
        self.assertContains(ws_detail_resp, alpha_ticket.ticket_code)
        self.assertEqual(
            self.client.get(
                reverse('workspaces:support_request_detail', kwargs={'slug': ws_beta.slug, 'ticket_code': alpha_ticket.ticket_code})
            ).status_code,
            403,
        )


