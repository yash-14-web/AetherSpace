import logging
import re
import secrets
from datetime import timedelta
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.core.exceptions import ValidationError
from channels.layers import get_channel_layer
from asgiref.sync import async_to_sync

logger = logging.getLogger(__name__)

from workspaces.models import WorkspaceMembership, MembershipStatus
from .models import (
    Meeting, MeetingParticipant, MeetingInvite,
    MeetingType, MeetingStatus, ParticipantRole,
    CallSession, CallStatus, CallEndedReason
)


MEETING_CHARS = '23456789abcdefghjkmnpqrstuvwxyz'


def extract_meeting_code(raw_input: str) -> str:
    """Safely extract a normalized meeting code from a URL, fragment, or raw input."""
    raw = (raw_input or '').strip().lower()
    match = re.search(r'meet-[a-z0-9]{3,5}-[a-z0-9]{4,5}', raw)
    if match:
        return match.group(0)
    if '/' in raw:
        parts = [p for p in raw.split('?')[0].split('#')[0].split('/') if p]
        if parts:
            return parts[-1].split(':')[0].strip()
    return raw.split(':')[0].strip()


def get_meethub_meetings_base_queryset(workspace=None, workspace_ids=None):
    """
    Authoritative queryset for Meet Hub & Dashboards:
    strictly scheduled and instant meetings, excluding DM/Channel chat calls.
    """
    qs = Meeting.objects.exclude(
        meeting_type=MeetingType.CHAT_CALL
    ).filter(
        channel__isnull=True,
        call_sessions__isnull=True
    )
    if workspace is not None:
        qs = qs.filter(workspace=workspace)
    elif workspace_ids is not None:
        qs = qs.filter(workspace_id__in=workspace_ids)
    return qs


def user_can_access_meeting(meeting: Meeting, user):
    """
    Verify workspace membership and private 1-on-1 / channel call access control.
    Returns (allowed: bool, denial_reason: str).
    """
    if not user or not user.is_authenticated:
        return False, "Authentication required."

    from .governance import check_user_meet_access
    meet_allowed, restriction = check_user_meet_access(user)
    if not meet_allowed and restriction:
        return False, (
            f"Your Meet & Chat Call access is restricted until "
            f"{restriction.restricted_until:%b %d, %Y}. Reason: {restriction.reason}"
        )

    is_member = WorkspaceMembership.objects.filter(
        workspace=meeting.workspace,
        user=user,
        status=MembershipStatus.ACTIVE
    ).exists()
    if not is_member:
        return False, "You are not an active member of this workspace."

    # 1-on-1 CallSession calls are strictly private to designated caller & recipient
    sessions = CallSession.objects.filter(meeting=meeting)
    if sessions.exists():
        is_participant = sessions.filter(Q(caller=user) | Q(recipient=user)).exists()
        if not is_participant:
            return False, "This is a private 1-on-1 call."

    # Channel calls are restricted to members of that channel
    if meeting.channel_id and not meeting.channel.has_member(user):
        return False, "You do not have access to this channel call."

    # Legacy/fallback CHAT_CALL meetings without channel or CallSession fail closed:
    # never grant access solely from a MeetingParticipant attendance record.
    if meeting.meeting_type == MeetingType.CHAT_CALL and not meeting.channel_id and not sessions.exists():
        if meeting.host_id != user.id:
            return False, "This is a private 1-on-1 call."

    return True, ""


MEETING_ADMISSION_TTL_SECONDS = 3600


def is_private_chat_call(meeting: Meeting) -> bool:
    """
    Return True for direct Chat Hub DM / channel calls (which bypass Meet Hub pre-join).
    """
    if not meeting:
        return False
    return bool(
        meeting.meeting_type == MeetingType.CHAT_CALL
        or meeting.channel_id
        or CallSession.objects.filter(meeting=meeting).exists()
    )


def meeting_admission_session_key(meeting_code: str) -> str:
    return f"meeting_admitted_{(meeting_code or '').strip().lower()}"


def grant_meeting_admission(session, meeting: Meeting) -> None:
    """Mark a meeting as explicitly admitted in the user's Django session."""
    import time
    if session is None or not meeting:
        return
    session[meeting_admission_session_key(meeting.meeting_code)] = {
        'meeting_id': str(meeting.id),
        'granted_at': int(time.time()),
    }
    session.modified = True


def has_meeting_admission(session, meeting: Meeting) -> bool:
    """Return True iff the user holds a valid, unexpired pre-join admission for this meeting."""
    import time
    if session is None or not meeting:
        return False
    entry = session.get(meeting_admission_session_key(meeting.meeting_code))
    if not isinstance(entry, dict):
        return False
    if str(entry.get('meeting_id') or '') != str(meeting.id):
        return False
    try:
        granted_at = int(entry.get('granted_at') or 0)
    except (TypeError, ValueError):
        return False
    age = int(time.time()) - granted_at
    return 0 <= age <= MEETING_ADMISSION_TTL_SECONDS


def clear_meeting_admission(session, meeting_code: str) -> None:
    """Clear a meeting's pre-join admission flag from the user's Django session."""
    if session is None:
        return
    key = meeting_admission_session_key(meeting_code)
    if key in session:
        session.pop(key, None)
        session.modified = True


def generate_unique_meeting_code() -> str:
    """
    Generate a unique, collision-safe meeting code formatted as 'meet-xxxx-xxxx'.
    Uses cryptographically strong secrets.choice on an unambiguous character set.
    """
    max_attempts = 30
    for _ in range(max_attempts):
        part1 = ''.join(secrets.choice(MEETING_CHARS) for _ in range(4))
        part2 = ''.join(secrets.choice(MEETING_CHARS) for _ in range(4))
        candidate = f"meet-{part1}-{part2}"
        if not Meeting.objects.filter(meeting_code=candidate).exists():
            return candidate

    # Fallback to timestamp salted code in saturation
    suffix = str(secrets.randbelow(90000) + 10000)
    return f"meet-{secrets.choice(MEETING_CHARS)}{secrets.choice(MEETING_CHARS)}{secrets.choice(MEETING_CHARS)}-{suffix}"


EMPTY_ROOM_GRACE_SECONDS = 600
PARTICIPANT_HEARTBEAT_FRESHNESS_SECONDS = 180
CALL_RINGING_TIMEOUT_SECONDS = 45
CALL_ACCEPTED_JOIN_GRACE_SECONDS = 30


@transaction.atomic
def create_instant_meeting(workspace, host, title='Instant Meeting',
                           meeting_type=MeetingType.INSTANT, is_audio_only=False,
                           add_host_participant=True) -> Meeting:
    """
    Start an instant meeting that is immediately LIVE.
    When add_host_participant is False (pre-join sharing flow), starts the 600s
    empty_since grace window until the creator or a participant enters the room.
    """
    if host:
        from .governance import check_user_meet_access
        meet_allowed, restriction = check_user_meet_access(host)
        if not meet_allowed and restriction:
            raise PermissionError(
                f"Your Meet & Chat Call access is restricted until {restriction.restricted_until:%b %d, %Y}."
            )
    now = timezone.now()
    code = generate_unique_meeting_code()
    meeting = Meeting.objects.create(
        workspace=workspace,
        meeting_code=code,
        title=title.strip() if title else 'Instant Meeting',
        host=host,
        meeting_type=meeting_type,
        status=MeetingStatus.LIVE,
        is_audio_only=is_audio_only,
        actual_start=now,
        empty_since=None if add_host_participant else now,
    )

    if host and add_host_participant:
        MeetingParticipant.objects.create(
            meeting=meeting,
            user=host,
            role=ParticipantRole.HOST
        )

    return meeting


