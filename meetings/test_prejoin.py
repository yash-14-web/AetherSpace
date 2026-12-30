import json
from datetime import timedelta
from unittest.mock import patch

from asgiref.sync import async_to_sync
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import ApprovalStatus, UserRole
from chat.models import Channel, ChannelMembership, ChannelRole
from core.models import ModuleStatus
from meetings.consumers import MeetingSignalingConsumer
from meetings.models import (
    CallSession,
    CallStatus,
    Meeting,
    MeetingParticipant,
    MeetingStatus,
    MeetingType,
)
from meetings.services import (
    has_meeting_admission,
    is_private_chat_call,
    schedule_meeting,
)
from workspaces.models import MembershipStatus, Workspace, WorkspaceMembership, WorkspaceRole

User = get_user_model()


def _make_rsa_private_key_pem():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode('utf-8')


class MeetPrejoinPrivacyTests(TestCase):
    """Comprehensive tests for MEET-PREJOIN-01 shared pre-join privacy screen."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.private_key_pem = _make_rsa_private_key_pem()

    def setUp(self):
        ModuleStatus.objects.update_or_create(
            module_key='meetings',
            defaults={'name': 'Meet Hub', 'status': ModuleStatus.STATUS_AVAILABLE},
        )
        self.host = User.objects.create_user(
            email='prejoin.host@aetherspace.dev',
            username='prejoin_host',
            password='Password123!',
            full_name='Prejoin Host',
            role=UserRole.MANAGER,
            approval_status=ApprovalStatus.APPROVED,
            is_active=True,
        )
        self.member = User.objects.create_user(
            email='prejoin.member@aetherspace.dev',
            username='prejoin_member',
            password='Password123!',
            full_name='Prejoin Member',
            role=UserRole.CONTRIBUTOR,
            approval_status=ApprovalStatus.APPROVED,
            is_active=True,
        )
        self.outsider = User.objects.create_user(
            email='prejoin.outsider@aetherspace.dev',
            username='prejoin_outsider',
            password='Password123!',
            full_name='Prejoin Outsider',
            role=UserRole.CONTRIBUTOR,
            approval_status=ApprovalStatus.APPROVED,
            is_active=True,
        )
        self.workspace = Workspace.objects.create(
            name='Prejoin Workspace',
            slug='prejoin-ws',
            owner=self.host,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.host,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.member,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE,
        )

        self.scheduled_meeting = schedule_meeting(
            workspace=self.workspace,
            host=self.host,
            title='Scheduled Privacy Sync',
            scheduled_start=timezone.now() + timedelta(minutes=15),
            duration_minutes=30,
            meeting_type=MeetingType.STANDUP,
            invitees=[self.member],
        )
        self.instant_meeting = Meeting.objects.create(
            workspace=self.workspace,
            title='Instant Privacy Sync',
            meeting_code='meet-inst-9012',
            host=self.host,
            meeting_type=MeetingType.INSTANT,
            status=MeetingStatus.LIVE,
            actual_start=timezone.now(),
            empty_since=timezone.now() - timedelta(seconds=30),
        )
        self.audio_only_meeting = Meeting.objects.create(
            workspace=self.workspace,
            title='Audio Only Standup',
            meeting_code='meet-aud1-2345',
            host=self.host,
            meeting_type=MeetingType.STANDUP,
            status=MeetingStatus.SCHEDULED,
            scheduled_start=timezone.now() + timedelta(minutes=10),
            scheduled_end=timezone.now() + timedelta(minutes=40),
            is_audio_only=True,
        )
        self.channel = Channel.objects.create(
            workspace=self.workspace,
            name='prejoin-chat',
            slug='prejoin-chat',
            created_by=self.host,
            is_private=False,
        )
        ChannelMembership.objects.create(channel=self.channel, user=self.host, role=ChannelRole.OWNER)
        ChannelMembership.objects.create(channel=self.channel, user=self.member, role=ChannelRole.MEMBER)
        self.chat_call_meeting = Meeting.objects.create(
            workspace=self.workspace,
            title='Channel Huddle',
            meeting_code='meet-chat-7788',
            host=self.host,
            meeting_type=MeetingType.CHAT_CALL,
            status=MeetingStatus.LIVE,
            actual_start=timezone.now(),
            channel=self.channel,
        )
        CallSession.objects.create(
            workspace=self.workspace,
            caller=self.host,
            recipient=self.member,
            meeting=self.chat_call_meeting,
            status=CallStatus.CONNECTED,
        )

    def _room_url(self, meeting):
        return reverse(
            'meetings:meeting_room',
            kwargs={'slug': self.workspace.slug, 'meeting_code': meeting.meeting_code},
        )

    def test_get_scheduled_meeting_renders_prejoin_without_side_effects(self):
        """GET on a scheduled Meet Hub meeting must not join, flip LIVE, mint JWT, or load Jitsi."""
        self.client.force_login(self.member)
        original_empty_since = self.scheduled_meeting.empty_since

        with patch('meetings.views.generate_jaas_jwt') as mock_jwt, \
             patch('meetings.views.record_participant_join') as mock_join, \
             patch('meetings.views.mark_call_connected') as mock_connected:
            resp = self.client.get(self._room_url(self.scheduled_meeting))

        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, 'meetings/meeting_prejoin.html')
        self.assertContains(resp, 'camOn: false')
        self.assertContains(resp, 'micOn: false')
        self.assertContains(resp, 'Not joined yet')
        self.assertNotContains(resp, 'external_api.js')
        self.assertNotContains(resp, 'connectRoomSocket')
        self.assertNotContains(resp, 'sendHeartbeat')
        self.assertNotContains(resp, 'navigator.sendBeacon')
        mock_jwt.assert_not_called()
        mock_join.assert_not_called()
        mock_connected.assert_not_called()

        self.scheduled_meeting.refresh_from_db()
        self.assertEqual(self.scheduled_meeting.status, MeetingStatus.SCHEDULED)
        self.assertEqual(self.scheduled_meeting.empty_since, original_empty_since)
        self.assertEqual(MeetingParticipant.objects.filter(meeting=self.scheduled_meeting).count(), 0)
        self.assertFalse(has_meeting_admission(self.client.session, self.scheduled_meeting))

    def test_get_instant_meeting_preserves_empty_since_and_records_no_participant(self):
        """GET on an instant meeting keeps empty_since intact and creates 0 participant rows."""
        self.client.force_login(self.member)
        before_empty_since = self.instant_meeting.empty_since
        resp = self.client.get(self._room_url(self.instant_meeting))

        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, 'meetings/meeting_prejoin.html')
        self.instant_meeting.refresh_from_db()
        self.assertEqual(self.instant_meeting.empty_since, before_empty_since)
        self.assertEqual(MeetingParticipant.objects.filter(meeting=self.instant_meeting).count(), 0)
        self.assertFalse(has_meeting_admission(self.client.session, self.instant_meeting))

    def test_all_four_camera_and_microphone_combinations_preserved(self):
        """POST confirm-join preserves all 4 mic/cam combinations, display name, and transient device labels."""
        combos = [
            ('false', 'false', True, True),
            ('true', 'false', False, True),
            ('false', 'true', True, False),
            ('true', 'true', False, False),
        ]
        for mic_flag, cam_flag, expect_audio_muted, expect_video_muted in combos:
            with self.subTest(mic=mic_flag, cam=cam_flag):
                client = Client()
                client.force_login(self.member)
                resp = client.post(
                    self._room_url(self.instant_meeting),
                    {
                        'mic_enabled': mic_flag,
                        'camera_enabled': cam_flag,
                        'display_name': f'Tester {mic_flag}-{cam_flag}',
                        'audio_device_label': 'USB Microphone',
                        'video_device_label': 'HD Webcam',
                        'speaker_device_label': 'Bluetooth Speaker',
                    },
                )
                self.assertEqual(resp.status_code, 200)
                self.assertTemplateUsed(resp, 'meetings/meeting_room.html')
                self.assertEqual(resp.context['start_audio_muted'], expect_audio_muted)
                self.assertEqual(resp.context['start_video_muted'], expect_video_muted)
                self.assertEqual(resp.context['user_display_name'], f'Tester {mic_flag}-{cam_flag}')
                devices = json.loads(resp.context['preferred_devices_json'])
                self.assertEqual(devices['audioInputLabel'], '' if expect_audio_muted else 'USB Microphone')
                self.assertEqual(devices['videoInputLabel'], '' if expect_video_muted else 'HD Webcam')
                self.assertEqual(devices['audioOutputLabel'], 'Bluetooth Speaker')
                # Ensure no device IDs or labels are persisted inside the server session
                session_media = client.session.get(f'meeting_media_{self.instant_meeting.meeting_code}', {})
                self.assertEqual(set(session_media.keys()), {'audio_muted', 'video_muted'})

                participants = json.loads(resp.context['participants_json'])
                self_entry = next(p for p in participants if p['is_self'])
                self.assertEqual(self_entry['is_muted'], expect_audio_muted)
                self.assertEqual(self_entry['is_camera_on'], not expect_video_muted)
                self.assertTrue(has_meeting_admission(client.session, self.instant_meeting))

    def test_audio_only_meeting_forces_camera_off_even_if_spoofed(self):
        """Audio-only meetings disable camera on pre-join and force video muted server-side on POST."""
        self.client.force_login(self.member)
        get_resp = self.client.get(self._room_url(self.audio_only_meeting))
        self.assertEqual(get_resp.status_code, 200)
        self.assertTrue(get_resp.context['is_audio_only'])
        self.assertContains(get_resp, 'Audio Only')

        post_resp = self.client.post(
            self._room_url(self.audio_only_meeting),
            {'mic_enabled': 'true', 'camera_enabled': 'true'},
        )
        self.assertEqual(post_resp.status_code, 200)
        self.assertTrue(post_resp.context['start_video_muted'])
        self.assertFalse(post_resp.context['start_audio_muted'])
        self.assertTrue(post_resp.context['is_audio_only'])
        self.assertContains(post_resp, 'const isAudioOnly = true;')

    def test_refresh_returns_to_prejoin_with_media_off(self):
        """Refreshing (GET after POST) returns to pre-join with camera and mic reset to OFF."""
        self.client.force_login(self.member)
        post_resp = self.client.post(
            self._room_url(self.instant_meeting),
            {'mic_enabled': 'true', 'camera_enabled': 'true'},
        )
        self.assertEqual(post_resp.status_code, 200)
        self.assertTemplateUsed(post_resp, 'meetings/meeting_room.html')

        refresh_resp = self.client.get(self._room_url(self.instant_meeting))
        self.assertEqual(refresh_resp.status_code, 200)
        self.assertTemplateUsed(refresh_resp, 'meetings/meeting_prejoin.html')
        self.assertContains(refresh_resp, 'camOn: false')
        self.assertContains(refresh_resp, 'micOn: false')

    def test_failed_jaas_jwt_on_post_leaves_zero_attendance_and_no_admission(self):
        """Provider JWT failure on POST must fail closed (503) with zero attendance/presence/admission."""
        self.client.force_login(self.host)
        with override_settings(
            JAAS_APP_ID='vpaas-magic-cookie-test',
            JAAS_API_KEY_ID='test-kid',
            JAAS_PRIVATE_KEY='NOT-A-VALID-KEY',
        ):
            resp = self.client.post(
                self._room_url(self.scheduled_meeting),
                {'mic_enabled': 'true', 'camera_enabled': 'true'},
            )
        self.assertEqual(resp.status_code, 503)
        self.assertTemplateUsed(resp, 'meetings/meeting_prejoin.html')
        self.scheduled_meeting.refresh_from_db()
        self.assertEqual(self.scheduled_meeting.status, MeetingStatus.SCHEDULED)
        self.assertEqual(MeetingParticipant.objects.filter(meeting=self.scheduled_meeting).count(), 0)
        self.assertFalse(has_meeting_admission(self.client.session, self.scheduled_meeting))

    def test_heartbeat_and_leave_require_server_side_admission(self):
        """Direct ping/leave API calls before pre-join confirmation must not record attendance or alter empty_since."""
        self.client.force_login(self.member)
        ping_url = reverse(
            'meetings:meeting_ping_api',
            kwargs={'slug': self.workspace.slug, 'meeting_code': self.scheduled_meeting.meeting_code},
        )
        end_url = reverse(
            'meetings:meeting_end_api',
            kwargs={'slug': self.workspace.slug, 'meeting_code': self.scheduled_meeting.meeting_code},
        )

        # Before admission: ping rejected 403, leave ignored safely
        ping_before = self.client.post(ping_url, data=json.dumps({'action': 'ping'}), content_type='application/json')
        self.assertEqual(ping_before.status_code, 403)
        self.assertEqual(ping_before.json().get('status'), 'admission_required')
        self.assertEqual(MeetingParticipant.objects.filter(meeting=self.scheduled_meeting).count(), 0)

        leave_before = self.client.post(end_url, data=json.dumps({'action': 'leave'}), content_type='application/json')
        self.assertEqual(leave_before.status_code, 200)
        self.assertEqual(leave_before.json().get('status'), 'not_joined')

        # After POST admission: ping succeeds; explicit leave clears admission
        join_resp = self.client.post(
            self._room_url(self.scheduled_meeting),
            {'mic_enabled': 'false', 'camera_enabled': 'false'},
        )
        self.assertEqual(join_resp.status_code, 200)
        self.assertTrue(has_meeting_admission(self.client.session, self.scheduled_meeting))

        ping_after = self.client.post(ping_url, data=json.dumps({'action': 'ping'}), content_type='application/json')
        self.assertEqual(ping_after.status_code, 200)
        self.assertTrue(ping_after.json().get('success'))

        leave_after = self.client.post(end_url, data=json.dumps({'action': 'leave'}), content_type='application/json')
        self.assertEqual(leave_after.status_code, 200)
        self.assertFalse(has_meeting_admission(self.client.session, self.scheduled_meeting))

    def test_websocket_validate_access_requires_admission_and_does_not_flip_scheduled(self):
        """MeetingSignalingConsumer rejects unadmitted Meet Hub users and does not flip SCHEDULED->LIVE."""
        consumer = MeetingSignalingConsumer()
        consumer.user = self.host
        consumer.workspace_slug = self.workspace.slug
        consumer.meeting_code = self.scheduled_meeting.meeting_code
        consumer.scope = {'session': {}}

        unadmitted = async_to_sync(consumer.validate_meeting_access)(
            self.workspace.slug, self.scheduled_meeting.meeting_code, self.host
        )
        self.assertIsNone(unadmitted)
        self.scheduled_meeting.refresh_from_db()
        self.assertEqual(self.scheduled_meeting.status, MeetingStatus.SCHEDULED)
        self.assertEqual(MeetingParticipant.objects.filter(meeting=self.scheduled_meeting).count(), 0)

        # Grant session admission via confirm-join POST and re-check WS validation
        self.client.force_login(self.host)
        join_resp = self.client.post(
            self._room_url(self.scheduled_meeting),
            {'mic_enabled': 'false', 'camera_enabled': 'false'},
        )
        self.assertEqual(join_resp.status_code, 200)
        consumer.scope = {'session': self.client.session}
        admitted = async_to_sync(consumer.validate_meeting_access)(
            self.workspace.slug, self.scheduled_meeting.meeting_code, self.host
        )
        self.assertIsNotNone(admitted)
        self.assertEqual(admitted['meeting_id'], self.scheduled_meeting.id)
        self.assertTrue(admitted['is_host'])

    def test_chat_hub_call_bypasses_prejoin_unchanged(self):
        """Direct Chat Hub calls (CHAT_CALL / CallSession) remain immediate and bypass pre-join."""
        self.assertTrue(is_private_chat_call(self.chat_call_meeting))
        self.client.force_login(self.member)
        resp = self.client.get(self._room_url(self.chat_call_meeting))
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, 'meetings/meeting_room.html')
        self.assertTrue(MeetingParticipant.objects.filter(meeting=self.chat_call_meeting, user=self.member).exists())

        # Ping works directly for private chat calls without pre-join session admission
        ping_url = reverse(
            'meetings:meeting_ping_api',
            kwargs={'slug': self.workspace.slug, 'meeting_code': self.chat_call_meeting.meeting_code},
        )
        ping_resp = self.client.post(ping_url, data=json.dumps({'action': 'ping'}), content_type='application/json')
        self.assertEqual(ping_resp.status_code, 200)
        self.assertTrue(ping_resp.json().get('success'))

    def test_rbac_and_status_gates_enforced_on_get_and_post(self):
        """Outsiders get 403 and cancelled/ended meetings show status page on both GET and POST."""
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self._room_url(self.scheduled_meeting)).status_code, 403)
        self.assertEqual(self.client.post(self._room_url(self.scheduled_meeting)).status_code, 403)

        self.scheduled_meeting.status = MeetingStatus.CANCELLED
        self.scheduled_meeting.save(update_fields=['status'])
        self.client.force_login(self.host)
        for method in (self.client.get, self.client.post):
            resp = method(self._room_url(self.scheduled_meeting))
            self.assertEqual(resp.status_code, 200)
            self.assertTemplateUsed(resp, 'meetings/meeting_room_status.html')
            self.assertContains(resp, 'Meeting Cancelled')

        ModuleStatus.objects.filter(module_key='meetings').update(status=ModuleStatus.STATUS_COMING_SOON)
        try:
            self.assertEqual(self.client.get(self._room_url(self.instant_meeting)).status_code, 503)
            self.assertEqual(self.client.post(self._room_url(self.instant_meeting)).status_code, 503)
        finally:
            ModuleStatus.objects.filter(module_key='meetings').update(status=ModuleStatus.STATUS_AVAILABLE)

    def test_template_privacy_and_security_contracts(self):
        """Verify pre-join JS race guards, track cleanup, zero innerHTML, and accurate encryption copy."""
        from pathlib import Path
        prejoin_html = Path('templates/meetings/meeting_prejoin.html').read_text(encoding='utf-8')
        start_html = Path('templates/meetings/meeting_start.html').read_text(encoding='utf-8')

        self.assertNotIn('.innerHTML', prejoin_html)
        self.assertIn('camReqSeq', prejoin_html)
        self.assertIn('micReqSeq', prejoin_html)
        self.assertIn('track.stop()', prejoin_html)
        self.assertIn('beforeunload', prejoin_html)
        self.assertIn('pagehide', prejoin_html)
        self.assertIn('NotAllowedError', prejoin_html)
        self.assertIn('NotFoundError', prejoin_html)
        self.assertIn('this.cleanupMediaStreams()', prejoin_html)

        # Ensure meeting_start defaults OFF and removes unverified E2E wording
        self.assertIn('cameraEnabled: false', start_html)
        self.assertIn('micEnabled: false', start_html)
        self.assertNotIn('End-to-end encrypted', start_html)
        self.assertIn('Encrypted in transit (WebRTC/TLS)', start_html)

    def test_entry_routes_route_through_prejoin(self):
        """Meet Hub, meeting detail, meeting join, and global room URLs lead to pre-join on GET."""
        self.client.force_login(self.member)
        for url in [
            reverse('meetings:meet_hub', kwargs={'slug': self.workspace.slug}),
            reverse('meetings:meeting_detail', kwargs={'slug': self.workspace.slug, 'meeting_code': self.scheduled_meeting.meeting_code}),
        ]:
            self.assertEqual(self.client.get(url).status_code, 200)

        join_redirect = self.client.get(
            reverse('meetings:meeting_join', kwargs={'slug': self.workspace.slug}) + f'?code={self.scheduled_meeting.meeting_code}',
            follow=True,
        )
        self.assertEqual(join_redirect.status_code, 200)
        self.assertTemplateUsed(join_redirect, 'meetings/meeting_prejoin.html')

        global_redirect = self.client.get(
            reverse('meetings:meeting_room_global', kwargs={'meeting_code': self.scheduled_meeting.meeting_code}),
            follow=True,
        )
        self.assertEqual(global_redirect.status_code, 200)
        self.assertTemplateUsed(global_redirect, 'meetings/meeting_prejoin.html')
        self.assertEqual(MeetingParticipant.objects.filter(meeting=self.scheduled_meeting).count(), 0)

    def test_schedule_form_and_edit_exclude_instant_and_chat_call_types(self):
        """Scheduled meetings cannot use INSTANT or CHAT_CALL types that hide them from Meet Hub/Calendar."""
        from meetings.forms import ScheduleMeetingForm
        form = ScheduleMeetingForm(workspace=self.workspace)
        choice_keys = [k for k, _ in form.fields['meeting_type'].choices]
        self.assertNotIn(MeetingType.INSTANT, choice_keys)
        self.assertNotIn(MeetingType.CHAT_CALL, choice_keys)
        self.assertIn(MeetingType.STANDUP, choice_keys)
        self.assertIn(MeetingType.GENERAL, choice_keys)

        # Attempting to change a scheduled meeting to CHAT_CALL via edit must be ignored
        self.client.force_login(self.host)
        edit_url = reverse(
            'meetings:meeting_edit',
            kwargs={'slug': self.workspace.slug, 'meeting_code': self.scheduled_meeting.meeting_code},
        )
        resp = self.client.post(edit_url, {
            'title': self.scheduled_meeting.title,
            'meeting_type': MeetingType.CHAT_CALL,
        })
        self.assertEqual(resp.status_code, 302)
        self.scheduled_meeting.refresh_from_db()
        self.assertEqual(self.scheduled_meeting.meeting_type, MeetingType.STANDUP)

        # Meet Hub overview displays the upcoming scheduled meeting
        hub_resp = self.client.get(reverse('meetings:meet_hub', kwargs={'slug': self.workspace.slug}))
        self.assertEqual(hub_resp.status_code, 200)
        self.assertContains(hub_resp, self.scheduled_meeting.title)
        self.assertEqual(hub_resp.context['metrics']['upcoming_count'], 2)

    def test_rsvp_bidirectional_sync_includes_maybe_and_never_joins_meeting(self):
        """Accept / Maybe / Decline synchronize across Meet Hub, Calendar, and Email without joining."""
        from calendars.models import CalendarEventAttendee, AttendeeStatus
        from calendars.services import generate_email_rsvp_token
        from meetings.models import MeetingInvite

        linked_event = self.scheduled_meeting.calendar_events.order_by('created_at').first()
        self.assertIsNotNone(linked_event)
        rsvp_url = reverse(
            'meetings:meeting_rsvp',
            kwargs={'slug': self.workspace.slug, 'meeting_code': self.scheduled_meeting.meeting_code},
        )
        cal_rsvp_url = reverse(
            'calendars:event_rsvp',
            kwargs={'slug': self.workspace.slug, 'event_id': linked_event.id},
        )
        detail_url = reverse(
            'meetings:meeting_detail',
            kwargs={'slug': self.workspace.slug, 'meeting_code': self.scheduled_meeting.meeting_code},
        )

        # 1. Meet Hub RSVP: TENTATIVE (Maybe) -> syncs cleanly to Calendar & shows label/counts
        self.client.force_login(self.member)
        resp = self.client.post(rsvp_url, {'status': 'TENTATIVE'}, follow=True)
        self.assertEqual(resp.status_code, 200)
        inv = MeetingInvite.objects.get(meeting=self.scheduled_meeting, user=self.member)
        att = CalendarEventAttendee.objects.get(event=linked_event, user=self.member)
        self.assertEqual(inv.status, 'TENTATIVE')
        self.assertEqual(inv.status_label, 'Maybe')
        self.assertEqual(att.status, AttendeeStatus.TENTATIVE)
        self.assertContains(resp, 'Maybe: 1')

        # 2. Calendar RSVP change: ACCEPTED -> syncs back to Meet Hub without joining
        resp_cal = self.client.post(cal_rsvp_url, {'status': 'ACCEPTED'}, follow=True)
        self.assertEqual(resp_cal.status_code, 200)
        inv.refresh_from_db()
        att.refresh_from_db()
        self.assertEqual(inv.status, 'ACCEPTED')
        self.assertEqual(att.status, AttendeeStatus.ACCEPTED)
        self.assertContains(resp_cal, 'Accepted:')

        # 3. Signed email RSVP link: GET does not mutate; POST applies TENTATIVE; wrong user gets 403
        token = generate_email_rsvp_token(
            self.member.id, self.workspace.slug, 'calendar_event', linked_event.id, 'TENTATIVE'
        )
        email_url = reverse('calendars:email_rsvp', kwargs={'token': token})

        # Unauthorized user cannot use recipient's link
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(email_url).status_code, 403)
        self.assertEqual(self.client.post(email_url, {'status': 'DECLINED'}).status_code, 403)
        inv.refresh_from_db()
        self.assertEqual(inv.status, 'ACCEPTED')

        # Intended recipient: GET is read-only; POST updates to TENTATIVE (no downgrade to PENDING)
        self.client.force_login(self.member)
        get_email = self.client.get(email_url)
        self.assertEqual(get_email.status_code, 200)
        inv.refresh_from_db()
        self.assertEqual(inv.status, 'ACCEPTED')

        post_email = self.client.post(email_url, {'status': 'TENTATIVE'})
        self.assertEqual(post_email.status_code, 200)
        inv.refresh_from_db()
        att.refresh_from_db()
        self.assertEqual(inv.status, 'TENTATIVE')
        self.assertEqual(att.status, AttendeeStatus.TENTATIVE)

        # 3b. Signed email RSVP token targeting 'meeting' directly also syncs linked CalendarEventAttendee
        meeting_token = generate_email_rsvp_token(
            self.member.id, self.workspace.slug, 'meeting', self.scheduled_meeting.id, 'DECLINED'
        )
        post_meeting_email = self.client.post(
            reverse('calendars:email_rsvp', kwargs={'token': meeting_token}),
            {'status': 'DECLINED'},
        )
        self.assertEqual(post_meeting_email.status_code, 200)
        inv.refresh_from_db()
        att.refresh_from_db()
        self.assertEqual(inv.status, 'DECLINED')
        self.assertEqual(att.status, AttendeeStatus.DECLINED)

        # 4. RSVP acceptance NEVER joins meeting, grants admission, or flips SCHEDULED -> LIVE
        self.client.post(rsvp_url, {'status': 'ACCEPTED'})
        self.scheduled_meeting.refresh_from_db()
        self.assertEqual(self.scheduled_meeting.status, MeetingStatus.SCHEDULED)
        self.assertEqual(MeetingParticipant.objects.filter(meeting=self.scheduled_meeting).count(), 0)
        self.assertFalse(has_meeting_admission(self.client.session, self.scheduled_meeting))

        # 5. Cancelled meeting rejects RSVP
        self.scheduled_meeting.status = MeetingStatus.CANCELLED
        self.scheduled_meeting.save(update_fields=['status'])
        cancel_rsvp = self.client.post(rsvp_url, {'status': 'DECLINED'}, follow=True)
        self.assertContains(cancel_rsvp, 'Cannot RSVP to a cancelled or ended meeting.')
        inv.refresh_from_db()
        self.assertEqual(inv.status, 'ACCEPTED')
        self.assertEqual(self.client.get(detail_url).status_code, 200)

    def test_permissions_policy_omits_deprecated_browsing_topics(self):
        """Permissions-Policy removes deprecated browsing-topics while preserving all active directives."""
        resp = self.client.get(reverse('core:landing'))
        self.assertEqual(resp.status_code, 200)
        pp = resp.get('Permissions-Policy', '')
        self.assertNotIn('browsing-topics', pp)
        for kept in ('camera=', 'microphone=', 'display-capture=', 'geolocation=()', 'payment=()', 'usb=()'):
            self.assertIn(kept, pp)

    def test_f1_heartbeat_renews_admission_over_one_hour_and_blocks_revoked_or_ended(self):
        """Active authorized heartbeats renew admission past 1 hr; stale, unadmitted, revoked, and ended stay blocked."""
        ping_url = reverse(
            'meetings:meeting_ping_api',
            kwargs={'slug': self.workspace.slug, 'meeting_code': self.scheduled_meeting.meeting_code},
        )
        # Keep scheduled_end safely in the future while simulated epoch advances
        self.scheduled_meeting.scheduled_end = timezone.now() + timedelta(hours=4)
        self.scheduled_meeting.save(update_fields=['scheduled_end'])

        t0 = 1_700_000_000
        self.client.force_login(self.member)
        with patch('time.time', return_value=t0):
            join_resp = self.client.post(
                self._room_url(self.scheduled_meeting),
                {'mic_enabled': 'false', 'camera_enabled': 'false'},
            )
            self.assertEqual(join_resp.status_code, 200)
            self.assertTrue(has_meeting_admission(self.client.session, self.scheduled_meeting))

        # 50 minutes later: heartbeat succeeds and renews granted_at to t0 + 3000
        with patch('time.time', return_value=t0 + 3000):
            hb1 = self.client.post(ping_url, data=json.dumps({'action': 'ping'}), content_type='application/json')
            self.assertEqual(hb1.status_code, 200)
            self.assertTrue(hb1.json().get('success'))

        # 100 minutes after initial join (> 1 hr continuous, 50 min after hb1): still admitted & WS reconnect succeeds
        with patch('time.time', return_value=t0 + 6000):
            self.assertTrue(has_meeting_admission(self.client.session, self.scheduled_meeting))
            hb2 = self.client.post(ping_url, data=json.dumps({'action': 'ping'}), content_type='application/json')
            self.assertEqual(hb2.status_code, 200)
            self.assertTrue(hb2.json().get('success'))

            consumer = MeetingSignalingConsumer()
            consumer.user = self.member
            consumer.workspace_slug = self.workspace.slug
            consumer.meeting_code = self.scheduled_meeting.meeting_code
            consumer.scope = {'session': self.client.session}
            ws_ok = async_to_sync(consumer.validate_meeting_access)(
                self.workspace.slug, self.scheduled_meeting.meeting_code, self.member
            )
            self.assertIsNotNone(ws_ok)

        # Idle > 3600s after hb2: admission expires and heartbeat CANNOT self-grant admission
        with patch('time.time', return_value=t0 + 9700):
            self.assertFalse(has_meeting_admission(self.client.session, self.scheduled_meeting))
            hb_expired = self.client.post(ping_url, data=json.dumps({'action': 'ping'}), content_type='application/json')
            self.assertEqual(hb_expired.status_code, 403)
            self.assertEqual(hb_expired.json().get('status'), 'admission_required')
            self.assertFalse(has_meeting_admission(self.client.session, self.scheduled_meeting))

        # Re-admit then verify suspended member and ended meeting remain blocked
        with patch('time.time', return_value=t0 + 9800):
            self.assertEqual(
                self.client.post(self._room_url(self.scheduled_meeting), {'mic_enabled': 'false', 'camera_enabled': 'false'}).status_code,
                200,
            )
            WorkspaceMembership.objects.filter(workspace=self.workspace, user=self.member).update(
                status=MembershipStatus.SUSPENDED
            )
            self.assertEqual(
                self.client.post(ping_url, data=json.dumps({'action': 'ping'}), content_type='application/json').status_code,
                403,
            )
            WorkspaceMembership.objects.filter(workspace=self.workspace, user=self.member).update(
                status=MembershipStatus.ACTIVE
            )
            self.scheduled_meeting.status = MeetingStatus.ENDED
            self.scheduled_meeting.save(update_fields=['status'])
            hb_ended = self.client.post(ping_url, data=json.dumps({'action': 'ping'}), content_type='application/json')
            self.assertEqual(hb_ended.status_code, 200)
            self.assertEqual(hb_ended.json().get('status'), 'ended')

    def test_f2_multitab_leave_preserves_admission_until_final_tab_exits(self):
        """Closing a secondary tab preserves shared admission; final explicit leave clears it."""
        ping_url = reverse(
            'meetings:meeting_ping_api',
            kwargs={'slug': self.workspace.slug, 'meeting_code': self.instant_meeting.meeting_code},
        )
        end_url = reverse(
            'meetings:meeting_end_api',
            kwargs={'slug': self.workspace.slug, 'meeting_code': self.instant_meeting.meeting_code},
        )
        self.client.force_login(self.member)
        self.assertEqual(
            self.client.post(self._room_url(self.instant_meeting), {'mic_enabled': 'false', 'camera_enabled': 'false'}).status_code,
            200,
        )
        self.assertTrue(has_meeting_admission(self.client.session, self.instant_meeting))

        # Secondary tab closes while 1 socket remains open -> admission preserved, surviving tab heartbeat OK
        with patch('core.cache_utils.safe_cache_get', return_value=1):
            leave_tab1 = self.client.post(
                end_url,
                data=json.dumps({'action': 'leave'}),
                content_type='application/json',
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
        self.assertEqual(leave_tab1.status_code, 200)
        self.assertEqual(leave_tab1.json().get('active_sockets'), 1)
        self.assertTrue(has_meeting_admission(self.client.session, self.instant_meeting))
        hb_surviving = self.client.post(ping_url, data=json.dumps({'action': 'ping'}), content_type='application/json')
        self.assertEqual(hb_surviving.status_code, 200)
        self.assertTrue(hb_surviving.json().get('success'))

        # Page reload / unload beacon preserves admission even when active_sockets == 0
        with patch('core.cache_utils.safe_cache_get', return_value=0):
            unload_resp = self.client.post(
                end_url,
                data=json.dumps({'action': 'leave', 'is_unload': True}),
                content_type='application/json',
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
        self.assertEqual(unload_resp.status_code, 200)
        self.assertTrue(has_meeting_admission(self.client.session, self.instant_meeting))

        # Final explicit leave with active_sockets == 0 clears admission and marks participant left
        with patch('core.cache_utils.safe_cache_get', return_value=0):
            final_leave = self.client.post(
                end_url,
                data=json.dumps({'action': 'leave'}),
                content_type='application/json',
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
        self.assertEqual(final_leave.status_code, 200)
        self.assertFalse(has_meeting_admission(self.client.session, self.instant_meeting))
        participant = MeetingParticipant.objects.get(meeting=self.instant_meeting, user=self.member)
        self.assertIsNotNone(participant.left_at)

    def test_f3_event_edit_syncs_linked_meeting_under_consistent_lock_order(self):
        """event_edit_view locks linked Meeting row(s) before CalendarEvent and syncs title/schedule."""
        linked_event = self.scheduled_meeting.calendar_events.order_by('created_at').first()
        self.assertIsNotNone(linked_event)
        edit_url = reverse(
            'calendars:event_edit',
            kwargs={'slug': self.workspace.slug, 'event_id': linked_event.id},
        )
        new_start_local = (timezone.now() + timedelta(days=1)).astimezone(timezone.get_current_timezone())
        new_end_local = new_start_local + timedelta(minutes=45)
        self.client.force_login(self.host)
        resp = self.client.post(
            edit_url,
            {
                'title': 'Updated Sync Title',
                'event_type': linked_event.event_type,
                'calendar_category': linked_event.calendar_category,
                'repeat': linked_event.repeat,
                'start_date': new_start_local.strftime('%Y-%m-%d'),
                'start_time': new_start_local.strftime('%H:%M'),
                'end_date': new_end_local.strftime('%Y-%m-%d'),
                'end_time': new_end_local.strftime('%H:%M'),
                'meeting_link': '',
                'linked_meeting': str(self.scheduled_meeting.id),
                'invitees': [str(self.member.id)],
            },
        )
        self.assertEqual(resp.status_code, 302)
        linked_event.refresh_from_db()
        self.scheduled_meeting.refresh_from_db()
        self.assertEqual(linked_event.title, 'Updated Sync Title')
        self.assertEqual(self.scheduled_meeting.title, 'Updated Sync Title')
        self.assertEqual(self.scheduled_meeting.scheduled_start, linked_event.start_at)
        self.assertEqual(self.scheduled_meeting.scheduled_end, linked_event.end_at)

    def test_f4_cross_origin_provider_device_resolution_contract(self):
        """Verify provider-origin label matching, no foreign deviceIds, and muted/audio-only safety."""
        from pathlib import Path
        prejoin_html = Path('templates/meetings/meeting_prejoin.html').read_text(encoding='utf-8')
        room_html = Path('templates/meetings/meeting_room.html').read_text(encoding='utf-8')

        # Pre-join sends transient labels only, never origin-scoped deviceIds
        for field in ('audio_device_label', 'video_device_label', 'speaker_device_label'):
            self.assertIn(f'name="{field}"', prejoin_html)
        for old_field in ('audio_device_id', 'video_device_id', 'speaker_device_id'):
            self.assertNotIn(f'name="{old_field}"', prejoin_html)
        self.assertIn('selectedDeviceLabel(', prejoin_html)

        # Room resolves labels inside provider iframe origin with uniqueness check and mute guards
        self.assertNotIn('.innerHTML', room_html)
        self.assertIn('getAvailableDevices', room_html)
        self.assertIn('matches.length === 1', room_html)
        self.assertIn('preferredDevices.audioInputLabel', room_html)
        self.assertIn('preferredDevices.videoInputLabel', room_html)
        self.assertIn('preferredDevices.audioOutputLabel', room_html)
        self.assertIn('!startAudioMuted && Boolean(preferredDevices.audioInputLabel)', room_html)
        self.assertIn('!isAudioOnly && !startVideoMuted && Boolean(preferredDevices.videoInputLabel)', room_html)
        self.assertIn('setAudioInputDevice(mic.label, mic.deviceId)', room_html)
        self.assertIn('setVideoInputDevice(cam.label, cam.deviceId)', room_html)
        self.assertIn('setAudioOutputDevice(spk.label, spk.deviceId)', room_html)

        # Server clears video_device_label on audio-only meetings even if spoofed
        self.client.force_login(self.member)
        post_audio = self.client.post(
            self._room_url(self.audio_only_meeting),
            {
                'mic_enabled': 'true',
                'camera_enabled': 'true',
                'audio_device_label': 'Desk Mic',
                'video_device_label': 'Spoofed Cam',
                'speaker_device_label': 'Headphones',
            },
        )
        self.assertEqual(post_audio.status_code, 200)
        devices = json.loads(post_audio.context['preferred_devices_json'])
        self.assertEqual(devices['audioInputLabel'], 'Desk Mic')
        self.assertEqual(devices['videoInputLabel'], '')
        self.assertEqual(devices['audioOutputLabel'], 'Headphones')


class MeetOrganizerRsvpNotificationTests(TestCase):
    """Focused regression suite for MEET-RSVP-02 organizer RSVP notifications."""

    def setUp(self):
        from accounts.models import UserProfile
        from calendars.models import CalendarEvent, CalendarCategory, CalendarEventType
        ModuleStatus.objects.update_or_create(
            module_key='meetings',
            defaults={'name': 'Meet Hub', 'status': ModuleStatus.STATUS_AVAILABLE},
        )
        self.host = User.objects.create_user(
            email='rsvp.host@aetherspace.dev',
            username='rsvp_host',
            password='Password123!',
            full_name='RSVP Host',
            role=UserRole.MANAGER,
            approval_status=ApprovalStatus.APPROVED,
            is_active=True,
        )
        self.invitee = User.objects.create_user(
            email='rsvp.guest@aetherspace.dev',
            username='rsvp_guest',
            password='Password123!',
            full_name='RSVP Guest',
            role=UserRole.CONTRIBUTOR,
            approval_status=ApprovalStatus.APPROVED,
            is_active=True,
        )
        self.host_profile, _ = UserProfile.objects.get_or_create(user=self.host)
        self.workspace = Workspace.objects.create(
            name='RSVP Notify WS',
            slug='rsvp-notify-ws',
            owner=self.host,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.host,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.invitee,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE,
        )
        self.meeting = schedule_meeting(
            workspace=self.workspace,
            host=self.host,
            title='Quarterly Planning Sync',
            scheduled_start=timezone.now() + timedelta(hours=4),
            duration_minutes=45,
            meeting_type=MeetingType.SPRINT_PLANNING,
            invitees=[self.invitee],
        )
        self.linked_event = self.meeting.calendar_events.order_by('created_at').first()
        self.standalone_event = CalendarEvent.objects.create(
            workspace=self.workspace,
            created_by=self.host,
            title='Team Design Crit',
            event_type=CalendarEventType.WORK_SESSION,
            calendar_category=CalendarCategory.WORKSPACE,
            start_at=timezone.now() + timedelta(hours=6),
            end_at=timezone.now() + timedelta(hours=7),
        )
        self.rsvp_url = reverse(
            'meetings:meeting_rsvp',
            kwargs={'slug': self.workspace.slug, 'meeting_code': self.meeting.meeting_code},
        )
        self.cal_rsvp_url = reverse(
            'calendars:event_rsvp',
            kwargs={'slug': self.workspace.slug, 'event_id': self.linked_event.id},
        )
        self.standalone_rsvp_url = reverse(
            'calendars:event_rsvp',
            kwargs={'slug': self.workspace.slug, 'event_id': self.standalone_event.id},
        )

    def _mock_smtp_send(self):
        captured = []

        def _fake_send(msg_self, fail_silently=False):
            captured.append(msg_self)
            return 1

        ctx_settings = override_settings(
            EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend',
            EMAIL_HOST='smtp-relay.mock.local',
            EMAIL_HOST_USER='mock-user',
            EMAIL_HOST_PASSWORD='mock-password',
            DEFAULT_FROM_EMAIL='noreply@aetherspace.test',
        )
        ctx_patch = patch('django.core.mail.message.EmailMultiAlternatives.send', autospec=True, side_effect=_fake_send)
        return captured, ctx_settings, ctx_patch

    def test_meet_hub_calendar_and_email_rsvp_notify_organizer_immediately(self):
        """All 3 RSVP paths send immediate organizer email + in-app notification with meeting_detail CTA."""
        from calendars.services import generate_email_rsvp_token
        from notifications.models import EmailDeliveryLog, EmailDeliveryStatus, EmailEventType, Notification

        captured, ctx_settings, ctx_patch = self._mock_smtp_send()
        expected_detail = reverse(
            'meetings:meeting_detail',
            kwargs={'slug': self.workspace.slug, 'meeting_code': self.meeting.meeting_code},
        )
        self.client.force_login(self.invitee)

        with ctx_settings, ctx_patch:
            # 1. Meet Hub RSVP -> ACCEPTED
            with self.captureOnCommitCallbacks(execute=True):
                resp = self.client.post(self.rsvp_url, {'status': 'ACCEPTED'})
            self.assertEqual(resp.status_code, 302)

            # 2. Calendar RSVP -> TENTATIVE (Maybe)
            with self.captureOnCommitCallbacks(execute=True):
                resp_cal = self.client.post(self.cal_rsvp_url, {'status': 'TENTATIVE'})
            self.assertEqual(resp_cal.status_code, 302)

            # 3. Email RSVP (GET does not send; POST -> DECLINED sends)
            token = generate_email_rsvp_token(
                self.invitee.id, self.workspace.slug, 'meeting', self.meeting.id, 'DECLINED'
            )
            email_url = reverse('calendars:email_rsvp', kwargs={'token': token})
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.client.get(email_url).status_code, 200)
            self.assertEqual(len(captured), 2)

            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.client.post(email_url, {'status': 'DECLINED'}).status_code, 200)

        self.assertEqual(len(captured), 3)
        subjects = [m.subject for m in captured]
        self.assertIn('RSVP Accepted', subjects[0])
        self.assertIn('RSVP Maybe', subjects[1])
        self.assertIn('RSVP Declined', subjects[2])

        # Verify CTA opens meeting_detail, never /room/, and previous response appears
        for msg in captured:
            self.assertEqual(msg.to, [self.host.email])
            html_body = msg.alternatives[0][0]
            self.assertIn(expected_detail, html_body)
            self.assertNotIn('/room/', html_body)
            self.assertIn(expected_detail, msg.body)
        self.assertIn('was Accepted', captured[1].body)
        self.assertIn('was Maybe', captured[2].body)
        self.assertIn('Totals', captured[2].body)

        # Matching in-app notifications created with meeting_detail link
        notifs = Notification.objects.filter(recipient=self.host, workspace=self.workspace)
        self.assertEqual(notifs.count(), 3)
        for n in notifs:
            self.assertEqual(n.action_url, expected_detail)

        # Delivery logs reuse EmailEventType.MEETING_UPDATED and mark SENT
        logs = EmailDeliveryLog.objects.filter(
            recipient_email=self.host.email,
            event_type=EmailEventType.MEETING_UPDATED,
            status=EmailDeliveryStatus.SENT,
        )
        self.assertEqual(logs.count(), 3)

        # RSVP NEVER joins meeting, grants admission, or flips SCHEDULED -> LIVE
        self.meeting.refresh_from_db()
        self.assertEqual(self.meeting.status, MeetingStatus.SCHEDULED)
        self.assertEqual(MeetingParticipant.objects.filter(meeting=self.meeting).count(), 0)
        self.assertFalse(has_meeting_admission(self.client.session, self.meeting))

    def test_duplicate_unchanged_suppressed_but_subsequent_change_allowed(self):
        """ACCEPTED -> ACCEPTED sends 0 duplicate emails; ACCEPTED -> DECLINED -> ACCEPTED sends 3."""
        from notifications.models import Notification

        captured, ctx_settings, ctx_patch = self._mock_smtp_send()
        self.client.force_login(self.invitee)

        with ctx_settings, ctx_patch:
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(self.rsvp_url, {'status': 'ACCEPTED'})
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(self.rsvp_url, {'status': 'ACCEPTED'})
            self.assertEqual(len(captured), 1)
            self.assertEqual(Notification.objects.filter(recipient=self.host).count(), 1)

            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(self.rsvp_url, {'status': 'DECLINED'})
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(self.rsvp_url, {'status': 'ACCEPTED'})

        self.assertEqual(len(captured), 3)
        self.assertEqual(Notification.objects.filter(recipient=self.host).count(), 3)

    def test_self_rsvp_preferences_opt_out_and_revoked_organizer(self):
        """Verify self-notification suppression, meeting_reminders/never opt-outs, and membership revalidation."""
        from notifications.models import Notification

        captured, ctx_settings, ctx_patch = self._mock_smtp_send()

        with ctx_settings, ctx_patch:
            # 1. Self-RSVP on standalone event sends 0 emails & 0 notifications
            self.client.force_login(self.host)
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(self.standalone_rsvp_url, {'status': 'ACCEPTED'})
            self.assertEqual(len(captured), 0)
            self.assertEqual(Notification.objects.filter(recipient=self.host).count(), 0)

            # 2. meeting_reminders=False suppresses email while keeping in-app notification
            self.host_profile.preferences = {'notifications': {'meeting_reminders': False}}
            self.host_profile.save(update_fields=['preferences'])
            self.client.force_login(self.invitee)
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(self.rsvp_url, {'status': 'ACCEPTED'})
            self.assertEqual(len(captured), 0)
            self.assertEqual(Notification.objects.filter(recipient=self.host).count(), 1)

            # 3. email_frequency='never' suppresses email even if meeting_reminders=True
            self.host_profile.preferences = {'notifications': {'meeting_reminders': True, 'email_frequency': 'never'}}
            self.host_profile.save(update_fields=['preferences'])
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(self.rsvp_url, {'status': 'TENTATIVE'})
            self.assertEqual(len(captured), 0)
            self.assertEqual(Notification.objects.filter(recipient=self.host).count(), 2)

            # 4. Revoked organizer membership blocks both email & in-app notification
            self.host_profile.preferences = {'notifications': {'meeting_reminders': True, 'email_frequency': 'instant'}}
            self.host_profile.save(update_fields=['preferences'])
            WorkspaceMembership.objects.filter(workspace=self.workspace, user=self.host).update(
                status=MembershipStatus.SUSPENDED
            )
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(self.rsvp_url, {'status': 'DECLINED'})
            self.assertEqual(len(captured), 0)
            self.assertEqual(Notification.objects.filter(recipient=self.host).count(), 2)

    def test_cancelled_meeting_and_quota_exhaustion_suppress_email(self):
        """Cancelled meetings skip RSVP dispatch; exhausted optional quota defers organizer RSVP email."""
        from contextlib import contextmanager
        from notifications.models import EmailDeliveryLog, EmailDeliveryStatus

        captured, ctx_settings, ctx_patch = self._mock_smtp_send()
        self.client.force_login(self.invitee)

        @contextmanager
        def _full_quota():
            yield False, 270, 270

        with ctx_settings, ctx_patch:
            # 1. Quota exhausted -> suppressed with QUOTA_RESERVED, 0 SMTP sends
            with patch('notifications.digest_service.optional_email_quota_slot', _full_quota):
                with self.captureOnCommitCallbacks(execute=True):
                    self.client.post(self.rsvp_url, {'status': 'ACCEPTED'})
            self.assertEqual(len(captured), 0)
            self.assertTrue(
                EmailDeliveryLog.objects.filter(
                    recipient_email=self.host.email,
                    status=EmailDeliveryStatus.SUPPRESSED,
                    error_message__contains='QUOTA_RESERVED',
                ).exists()
            )

            # 2. Cancelled meeting -> post-commit guard suppresses email
            self.meeting.status = MeetingStatus.CANCELLED
            self.meeting.save(update_fields=['status'])
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post(self.rsvp_url, {'status': 'DECLINED'})
            self.assertEqual(len(captured), 0)

