import html
import logging
import re
from datetime import timedelta
from urllib.parse import urlsplit, urlunsplit
import bleach
from bs4 import BeautifulSoup
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string, get_template
from django.utils.html import strip_tags
from django.utils import timezone

from .models import EmailDeliveryLog, EmailDeliveryStatus, EmailEventType

logger = logging.getLogger(__name__)

_LOOPBACK_HOSTS = {'localhost', '127.0.0.1', '0.0.0.0', '::1'}


def get_canonical_site_url(*, require_https=False):
    """
    Return the single validated canonical base URL from settings.SITE_URL.
    Never falls back to localhost, request hosts, or hardcoded domains.
    Enforces HTTPS and non-loopback hosts in production (not DEBUG) or when require_https=True.
    """
    raw = str(getattr(settings, 'SITE_URL', '') or '').strip().rstrip('/')
    if not raw:
        raise ImproperlyConfigured("SITE_URL must be configured for outbound email links.")
    if any(ch in raw for ch in ('\r', '\n', '\t', ' ', '"', "'", '*')):
        raise ImproperlyConfigured("SITE_URL contains invalid characters.")

    parsed = urlsplit(raw)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc or not parsed.hostname:
        raise ImproperlyConfigured("SITE_URL must be a valid http(s) URL with a hostname.")
    if parsed.username or parsed.password:
        raise ImproperlyConfigured("SITE_URL must not contain embedded credentials.")

    host = parsed.hostname.lower()
    is_real_smtp = 'smtp' in str(getattr(settings, 'EMAIL_BACKEND', '')).lower()
    must_be_hosted_https = require_https or (not settings.DEBUG and is_real_smtp) or (not settings.DEBUG)
    if must_be_hosted_https:
        if parsed.scheme != 'https':
            raise ImproperlyConfigured("SITE_URL must use https:// when DEBUG=False.")
        if host in _LOOPBACK_HOSTS:
            raise ImproperlyConfigured("SITE_URL must not point to a localhost/loopback address when DEBUG=False.")

    return urlunsplit((parsed.scheme, parsed.netloc, '', '', '')).rstrip('/')


def build_canonical_email_url(raw_url):
    """
    Build a canonical outbound email URL from SITE_URL.
    - Relative paths are prefixed with get_canonical_site_url().
    - Both http:// and https:// loopback URLs are rewritten to get_canonical_site_url(),
      preserving path, signed tokens, query parameters, and fragments.
    - Legitimate external http(s) URLs are preserved unchanged.
    """
    if not raw_url:
        return ''
    value = str(raw_url).strip()
    if value == '#' or value.startswith('#'):
        return value

    parsed = urlsplit(value)
    if not parsed.scheme and not parsed.netloc:
        base = get_canonical_site_url()
        rel = value if value.startswith('/') else f'/{value}'
        return f"{base}{rel}"

    if parsed.scheme not in ('http', 'https'):
        return ''

    if parsed.hostname and parsed.hostname.lower() in _LOOPBACK_HOSTS:
        base = get_canonical_site_url()
        return urlunsplit((
            urlsplit(base).scheme,
            urlsplit(base).netloc,
            parsed.path or '/',
            parsed.query,
            parsed.fragment,
        ))

    return value

# Mandatory transactional events that cannot be suppressed by user preferences
MANDATORY_TRANSACTIONAL_EVENTS = {
    EmailEventType.PASSWORD_RESET,
    EmailEventType.EMAIL_VERIFICATION,
    EmailEventType.SUPPORT_CONFIRMATION,
    EmailEventType.SUPPORT_ADMIN_ALERT,
    EmailEventType.SUPPORT_STATUS_UPDATE,
    EmailEventType.SUPPORT_ADMIN_RESPONSE,
    EmailEventType.SUPPORT_RESOLVED,
    'PASSWORD_RESET',
    'EMAIL_VERIFICATION',
    'SUPPORT_CONFIRMATION',
    'SUPPORT_ADMIN_ALERT',
    'SUPPORT_STATUS_UPDATE',
    'SUPPORT_ADMIN_RESPONSE',
    'SUPPORT_RESOLVED',
}


