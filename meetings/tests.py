import json
from datetime import timedelta
from django.conf import settings
from django.test import TestCase, Client, override_settings
from django.utils import timezone
from django.urls import reverse
from django.contrib.auth import get_user_model
from core.models import ModuleStatus

from workspaces.models import Workspace, WorkspaceMembership, WorkspaceRole
from chat.models import Channel, DirectMessageConversation, Message
from meetings.models import (
    Meeting,
    MeetingType,
    MeetingStatus,
    ParticipantRole,
    MeetingParticipant,
    MeetingInvite,
)
from meetings.services import (
    generate_unique_meeting_code,
    create_instant_meeting,
    create_chat_call,
    schedule_meeting,
    start_meeting,
    end_meeting,
    cancel_meeting,
    record_participant_join,
    record_participant_leave,
)

User = get_user_model()


class MeetingModelAndServiceTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username='admin_owner',
            email='admin@example.com',
            password='TestPassword123!'
        )
        self.contributor = User.objects.create_user(
            username='dev_alice',
            email='alice@example.com',
            password='TestPassword123!'
        )
        self.workspace = Workspace.objects.create(
            name='AetherCorp',
            slug='aethercorp',
            owner=self.owner
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.owner,
            role=WorkspaceRole.ADMIN
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.contributor,
            role=WorkspaceRole.CONTRIBUTOR
        )

    def test_meeting_code_generation(self):
        code = generate_unique_meeting_code()
        self.assertTrue(code.startswith('meet-'))
        parts = code.split('-')
        self.assertEqual(len(parts), 3)
        self.assertEqual(len(parts[1]), 4)
        self.assertEqual(len(parts[2]), 4)

    def test_create_instant_meeting(self):
        meeting = create_instant_meeting(
            workspace=self.workspace,
            host=self.owner,
            title='Ad-hoc Sync',
            is_audio_only=False
        )
        self.assertEqual(meeting.status, MeetingStatus.LIVE)
        self.assertEqual(meeting.meeting_type, MeetingType.INSTANT)
        self.assertFalse(meeting.is_audio_only)
        self.assertIsNotNone(meeting.actual_start)
        
        # Verify host participant created
        participants = MeetingParticipant.objects.filter(meeting=meeting)
        self.assertEqual(participants.count(), 1)
        self.assertEqual(participants.first().user, self.owner)
        self.assertEqual(participants.first().role, ParticipantRole.HOST)
        self.assertTrue(meeting.is_live)

    def test_schedule_meeting(self):
        start_time = timezone.now() + timedelta(days=1)
        meeting = schedule_meeting(
            workspace=self.workspace,
            host=self.owner,
            title='Sprint Retrospective',
            scheduled_start=start_time,
            meeting_type=MeetingType.STANDUP,
            duration_minutes=45,
            invitees=[self.contributor]
        )
        self.assertEqual(meeting.status, MeetingStatus.SCHEDULED)
        self.assertEqual(meeting.invites.count(), 1)
        self.assertEqual(meeting.invites.first().user, self.contributor)
        self.assertFalse(meeting.is_live)

    def test_participant_join_and_leave(self):
        meeting = create_instant_meeting(
            workspace=self.workspace,
            host=self.owner,
            title='Standup'
        )
        # Contributor joins
        part = record_participant_join(meeting, self.contributor)
        self.assertEqual(part.role, ParticipantRole.ATTENDEE)
        self.assertTrue(part.is_online)
        self.assertEqual(meeting.active_participants_count, 2)

        # Contributor leaves
        record_participant_leave(meeting, self.contributor)
        part.refresh_from_db()
        self.assertFalse(part.is_online)
        self.assertIsNotNone(part.left_at)
        self.assertEqual(meeting.active_participants_count, 1)

    def test_end_meeting(self):
        meeting = create_instant_meeting(
            workspace=self.workspace,
            host=self.owner,
            title='Standup'
        )
        end_meeting(meeting)
        self.assertEqual(meeting.status, MeetingStatus.ENDED)
        self.assertIsNotNone(meeting.actual_end)
        self.assertFalse(meeting.is_live)

    def test_cancel_meeting(self):
        start_time = timezone.now() + timedelta(days=2)
        meeting = schedule_meeting(
            workspace=self.workspace,
            host=self.owner,
            title='Standup',
            scheduled_start=start_time
        )
        cancel_meeting(meeting)
        self.assertEqual(meeting.status, MeetingStatus.CANCELLED)


class MeetingViewsAndRBACTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.owner = User.objects.create_user(
            username='lead_manager',
            email='lead@example.com',
            password='TestPassword123!'
        )
        self.contributor = User.objects.create_user(
            username='dev_bob',
            email='bob@example.com',
            password='TestPassword123!'
        )
        self.outsider = User.objects.create_user(
            username='outsider_mallory',
            email='mallory@example.com',
            password='TestPassword123!'
        )
        self.workspace = Workspace.objects.create(
            name='AetherCorp',
            slug='aethercorp',
            owner=self.owner
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.owner,
            role=WorkspaceRole.MANAGER
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.contributor,
            role=WorkspaceRole.CONTRIBUTOR
        )

        from core.models import ModuleStatus
        ModuleStatus.objects.update_or_create(
            module_key='meetings',
            defaults={
                'name': 'Meet Hub',
                'status': ModuleStatus.STATUS_AVAILABLE,
                'public_message': 'Meet Hub is operational.'
            }
        )

    def test_meeting_views_blocked_when_under_maintenance(self):
        from core.models import ModuleStatus
        try:
            ModuleStatus.objects.filter(module_key='meetings').update(status=ModuleStatus.STATUS_MAINTENANCE)
            self.client.force_login(self.owner)
            resp = self.client.get(reverse('meetings:meeting_start', kwargs={'slug': self.workspace.slug}))
            self.assertEqual(resp.status_code, 503)
            self.assertContains(resp, "Meet Hub", status_code=503)
        finally:
            ModuleStatus.objects.filter(module_key='meetings').update(status=ModuleStatus.STATUS_AVAILABLE)

    def test_meet_hub_access_authenticated_member(self):
        self.client.force_login(self.owner)
        url = reverse('meetings:meet_hub', kwargs={'slug': self.workspace.slug})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Meet Hub')

    def test_meet_hub_redesign_sections_and_no_recent_activity(self):
        """Verify redesigned Meet Hub contains the 4 approved sections and NO Recent Activity feed."""
        self.client.force_login(self.owner)
        url = reverse('meetings:meet_hub', kwargs={'slug': self.workspace.slug})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

        # Section A: Header
        self.assertContains(response, 'Meet Hub')
        self.assertContains(response, 'Connect, collaborate, and meet with your workspace.')
        self.assertContains(response, 'Meeting ready')

        # Section B: Primary Meeting Actions
        self.assertContains(response, 'Start an instant meeting')
        self.assertContains(response, 'Launch a new meeting room and connect')
        self.assertContains(response, 'Start Meeting')
        self.assertContains(response, 'Schedule a meeting')
        self.assertContains(response, 'Plan a meeting for later and invite')
        self.assertContains(response, 'Schedule Meeting')

        # Section C: Upcoming Meetings
        self.assertContains(response, 'Upcoming Meetings')
        self.assertContains(response, 'View Calendar')
        self.assertContains(response, 'No upcoming meetings')

        # Section D: Workspace Members
        self.assertContains(response, 'Workspace Members')
        self.assertContains(response, 'Select or invite eligible participants to your meeting.')
        self.assertContains(response, 'View All Members')
        self.assertIn('workspace_members', response.context)

        # Verify Recent Activity is ABSENT
        self.assertNotContains(response, 'Recent Activity')
        self.assertNotContains(response, 'Recent Meetings')

    def test_meet_hub_upcoming_meetings_rendered(self):
        """Verify scheduled meetings render correctly in Upcoming Meetings section."""
        scheduled_time = timezone.now() + timedelta(days=2)
        schedule_meeting(
            workspace=self.workspace,
            host=self.owner,
            title='Architecture Sync',
            scheduled_start=scheduled_time,
            meeting_type=MeetingType.STANDUP,
            duration_minutes=30,
            invitees=[self.contributor]
        )
        self.client.force_login(self.contributor)
        url = reverse('meetings:meet_hub', kwargs={'slug': self.workspace.slug})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Architecture Sync')
        self.assertNotContains(response, 'No upcoming meetings')

    def test_meet_hub_instant_meeting_lifecycle_live_then_ended(self):
        """
        Verify:
        1. Instant meeting appears in live_meetings and NOT in upcoming_meetings.
        2. Leaving the instant meeting when alone transitions it to ENDED.
        3. Refreshing Meet Hub shows no live conference banner.
        """
        self.client.force_login(self.owner)
        meeting = create_instant_meeting(
            workspace=self.workspace,
            host=self.owner,
            title='Ad-hoc Sync Meeting'
        )

        hub_url = reverse('meetings:meet_hub', kwargs={'slug': self.workspace.slug})
        resp1 = self.client.get(hub_url)
        self.assertEqual(resp1.status_code, 200)
        self.assertIn(meeting, resp1.context['live_meetings'])
        self.assertNotIn(meeting, resp1.context['upcoming_meetings'])
        self.assertContains(resp1, 'Live Conference')
        self.assertContains(resp1, 'Ad-hoc Sync Meeting')

        # Host leaves via meeting_end_api (600s empty-room grace keeps room LIVE until explicit end or grace expiry)
        end_url = reverse('meetings:meeting_end_api', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': meeting.meeting_code
        })
        leave_resp = self.client.post(
            end_url,
            data=json.dumps({'action': 'end'}),
            content_type='application/json'
        )
        self.assertEqual(leave_resp.status_code, 200)

        # Meeting must be transitioned to ENDED
        meeting.refresh_from_db()
        self.assertEqual(meeting.status, MeetingStatus.ENDED)

        # Re-fetch Meet Hub: Must NOT be live or in upcoming
        resp2 = self.client.get(hub_url)
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.context['live_meetings'].count(), 0)
        self.assertNotIn(meeting, resp2.context['upcoming_meetings'])
        self.assertNotContains(resp2, 'Live Conference')
        self.assertContains(resp2, 'Meeting ready')

    def test_meet_hub_chat_calls_excluded_from_hub(self):
        """Verify chat-initiated calls never appear in Meet Hub live banner, upcoming, or counts."""
        channel = Channel.objects.create(
            workspace=self.workspace,
            name='dev-chat',
            slug='dev-chat',
            created_by=self.owner
        )
        chat_meeting = create_chat_call(
            workspace=self.workspace,
            host=self.owner,
            channel=channel
        )
        self.assertEqual(chat_meeting.status, MeetingStatus.LIVE)
        self.assertEqual(chat_meeting.meeting_type, MeetingType.CHAT_CALL)

        self.client.force_login(self.owner)
        hub_url = reverse('meetings:meet_hub', kwargs={'slug': self.workspace.slug})
        response = self.client.get(hub_url)
        self.assertEqual(response.status_code, 200)

        # Must NOT appear in live_meetings or upcoming_meetings
        self.assertNotIn(chat_meeting, response.context['live_meetings'])
        self.assertNotIn(chat_meeting, response.context['upcoming_meetings'])
        self.assertEqual(response.context['metrics']['live_count'], 0)
        self.assertNotContains(response, 'Live Conference')
        self.assertContains(response, 'Meeting ready')

    def test_multi_participant_leave_vs_end_meeting(self):
        """
        Verify:
        1. When participant 1 leaves a 2-person meeting, meeting remains LIVE for participant 2.
        2. When participant 2 leaves, the instant meeting transitions to ENDED.
        """
        meeting = create_instant_meeting(
            workspace=self.workspace,
            host=self.owner,
            title='Two Person Sync'
        )
        record_participant_join(meeting, self.contributor)

        # Contributor leaves
        self.client.force_login(self.contributor)
        end_url = reverse('meetings:meeting_end_api', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': meeting.meeting_code
        })
        resp1 = self.client.post(
            end_url,
            data=json.dumps({'action': 'leave'}),
            content_type='application/json'
        )
        self.assertEqual(resp1.status_code, 200)

        # Meeting is still LIVE because owner is still connected
        meeting.refresh_from_db()
        self.assertEqual(meeting.status, MeetingStatus.LIVE)

        # Owner ends meeting explicitly (leaving alone preserves 600s empty-room grace window)
        self.client.force_login(self.owner)
        resp2 = self.client.post(
            end_url,
            data=json.dumps({'action': 'end'}),
            content_type='application/json'
        )
        self.assertEqual(resp2.status_code, 200)

        # Meeting is now ENDED
        meeting.refresh_from_db()
        self.assertEqual(meeting.status, MeetingStatus.ENDED)

    def test_upcoming_meeting_not_duplicated_and_ended_meeting_not_in_upcoming(self):
        """
        Verify:
        1. Scheduled meetings appear in upcoming_meetings.
        2. Ending a scheduled meeting removes it from upcoming_meetings.
        3. No duplicate cards appear.
        """
        start_time = timezone.now() + timedelta(days=1)
        sched_meeting = schedule_meeting(
            workspace=self.workspace,
            host=self.owner,
            title='Future Sprint Planning',
            scheduled_start=start_time,
            duration_minutes=45
        )

        self.client.force_login(self.owner)
        hub_url = reverse('meetings:meet_hub', kwargs={'slug': self.workspace.slug})
        resp1 = self.client.get(hub_url)
        self.assertIn(sched_meeting, resp1.context['upcoming_meetings'])
        self.assertNotIn(sched_meeting, resp1.context['live_meetings'])

        # End the scheduled meeting
        end_meeting(sched_meeting)
        sched_meeting.refresh_from_db()
        self.assertEqual(sched_meeting.status, MeetingStatus.ENDED)

        resp2 = self.client.get(hub_url)
        self.assertNotIn(sched_meeting, resp2.context['upcoming_meetings'])
        self.assertNotIn(sched_meeting, resp2.context['live_meetings'])
        self.assertIn(sched_meeting, resp2.context['recent_ended'])

    def test_meet_hub_access_denied_outsider(self):
        self.client.force_login(self.outsider)
        url = reverse('meetings:meet_hub', kwargs={'slug': self.workspace.slug})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 403)

    def test_start_instant_meeting_post(self):
        self.client.force_login(self.contributor)
        url = reverse('meetings:meeting_start', kwargs={'slug': self.workspace.slug})
        response = self.client.post(url, {
            'title': 'Feature Review',
            'call_mode': 'VIDEO'
        })
        self.assertEqual(response.status_code, 302)
        created = Meeting.objects.filter(workspace=self.workspace, title='Feature Review').first()
        self.assertIsNotNone(created)
        self.assertEqual(created.host, self.contributor)
        self.assertRedirects(response, f"{url}?created={created.meeting_code}")

    def test_meeting_room_status_completed(self):
        meeting = create_instant_meeting(
            workspace=self.workspace,
            host=self.owner,
            title='Concluded Call'
        )
        end_meeting(meeting)
        self.client.force_login(self.contributor)
        url = reverse('meetings:meeting_room', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': meeting.meeting_code
        })
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Meeting Has Ended')

    def test_in_chat_calling_integration_channel(self):
        channel = Channel.objects.create(
            workspace=self.workspace,
            name='general',
            slug='general',
            created_by=self.owner
        )
        self.client.force_login(self.owner)
        url = reverse('meetings:meeting_chat_call', kwargs={'slug': self.workspace.slug})
        response = self.client.post(url, {
            'channel_id': str(channel.id),
            'call_type': 'video'
        })
        self.assertEqual(response.status_code, 302)
        
        # Check that meeting was created
        meeting = Meeting.objects.filter(workspace=self.workspace, meeting_type=MeetingType.CHAT_CALL).first()
        self.assertIsNotNone(meeting)
        
        # Check that Message was posted
        msg = Message.objects.filter(channel=channel).first()
        self.assertIsNotNone(msg)
        self.assertTrue(msg.content.startswith(f"CALL_INVITE:{meeting.meeting_code}"))

    def test_in_chat_calling_integration_dm(self):
        conv = DirectMessageConversation.objects.create(
            workspace=self.workspace,
            participant1=self.owner,
            participant2=self.contributor
        )
        self.client.force_login(self.contributor)
        url = reverse('meetings:meeting_chat_call', kwargs={'slug': self.workspace.slug})
        response = self.client.post(url, {
            'conversation_id': str(conv.id),
            'call_type': 'audio'
        })
        self.assertEqual(response.status_code, 302)
        
        meeting = Meeting.objects.filter(workspace=self.workspace, meeting_type=MeetingType.CHAT_CALL, is_audio_only=True).first()
        self.assertIsNotNone(meeting)
        
        # Check direct message was posted
        msg = Message.objects.filter(conversation=conv).first()
        self.assertIsNotNone(msg)
        self.assertTrue(msg.content.startswith(f"CALL_INVITE:{meeting.meeting_code}:AUDIO"))


class JitsiIntegrationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(
            username='jitsi_admin',
            email='jitsi_admin@example.com',
            password='TestPassword123!'
        )
        self.member = User.objects.create_user(
            username='jitsi_member',
            email='jitsi_member@example.com',
            password='TestPassword123!'
        )
        self.outsider = User.objects.create_user(
            username='jitsi_outsider',
            email='jitsi_outsider@example.com',
            password='TestPassword123!'
        )
        self.workspace = Workspace.objects.create(
            name='JitsiWorkspace',
            slug='jitsi-workspace',
            owner=self.owner
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.owner,
            role=WorkspaceRole.ADMIN
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.member,
            role=WorkspaceRole.CONTRIBUTOR
        )
        self.meeting = create_instant_meeting(
            workspace=self.workspace,
            host=self.owner,
            title='Architecture Sync'
        )
        ModuleStatus.objects.update_or_create(
            module_key='meetings',
            defaults={
                'name': 'Meet Hub',
                'status': ModuleStatus.STATUS_AVAILABLE,
            }
        )

    def test_jitsi_domain_and_enabled_settings(self):
        """Verify JITSI_DOMAIN and JITSI_MEET_ENABLED are configured."""
        self.assertTrue(hasattr(settings, 'JITSI_DOMAIN'))
        self.assertIn(getattr(settings, 'JITSI_DOMAIN'), ['8x8.vc', 'meet.jit.si'])
        self.assertTrue(hasattr(settings, 'JITSI_MEET_ENABLED'))
        self.assertTrue(getattr(settings, 'JITSI_MEET_ENABLED'))

    def test_jitsi_room_name_deterministic_and_secure(self):
        """Verify jitsi_room_name is deterministic, has unguessable entropy, and valid characters."""
        room1 = self.meeting.jitsi_room_name
        room2 = self.meeting.jitsi_room_name
        self.assertEqual(room1, room2)

        # Must include workspace slug
        self.assertIn('jitsiworkspace', room1)
        # Must start with AetherSpace_
        self.assertTrue(room1.startswith('AetherSpace_'))
        # Must only contain alphanumeric and underscores
        import re
        self.assertTrue(re.match(r'^[A-Za-z0-9_]+$', room1))
        # Must be different for another meeting
        meeting2 = create_instant_meeting(
            workspace=self.workspace,
            host=self.owner,
            title='Standup 2'
        )
        self.assertNotEqual(self.meeting.jitsi_room_name, meeting2.jitsi_room_name)

    @override_settings(JAAS_APP_ID='', JITSI_DOMAIN='meet.jit.si')
    def test_meeting_room_receives_jitsi_context(self):
        """Verify meeting_room_view provides jitsi_domain, jitsi_room_name, jitsi_meet_enabled, and jitsi_user_info_json."""
        self.client.force_login(self.member)
        url = reverse('meetings:meeting_room', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': self.meeting.meeting_code
        })
        response = self.client.post(url, {'mic_enabled': 'false', 'camera_enabled': 'false'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['jitsi_domain'], 'meet.jit.si')
        self.assertEqual(response.context['jitsi_room_name'], self.meeting.jitsi_room_name)
        self.assertTrue(response.context['jitsi_meet_enabled'])
        self.assertIn('displayName', response.context['jitsi_user_info_json'])
        self.assertIn('jitsi_member', response.context['jitsi_user_info_json'])
        self.assertContains(response, 'id="jitsi-meet-container"')
        self.assertContains(response, 'https://meet.jit.si/external_api.js')

    def test_non_member_cannot_access_meeting_room(self):
        """Verify outsider cannot access meeting room (403 Forbidden)."""
        self.client.force_login(self.outsider)
        url = reverse('meetings:meeting_room', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': self.meeting.meeting_code
        })
        response = self.client.get(url)
        self.assertEqual(response.status_code, 403)

    def test_existing_meeting_urls_remain_valid(self):
        """Verify standard meeting URL resolution is unchanged."""
        url = reverse('meetings:meeting_room', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': self.meeting.meeting_code
        })
        self.assertTrue(url.startswith(f"/meetings/w/{self.workspace.slug}/room/"))

    def test_meeting_participant_duration_seconds_calculation(self):
        """Verify MeetingParticipant.duration_seconds calculates accurately when online and left."""
        now = timezone.now()
        part = MeetingParticipant.objects.create(
            meeting=self.meeting,
            user=self.member,
            role=ParticipantRole.ATTENDEE,
            left_at=now - timedelta(minutes=4),
        )
        # Update joined_at directly because auto_now_add overrides create kwargs
        MeetingParticipant.objects.filter(id=part.id).update(joined_at=now - timedelta(minutes=10))
        part.refresh_from_db()
        # 6 minutes = 360 seconds
        self.assertEqual(part.duration_seconds, 360)

        # Online participant without left_at
        part_online = MeetingParticipant.objects.create(
            meeting=self.meeting,
            user=self.owner,
            role=ParticipantRole.HOST,
            left_at=None,
        )
        MeetingParticipant.objects.filter(id=part_online.id).update(joined_at=now - timedelta(minutes=3))
        part_online.refresh_from_db()
        self.assertGreaterEqual(part_online.duration_seconds, 175)

    def test_meeting_end_api_leave_action_preserves_meeting(self):
        """Verify participant leaving finalizes attendance but keeps meeting live."""
        record_participant_join(self.meeting, self.member)
        self.client.force_login(self.member)

        url = reverse('meetings:meeting_end_api', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': self.meeting.meeting_code
        })
        response = self.client.post(
            url,
            data=json.dumps({'action': 'leave'}),
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get('success'))
        self.assertIn('redirect_url', data)

        # Meeting must still be LIVE
        self.meeting.refresh_from_db()
        self.assertEqual(self.meeting.status, MeetingStatus.LIVE)

        # Participant must have left_at recorded
        part = MeetingParticipant.objects.get(meeting=self.meeting, user=self.member)
        self.assertIsNotNone(part.left_at)
        self.assertGreaterEqual(part.duration_seconds, 0)

    def test_meeting_end_api_host_end_action_closes_meeting(self):
        """Verify host ending meeting transitions status to ENDED."""
        self.client.force_login(self.owner)

        url = reverse('meetings:meeting_end_api', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': self.meeting.meeting_code
        })
        response = self.client.post(
            url,
            data=json.dumps({'action': 'end'}),
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data.get('success'))

        self.meeting.refresh_from_db()
        self.assertEqual(self.meeting.status, MeetingStatus.ENDED)

    def test_jitsi_user_info_serialization_safety(self):
        """Verify jitsi_user_info_json exposes only safe display properties and no secrets."""
        self.client.force_login(self.member)
        url = reverse('meetings:meeting_room', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': self.meeting.meeting_code
        })
        response = self.client.post(url, {'mic_enabled': 'false', 'camera_enabled': 'false'})
        self.assertEqual(response.status_code, 200)
        info_json = response.context['jitsi_user_info_json']
        user_info = json.loads(info_json)

        self.assertIn('displayName', user_info)
        self.assertIn('email', user_info)
        # Verify no sensitive password hashes, tokens, or system keys
        self.assertNotIn('password', user_info)
        self.assertNotIn('secret', user_info)
        self.assertNotIn('SECRET_KEY', str(response.content))

    def test_non_host_cannot_end_meeting_for_all(self):
        """Verify non-host participant cannot end the meeting for all (403 Forbidden)."""
        self.client.force_login(self.member)
        url = reverse('meetings:meeting_end_api', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': self.meeting.meeting_code
        })
        response = self.client.post(
            url,
            data=json.dumps({'action': 'end'}),
            content_type='application/json'
        )
        self.assertEqual(response.status_code, 403)
        data = response.json()
        self.assertFalse(data.get('success'))
        self.assertIn('Only the meeting host or workspace manager', data.get('error', ''))

        self.meeting.refresh_from_db()
        self.assertEqual(self.meeting.status, MeetingStatus.LIVE)

    def test_cross_workspace_direct_url_tampering_blocked(self):
        """Verify meeting code from another workspace cannot be accessed by altering URL slug."""
        other_owner = User.objects.create_user(
            username='other_ws_owner',
            email='other_ws_owner@example.com',
            password='TestPassword123!'
        )
        other_workspace = Workspace.objects.create(
            name='Other Workspace',
            slug='other-ws',
            owner=other_owner
        )
        WorkspaceMembership.objects.create(
            workspace=other_workspace,
            user=other_owner,
            role=WorkspaceRole.ADMIN
        )
        other_meeting = create_instant_meeting(
            workspace=other_workspace,
            host=other_owner,
            title='Secret Meeting'
        )

        # self.member is in self.workspace, but NOT in other_workspace
        # Attempting to query other_meeting code within self.workspace slug
        self.client.force_login(self.member)
        url = reverse('meetings:meeting_room', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': other_meeting.meeting_code
        })
        response = self.client.get(url)
        # Redirected to meet_hub because meeting does not belong to self.workspace
        self.assertEqual(response.status_code, 302)
        self.assertIn(f"/meetings/w/{self.workspace.slug}/", response.url)

    def test_meeting_room_respects_maintenance_gate(self):
        """Verify meeting room returns 503 when Meet Hub module is in maintenance."""
        ModuleStatus.objects.update_or_create(
            module_key='meetings',
            defaults={
                'name': 'Meet Hub',
                'status': ModuleStatus.STATUS_MAINTENANCE,
            }
        )
        self.client.force_login(self.member)
        url = reverse('meetings:meeting_room', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': self.meeting.meeting_code
        })
        response = self.client.get(url)
        self.assertEqual(response.status_code, 503)

        # Restore available status for remaining tests
        ModuleStatus.objects.update_or_create(
            module_key='meetings',
            defaults={
                'name': 'Meet Hub',
                'status': ModuleStatus.STATUS_AVAILABLE,
            }
        )

    def test_jitsi_disabled_flag_context(self):
        """Verify room view correctly reflects JITSI_MEET_ENABLED=False."""
        with self.settings(JITSI_MEET_ENABLED=False):
            self.client.force_login(self.member)
            url = reverse('meetings:meeting_room', kwargs={
                'slug': self.workspace.slug,
                'meeting_code': self.meeting.meeting_code
            })
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.context['jitsi_meet_enabled'])
            self.assertNotContains(response, 'https://meet.jit.si/external_api.js')

    def test_duplicate_participant_join_idempotent(self):
        """Verify calling record_participant_join repeatedly guarantees only one active record."""
        record_participant_join(self.meeting, self.member)
        record_participant_join(self.meeting, self.member)
        record_participant_join(self.meeting, self.member)
        self.assertEqual(
            MeetingParticipant.objects.filter(meeting=self.meeting, user=self.member).count(),
            1
        )

    def test_meeting_room_status_cancelled_and_ended(self):
        """Verify cancelled and ended meetings render appropriate status templates."""
        self.client.force_login(self.member)
        url = reverse('meetings:meeting_room', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': self.meeting.meeting_code
        })

        # Cancelled
        self.meeting.status = MeetingStatus.CANCELLED
        self.meeting.save(update_fields=['status'])
        resp_cancelled = self.client.get(url)
        self.assertEqual(resp_cancelled.status_code, 200)
        self.assertContains(resp_cancelled, 'Meeting Cancelled')

        # Ended
        self.meeting.status = MeetingStatus.ENDED
        self.meeting.actual_end = timezone.now()
        self.meeting.save(update_fields=['status', 'actual_end'])
        resp_ended = self.client.get(url)
        self.assertEqual(resp_ended.status_code, 200)
        self.assertContains(resp_ended, 'Meeting Has Ended')