@transaction.atomic
def create_chat_call(workspace, host, channel=None, conversation=None, is_audio_only=False) -> Meeting:
    """
    Create a GChat-style instant call originating from a chat channel or direct message.
    Posts an automated interactive call card to the chat thread.
    """
    if host:
        from .governance import check_user_meet_access
        meet_allowed, restriction = check_user_meet_access(host)
        if not meet_allowed and restriction:
            raise ValidationError(
                f"Your Meet & Chat Call access is restricted until {restriction.restricted_until:%b %d, %Y}."
            )
    call_kind = "Audio" if is_audio_only else "Video"
    if conversation:
        other = conversation.get_other_participant(host)
        if other:
            session = initiate_call_session(
                workspace=workspace,
                caller=host,
                recipient=other,
                call_mode="AUDIO" if is_audio_only else "VIDEO",
                conversation=conversation
            )
            return session.meeting
        other_name = "User"
        title = f"{call_kind} call with {other_name}"
    elif channel:
        if host:
            _lock_users_deterministically(host)
            _reconcile_user_live_meetings(host)
            reconcile_and_prune_stale_calls(host)
            busy_reason = _get_user_busy_conflict(host)
            if busy_reason:
                raise ValidationError(busy_reason)
        title = f"{call_kind} call in {channel.display_name}"
    else:
        title = f"Team {call_kind} Call"

    meeting = Meeting.objects.create(
        workspace=workspace,
        meeting_code=generate_unique_meeting_code(),
        title=title,
        host=host,
        meeting_type=MeetingType.CHAT_CALL,
        status=MeetingStatus.LIVE,
        is_audio_only=is_audio_only,
        channel=channel,
        actual_start=timezone.now()
    )

    if host:
        MeetingParticipant.objects.create(
            meeting=meeting,
            user=host,
            role=ParticipantRole.HOST
        )

    # Post meeting invitation card message to Chat thread
    try:
        from chat.models import Message, Channel, DirectMessageConversation
        from chat.services import broadcast_chat_message

        card_content = (
            f"CALL_INVITE:{meeting.meeting_code}:{'AUDIO' if is_audio_only else 'VIDEO'}:{meeting.title}"
        )
        msg = Message.objects.create(
            workspace=workspace,
            sender=host,
            channel=channel,
            conversation=conversation,
            content=card_content
        )
        if channel:
            Channel.objects.filter(pk=channel.pk).update(updated_at=msg.created_at)
        elif conversation:
            DirectMessageConversation.objects.filter(pk=conversation.pk).update(updated_at=msg.created_at)

        transaction.on_commit(lambda m=msg: broadcast_chat_message(m))
    except Exception:
        pass

    return meeting


def sync_meeting_to_calendar(meeting: Meeting):
    """
    Synchronize a scheduled Meet Hub meeting with a linked CalendarEvent
    using update_or_create(linked_meeting=meeting) to prevent duplicate events.
    Instant and chat calls without scheduled_start/scheduled_end are excluded.
    """
    if not meeting or not meeting.scheduled_start or not meeting.scheduled_end:
        return None
    if getattr(meeting, '_syncing_from_calendar', False):
        return None
    if meeting.meeting_type in (MeetingType.INSTANT, MeetingType.CHAT_CALL):
        return None

    from calendars.models import (
        CalendarEvent, CalendarEventType, CalendarCategory,
        EventStatus, CalendarEventAttendee, AttendeeStatus
    )

    status_map = {
        MeetingStatus.SCHEDULED: EventStatus.UPCOMING,
        MeetingStatus.LIVE: EventStatus.IN_PROGRESS,
        MeetingStatus.ENDED: EventStatus.COMPLETED,
        MeetingStatus.CANCELLED: EventStatus.CANCELLED,
    }
    event_status = status_map.get(meeting.status, EventStatus.UPCOMING)
    meeting_link = f"/meetings/room/{meeting.meeting_code}/"

    defaults = {
        'workspace': meeting.workspace,
        'title': meeting.title,
        'description': meeting.description or '',
        'event_type': CalendarEventType.MEETING,
        'calendar_category': CalendarCategory.WORKSPACE,
        'start_at': meeting.scheduled_start,
        'end_at': meeting.scheduled_end,
        'status': event_status,
        'meeting_link': meeting_link,
        'created_by': meeting.host,
    }
    with transaction.atomic():
        Meeting.objects.select_for_update().filter(pk=meeting.pk).first()
        event = (
            CalendarEvent.objects
            .filter(linked_meeting=meeting)
            .order_by('created_at')
            .first()
        )
        if event is not None:
            for field_name, field_val in defaults.items():
                setattr(event, field_name, field_val)
            event.save(update_fields=list(defaults.keys()) + ['updated_at'])
        else:
            event = CalendarEvent.objects.create(linked_meeting=meeting, **defaults)

    invite_status_map = {
        inv.user_id: inv.status
        for inv in meeting.invites.all()
    }
    invite_user_ids = set(invite_status_map.keys())
    if meeting.host_id:
        invite_user_ids.add(meeting.host_id)
    CalendarEventAttendee.objects.filter(event=event).exclude(user_id__in=invite_user_ids).delete()
    rsvp_to_attendee = {
        'ACCEPTED': AttendeeStatus.ACCEPTED,
        'TENTATIVE': AttendeeStatus.TENTATIVE,
        'DECLINED': AttendeeStatus.DECLINED,
    }
    for uid in invite_user_ids:
        default_status = (
            AttendeeStatus.ACCEPTED
            if uid == meeting.host_id
            else rsvp_to_attendee.get(invite_status_map.get(uid, ''), AttendeeStatus.INVITED)
        )
        CalendarEventAttendee.objects.get_or_create(
            event=event,
            user_id=uid,
            defaults={'status': default_status}
        )

    return event


@transaction.atomic
def schedule_meeting(workspace, host, title, scheduled_start, duration_minutes=30,
                     scheduled_end=None, meeting_type=MeetingType.GENERAL,
                     description='', invitees=None, is_audio_only=False) -> Meeting:
    """
    Schedule a meeting for a future date and time with invitees.
    """
    now = timezone.now()
    # Allow a small 5 minute grace period in case of form submission latency
    if scheduled_start < now - timedelta(minutes=5):
        raise ValidationError("Meeting cannot be scheduled in the past.")

    if not scheduled_end:
        scheduled_end = scheduled_start + timedelta(minutes=int(duration_minutes or 30))

    code = generate_unique_meeting_code()
    meeting = Meeting.objects.create(
        workspace=workspace,
        meeting_code=code,
        title=title.strip(),
        description=description.strip() if description else '',
        host=host,
        meeting_type=meeting_type,
        status=MeetingStatus.SCHEDULED,
        scheduled_start=scheduled_start,
        scheduled_end=scheduled_end,
        is_audio_only=is_audio_only
    )

    invited_recipients = []
    if invitees:
        for user in invitees:
            MeetingInvite.objects.get_or_create(meeting=meeting, user=user)
            # Notify invitee
            try:
                from notifications.services import create_notification
                from notifications.models import NotificationCategory, NotificationType
                host_name = host.full_name or host.email if host else "Someone"
                start_str = scheduled_start.strftime('%b %d at %I:%M %p')
                create_notification(
                    recipient=user,
                    category=NotificationCategory.MEETING,
                    notification_type=NotificationType.MEETING_INVITE,
                    title=f"Meeting Invite: {meeting.title}",
                    body=f"{host_name} invited you to '{meeting.title}' scheduled for {start_str}",
                    workspace=workspace,
                    actor=host,
                    action_url=f"/meetings/w/{workspace.slug}/room/{meeting.meeting_code}/"
                )
            except Exception:
                pass
            if not host or user.id != host.id:
                invited_recipients.append(user)

    sync_meeting_to_calendar(meeting)

    if invited_recipients:
        def _dispatch_meeting_invite_emails():
            try:
                from workspaces.permissions import has_active_workspace_access
                from notifications.email_service import send_meeting_scheduled_email
                for recipient in invited_recipients:
                    if not has_active_workspace_access(recipient, meeting.workspace):
                        continue
                    send_meeting_scheduled_email(meeting=meeting, recipient=recipient, actor=host)
            except Exception:
                pass

        transaction.on_commit(_dispatch_meeting_invite_emails)

    return meeting


@transaction.atomic
def start_meeting(meeting: Meeting, user) -> Meeting:
    """
    Start a scheduled meeting: transition from SCHEDULED to LIVE.
    """
    if meeting.status == MeetingStatus.SCHEDULED:
        meeting.status = MeetingStatus.LIVE
        meeting.actual_start = timezone.now()
        meeting.save(update_fields=['status', 'actual_start', 'updated_at'])

    record_participant_join(
        meeting,
        user,
        role=ParticipantRole.HOST if meeting.host == user else ParticipantRole.ATTENDEE
    )
    return meeting