def should_send_email_to_user(user, event_type):
    """
    Inspects user preferences to determine if email notifications are permitted.
    Mandatory transactional security/account emails (Password Reset, Email Verification)
    bypass normal notification frequency and suppression preferences.
    """
    if not user or not getattr(user, 'email', None):
        return False

    # Mandatory transactional security/account emails must never be suppressed by preferences
    if event_type in MANDATORY_TRANSACTIONAL_EVENTS:
        return True

    profile = getattr(user, 'profile', None)
    if not profile or not profile.preferences:
        return True

    prefs = profile.preferences.get('notifications', {})
    
    # 1. Global Frequency Check
    if prefs.get('email_frequency') == 'never':
        return False

    # 2. Specific Event Category Checks
    if event_type in ['TASK_ASSIGNED', 'TASK_STATUS_CHANGED'] and not prefs.get('task_alerts', True):
        return False
    if event_type in ['MEETING_SCHEDULED', 'MEETING_UPDATED', 'MEETING_CANCELLED'] and not prefs.get('meeting_reminders', True):
        return False
    if event_type in ['BUG_ASSIGNED', 'BUG_STATUS_CHANGED'] and not prefs.get('bug_alerts', True):
        return False
    if event_type in ['CHAT_MENTION', 'CHAT_DM', 'MENTION'] and not prefs.get('chat_mentions', True):
        return False

    return True


def is_duplicate_email(recipient_email, event_type, subject):
    """
    Prevents duplicate emails sent within a 60-second window.
    """
    recent_cutoff = timezone.now() - timedelta(seconds=60)
    return EmailDeliveryLog.objects.filter(
        recipient_email=recipient_email,
        event_type=event_type,
        subject=subject,
        status=EmailDeliveryStatus.SENT,
        sent_at__gte=recent_cutoff
    ).exists()