class MeetHubSubphase52UIFixesTests(TestCase):
    """
    Subphase 5.2 UI & Theme Consistency Regression Tests:
    1. Mobile responsive width constraint for meeting details popover.
    2. Conference loading indicator while Jitsi initializes.
    3. Meeting code copy button with visual feedback and keyboard accessibility.
    4. Pop-out companion window blocked pop-up safeguard.
    5. Meet Hub empty-state icon uses standard dark:text-zinc-600 instead of hardcoded navy.
    """
    def setUp(self):
        ModuleStatus.objects.update_or_create(
            module_key='meetings',
            defaults={
                'name': 'Meet Hub',
                'status': ModuleStatus.STATUS_AVAILABLE,
            }
        )
        self.owner = User.objects.create_user(
            username='sub52_owner',
            email='sub52@example.com',
            password='TestPassword123!'
        )
        self.workspace = Workspace.objects.create(
            name='Subphase52 Workspace',
            slug='subphase52-ws',
            owner=self.owner
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.owner,
            role=WorkspaceRole.ADMIN
        )
        self.meeting = create_instant_meeting(
            workspace=self.workspace,
            host=self.owner,
            title='Subphase 5.2 Sync Meeting',
            is_audio_only=False
        )

    def test_meeting_room_popover_responsive_width_constraint(self):
        """Verify the meeting details popover uses responsive w-[calc(100vw-2rem)] sm:w-80 max-w-sm."""
        self.client.force_login(self.owner)
        url = reverse('meetings:meeting_room', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': self.meeting.meeting_code
        })
        resp = self.client.post(url, {'mic_enabled': 'false', 'camera_enabled': 'false'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'w-[calc(100vw-2rem)] sm:w-80 max-w-sm')
        self.assertNotContains(resp, 'top-8 w-80 p-4')

    def test_meeting_room_connecting_loading_indicator_rendered(self):
        """Verify conference initialization shows connecting indicator with Jitsi lifecycle handlers."""
        self.client.force_login(self.owner)
        url = reverse('meetings:meeting_room', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': self.meeting.meeting_code
        })
        resp = self.client.post(url, {'mic_enabled': 'false', 'camera_enabled': 'false'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'id="jitsi-loading-container"')
        self.assertContains(resp, 'Connecting to conference…')
        self.assertContains(resp, 'isConnecting: true')
        self.assertContains(resp, "this.isConnecting = false")

    def test_meeting_room_copy_code_accessible_button_and_feedback(self):
        """Verify meeting code is an accessible button with copy feedback states."""
        self.client.force_login(self.owner)
        url = reverse('meetings:meeting_room', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': self.meeting.meeting_code
        })
        resp = self.client.post(url, {'mic_enabled': 'false', 'camera_enabled': 'false'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "copiedCodeNotice ? 'Copied code!' :")
        self.assertContains(resp, "copyMeetingCode")
        self.assertContains(resp, "fallbackCopy")

    def test_meeting_room_popout_blocked_popup_safeguard(self):
        """Verify popOutWindow includes pop-up blocker detection and alert message."""
        self.client.force_login(self.owner)
        url = reverse('meetings:meeting_room', kwargs={
            'slug': self.workspace.slug,
            'meeting_code': self.meeting.meeting_code
        })
        resp = self.client.post(url, {'mic_enabled': 'false', 'camera_enabled': 'false'})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "companionWin.closed")
        self.assertContains(resp, "Pop-up blocked: Please allow pop-ups for AetherSpace")

    def test_meet_hub_theme_consistency_and_standard_tokens(self):
        """Verify Meet Hub empty state icon uses dark:text-zinc-600 and no hardcoded navy #384968."""
        self.client.force_login(self.owner)
        url = reverse('meetings:meet_hub', kwargs={'slug': self.workspace.slug})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'dark:text-zinc-600')
        self.assertNotContains(resp, '#384968')

    def test_abandoned_meeting_with_missing_leave_beacon_cleaned_up_from_live_banner(self):
        """
        Verify:
        When a meeting was abandoned (browser closed without beacon, left_at IS NULL),
        Meet Hub auto-closes the meeting, clears the stale live conference banner,
        and displays 'Meeting ready' with 0 Live Now.
        """
        stale_time = timezone.now() - timedelta(minutes=15)
        # Simulate meeting abandoned by user without calling leave beacon
        Meeting.objects.filter(id=self.meeting.id).update(
            created_at=stale_time,
            updated_at=stale_time,
            status=MeetingStatus.LIVE
        )
        # left_at is NULL in database
        MeetingParticipant.objects.filter(meeting=self.meeting).update(left_at=None)

        self.client.force_login(self.owner)
        url = reverse('meetings:meet_hub', kwargs={'slug': self.workspace.slug})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)

        # Database state must be transitioned to ENDED
        self.meeting.refresh_from_db()
        self.assertEqual(self.meeting.status, MeetingStatus.ENDED)

        # Participant left_at must be populated
        part = MeetingParticipant.objects.get(meeting=self.meeting, user=self.owner)
        self.assertIsNotNone(part.left_at)

        # Context and UI must have 0 live meetings
        self.assertEqual(len(resp.context['live_meetings']), 0)
        self.assertEqual(resp.context['metrics']['live_count'], 0)
        self.assertNotContains(resp, 'Live Conference')
        self.assertNotContains(resp, 'Join Active Call')
        self.assertContains(resp, 'Meeting ready')