def broadcast_user_presence(user_or_id):
    """
    Broadcast a user's derived availability_status to all shared active workspace
    presence groups via the centralized GlobalCallConsumer presence_broadcast handler.
    Uses transaction.on_commit when inside an atomic block so peers read committed state.
    Never exposes confidential meeting titles.
    """
    from django.db import connection
    from django.contrib.auth import get_user_model
    from workspaces.models import WorkspaceMembership, MembershipStatus, WorkspaceStatus

    user_id = getattr(user_or_id, 'id', user_or_id)
    if not user_id:
        return

    def _dispatch():
        try:
            User = get_user_model()
            user = User.objects.filter(id=user_id).select_related('profile').first()
            if not user:
                return
            status = user.availability_status
            status_message = '' if status == 'in_meeting' else (getattr(user, 'status_message', '') or '')

            workspace_ids = list(
                WorkspaceMembership.objects.filter(
                    user_id=user.id,
                    status=MembershipStatus.ACTIVE,
                    workspace__status=WorkspaceStatus.ACTIVE,
                ).values_list('workspace_id', flat=True)
            )
            if not workspace_ids:
                return

            channel_layer = get_channel_layer()
            if not channel_layer:
                return

            payload = {
                "type": "presence_broadcast",
                "user_id": str(user.id),
                "status": status,
                "status_message": status_message,
            }
            for wid in workspace_ids:
                async_to_sync(channel_layer.group_send)(f"workspace_presence_{wid}", payload)
        except Exception as exc:
            logger.warning("broadcast_user_presence failed for user=%s: %s", user_id, exc)

    if connection.in_atomic_block:
        transaction.on_commit(_dispatch)
    else:
        _dispatch()


@transaction.atomic
@transaction.atomic
def end_call_session_for_meeting(meeting, user=None, reason=CallEndedReason.NORMAL):
    """
    Finds any active CallSessions associated with this meeting and transitions them to ENDED.
    """
    now = timezone.now()
    active_sessions = list(CallSession.objects.select_for_update().filter(
        meeting=meeting,
        status__in=[CallStatus.RINGING, CallStatus.ACCEPTED, CallStatus.CONNECTED]
    ))
    affected_users = set()
    for session in active_sessions:
        affected_users.add(session.caller_id)
        affected_users.add(session.recipient_id)
        session.status = CallStatus.ENDED
        session.ended_at = now
        session.ended_reason = reason
        session.save(update_fields=['status', 'ended_at', 'ended_reason'])
        logger.info(f"[CALL-DIAG] end_call_session_for_meeting: session {session.id} marked ENDED (reason={reason})")
    if active_sessions:
        _sync_call_invite_messages_after_commit(meeting)
    for uid in affected_users:
        broadcast_user_presence(uid)


@transaction.atomic
def end_meeting(meeting: Meeting, user=None) -> Meeting:
    """
    End a live meeting and close all participant sessions.
    Only the meeting host or workspace Admin/Manager can end the call for all.
    """
    now = timezone.now()
    meeting.status = MeetingStatus.ENDED
    meeting.actual_end = now
    meeting.empty_since = None
    if not meeting.actual_start:
        meeting.actual_start = now
    meeting.save(update_fields=['status', 'actual_end', 'actual_start', 'empty_since', 'updated_at'])

    # Close active participant sessions
    affected_user_ids = list(
        meeting.participants.filter(left_at__isnull=True).values_list('user_id', flat=True)
    )
    meeting.participants.filter(left_at__isnull=True).update(left_at=now)

    # End any active CallSessions associated with this meeting
    end_call_session_for_meeting(meeting, user=user)
    if meeting.scheduled_start and meeting.scheduled_end:
        sync_meeting_to_calendar(meeting)
    for uid in affected_user_ids:
        broadcast_user_presence(uid)

    return meeting


@transaction.atomic
def cancel_meeting(meeting: Meeting, user=None) -> Meeting:
    """
    Cancel a scheduled meeting.
    """
    if meeting.status != MeetingStatus.SCHEDULED:
        raise ValidationError("Only scheduled meetings can be cancelled.")
    meeting.status = MeetingStatus.CANCELLED
    meeting.save(update_fields=['status', 'updated_at'])
    sync_meeting_to_calendar(meeting)

    if not getattr(meeting, '_syncing_from_calendar', False):
        invite_recipients = [
            invite.user
            for invite in meeting.invites.select_related('user')
            if not user or invite.user_id != user.id
        ]
        if invite_recipients:
            def _dispatch_cancel_emails():
                try:
                    from workspaces.permissions import has_active_workspace_access
                    from notifications.email_service import send_meeting_status_email
                    for recipient in invite_recipients:
                        if not has_active_workspace_access(recipient, meeting.workspace):
                            continue
                        send_meeting_status_email(
                            meeting=meeting,
                            recipient=recipient,
                            status_change='cancelled',
                            actor=user,
                        )
                except Exception:
                    pass

            transaction.on_commit(_dispatch_cancel_emails)

    return meeting


@transaction.atomic
def record_participant_join(meeting: Meeting, user, role=ParticipantRole.ATTENDEE, client_meta=None) -> MeetingParticipant:
    """
    Record that a user joined the meeting room.
    Locks the meeting row to serialize concurrent join/leave/expiry transitions
    and clears empty_since so the empty-room grace timer stops on (re)join.
    """
    from .governance import check_user_meet_access, evaluate_and_alert_mau_thresholds, purge_expired_client_metadata
    meet_allowed, restriction = check_user_meet_access(user)
    if not meet_allowed and restriction:
        raise PermissionError(
            f"Your Meet & Chat Call access is restricted until {restriction.restricted_until:%b %d, %Y}."
        )

    meeting = Meeting.objects.select_for_update().get(pk=meeting.pk)
    now = timezone.now()
    update_fields = []

    # If meeting is SCHEDULED and host joins, auto-transition to LIVE
    if meeting.status == MeetingStatus.SCHEDULED and (meeting.host == user or role == ParticipantRole.HOST):
        meeting.status = MeetingStatus.LIVE
        meeting.actual_start = now
        update_fields.extend(['status', 'actual_start'])

    if meeting.empty_since is not None:
        meeting.empty_since = None
        update_fields.append('empty_since')

    if update_fields:
        update_fields.append('updated_at')
        meeting.save(update_fields=update_fields)

    if meeting.host == user:
        role = ParticipantRole.HOST

    active_participant = meeting.participants.filter(user=user, left_at__isnull=True).order_by('-joined_at').first()
    if active_participant:
        p_fields = []
        if active_participant.is_removed:
            active_participant.is_removed = False
            p_fields.append('is_removed')
        if role and role != active_participant.role:
            active_participant.role = role
            p_fields.append('role')
        if client_meta:
            new_b = client_meta.get('client_browser', '')
            new_o = client_meta.get('client_os', '')
            new_d = client_meta.get('client_device_type', '')
            if new_b and (not active_participant.client_browser or (active_participant.client_browser == 'Unknown' and new_b != 'Unknown')):
                active_participant.client_browser = new_b[:32]
                p_fields.append('client_browser')
            if new_o and (not active_participant.client_os or (active_participant.client_os == 'Unknown' and new_o != 'Unknown')):
                active_participant.client_os = new_o[:32]
                p_fields.append('client_os')
            if new_d and (not active_participant.client_device_type or (active_participant.client_device_type == 'Unknown' and new_d != 'Unknown')):
                active_participant.client_device_type = new_d[:16]
                p_fields.append('client_device_type')
        if p_fields:
            active_participant.save(update_fields=p_fields)
        broadcast_user_presence(user.id)
        return active_participant

    # Create a new attendance session row on initial join or rejoin after leaving,
    # preserving historical joined_at/left_at durations accurately (REL-07).
    participant = MeetingParticipant.objects.create(
        meeting=meeting,
        user=user,
        role=role,
        joined_at=now,
        client_browser=(client_meta or {}).get('client_browser', '')[:32],
        client_os=(client_meta or {}).get('client_os', '')[:32],
        client_device_type=(client_meta or {}).get('client_device_type', '')[:16],
    )
    purge_expired_client_metadata(now=now)
    evaluate_and_alert_mau_thresholds(now=now)
    broadcast_user_presence(user.id)
    return participant


@transaction.atomic
@transaction.atomic
def record_participant_leave(meeting: Meeting, user, start_grace_if_empty: bool = True) -> bool:
    """
    Record that a user left the meeting room.
    Locks the meeting row and starts empty_since ONLY when transitioning to empty
    (never extending an existing empty_since on repeated leave requests).
    """
    meeting = Meeting.objects.select_for_update().get(pk=meeting.pk)
    now = timezone.now()
    active_sessions = meeting.participants.filter(user=user, left_at__isnull=True)
    active_sessions.update(left_at=now)

    if (
        start_grace_if_empty
        and meeting.status == MeetingStatus.LIVE
        and not meeting.participants.filter(left_at__isnull=True).exists()
        and meeting.empty_since is None
    ):
        meeting.empty_since = now
        meeting.save(update_fields=['empty_since', 'updated_at'])

    broadcast_user_presence(user.id)
    return True