def html_to_plain_text(html_content):
    """
    Safely converts HTML email content to clean, human-readable plain text.
    Uses BeautifulSoup with the html5lib WHATWG HTML5-compliant parser to parse
    the document structure and safely decompose non-renderable script, style,
    and metadata elements. This completely replaces vulnerable regular expression
    tag blacklists (CWE-116 / CodeQL py/bad-tag-filter).
    """
    if not html_content:
        return ""
    try:
        soup = BeautifulSoup(html_content, "html5lib")
        for tag in soup(["script", "style", "head", "meta", "title", "noscript"]):
            tag.decompose()
        # Add newlines after block elements and replace br with newline
        for br in soup.find_all(["br"]):
            br.replace_with("\n")
        for block in soup.find_all(["p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "blockquote"]):
            block.append("\n")
        text = soup.get_text()
    except Exception:
        cleaned = bleach.clean(html_content, tags=[], strip=True)
        text = html.unescape(cleaned)

    # Clean whitespace and collapse excessive consecutive blank lines
    lines = [line.strip() for line in text.splitlines()]
    cleaned_lines = []
    prev_empty = False
    for line in lines:
        if not line:
            if not prev_empty:
                cleaned_lines.append("")
                prev_empty = True
        else:
            cleaned_lines.append(line)
            prev_empty = False
    return "\n".join(cleaned_lines).strip()


def send_notification_email(recipient_user, event_type, subject, template_name, context):
    """
    Primary multi-part HTML & text email delivery pipeline.
    Respects preferences, prevents duplicates, and logs results safely.
    """
    recipient_email = getattr(recipient_user, 'email', None)
    if not recipient_email:
        return False

    # Check recipient preferences
    if not should_send_email_to_user(recipient_user, event_type):
        EmailDeliveryLog.objects.create(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            status=EmailDeliveryStatus.SUPPRESSED,
            error_message="Suppressed by user notification preferences (frequency=never or alert disabled)."
        )
        return False

    # Check duplicate prevention
    if is_duplicate_email(recipient_email, event_type, subject):
        EmailDeliveryLog.objects.create(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            status=EmailDeliveryStatus.SUPPRESSED,
            error_message="Suppressed duplicate email within 60s deduplication window."
        )
        return False

    # Build context with centralized validated SITE_URL (no localhost fallback)
    site_url = get_canonical_site_url()
    normalized_context = dict(context or {})
    for url_key in ('action_url', 'cta_url', 'reset_url', 'verify_url'):
        if normalized_context.get(url_key):
            normalized_context[url_key] = build_canonical_email_url(normalized_context[url_key])

    ctx = {
        'user': recipient_user,
        'app_name': 'AetherSpace',
        'site_url': site_url,
        'year': timezone.now().year,
        **normalized_context
    }

    try:
        html_content = render_to_string(template_name, ctx)

        # Check if matching dedicated plain-text template exists
        text_template = template_name.replace('.html', '.txt')
        try:
            get_template(text_template)
            raw_text = render_to_string(text_template, ctx)
            text_content = html.unescape(raw_text).strip()
        except Exception:
            text_content = html_to_plain_text(html_content)

        from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', '')
        if not from_email:
            raise ImproperlyConfigured("DEFAULT_FROM_EMAIL is not configured.")
        msg = EmailMultiAlternatives(subject, text_content, from_email, [recipient_email])
        msg.attach_alternative(html_content, "text/html")
        msg.send(fail_silently=False)

        EmailDeliveryLog.objects.create(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            status=EmailDeliveryStatus.SENT
        )
        return True

    except Exception as e:
        logger.error(f"Email delivery failure for {recipient_email} ({subject}): {e}", exc_info=True)
        EmailDeliveryLog.objects.create(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            status=EmailDeliveryStatus.FAILED,
            error_message=str(e)
        )
        return False


def send_aether_email(recipient_email, subject, html_content, text_content=None, event_type='GENERAL', recipient_user=None):
    """
    Direct HTML/text email dispatch with preference and duplicate checking.
    """
    if not recipient_email:
        return False

    if recipient_user and not should_send_email_to_user(recipient_user, event_type):
        EmailDeliveryLog.objects.create(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            status=EmailDeliveryStatus.SUPPRESSED,
            error_message="Skipped by user notification preferences."
        )
        return False

    if is_duplicate_email(recipient_email, event_type, subject):
        EmailDeliveryLog.objects.create(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            status=EmailDeliveryStatus.SUPPRESSED,
            error_message="Suppressed duplicate within 60s."
        )
        return False

    try:
        from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', '')
        if not from_email:
            raise ImproperlyConfigured("DEFAULT_FROM_EMAIL is not configured.")
        if text_content:
            text = text_content
        else:
            text = html_to_plain_text(html_content)
        msg = EmailMultiAlternatives(subject, text, from_email, [recipient_email])
        msg.attach_alternative(html_content, "text/html")
        msg.send(fail_silently=False)


        EmailDeliveryLog.objects.create(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            status=EmailDeliveryStatus.SENT
        )
        return True
    except Exception as e:
        logger.error(f"Failed to send direct email to {recipient_email}: {e}")
        EmailDeliveryLog.objects.create(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            status=EmailDeliveryStatus.FAILED,
            error_message=str(e)
        )
        return False


# Specific Event Dispatchers

def send_task_assigned_email(task, assignee, actor=None):
    """Notify contributor that a task (#619347) was assigned to them."""
    if not assignee or (actor and actor.id == assignee.id):
        return False

    subject = f"[AetherSpace] Task Assigned: #{task.task_code} — {task.title}"
    context = {
        'task': task,
        'actor': actor,
        'action_url': f"/tasks/w/{task.workspace.slug}/{task.task_code}/",
    }
    return send_notification_email(
        recipient_user=assignee,
        event_type=EmailEventType.TASK_ASSIGNED,
        subject=subject,
        template_name='emails/task_assigned.html',
        context=context
    )


def _format_schedule_context(start_dt, end_dt=None, old_start=None, old_end=None):
    """Build timezone-aware local and UTC schedule metadata for email templates."""
    tz_name = timezone.get_current_timezone_name()
    local_start = timezone.localtime(start_dt) if start_dt else None
    local_end = timezone.localtime(end_dt) if end_dt else None
    old_local_start = timezone.localtime(old_start) if old_start else None
    old_local_end = timezone.localtime(old_end) if old_end else None
    return {
        'tz_name': tz_name,
        'local_start': local_start,
        'local_end': local_end,
        'old_local_start': old_local_start,
        'old_local_end': old_local_end,
    }


def _build_rsvp_context(recipient, workspace_slug, target_type, target_id, include_rsvp=True):
    """Build signed, expiring, recipient-bound Yes/Maybe/No RSVP URLs."""
    if not include_rsvp or not recipient or not workspace_slug or not target_id:
        return {}
    try:
        from calendars.services import build_email_rsvp_links
        site_url = get_canonical_site_url()
        return {'rsvp_links': build_email_rsvp_links(recipient, workspace_slug, target_type, target_id, site_url=site_url)}
    except Exception:
        return {}


def send_calendar_event_email(event, recipient, action='invited', actor=None, old_start=None, old_end=None):
    """
    Notify an invitee/attendee about a Calendar event (invitation, reschedule/update,
    cancellation, participant addition, or participant removal) via the centralized Brevo engine.
    """
    if not event or not recipient or (actor and actor.id == recipient.id):
        return False

    action_norm = str(action or 'invited').lower()
    action_map = {
        'invited': ('Invitation', EmailEventType.MEETING_SCHEDULED, True),
        'added': ('Participant Added', EmailEventType.MEETING_SCHEDULED, True),
        'rescheduled': ('Rescheduled', EmailEventType.MEETING_UPDATED, True),
        'updated': ('Updated', EmailEventType.MEETING_UPDATED, True),
        'cancelled': ('Cancelled', EmailEventType.MEETING_CANCELLED, False),
        'removed': ('Removed', EmailEventType.MEETING_UPDATED, False),
    }
    action_label, event_type, include_rsvp = action_map.get(
        action_norm, ('Updated', EmailEventType.MEETING_UPDATED, True)
    )
    ws_name = event.workspace.name if event.workspace_id else 'AetherSpace'
    subject = f"[{ws_name}] {action_label}: {event.title}"

    if action_norm in ('cancelled', 'removed'):
        action_url = f"/calendar/w/{event.workspace.slug}/"
    else:
        action_url = f"/calendar/w/{event.workspace.slug}/events/{event.id}/"

    context = {
        'event': event,
        'meeting': event.linked_meeting,
        'actor': actor,
        'action': action_norm,
        'action_label': action_label,
        'action_url': action_url,
        **_format_schedule_context(event.start_at, event.end_at, old_start=old_start, old_end=old_end),
        **_build_rsvp_context(recipient, event.workspace.slug, 'calendar_event', event.id, include_rsvp=include_rsvp),
    }
    return send_notification_email(
        recipient_user=recipient,
        event_type=event_type,
        subject=subject,
        template_name='emails/calendar_event.html',
        context=context,
    )


def send_meeting_scheduled_email(meeting, participant_user=None, recipient=None, actor=None):
    """Notify participant of a scheduled meeting with timezone-aware details and signed RSVP links."""
    target = participant_user or recipient
    if not target or (actor and actor.id == target.id):
        return False

    linked_event = getattr(meeting, 'linked_calendar_event', None)
    rsvp_target_type = 'calendar_event' if linked_event else 'meeting'
    rsvp_target_id = linked_event.id if linked_event else meeting.id
    ws_slug = meeting.workspace.slug if meeting.workspace_id else ''

    subject = f"[AetherSpace] Meeting Scheduled: {meeting.title}"
    context = {
        'meeting': meeting,
        'status_str': 'Scheduled',
        'action_norm': 'scheduled',
        'actor': actor,
        'action_url': f"/meetings/w/{ws_slug}/room/{meeting.meeting_code}/",
        **_format_schedule_context(meeting.scheduled_start, meeting.scheduled_end),
        **_build_rsvp_context(target, ws_slug, rsvp_target_type, rsvp_target_id, include_rsvp=True),
    }
    return send_notification_email(
        recipient_user=target,
        event_type=EmailEventType.MEETING_SCHEDULED,
        subject=subject,
        template_name='emails/meeting_event.html',
        context=context
    )


def send_meeting_status_email(meeting, participant_user=None, recipient=None, status_change='UPDATED', actor=None, old_start=None, old_end=None):
    """Notify participant of a meeting update, reschedule, cancellation, or participant add/remove."""
    target = participant_user or recipient
    if not target or (actor and actor.id == target.id):
        return False

    norm = str(status_change or 'UPDATED').strip().lower()
    if norm in ('cancelled', 'cancel'):
        status_str = "Cancelled"
        event_type = EmailEventType.MEETING_CANCELLED
        include_rsvp = False
    elif norm == 'rescheduled':
        status_str = "Rescheduled"
        event_type = EmailEventType.MEETING_UPDATED
        include_rsvp = True
    elif norm == 'added':
        status_str = "Participant Added"
        event_type = EmailEventType.MEETING_SCHEDULED
        include_rsvp = True
    elif norm == 'removed':
        status_str = "Removed"
        event_type = EmailEventType.MEETING_UPDATED
        include_rsvp = False
    else:
        status_str = "Updated"
        event_type = EmailEventType.MEETING_UPDATED
        include_rsvp = True

    ws_slug = meeting.workspace.slug if meeting.workspace_id else ''
    action_url = (
        f"/meetings/w/{ws_slug}/"
        if norm in ('cancelled', 'cancel', 'removed')
        else f"/meetings/w/{ws_slug}/room/{meeting.meeting_code}/"
    )
    linked_event = getattr(meeting, 'linked_calendar_event', None)
    rsvp_target_type = 'calendar_event' if linked_event else 'meeting'
    rsvp_target_id = linked_event.id if linked_event else meeting.id

    subject = f"[AetherSpace] Meeting {status_str}: {meeting.title}"
    context = {
        'meeting': meeting,
        'status_str': status_str,
        'action_norm': norm,
        'actor': actor,
        'action_url': action_url,
        **_format_schedule_context(meeting.scheduled_start, meeting.scheduled_end, old_start=old_start, old_end=old_end),
        **_build_rsvp_context(target, ws_slug, rsvp_target_type, rsvp_target_id, include_rsvp=include_rsvp),
    }
    return send_notification_email(
        recipient_user=target,
        event_type=event_type,
        subject=subject,
        template_name='emails/meeting_event.html',
        context=context
    )


def send_account_approved_email(user, approved_by=None):
    """Notify contributor that their account was approved and can now sign in."""
    subject = f"[AetherSpace] Your Account has been Approved! (Contributor ID: {user.contributor_id})"
    context = {
        'user': user,
        'approved_by': approved_by,
        'action_url': "/auth/login/",
    }
    return send_notification_email(
        recipient_user=user,
        event_type=EmailEventType.ACCOUNT_APPROVED,
        subject=subject,
        template_name='emails/account_status.html',
        context=context
    )


def send_account_status_email(user, status=None, status_name=None, actor=None, reason=''):
    """Notify contributor of account status change (e.g. REJECTED or SUSPENDED)."""
    stat = status or status_name or 'UPDATED'
    subject = f"[AetherSpace] Account Status Update: {stat.title()}"
    context = {
        'user': user,
        'status': stat,
        'actor': actor,
        'reason': reason,
        'action_url': "/auth/login/",
    }
    return send_notification_email(
        recipient_user=user,
        event_type=f'ACCOUNT_{str(stat).upper()}',
        subject=subject,
        template_name='emails/account_status.html',
        context=context
    )


def send_workspace_invitation_email(invitation=None, recipient_email=None, workspace=None, invitation_url=None, role_name=None, actor=None):
    """Notify user of a workspace invitation."""
    email = recipient_email or (invitation.email if invitation else None)
    ws = workspace or (invitation.workspace if invitation else None)
    
    # Normalize url: if absolute URL is passed, extract relative path so site_url applies cleanly
    if invitation_url:
        url = invitation_url
        if url.startswith('http://') or url.startswith('https://'):
            from urllib.parse import urlparse
            parsed = urlparse(url)
            url = parsed.path
            if parsed.query:
                url += f"?{parsed.query}"
    elif invitation:
        url = f"/workspaces/join/{invitation.token}/"
    else:
        url = "#"

    role = role_name or (invitation.get_role_display() if invitation else "Contributor")
    inviter = actor or (invitation.invited_by if invitation else None)

    if not email or not ws:
        return False

    subject = f"[AetherSpace] You have been invited to join '{ws.name}'"
    context = {
        'workspace': ws,
        'role_name': role,
        'actor': inviter,
        'action_url': url,
        'invitation': invitation or {
            'workspace': ws,
            'get_role_display': role,
            'role': role,
            'invited_by': inviter,
            'email': email,
        },
    }
    # For invitations, recipient is an email address; wrap in an object with email
    class TempRecipient:
        def __init__(self, email):
            self.email = email
            self.profile = None

    return send_notification_email(
        recipient_user=TempRecipient(email),
        event_type=EmailEventType.WORKSPACE_INVITE,
        subject=subject,
        template_name='emails/workspace_invite.html',
        context=context
    )


def send_bug_assigned_email(bug, assignee, actor=None):
    """Notify contributor that a defect (B-######) was assigned to them."""
    if not assignee or (actor and actor.id == assignee.id):
        return False

    subject = f"[AetherSpace] Defect Assigned: {bug.bug_code} — {bug.title}"
    context = {
        'bug': bug,
        'actor': actor,
        'action_url': f"/bugs/w/{bug.workspace.slug}/{bug.bug_code}/",
    }
    return send_notification_email(
        recipient_user=assignee,
        event_type=EmailEventType.BUG_ASSIGNED,
        subject=subject,
        template_name='emails/bug_assigned.html',
        context=context
    )


def _apply_configured_site_url(raw_url):
    """Backward-compatible wrapper delegating to build_canonical_email_url()."""
    return build_canonical_email_url(raw_url)


def send_password_reset_email(user, reset_url):
    """Send secure password reset link to user."""
    if not user or not user.email:
        return False

    subject = "[AetherSpace] Reset Your Account Password"
    context = {
        'user': user,
        'reset_url': _apply_configured_site_url(reset_url),
    }
    return send_notification_email(
        recipient_user=user,
        event_type=EmailEventType.PASSWORD_RESET,
        subject=subject,
        template_name='emails/password_reset.html',
        context=context
    )


def send_email_verification_email(user, verify_url):
    """Send email verification link to newly registered user."""
    if not user or not user.email:
        return False

    subject = "[AetherSpace] Verify Your Email Address"
    context = {
        'user': user,
        'verify_url': _apply_configured_site_url(verify_url),
    }
    return send_notification_email(
        recipient_user=user,
        event_type=EmailEventType.EMAIL_VERIFICATION,
        subject=subject,
        template_name='emails/verification.html',
        context=context
    )


def send_mention_email(user, actor, context_type, context_title, snippet, action_url):
    """Notify user that they were mentioned in a task or bug comment."""
    if not user or not user.email or (actor and actor.id == user.id):
        return False

    actor_name = actor.full_name or actor.email if actor else "A teammate"
    subject = f"[AetherSpace] {actor_name} mentioned you in {context_type}: {context_title}"
    context = {
        'user': user,
        'actor': actor,
        'context_type': context_type,
        'context_title': context_title,
        'snippet': snippet,
        'action_url': action_url,
    }
    return send_notification_email(
        recipient_user=user,
        event_type=EmailEventType.MENTION,
        subject=subject,
        template_name='emails/mention_notification.html',
        context=context
    )


class _SupportRecipient:
    """Lightweight recipient wrapper for unauthenticated support requesters."""

    def __init__(self, email, full_name='', contributor_id=''):
        self.email = email
        self.full_name = full_name
        self.contributor_id = contributor_id
        self.profile = None


def _get_support_recipient(support_request):
    if support_request.requester and getattr(support_request.requester, 'email', None):
        return support_request.requester
    return _SupportRecipient(
        email=support_request.email,
        full_name=support_request.full_name,
        contributor_id=support_request.contributor_id,
    )


def send_support_confirmation_email(support_request):
    """Send confirmation email with ticket ID to guest or authenticated requester."""
    if not support_request or not support_request.email:
        return False

    recipient = _get_support_recipient(support_request)
    subject = f"[AetherSpace] Support Request Received: {support_request.ticket_code}"
    action_url = "/support/my-requests/" if support_request.requester_id else "/contact/"
    context = {
        'support_request': support_request,
        'recipient_name': support_request.full_name,
        'is_authenticated_requester': bool(support_request.requester_id),
        'action_url': action_url,
    }
    return send_notification_email(
        recipient_user=recipient,
        event_type=EmailEventType.SUPPORT_CONFIRMATION,
        subject=subject,
        template_name='emails/support_confirmation.html',
        context=context,
    )


def _resolve_support_admin_recipients(support_request):
    """
    Resolve alert recipients for a support request:
    - When workspace is selected: notify ONLY active Workspace Admins of that specific
      workspace (falling back to workspace owner if no active ADMIN membership exists,
      and to Platform Admins only if no reachable workspace admin exists).
    - When no workspace is selected: notify active Platform Admins.
    """
    from django.db.models import Q
    from accounts.models import User, UserRole
    from workspaces.models import MembershipStatus, WorkspaceRole

    if getattr(support_request, 'workspace_id', None) and getattr(support_request, 'workspace', None):
        ws = support_request.workspace
        ws_admins = User.objects.filter(
            workspace_memberships__workspace=ws,
            workspace_memberships__role=WorkspaceRole.ADMIN,
            workspace_memberships__status=MembershipStatus.ACTIVE,
            is_active=True,
        ).exclude(email='').distinct()
        if ws_admins.exists():
            return ws_admins, True

        if ws.owner_id:
            owner_qs = User.objects.filter(
                id=ws.owner_id,
                is_active=True,
            ).exclude(email='')
            if owner_qs.exists():
                return owner_qs, True

    platform_admins = User.objects.filter(
        Q(role=UserRole.ADMIN) | Q(is_superuser=True),
        is_active=True,
    ).exclude(email='').distinct()
    return platform_admins, False


def send_support_admin_alert_email(support_request, followup_message=None):
    """
    Notify targeted administrators (specific Workspace Admins when workspace is set,
    otherwise active Platform Administrators) of a new support request or follow-up.
    """
    if not support_request:
        return False

    admins, is_ws_scoped = _resolve_support_admin_recipients(support_request)
    ws_label = support_request.workspace.name if getattr(support_request, 'workspace_id', None) and support_request.workspace else ''
    prefix = f"[AetherSpace Admin · {ws_label}]" if ws_label else "[AetherSpace Admin]"

    sent_any = False
    is_followup = bool(followup_message)
    subject = (
        f"{prefix} Requester Follow-Up on {support_request.ticket_code}"
        if is_followup
        else f"{prefix} New Support Request {support_request.ticket_code} — {support_request.get_category_display()}"
    )
    for admin_user in admins:
        is_plat_admin = bool(
            getattr(admin_user, 'is_superuser', False) or
            getattr(admin_user, 'is_admin_role', False)
        )
        if is_plat_admin:
            target_url = f"/admin-panel/support/{support_request.ticket_code}/"
        elif getattr(support_request, 'workspace_id', None) and support_request.workspace:
            target_url = f"/workspaces/w/{support_request.workspace.slug}/support/{support_request.ticket_code}/"
        else:
            target_url = f"/admin-panel/support/{support_request.ticket_code}/"

        context = {
            'support_request': support_request,
            'is_followup': is_followup,
            'followup_message': followup_message,
            'workspace_scoped': is_ws_scoped,
            'recipient_name': admin_user.full_name or admin_user.email,
            'action_url': target_url,
        }
        try:
            ok = send_notification_email(
                recipient_user=admin_user,
                event_type=EmailEventType.SUPPORT_ADMIN_ALERT,
                subject=subject,
                template_name='emails/support_admin_alert.html',
                context=context,
            )
            if ok:
                sent_any = True
        except Exception as exc:
            logger.error("Failed dispatching support admin alert to %s: %s", getattr(admin_user, 'email', ''), exc)
    return sent_any


def send_support_status_update_email(support_request, previous_status_label):
    """Notify requester when Administrator updates request status."""
    if not support_request or not support_request.email:
        return False

    recipient = _get_support_recipient(support_request)
    new_label = support_request.get_status_display()
    subject = f"[AetherSpace] Status Update for {support_request.ticket_code}: {new_label}"
    action_url = "/support/my-requests/" if support_request.requester_id else "/contact/"
    context = {
        'support_request': support_request,
        'recipient_name': support_request.full_name,
        'previous_status': previous_status_label,
        'new_status': new_label,
        'is_authenticated_requester': bool(support_request.requester_id),
        'action_url': action_url,
    }
    return send_notification_email(
        recipient_user=recipient,
        event_type=EmailEventType.SUPPORT_STATUS_UPDATE,
        subject=subject,
        template_name='emails/support_status_update.html',
        context=context,
    )


def send_support_admin_response_email(support_request, response_obj):
    """
    Notify requester of a public Administrator response.
    Strictly includes only SupportResponse.message (never SupportInternalNote).
    """
    if not support_request or not support_request.email or not response_obj:
        return False

    recipient = _get_support_recipient(support_request)
    subject = f"[AetherSpace] Administrator Response on {support_request.ticket_code}"
    action_url = "/support/my-requests/" if support_request.requester_id else "/contact/"
    context = {
        'support_request': support_request,
        'recipient_name': support_request.full_name,
        'response_message': response_obj.message,
        'author_label': response_obj.author_label,
        'is_authenticated_requester': bool(support_request.requester_id),
        'action_url': action_url,
    }
    return send_notification_email(
        recipient_user=recipient,
        event_type=EmailEventType.SUPPORT_ADMIN_RESPONSE,
        subject=subject,
        template_name='emails/support_admin_response.html',
        context=context,
    )


def send_support_resolved_email(support_request):
    """Notify requester when a SupportRequest is resolved with its resolution summary."""
    if not support_request or not support_request.email:
        return False

    recipient = _get_support_recipient(support_request)
    subject = f"[AetherSpace] Resolved: {support_request.ticket_code} — {support_request.subject}"
    action_url = "/support/my-requests/" if support_request.requester_id else "/contact/"
    context = {
        'support_request': support_request,
        'recipient_name': support_request.full_name,
        'is_authenticated_requester': bool(support_request.requester_id),
        'action_url': action_url,
    }
    return send_notification_email(
        recipient_user=recipient,
        event_type=EmailEventType.SUPPORT_RESOLVED,
        subject=subject,
        template_name='emails/support_resolved.html',
        context=context,
    )