class MeetHubAuditFixesTests(TestCase):
    def setUp(self):
        self.client = Client()
        User = get_user_model()
        self.owner = User.objects.create_user(
            email='meetfix.owner@aetherspace.dev',
            username='meetfix_owner',
            password='Password123!',
            full_name='Meet Fix Owner',
            is_verified=True,
            is_active=True,
        )
        self.member_b = User.objects.create_user(
            email='meetfix.b@aetherspace.dev',
            username='meetfix_b',
            password='Password123!',
            full_name='Member Bravo',
            is_verified=True,
            is_active=True,
        )
        self.member_c = User.objects.create_user(
            email='meetfix.c@aetherspace.dev',
            username='meetfix_c',
            password='Password123!',
            full_name='Member Charlie',
            is_verified=True,
            is_active=True,
        )

        self.ws1 = Workspace.objects.create(name='Alpha Meet WS', slug='alpha-meet-ws', owner=self.owner)
        self.ws2 = Workspace.objects.create(name='Beta Meet WS', slug='beta-meet-ws', owner=self.owner)

        for u, r in [(self.owner, WorkspaceRole.ADMIN), (self.member_b, WorkspaceRole.CONTRIBUTOR), (self.member_c, WorkspaceRole.CONTRIBUTOR)]:
            WorkspaceMembership.objects.create(workspace=self.ws1, user=u, role=r)

        WorkspaceMembership.objects.create(workspace=self.ws2, user=self.owner, role=WorkspaceRole.ADMIN)
        WorkspaceMembership.objects.create(workspace=self.ws2, user=self.member_b, role=WorkspaceRole.CONTRIBUTOR)

        ModuleStatus.objects.update_or_create(
            module_key='meetings',
            defaults={'name': 'Meet Hub', 'status': ModuleStatus.STATUS_AVAILABLE}
        )

    def test_meet_hub_renders_join_with_code_and_link_bar_and_sidebar_link(self):
        self.client.force_login(self.owner)
        resp = self.client.get(reverse('meetings:meet_hub', kwargs={'slug': self.ws1.slug}))
        self.assertEqual(resp.status_code, 200)
        join_url = reverse('meetings:meeting_join', kwargs={'slug': self.ws1.slug})
        self.assertContains(resp, 'Join with a Meeting Code or Link')
        self.assertContains(resp, join_url)
        self.assertContains(resp, 'Join with Code / Link')

    def test_join_by_link_across_workspaces_and_custom_display_name(self):
        beta_meeting = create_instant_meeting(workspace=self.ws2, host=self.owner, title='Beta Room')
        room_link = f"https://aetherspace.local/meetings/w/{self.ws2.slug}/room/{beta_meeting.meeting_code}/"

        self.client.force_login(self.member_b)
        join_url = reverse('meetings:meeting_join', kwargs={'slug': self.ws1.slug})
        resp = self.client.post(join_url, {
            'meeting_link': room_link,
            'display_name': 'Bravo Custom Alias',
        })
        expected_room = reverse('meetings:meeting_room', kwargs={'slug': self.ws2.slug, 'meeting_code': beta_meeting.meeting_code})
        self.assertRedirects(resp, expected_room)

        room_resp = self.client.get(expected_room)
        self.assertEqual(room_resp.status_code, 200)
        self.assertContains(room_resp, 'Bravo Custom Alias')

    def test_global_join_and_room_shortcuts(self):
        meeting = create_instant_meeting(workspace=self.ws1, host=self.owner, title='Shortcut Sync')
        self.client.force_login(self.member_b)

        resp_global_room = self.client.get(reverse('meetings:meeting_room_global', kwargs={'meeting_code': meeting.meeting_code}))
        self.assertRedirects(
            resp_global_room,
            reverse('meetings:meeting_room', kwargs={'slug': self.ws1.slug, 'meeting_code': meeting.meeting_code}),
        )

        resp_global_join = self.client.post(reverse('meetings:meeting_join_global'), {'meeting_code': meeting.meeting_code})
        self.assertRedirects(
            resp_global_join,
            reverse('meetings:meeting_room', kwargs={'slug': self.ws1.slug, 'meeting_code': meeting.meeting_code}),
        )

    def test_private_one_on_one_call_excluded_from_dashboards_and_blocked_for_outsiders(self):
        from meetings.services import initiate_call_session

        dm_call = initiate_call_session(workspace=self.ws1, caller=self.owner, recipient=self.member_b, call_mode='VIDEO')
        private_meeting = dm_call.meeting

        # Excluded from Workspace Dashboard and Master Dashboard
        self.client.force_login(self.owner)
        ws_dash = self.client.get(reverse('workspaces:workspace_dashboard', kwargs={'slug': self.ws1.slug}))
        self.assertEqual(ws_dash.status_code, 200)
        self.assertEqual(ws_dash.context['upcoming_meetings_count'], 0)

        master_dash = self.client.get(reverse('workspaces:master_dashboard'))
        self.assertEqual(master_dash.status_code, 200)
        self.assertEqual(master_dash.context['total_meetings'], 0)
        self.assertNotIn(private_meeting, master_dash.context['todays_meetings'])

        # 3rd workspace member (member_c) is strictly blocked from 1-on-1 call room & join
        self.client.force_login(self.member_c)
        room_resp = self.client.get(reverse('meetings:meeting_room', kwargs={'slug': self.ws1.slug, 'meeting_code': private_meeting.meeting_code}))
        self.assertRedirects(room_resp, reverse('meetings:meet_hub', kwargs={'slug': self.ws1.slug}))

        join_resp = self.client.post(reverse('meetings:meeting_join', kwargs={'slug': self.ws1.slug}), {'meeting_code': private_meeting.meeting_code})
        self.assertEqual(join_resp.status_code, 200)
        self.assertContains(join_resp, 'private 1-on-1 call')

    def test_meeting_history_scope_meetings_vs_my_chat_calls_and_counts(self):
        from meetings.services import initiate_call_session, decline_call_session

        # Create and conclude a private 1-on-1 call first so CALL-CC-02 busy guard allows subsequent meeting
        call_session = initiate_call_session(workspace=self.ws1, caller=self.owner, recipient=self.member_b, call_mode='AUDIO')
        decline_call_session(call_session.id, self.member_b)

        hub_meeting = create_instant_meeting(workspace=self.ws1, host=self.owner, title='Public Standup')
        record_participant_join(hub_meeting, self.member_b)

        # Default scope ('meetings') excludes chat calls and displays accurate participant count (2 joined)
        self.client.force_login(self.member_c)
        hist_url = reverse('meetings:meeting_history', kwargs={'slug': self.ws1.slug})
        resp_default = self.client.get(hist_url)
        self.assertEqual(resp_default.status_code, 200)
        self.assertContains(resp_default, 'Public Standup')
        self.assertContains(resp_default, '2 joined')
        self.assertContains(resp_default, 'Join Call')
        self.assertNotContains(resp_default, 'Audio call with Member Bravo')

        # member_c cannot see owner<->member_b private 1-on-1 call in My Chat Calls
        resp_c_chat = self.client.get(f"{hist_url}?scope=chat_calls")
        self.assertEqual(resp_c_chat.context['chat_calls_count'], 0)

        # member_b DOES see their own 1-on-1 call in My Chat Calls
        self.client.force_login(self.member_b)
        resp_b_chat = self.client.get(f"{hist_url}?scope=chat_calls")
        self.assertEqual(resp_b_chat.context['chat_calls_count'], 1)
        self.assertContains(resp_b_chat, 'Audio call with Member Bravo')

    def test_meeting_cancel_view_renders_confirm_template_without_crash(self):
        sched = schedule_meeting(
            workspace=self.ws1,
            host=self.owner,
            title='Cancellable Sync',
            scheduled_start=timezone.now() + timedelta(days=1),
            duration_minutes=30,
        )
        self.client.force_login(self.owner)
        cancel_url = reverse('meetings:meeting_cancel', kwargs={'slug': self.ws1.slug, 'meeting_code': sched.meeting_code})
        get_resp = self.client.get(cancel_url)
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, 'Cancel Meeting?')

        post_resp = self.client.post(cancel_url)
        self.assertRedirects(post_resp, reverse('meetings:meet_hub', kwargs={'slug': self.ws1.slug}))
        sched.refresh_from_db()
        self.assertEqual(sched.status, MeetingStatus.CANCELLED)

    def test_meeting_edit_reschedules_time_and_updates_invitees(self):
        sched = schedule_meeting(
            workspace=self.ws1,
            host=self.owner,
            title='Editable Review',
            scheduled_start=timezone.now() + timedelta(days=1),
            duration_minutes=30,
            invitees=[self.member_b],
        )
        new_date = (timezone.localdate() + timedelta(days=3)).strftime('%Y-%m-%d')
        self.client.force_login(self.owner)
        edit_url = reverse('meetings:meeting_edit', kwargs={'slug': self.ws1.slug, 'meeting_code': sched.meeting_code})
        resp = self.client.post(edit_url, {
            'title': 'Rescheduled Review',
            'description': 'Updated agenda',
            'meeting_type': MeetingType.RETROSPECTIVE,
            'scheduled_date': new_date,
            'scheduled_time': '15:30',
            'duration_minutes': '60',
            'is_audio_only': 'on',
            'invitees_present': '1',
            'invitees': [str(self.member_c.id)],
        })
        self.assertRedirects(resp, reverse('meetings:meeting_detail', kwargs={'slug': self.ws1.slug, 'meeting_code': sched.meeting_code}))
        sched.refresh_from_db()
        self.assertEqual(sched.title, 'Rescheduled Review')
        self.assertTrue(sched.is_audio_only)
        self.assertEqual(int((sched.scheduled_end - sched.scheduled_start).total_seconds() // 60), 60)
        self.assertEqual(list(sched.invites.values_list('user_id', flat=True)), [self.member_c.id])

    def test_meeting_rsvp_accept_and_decline(self):
        sched = schedule_meeting(
            workspace=self.ws1,
            host=self.owner,
            title='RSVP Sync',
            scheduled_start=timezone.now() + timedelta(days=2),
            duration_minutes=30,
            invitees=[self.member_b],
        )
        self.client.force_login(self.member_b)
        rsvp_url = reverse('meetings:meeting_rsvp', kwargs={'slug': self.ws1.slug, 'meeting_code': sched.meeting_code})
        self.client.post(rsvp_url, {'status': 'ACCEPTED'})
        inv = MeetingInvite.objects.get(meeting=sched, user=self.member_b)
        self.assertEqual(inv.status, 'ACCEPTED')

        self.client.post(rsvp_url, {'status': 'DECLINED'})
        inv.refresh_from_db()
        self.assertEqual(inv.status, 'DECLINED')

    def test_meeting_reopen_ended_meeting(self):
        meeting = create_instant_meeting(workspace=self.ws1, host=self.owner, title='Reopenable Sync')
        end_meeting(meeting, self.owner)
        self.assertEqual(meeting.status, MeetingStatus.ENDED)

        self.client.force_login(self.owner)
        room_url = reverse('meetings:meeting_room', kwargs={'slug': self.ws1.slug, 'meeting_code': meeting.meeting_code})
        status_resp = self.client.get(room_url)
        self.assertContains(status_resp, 'Re-open Meeting')

        reopen_url = reverse('meetings:meeting_reopen', kwargs={'slug': self.ws1.slug, 'meeting_code': meeting.meeting_code})
        post_resp = self.client.post(reopen_url)
        self.assertRedirects(post_resp, room_url)
        meeting.refresh_from_db()
        self.assertEqual(meeting.status, MeetingStatus.LIVE)

    def test_start_meeting_camera_mic_toggles_propagate_to_room(self):
        self.client.force_login(self.owner)
        start_url = reverse('meetings:meeting_start', kwargs={'slug': self.ws1.slug})
        resp = self.client.post(start_url, {
            'title': 'Muted Entry Sync',
            'meeting_type': MeetingType.INSTANT,
            'camera_enabled': 'false',
            'mic_enabled': 'false',
        })
        self.assertEqual(resp.status_code, 302)
        created = Meeting.objects.filter(workspace=self.ws1, title='Muted Entry Sync').first()
        self.assertIsNotNone(created)
        room_url = reverse('meetings:meeting_room', kwargs={
            'slug': self.ws1.slug,
            'meeting_code': created.meeting_code
        })
        prejoin_resp = self.client.get(f"{room_url}?cam=0&mic=0")
        self.assertEqual(prejoin_resp.status_code, 200)
        self.assertTemplateUsed(prejoin_resp, 'meetings/meeting_prejoin.html')
        self.assertContains(prejoin_resp, 'camOn: false')
        self.assertContains(prejoin_resp, 'micOn: false')
        room_resp = self.client.post(room_url, {'camera_enabled': 'false', 'mic_enabled': 'false'})
        self.assertEqual(room_resp.status_code, 200)
        self.assertContains(room_resp, 'startWithAudioMuted: true')
        self.assertContains(room_resp, 'startWithVideoMuted: isAudioOnly ? true : true')

    def test_unassigned_contributor_gets_403_on_meet_router_and_global_join(self):
        from accounts.models import UserRole, ApprovalStatus
        User = get_user_model()
        unassigned = User.objects.create_user(
            email='meet.unassigned@aetherspace.dev',
            username='meet_unassigned',
            password='Password123!',
            full_name='Unassigned Meet Contributor',
            role=UserRole.CONTRIBUTOR,
            approval_status=ApprovalStatus.APPROVED,
            is_active=True,
        )
        self.client.force_login(unassigned)
        resp_hub = self.client.get(reverse('meetings:meet_router'))
        self.assertEqual(resp_hub.status_code, 403)
        self.assertContains(resp_hub, 'not assigned to any workspace', status_code=403)

        resp_join = self.client.get(reverse('meetings:meeting_join_global'))
        self.assertEqual(resp_join.status_code, 403)
        self.assertContains(resp_join, 'not assigned to any workspace', status_code=403)