@transaction.atomic
def expire_meeting_if_grace_elapsed(meeting: Meeting, now=None) -> bool:
    """
    Lazily enforce the 180s participant heartbeat freshness window and the
    600s empty-room grace period under a row-level lock.
    Returns True if the meeting is now ENDED (either already ended or expired here).
    """
    meeting = Meeting.objects.select_for_update().get(pk=meeting.pk)
    if meeting.status == MeetingStatus.ENDED:
        return True

    now = now or timezone.now()
    if meeting.status == MeetingStatus.SCHEDULED:
        if meeting.scheduled_end and meeting.scheduled_end <= now:
            meeting.status = MeetingStatus.ENDED
            meeting.actual_end = meeting.scheduled_end
            if not meeting.actual_start:
                meeting.actual_start = meeting.scheduled_start or meeting.created_at
            meeting.empty_since = None
            meeting.save(update_fields=['status', 'actual_end', 'actual_start', 'empty_since', 'updated_at'])
            sync_meeting_to_calendar(meeting)
            return True
        return False

    if meeting.status != MeetingStatus.LIVE:
        return False

    time_since_creation = (now - meeting.created_at).total_seconds()
    time_since_update = (now - meeting.updated_at).total_seconds()

    # Preserve 180s participant heartbeat freshness window for abandoned sessions
    stale_user_ids = []
    if time_since_creation > 120 and time_since_update > PARTICIPANT_HEARTBEAT_FRESHNESS_SECONDS:
        stale_user_ids = list(
            meeting.participants.filter(left_at__isnull=True).values_list('user_id', flat=True)
        )
        if stale_user_ids:
            meeting.participants.filter(left_at__isnull=True).update(left_at=meeting.updated_at)

    has_active = meeting.participants.filter(left_at__isnull=True).exists()
    if has_active:
        if meeting.empty_since is not None:
            meeting.empty_since = None
            meeting.save(update_fields=['empty_since', 'updated_at'])
        for uid in set(stale_user_ids):
            broadcast_user_presence(uid)
        return False

    # Room is empty: preserve existing 1-on-1 Chat CallSession cleanup semantics
    has_call_session = CallSession.objects.filter(meeting=meeting).exists()
    if has_call_session or meeting.meeting_type == MeetingType.CHAT_CALL:
        is_abandoned = (
            time_since_creation > 120
            and time_since_update > PARTICIPANT_HEARTBEAT_FRESHNESS_SECONDS
        )
        if is_abandoned or not has_call_session:
            end_meeting(meeting)
            for uid in set(stale_user_ids):
                broadcast_user_presence(uid)
            return True
        return False

    is_instant = (
        meeting.meeting_type == MeetingType.INSTANT
        or meeting.scheduled_start is None
    )
    if is_instant:
        # Handle existing LIVE rows with NULL empty_since safely via updated_at/created_at
        if meeting.empty_since is None:
            meeting.empty_since = meeting.updated_at or meeting.created_at or now
            meeting.save(update_fields=['empty_since', 'updated_at'])

        if (now - meeting.empty_since).total_seconds() >= EMPTY_ROOM_GRACE_SECONDS:
            end_meeting(meeting)
            for uid in set(stale_user_ids):
                broadcast_user_presence(uid)
            return True

        for uid in set(stale_user_ids):
            broadcast_user_presence(uid)
        return False

    # Scheduled meetings with 0 active participants: expire if past scheduled_end
    if meeting.scheduled_end and meeting.scheduled_end <= now:
        end_meeting(meeting)
        for uid in set(stale_user_ids):
            broadcast_user_presence(uid)
        return True

    for uid in set(stale_user_ids):
        broadcast_user_presence(uid)
    return False


# ==============================================================================
# MEET HUB M1 — REAL-TIME CALL SESSION SERVICES (HARDENED CONCURRENCY)
# ==============================================================================

ACTIVE_CALL_STATUSES = (CallStatus.RINGING, CallStatus.ACCEPTED, CallStatus.CONNECTED)


def _lock_users_deterministically(*users):
    """
    Acquire row-level locks on distinct User rows in ascending PK order inside
    an atomic transaction so concurrent call/channel-call admissions serialize
    cleanly without cross-calling deadlocks.
    """
    from django.contrib.auth import get_user_model
    User = get_user_model()
    user_ids = sorted({u.id for u in users if u is not None}, key=lambda x: str(x))
    if not user_ids:
        return {}
    return {
        u.id: u
        for u in User.objects.select_for_update().filter(id__in=user_ids).order_by('id')
    }


def _sync_call_invite_messages_after_commit(meeting):
    """Broadcast updated DM/Channel CALL_INVITE cards after commit when call state ends."""
    if not meeting or not getattr(meeting, 'meeting_code', None):
        return
    meeting_code = meeting.meeting_code
    workspace_id = meeting.workspace_id

    def _dispatch():
        try:
            from chat.models import Message
            from chat.services import broadcast_message_edited
            prefix = f"CALL_INVITE:{meeting_code}:"
            invite_msgs = Message.objects.filter(
                workspace_id=workspace_id,
                is_deleted=False,
                content__startswith=prefix,
            ).select_related('sender', 'workspace', 'channel', 'conversation')
            for msg in invite_msgs:
                broadcast_message_edited(msg)
        except Exception as exc:
            logger.warning("[CALL-DIAG] Failed syncing CALL_INVITE card for %s: %s", meeting_code, exc)

    from django.db import connection
    if connection.in_atomic_block:
        transaction.on_commit(_dispatch)
    else:
        _dispatch()


def _close_backing_call_meeting(meeting, now=None, was_connected=False):
    """
    Close the backing Meeting row cleanly when a CallSession terminates before or
    after media join so no orphaned LIVE Meeting or stale MeetingParticipant stays open.
    """
    if not meeting:
        return
    now = now or timezone.now()
    update_fields = []
    if meeting.status != MeetingStatus.ENDED:
        meeting.status = MeetingStatus.ENDED
        update_fields.append('status')
    if not meeting.actual_end:
        meeting.actual_end = now
        update_fields.append('actual_end')
    if not meeting.actual_start and not was_connected:
        # Unanswered calls conclude with 0s duration (actual_start == actual_end)
        meeting.actual_start = now
        update_fields.append('actual_start')
    if meeting.empty_since is not None:
        meeting.empty_since = None
        update_fields.append('empty_since')
    if update_fields:
        update_fields.append('updated_at')
        meeting.save(update_fields=update_fields)
    meeting.participants.filter(left_at__isnull=True).update(left_at=now)


def _send_group_events_on_commit(events):
    """Dispatch Channels group_send events strictly after the DB transaction commits."""
    if not events:
        return

    def _dispatch():
        channel_layer = get_channel_layer()
        if not channel_layer:
            return
        for group_name, payload in events:
            try:
                async_to_sync(channel_layer.group_send)(group_name, payload)
            except Exception as exc:
                logger.error("[CALL-DIAG] FAILED group_send group=%s type=%s err=%s",
                             group_name, payload.get('type'), exc)

    from django.db import connection
    if connection.in_atomic_block:
        transaction.on_commit(_dispatch)
    else:
        _dispatch()


def _create_missed_call_notification_on_commit(session):
    """Create persistent Missed Call notification after transaction commit."""
    session_id = session.id
    workspace_id = session.workspace_id
    workspace_slug = session.workspace.slug
    caller_id = session.caller_id
    caller_name = session.caller.full_name or session.caller.email
    recipient_id = session.recipient_id
    mode_display = session.get_call_mode_display().lower()

    def _dispatch():
        try:
            from django.contrib.auth import get_user_model
            from workspaces.models import Workspace
            from notifications.services import create_notification
            from notifications.models import NotificationCategory, NotificationType

            User = get_user_model()
            recipient_obj = User.objects.filter(id=recipient_id).first()
            caller_obj = User.objects.filter(id=caller_id).first()
            ws_obj = Workspace.objects.filter(id=workspace_id).first()
            if not recipient_obj or not ws_obj:
                return
            create_notification(
                recipient=recipient_obj,
                category=NotificationCategory.MEETING,
                notification_type=NotificationType.GENERAL,
                title=f"Missed Call from {caller_name}",
                body=f"You missed a {mode_display} from {caller_name}.",
                workspace=ws_obj,
                actor=caller_obj,
                action_url=f"/meetings/w/{workspace_slug}/",
            )
        except Exception as exc:
            logger.warning("[CALL-DIAG] Missed call notification failed for session=%s: %s", session_id, exc)

    from django.db import connection
    if connection.in_atomic_block:
        transaction.on_commit(_dispatch)
    else:
        _dispatch()


