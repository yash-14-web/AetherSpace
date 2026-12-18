import re
from django import template

register = template.Library()


@register.filter(name='is_call_invite')
def is_call_invite(content):
    """Check if a chat message represents a Google Chat style call invite."""
    return isinstance(content, str) and content.startswith('CALL_INVITE:')


def parse_call_invite_fields(content):
    """Parse raw CALL_INVITE string fields without hitting the database."""
    if not isinstance(content, str) or not content.startswith('CALL_INVITE:'):
        return None

    raw = content.replace('CALL_INVITE:', '', 1).strip()

    code_match = re.search(r'meet-[a-z0-9]{4}-[a-z0-9]{4}', raw, re.IGNORECASE)
    if code_match:
        code = code_match.group(0).lower()
    else:
        code = re.split(r'[:|]', raw)[0].strip().lower()

    if '|' in raw:
        parts = raw.split('|')
        mode = parts[1].strip() if len(parts) > 1 else 'VIDEO'
        title = parts[2].strip() if len(parts) > 2 else 'Quick Meeting'
    else:
        parts = raw.split(':')
        mode = parts[1].strip() if len(parts) > 1 else 'VIDEO'
        title = ':'.join(parts[2:]).strip() if len(parts) > 2 else 'Quick Meeting'

    return {
        'code': code,
        'mode': mode or 'VIDEO',
        'title': title or 'Quick Meeting',
        'is_video': (mode or 'VIDEO').upper() == 'VIDEO',
    }


def format_call_invite_summary(content):
    """Return a concise human-readable preview string for CALL_INVITE/CALL_ENDED payloads."""
    if not isinstance(content, str):
        return ''
    if content.startswith('CALL_ENDED:'):
        return 'Call ended'
    fields = parse_call_invite_fields(content)
    if not fields:
        return content
    prefix = 'Video Call' if fields['is_video'] else 'Audio Call'
    return f"{prefix}: {fields['title']}"


def _format_call_outcome(meeting, call_session=None):
    """Derive human-readable status, outcome label, and duration for a call invite card."""
    from meetings.models import CallStatus, MeetingStatus

    if not meeting:
        return False, True, 'ended', 'Call ended', ''

    is_live = (meeting.status == MeetingStatus.LIVE)
    is_ended = (meeting.status in (MeetingStatus.ENDED, MeetingStatus.CANCELLED))
    if is_live:
        return True, False, meeting.status, 'Live Now', ''

    outcome_label = 'Call ended'
    duration_display = ''
    if call_session:
        if call_session.status == CallStatus.MISSED:
            outcome_label = 'Missed call'
        elif call_session.status == CallStatus.DECLINED:
            outcome_label = 'Call declined'
        elif call_session.status == CallStatus.CANCELLED:
            outcome_label = 'Call cancelled'
        elif call_session.status == CallStatus.FAILED:
            outcome_label = 'Call failed'
        elif call_session.status == CallStatus.ENDED:
            outcome_label = 'Call ended'
            if call_session.connected_at and call_session.ended_at:
                secs = max(0, int((call_session.ended_at - call_session.connected_at).total_seconds()))
                if secs > 0:
                    mins, rem = divmod(secs, 60)
                    duration_display = f"{mins}m {rem}s" if mins else f"{rem}s"
    elif meeting.status == MeetingStatus.CANCELLED:
        outcome_label = 'Call cancelled'

    if not duration_display and meeting.actual_start and meeting.actual_end:
        secs = max(0, int((meeting.actual_end - meeting.actual_start).total_seconds()))
        if secs > 0:
            mins, rem = divmod(secs, 60)
            duration_display = f"{mins}m {rem}s" if mins else f"{rem}s"

    return False, True, meeting.status, outcome_label, duration_display


def format_call_meta_for_message(content):
    """JSON-serializable call card metadata for Chat serializers."""
    parsed = parse_call_invite(content)
    if not parsed:
        return None
    return {
        'code': parsed['code'],
        'mode': parsed['mode'],
        'title': parsed['title'],
        'is_video': parsed['is_video'],
        'is_live': parsed['is_live'],
        'is_ended': parsed['is_ended'],
        'status': parsed['status'],
        'outcome_label': parsed['outcome_label'],
        'duration_display': parsed['duration_display'],
    }


@register.filter(name='parse_call_invite')
def parse_call_invite(content):
    """
    Parses 'CALL_INVITE:meet-xxxx-xxxx:VIDEO:Title' or pipe-separated into a dictionary
    with database-verified meeting and CallSession outcome metadata.
    """
    fields = parse_call_invite_fields(content)
    if not fields:
        return None

    code = fields['code']
    mode = fields['mode']
    title = fields['title']

    from meetings.models import Meeting
    meeting = (
        Meeting.objects.filter(meeting_code__iexact=code)
        .select_related('host')
        .prefetch_related('call_sessions')
        .first()
    )

    call_session = None
    if meeting:
        title = meeting.title or title
        call_session = meeting.call_sessions.order_by('-created_at').first()

    is_live, is_ended, status, outcome_label, duration_display = _format_call_outcome(meeting, call_session)

    return {
        'code': code,
        'mode': mode,
        'title': title,
        'is_video': mode.upper() == 'VIDEO',
        'is_live': is_live,
        'is_ended': is_ended,
        'status': status,
        'outcome_label': outcome_label,
        'duration_display': duration_display,
        'call_status': call_session.status if call_session else None,
        'meeting': meeting,
    }