def _reconcile_user_live_meetings(user, now=None):
    """
    Lazily expire abandoned LIVE meetings where this user still has left_at IS NULL
    so dead browser sessions past 180s heartbeat freshness do not block new calls.
    """
    if not user:
        return
    now = now or timezone.now()
    live_meeting_ids = list(
        MeetingParticipant.objects.filter(
            user=user,
            left_at__isnull=True,
            meeting__status=MeetingStatus.LIVE,
        ).values_list('meeting_id', flat=True).distinct()
    )
    for mid in live_meeting_ids:
        meeting = Meeting.objects.filter(id=mid).first()
        if meeting:
            expire_meeting_if_grace_elapsed(meeting, now=now)


def _get_user_busy_conflict(user, role_label="User", subject_is_self=True):
    """
    Check whether `user` is currently busy in a personal CallSession, Channel
    CHAT_CALL, or live Meet Hub Meeting room. Returns an explanatory error string
    or None if available.
    """
    if not user:
        return None

    active_call = CallSession.objects.filter(
        Q(caller=user) | Q(recipient=user),
        status__in=ACTIVE_CALL_STATUSES,
    ).select_related('caller', 'recipient').first()

    if active_call:
        if subject_is_self:
            if active_call.status == CallStatus.RINGING and active_call.recipient_id == user.id:
                caller_name = active_call.caller.full_name or active_call.caller.email
                return f"An incoming call from {caller_name} is already ringing — answer or decline it first."
            return "You already have an active call in progress."
        return f"{role_label} is currently on another call."

    active_participant = MeetingParticipant.objects.filter(
        user=user,
        left_at__isnull=True,
        meeting__status=MeetingStatus.LIVE,
    ).select_related('meeting').first()

    if active_participant:
        if active_participant.meeting.meeting_type == MeetingType.CHAT_CALL:
            return (
                "You are already in an active channel or team call."
                if subject_is_self
                else f"{role_label} is currently busy in a channel call."
            )
        return (
            "You are currently participating in an active meeting."
            if subject_is_self
            else f"{role_label} is currently in an active meeting."
        )

    return None


def reconcile_and_prune_stale_calls(user):
    """
    Auto-prune orphaned or abandoned call sessions for a user under row locks.
    Handles situations where:
    1. A ringing call timed out (>= 45s from ringing_at).
    2. An accepted or connected call is linked to an ended/cancelled meeting.
    3. An accepted call stayed without participants past the 30s join grace window.
    4. A connected call has zero active participants past join grace or exceeded 2h.
    """
    if not user:
        return
    now = timezone.now()
    active_sessions = list(
        CallSession.objects.select_for_update()
        .filter(Q(caller=user) | Q(recipient=user), status__in=ACTIVE_CALL_STATUSES)
        .select_related('meeting', 'caller', 'recipient', 'workspace')
        .order_by('created_at')
    )

    for session in active_sessions:
        meeting = session.meeting
        if session.status == CallStatus.RINGING:
            ring_anchor = session.ringing_at or session.created_at
            if (now - ring_anchor).total_seconds() >= CALL_RINGING_TIMEOUT_SECONDS:
                ok, _ = session.mark_missed()
                if ok:
                    _close_backing_call_meeting(meeting, now=now, was_connected=False)
                    payload = {
                        "type": "call_missed",
                        "call_id": str(session.id),
                        "caller_name": session.caller.full_name or session.caller.email,
                        "recipient_name": session.recipient.full_name or session.recipient.email,
                    }
                    _send_group_events_on_commit([
                        (f"user_calls_{session.recipient_id}", payload),
                        (f"user_calls_{session.caller_id}", payload),
                    ])
                    _create_missed_call_notification_on_commit(session)
                    _sync_call_invite_messages_after_commit(meeting)
                    broadcast_user_presence(session.caller_id)
                    broadcast_user_presence(session.recipient_id)
                    logger.info("[CALL-DIAG] Pruned timed-out ringing CallSession %s", session.id)
        elif session.status == CallStatus.ACCEPTED:
            is_meeting_closed = (not meeting) or (meeting.status in (MeetingStatus.ENDED, MeetingStatus.CANCELLED))
            has_no_participants = True if not meeting else (not meeting.participants.filter(left_at__isnull=True).exists())
            accept_anchor = session.accepted_at or session.created_at
            accepted_elapsed = (now - accept_anchor).total_seconds()
            if is_meeting_closed or (has_no_participants and accepted_elapsed > CALL_ACCEPTED_JOIN_GRACE_SECONDS):
                session.status = CallStatus.ENDED
                session.ended_at = now
                session.ended_reason = CallEndedReason.NORMAL if is_meeting_closed else CallEndedReason.TIMEOUT
                session.save(update_fields=['status', 'ended_at', 'ended_reason'])
                if meeting:
                    _close_backing_call_meeting(meeting, now=now, was_connected=False)
                    _sync_call_invite_messages_after_commit(meeting)
                broadcast_user_presence(session.caller_id)
                broadcast_user_presence(session.recipient_id)
                logger.info(
                    "[CALL-DIAG] Auto-pruned stale ACCEPTED CallSession %s (closed=%s, no_participants=%s, elapsed=%.1fs)",
                    session.id, is_meeting_closed, has_no_participants, accepted_elapsed
                )
        elif session.status == CallStatus.CONNECTED:
            if meeting and meeting.status == MeetingStatus.LIVE:
                expire_meeting_if_grace_elapsed(meeting, now=now)
                meeting.refresh_from_db()
            is_meeting_closed = (not meeting) or (meeting.status in (MeetingStatus.ENDED, MeetingStatus.CANCELLED))
            has_no_participants = True if not meeting else (not meeting.participants.filter(left_at__isnull=True).exists())
            connected_anchor = session.connected_at or session.accepted_at or session.created_at
            duration = (now - connected_anchor).total_seconds()
            if is_meeting_closed or (has_no_participants and duration > CALL_ACCEPTED_JOIN_GRACE_SECONDS) or duration > 7200:
                session.status = CallStatus.ENDED
                session.ended_at = now
                session.ended_reason = CallEndedReason.NORMAL
                session.save(update_fields=['status', 'ended_at', 'ended_reason'])
                if meeting:
                    _close_backing_call_meeting(meeting, now=now, was_connected=True)
                    _sync_call_invite_messages_after_commit(meeting)
                broadcast_user_presence(session.caller_id)
                broadcast_user_presence(session.recipient_id)
                logger.info(
                    "[CALL-DIAG] Auto-pruned stale CONNECTED CallSession %s (closed=%s, no_participants=%s)",
                    session.id, is_meeting_closed, has_no_participants
                )


@transaction.atomic
def initiate_call_session(workspace, caller, recipient, call_mode='VIDEO',
                          conversation=None, channel=None) -> CallSession:
    """
    Initiate a 1-on-1 audio or video call between caller and recipient.
    Uses deterministic ordered User row locking to enforce strict single-active-call
    concurrency across personal calls, channel calls, and live Meet Hub meetings.
    """
    from core.models import ModuleStatus
    status_obj = ModuleStatus.get_status_obj('meetings')
    if status_obj and not status_obj.is_available:
        raise PermissionError(status_obj.effective_message)

    if str(caller.id) == str(recipient.id):
        raise ValidationError("You cannot call yourself.")

    # Validate active workspace membership for both parties
    if not WorkspaceMembership.objects.filter(workspace=workspace, user=caller, status=MembershipStatus.ACTIVE).exists():
        raise PermissionError("Caller is not an active member of this workspace.")
    if not WorkspaceMembership.objects.filter(workspace=workspace, user=recipient, status=MembershipStatus.ACTIVE).exists():
        raise PermissionError("Recipient is not an active member of this workspace.")

    # Acquire deterministic ordered locks on both users before checking governance/busy state
    _lock_users_deterministically(caller, recipient)

    from .governance import check_user_meet_access
    caller_allowed, caller_restr = check_user_meet_access(caller)
    if not caller_allowed and caller_restr:
        raise PermissionError(
            f"Your Meet & Chat Call access is restricted until {caller_restr.restricted_until:%b %d, %Y}."
        )

    recipient_allowed, _ = check_user_meet_access(recipient)
    if not recipient_allowed:
        # Opaque refusal: never expose recipient's governance restriction details
        raise PermissionError("Recipient is unavailable for calls.")

    now = timezone.now()
    # Reconcile stale / orphaned calls and live meetings for both parties under lock
    reconcile_and_prune_stale_calls(caller)
    reconcile_and_prune_stale_calls(recipient)
    _reconcile_user_live_meetings(caller, now=now)
    _reconcile_user_live_meetings(recipient, now=now)

    # Check caller busy state first (preserves cross-calling incoming session)
    caller_conflict = _get_user_busy_conflict(caller, subject_is_self=True)
    if caller_conflict:
        raise ValidationError(caller_conflict)

    # Check recipient busy state (never replaces or cancels another ringing call)
    recipient_name = recipient.full_name or recipient.email
    recipient_conflict = _get_user_busy_conflict(recipient, role_label=recipient_name, subject_is_self=False)
    if recipient_conflict:
        raise ValidationError(recipient_conflict)

    recipient_profile = getattr(recipient, 'profile', None)
    recipient_status = recipient_profile.preferences.get('status', 'available') if (recipient_profile and isinstance(recipient_profile.preferences, dict)) else 'available'

    mode = (call_mode or 'VIDEO').upper()
    is_audio_only = (mode == 'AUDIO')
    call_kind = "Audio" if is_audio_only else "Video"
    title = f"{call_kind} call with {recipient_name}"

    meeting = Meeting.objects.create(
        workspace=workspace,
        meeting_code=generate_unique_meeting_code(),
        title=title,
        host=caller,
        meeting_type=MeetingType.CHAT_CALL,
        status=MeetingStatus.LIVE,
        is_audio_only=is_audio_only,
        channel=channel,
        actual_start=None,
        empty_since=now,
    )

    try:
        session = CallSession.objects.create(
            workspace=workspace,
            meeting=meeting,
            caller=caller,
            recipient=recipient,
            conversation=conversation,
            channel=channel,
            call_mode=mode,
            status=CallStatus.RINGING,
            ringing_at=now,
        )
    except IntegrityError:
        raise ValidationError("Either you or the recipient is currently busy on another call.")

    caller_avatar = caller.avatar_url if hasattr(caller, 'avatar_url') else ''
    caller_contributor_id = getattr(caller, 'contributor_id', '') or ''
    recipient_avatar = recipient.avatar_url if hasattr(recipient, 'avatar_url') else ''
    recipient_contributor_id = getattr(recipient, 'contributor_id', '') or ''
    room_url = f"/meetings/w/{workspace.slug}/room/{meeting.meeting_code}/"
    call_id_str = str(session.id)

    events_to_dispatch = [
        (
            f"user_calls_{recipient.id}",
            {
                "type": "call_incoming",
                "call_id": call_id_str,
                "meeting_code": meeting.meeting_code,
                "call_mode": session.call_mode,
                "is_audio_only": is_audio_only,
                "caller_id": str(caller.id),
                "caller_name": caller.full_name or caller.email,
                "caller_avatar": caller_avatar,
                "caller_contributor_id": caller_contributor_id,
                "workspace_slug": workspace.slug,
                "workspace_name": workspace.name,
                "room_url": room_url,
                "ringing_at": session.ringing_at.isoformat(),
                "timeout_seconds": CALL_RINGING_TIMEOUT_SECONDS,
                "remaining_ttl_seconds": CALL_RINGING_TIMEOUT_SECONDS,
                "recipient_status": recipient_status,
            },
        ),
        (
            f"user_calls_{caller.id}",
            {
                "type": "call_outgoing",
                "call_id": call_id_str,
                "meeting_code": meeting.meeting_code,
                "call_mode": session.call_mode,
                "is_audio_only": is_audio_only,
                "recipient_id": str(recipient.id),
                "recipient_name": recipient_name,
                "recipient_avatar": recipient_avatar,
                "recipient_contributor_id": recipient_contributor_id,
                "workspace_slug": workspace.slug,
                "workspace_name": workspace.name,
                "room_url": room_url,
                "ringing_at": session.ringing_at.isoformat(),
                "timeout_seconds": CALL_RINGING_TIMEOUT_SECONDS,
                "remaining_ttl_seconds": CALL_RINGING_TIMEOUT_SECONDS,
            },
        ),
    ]
    _send_group_events_on_commit(events_to_dispatch)

    # Post invite card to DM thread and update conversation ordering timestamp
    if conversation:
        try:
            from chat.models import Message, DirectMessageConversation
            from chat.services import broadcast_chat_message

            card_content = f"CALL_INVITE:{meeting.meeting_code}:{mode}:{meeting.title}"
            msg = Message.objects.create(
                workspace=workspace,
                sender=caller,
                conversation=conversation,
                content=card_content,
            )
            DirectMessageConversation.objects.filter(pk=conversation.pk).update(updated_at=msg.created_at)
            transaction.on_commit(lambda m=msg: broadcast_chat_message(m))
        except Exception as exc:
            logger.warning("[CALL-DIAG] Failed creating DM CALL_INVITE message for session=%s: %s", session.id, exc)

    return session


@transaction.atomic
def accept_call_session(call_id, user):
    """
    Recipient accepts the incoming call under row lock.
    Enforces server-authoritative 45s ringing TTL, transitions to ACCEPTED with
    30s join grace, updates presence, and broadcasts call_accepted after commit.
    """
    try:
        session = (
            CallSession.objects.select_for_update()
            .select_related('workspace', 'meeting', 'caller', 'recipient')
            .get(id=call_id)
        )
    except CallSession.DoesNotExist:
        return False, "Call session does not exist", None

    if session.recipient_id != user.id:
        raise PermissionError("Only the designated call recipient can accept this call.")

    from .governance import check_user_meet_access
    meet_allowed, restriction = check_user_meet_access(user)
    if not meet_allowed and restriction:
        raise PermissionError(
            f"Your Meet & Chat Call access is restricted until {restriction.restricted_until:%b %d, %Y}."
        )

    now = timezone.now()
    ring_anchor = session.ringing_at or session.created_at
    if session.status == CallStatus.RINGING and (now - ring_anchor).total_seconds() >= CALL_RINGING_TIMEOUT_SECONDS:
        ok, _ = session.mark_missed()
        if ok:
            _close_backing_call_meeting(session.meeting, now=now, was_connected=False)
            payload = {
                "type": "call_missed",
                "call_id": str(session.id),
                "caller_name": session.caller.full_name or session.caller.email,
                "recipient_name": session.recipient.full_name or session.recipient.email,
            }
            _send_group_events_on_commit([
                (f"user_calls_{session.recipient_id}", payload),
                (f"user_calls_{session.caller_id}", payload),
            ])
            _create_missed_call_notification_on_commit(session)
            _sync_call_invite_messages_after_commit(session.meeting)
        return False, "Call has timed out.", None

    success, msg = session.accept(user)
    if not success:
        return False, msg, None

    if session.meeting:
        session.meeting.empty_since = None
        session.meeting.actual_start = session.meeting.actual_start or now
        session.meeting.save(update_fields=['empty_since', 'actual_start', 'updated_at'])

    broadcast_user_presence(session.caller_id)
    broadcast_user_presence(session.recipient_id)

    room_url = f"/meetings/w/{session.workspace.slug}/room/{session.meeting.meeting_code}/"
    payload = {
        "type": "call_accepted",
        "call_id": str(session.id),
        "meeting_code": session.meeting.meeting_code,
        "room_url": room_url,
        "accepted_by_id": str(user.id),
        "accepted_by_name": user.full_name or user.email,
        "join_grace_seconds": CALL_ACCEPTED_JOIN_GRACE_SECONDS,
    }
    _send_group_events_on_commit([
        (f"user_calls_{session.caller_id}", payload),
        (f"user_calls_{session.recipient_id}", payload),
    ])

    return True, "Call accepted", room_url


@transaction.atomic
def decline_call_session(call_id, user, reason=CallEndedReason.DECLINED):
    """
    Recipient declines the incoming call under lock, closes the backing Meeting,
    syncs DM call invite cards & presence, and broadcasts call_declined after commit.
    """
    try:
        session = (
            CallSession.objects.select_for_update()
            .select_related('workspace', 'meeting', 'caller', 'recipient')
            .get(id=call_id)
        )
    except CallSession.DoesNotExist:
        return False, "Call session does not exist"

    if session.recipient_id != user.id:
        raise PermissionError("Only the designated call recipient can decline this call.")

    success, msg = session.decline(user, reason=reason)
    if not success:
        return False, msg

    _close_backing_call_meeting(session.meeting, now=session.ended_at or timezone.now(), was_connected=False)
    _sync_call_invite_messages_after_commit(session.meeting)
    broadcast_user_presence(session.caller_id)
    broadcast_user_presence(session.recipient_id)

    payload = {
        "type": "call_declined",
        "call_id": str(session.id),
        "declined_by_id": str(user.id),
        "declined_by_name": user.full_name or user.email,
        "reason": str(reason),
    }
    _send_group_events_on_commit([
        (f"user_calls_{session.caller_id}", payload),
        (f"user_calls_{session.recipient_id}", payload),
    ])

    return True, "Call declined"


@transaction.atomic
def cancel_call_session(call_id, user):
    """
    Caller cancels an unanswered call under lock, closes the backing Meeting,
    syncs DM call invite cards & presence, and broadcasts call_cancelled after commit.
    """
    try:
        session = (
            CallSession.objects.select_for_update()
            .select_related('workspace', 'meeting', 'caller', 'recipient')
            .get(id=call_id)
        )
    except CallSession.DoesNotExist:
        return False, "Call session does not exist"

    if session.caller_id != user.id:
        raise PermissionError("Only the initiating caller can cancel this call.")

    success, msg = session.cancel(user)
    if not success:
        return False, msg

    _close_backing_call_meeting(session.meeting, now=session.ended_at or timezone.now(), was_connected=False)
    _sync_call_invite_messages_after_commit(session.meeting)
    broadcast_user_presence(session.caller_id)
    broadcast_user_presence(session.recipient_id)

    payload = {
        "type": "call_cancelled",
        "call_id": str(session.id),
        "cancelled_by_id": str(user.id),
        "cancelled_by_name": user.full_name or user.email,
    }
    _send_group_events_on_commit([
        (f"user_calls_{session.recipient_id}", payload),
        (f"user_calls_{session.caller_id}", payload),
    ])

    return True, "Call cancelled"


@transaction.atomic
def timeout_call_session(call_id, actor=None, enforce_elapsed=False):
    """
    Ringing timeout (unanswered after 45s).
    Verifies caller/recipient authorization when `actor` is supplied, verifies
    server-authoritative elapsed ringing TTL when `enforce_elapsed=True`,
    closes the backing Meeting, syncs DM cards, and notifies caller/recipient after commit.
    """
    try:
        session = (
            CallSession.objects.select_for_update()
            .select_related('workspace', 'meeting', 'caller', 'recipient')
            .get(id=call_id)
        )
    except CallSession.DoesNotExist:
        return False, "Call session does not exist"

    if actor is not None and actor.id not in (session.caller_id, session.recipient_id):
        raise PermissionError("Only call participants can report call timeout.")

    if session.status != CallStatus.RINGING:
        return False, f"Call is in '{session.status}' state, not ringing."

    now = timezone.now()
    ring_anchor = session.ringing_at or session.created_at
    if enforce_elapsed and (now - ring_anchor).total_seconds() < (CALL_RINGING_TIMEOUT_SECONDS - 2):
        return False, "Call ringing timeout window has not elapsed yet."

    success, msg = session.mark_missed()
    if not success:
        return False, msg

    _close_backing_call_meeting(session.meeting, now=session.ended_at or now, was_connected=False)
    _sync_call_invite_messages_after_commit(session.meeting)
    broadcast_user_presence(session.caller_id)
    broadcast_user_presence(session.recipient_id)

    payload = {
        "type": "call_missed",
        "call_id": str(session.id),
        "caller_name": session.caller.full_name or session.caller.email,
        "recipient_name": session.recipient.full_name or session.recipient.email,
    }
    _send_group_events_on_commit([
        (f"user_calls_{session.recipient_id}", payload),
        (f"user_calls_{session.caller_id}", payload),
    ])
    _create_missed_call_notification_on_commit(session)

    return True, "Call marked missed"


@transaction.atomic
def mark_call_connected(meeting_code, user):
    """
    Invoked when caller or recipient enters meeting room. Transitions CallSession to CONNECTED.
    """
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    try:
        session = (
            CallSession.objects.select_for_update()
            .select_related('meeting')
            .filter(meeting__meeting_code=meeting_code, status=CallStatus.ACCEPTED)
            .first()
        )
        if session and user.id in (session.caller_id, session.recipient_id):
            ok, _ = session.mark_connected(user)
            if ok:
                if session.meeting and not session.meeting.actual_start:
                    session.meeting.actual_start = session.connected_at or timezone.now()
                    session.meeting.save(update_fields=['actual_start', 'updated_at'])
                _sync_call_invite_messages_after_commit(session.meeting)
                broadcast_user_presence(session.caller_id)
                broadcast_user_presence(session.recipient_id)
                return True
    except Exception as exc:
        logger.warning("[CALL-DIAG] mark_call_connected failed for meeting=%s: %s", meeting_code, exc)
    return False


@transaction.atomic
def get_active_call_for_user(user):
    """
    Reconcile stale calls and return the user's current active RINGING session
    (or pending ACCEPTED session during the 30s join grace window) with server-
    authoritative remaining TTL seconds.
    """
    if not user or not user.is_authenticated:
        return None

    reconcile_and_prune_stale_calls(user)
    now = timezone.now()

    # 1. Active incoming ringing call (recipient)
    incoming = (
        CallSession.objects.filter(recipient=user, status=CallStatus.RINGING)
        .select_related('workspace', 'meeting', 'caller')
        .order_by('-created_at')
        .first()
    )
    if incoming:
        elapsed = (now - (incoming.ringing_at or incoming.created_at)).total_seconds()
        remaining = max(1, int(round(CALL_RINGING_TIMEOUT_SECONDS - elapsed)))
        recipient_profile = getattr(user, 'profile', None)
        recipient_status = (
            recipient_profile.preferences.get('status', 'available')
            if (recipient_profile and isinstance(recipient_profile.preferences, dict))
            else 'available'
        )
        return {
            "role": "recipient",
            "type": "call_incoming",
            "call_id": str(incoming.id),
            "meeting_code": incoming.meeting.meeting_code,
            "call_mode": incoming.call_mode,
            "is_audio_only": (incoming.call_mode == 'AUDIO'),
            "caller_id": str(incoming.caller.id),
            "caller_name": incoming.caller.full_name or incoming.caller.email,
            "caller_avatar": incoming.caller.avatar_url if hasattr(incoming.caller, 'avatar_url') else '',
            "caller_contributor_id": getattr(incoming.caller, 'contributor_id', '') or '',
            "workspace_slug": incoming.workspace.slug,
            "workspace_name": incoming.workspace.name,
            "room_url": f"/meetings/w/{incoming.workspace.slug}/room/{incoming.meeting.meeting_code}/",
            "ringing_at": incoming.ringing_at.isoformat(),
            "timeout_seconds": CALL_RINGING_TIMEOUT_SECONDS,
            "remaining_ttl_seconds": remaining,
            "recipient_status": recipient_status,
        }

    # 2. Active outgoing ringing call (caller)
    outgoing = (
        CallSession.objects.filter(caller=user, status=CallStatus.RINGING)
        .select_related('workspace', 'meeting', 'recipient')
        .order_by('-created_at')
        .first()
    )
    if outgoing:
        elapsed = (now - (outgoing.ringing_at or outgoing.created_at)).total_seconds()
        remaining = max(1, int(round(CALL_RINGING_TIMEOUT_SECONDS - elapsed)))
        return {
            "role": "caller",
            "type": "call_outgoing",
            "call_id": str(outgoing.id),
            "meeting_code": outgoing.meeting.meeting_code,
            "call_mode": outgoing.call_mode,
            "is_audio_only": (outgoing.call_mode == 'AUDIO'),
            "recipient_id": str(outgoing.recipient.id),
            "recipient_name": outgoing.recipient.full_name or outgoing.recipient.email,
            "recipient_avatar": outgoing.recipient.avatar_url if hasattr(outgoing.recipient, 'avatar_url') else '',
            "recipient_contributor_id": getattr(outgoing.recipient, 'contributor_id', '') or '',
            "workspace_slug": outgoing.workspace.slug,
            "workspace_name": outgoing.workspace.name,
            "room_url": f"/meetings/w/{outgoing.workspace.slug}/room/{outgoing.meeting.meeting_code}/",
            "ringing_at": outgoing.ringing_at.isoformat(),
            "timeout_seconds": CALL_RINGING_TIMEOUT_SECONDS,
            "remaining_ttl_seconds": remaining,
        }

    return None


# ==============================================================================
# 8x8 JAAS (JITSI AS A SERVICE) RS256 JWT GENERATION & CONFIGURATION
# ==============================================================================

import base64
import json
import os
import time
from typing import Tuple, Optional, Dict, Any
from django.conf import settings


# Strings that indicate the API key ID has not been replaced with real credentials.
# These are checked case-insensitively against JAAS_API_KEY_ID.
_PLACEHOLDER_SUBSTRINGS = [
    'your_api_key',
    'your-api-key',
    'replace_me',
    'replace-me',
    'placeholder',
    'example',
    'changeme',
    'todo',
    'xxx',
    'insert_key',
    'insert-key',
]


def _is_placeholder_key_id(api_key_id: str) -> bool:
    """Return True if the API key ID looks like an unmodified placeholder."""
    lower = api_key_id.lower()
    return any(substr in lower for substr in _PLACEHOLDER_SUBSTRINGS)


def _b64url_encode(data: bytes) -> str:
    """Encode bytes using URL-safe Base64 without padding."""
    return base64.urlsafe_b64encode(data).decode('utf-8').rstrip('=')


def get_jaas_status() -> Dict[str, Any]:
    """
    Returns non-sensitive metadata about JaaS configuration status.
    Never exposes private keys or secret values.
    """
    app_id = getattr(settings, 'JAAS_APP_ID', '').strip()
    api_key_id = getattr(settings, 'JAAS_API_KEY_ID', '').strip()
    has_env_key = bool(getattr(settings, 'JAAS_PRIVATE_KEY', '').strip())
    key_path = getattr(settings, 'JAAS_PRIVATE_KEY_PATH', '').strip()
    has_path_key = bool(key_path and os.path.exists(key_path))
    placeholder_key = _is_placeholder_key_id(api_key_id) if api_key_id else False

    return {
        'is_configured': bool(app_id),
        'app_id': app_id,
        'has_api_key_id': bool(api_key_id),
        'has_placeholder_key_id': placeholder_key,
        'has_private_key': bool(has_env_key or has_path_key),
        'key_source': 'env' if has_env_key else ('file' if has_path_key else 'none'),
    }


def validate_jaas_credentials() -> Tuple[bool, Optional[str]]:
    """
    Comprehensive validation of JaaS credentials.
    Returns (is_valid, error_message).
    - If JaaS is not enabled (no JAAS_APP_ID), returns (True, None) — no validation needed.
    - If JaaS is enabled, checks that all required credentials are present and not placeholders.
    - Does NOT verify that credentials are registered with 8x8. That requires live testing.
    """
    app_id = getattr(settings, 'JAAS_APP_ID', '').strip()
    if not app_id:
        return True, None  # JaaS not enabled; nothing to validate.

    api_key_id = getattr(settings, 'JAAS_API_KEY_ID', '').strip()
    if not api_key_id:
        return False, "JaaS is enabled (JAAS_APP_ID is set) but JAAS_API_KEY_ID is missing."

    if _is_placeholder_key_id(api_key_id):
        return False, (
            "JaaS is enabled but JAAS_API_KEY_ID contains a placeholder value. "
            "Replace it with your real 8x8 JaaS API key ID from the JaaS console."
        )

    # Check private key availability
    has_env_key = bool(getattr(settings, 'JAAS_PRIVATE_KEY', '').strip())
    key_path = getattr(settings, 'JAAS_PRIVATE_KEY_PATH', '').strip()
    has_path_key = bool(key_path and os.path.exists(key_path))
    if not has_env_key and not has_path_key:
        return False, (
            "JaaS is enabled but no RSA private key is configured. "
            "Set JAAS_PRIVATE_KEY or JAAS_PRIVATE_KEY_PATH."
        )

    # Attempt to parse the private key without signing anything
    private_key, parse_err = load_jaas_private_key()
    if parse_err or not private_key:
        return False, f"JaaS private key is present but invalid: {parse_err}"

    return True, None


def load_jaas_private_key():
    """
    Safely load the RSA private key from JAAS_PRIVATE_KEY or JAAS_PRIVATE_KEY_PATH.
    Returns (private_key_object, error_message).
    """
    from cryptography.hazmat.primitives import serialization

    raw_key = getattr(settings, 'JAAS_PRIVATE_KEY', '').strip()
    key_path = getattr(settings, 'JAAS_PRIVATE_KEY_PATH', '').strip()

    key_bytes = None
    if raw_key:
        formatted_key = raw_key.replace('\\n', '\n').strip()
        key_bytes = formatted_key.encode('utf-8')
    elif key_path:
        if not os.path.exists(key_path):
            return None, f"JAAS_PRIVATE_KEY_PATH not found: {key_path}"
        try:
            with open(key_path, 'rb') as f:
                key_bytes = f.read().strip()
        except Exception as e:
            return None, f"Failed reading JAAS_PRIVATE_KEY_PATH: {e}"
    else:
        return None, "JaaS private key is not configured (neither JAAS_PRIVATE_KEY nor JAAS_PRIVATE_KEY_PATH provided)."

    try:
        private_key = serialization.load_pem_private_key(key_bytes, password=None)
        return private_key, None
    except Exception as e:
        return None, f"Invalid or unparseable RSA private key: {e}"


def generate_jaas_jwt(
    meeting: Meeting,
    user,
    is_moderator: bool = False,
    exp_seconds: Optional[int] = None
) -> Tuple[Optional[str], Optional[str]]:
    """
    Generate an official RS256-signed JWT for 8x8 JaaS.
    Returns: (jwt_token, error_message)
    - If JaaS is not configured (JAAS_APP_ID is blank), returns (None, None).
    - If JaaS is configured but has missing credentials or invalid key, returns (None, error_message).
    - If successful, returns (jwt_token, None).
    """
    app_id = getattr(settings, 'JAAS_APP_ID', '').strip()
    if not app_id:
        return None, None

    from .governance import check_user_meet_access
    meet_allowed, restriction = check_user_meet_access(user)
    if not meet_allowed and restriction:
        return None, (
            f"Meet access restricted until {restriction.restricted_until:%b %d, %Y}. "
            "JWT issuance is blocked."
        )

    api_key_id = getattr(settings, 'JAAS_API_KEY_ID', '').strip()
    if not api_key_id:
        return None, "8x8 JaaS is enabled but JAAS_API_KEY_ID is missing."

    if _is_placeholder_key_id(api_key_id):
        return None, (
            "8x8 JaaS is enabled but JAAS_API_KEY_ID contains a placeholder value "
            "('your_api_key_id'). Replace it with a real key ID from the 8x8 JaaS console."
        )

    private_key, err = load_jaas_private_key()
    if err or not private_key:
        return None, f"8x8 JaaS authentication failure: {err}"

    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives import hashes

    # Header
    # 8x8 JaaS kid format: "vpaas-magic-cookie-<app_id>/<key_id>"
    if "/" in api_key_id:
        kid = api_key_id
    else:
        kid = f"{app_id}/{api_key_id}"

    header = {
        "alg": "RS256",
        "typ": "JWT",
        "kid": kid
    }

    # Time bounds
    now = int(time.time())
    ttl = int(exp_seconds or getattr(settings, 'JAAS_JWT_EXP_SECONDS', 7200))
    exp = now + ttl
    nbf = now - 10  # 10s leeway for clock drift

    # User info
    user_name = user.full_name or user.get_full_name() or user.username or (user.email.split('@')[0] if user.email else 'Participant')
    user_avatar = user.avatar if getattr(user, 'avatar', None) and not user.avatar.startswith('preset:') else ''

    # Payload matching official 8x8 JaaS claims specification
    payload = {
        "aud": "jitsi",
        "iss": "chat",
        "sub": app_id,
        "room": meeting.jitsi_room_name,
        "exp": exp,
        "nbf": nbf,
        "context": {
            "user": {
                "id": str(user.id),
                "name": user_name,
                "email": user.email or "",
                "avatar": user_avatar,
                "moderator": bool(is_moderator),
            },
            "features": {
                "livestreaming": bool(is_moderator),
                "recording": bool(is_moderator),
                "transcription": bool(is_moderator),
                "file-upload": True
            }
        }
    }

    try:
        h_b64 = _b64url_encode(json.dumps(header, separators=(',', ':')).encode('utf-8'))
        p_b64 = _b64url_encode(json.dumps(payload, separators=(',', ':')).encode('utf-8'))
        signing_input = f"{h_b64}.{p_b64}".encode('utf-8')
        signature = private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
        sig_b64 = _b64url_encode(signature)
        jwt_token = f"{h_b64}.{p_b64}.{sig_b64}"
        return jwt_token, None
    except Exception as e:
        return None, f"Failed signing JaaS JWT: {e}"

