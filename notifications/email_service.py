import hashlib
import html
import logging
import re
from datetime import timedelta
from urllib.parse import urlsplit, urlunsplit
import bleach
from bs4 import BeautifulSoup
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import EmailMultiAlternatives
from django.template import TemplateDoesNotExist
from django.template.loader import render_to_string, get_template
from django.urls import reverse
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
    EmailEventType.ACCOUNT_APPROVED,
    EmailEventType.ACCOUNT_STATUS,
    EmailEventType.ACCESS_REQUEST_APPROVED,
    EmailEventType.ACCESS_REQUEST_REJECTED,
    EmailEventType.SUPPORT_CONFIRMATION,
    EmailEventType.SUPPORT_ADMIN_ALERT,
    EmailEventType.SUPPORT_STATUS_UPDATE,
    EmailEventType.SUPPORT_ADMIN_RESPONSE,
    EmailEventType.SUPPORT_RESOLVED,
    'PASSWORD_RESET',
    'EMAIL_VERIFICATION',
    'ACCOUNT_PENDING_APPROVAL',
    'ACCOUNT_APPROVED',
    'ACCOUNT_REJECTED',
    'ACCOUNT_SUSPENDED',
    'ACCOUNT_DEACTIVATED',
    'ACCOUNT_REACTIVATED',
    'ACCOUNT_STATUS',
    'ACCESS_REQUEST_SUBMITTED',
    'ACCESS_REQUEST_ADMIN_ALERT',
    'ACCESS_REQUEST_APPROVED',
    'ACCESS_REQUEST_REJECTED',
    'ACCESS_REQUEST_TEMP_GRANT',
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

    from accounts.models import UserProfile
    profile = UserProfile.objects.only('id', 'user_id', 'preferences').filter(user_id=user.id).first() if getattr(user, 'id', None) else None
    if not profile or not profile.preferences:
        return True

    prefs = profile.preferences.get('notifications', {})
    
    # 1. Global Frequency Check (supports both legacy 'disabled' and 'never')
    freq_raw = str(prefs.get('email_frequency', '') or '').strip().lower()
    if freq_raw in ('never', 'disabled', 'none', 'off'):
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
    if event_type in ['CODE_REVIEW_REQUESTED', 'CODE_REVIEW_DECISION'] and not prefs.get('code_review_alerts', True):
        return False
    if event_type in ['COMMENT_ADDED', 'COMMENT_REPLY'] and not prefs.get('comment_alerts', True):
        return False

    return True


def _get_real_smtp_block_reason():
    """
    Return a machine-readable reason when live digest dispatch must NOT proceed,
    or None when a real non-console mail backend with required credentials is configured.
    """
    if _is_console_or_local_backend():
        return 'console_only'
    backend = str(getattr(settings, 'EMAIL_BACKEND', '') or '').lower()
    if 'smtp' in backend:
        host = str(getattr(settings, 'EMAIL_HOST', '') or '').strip()
        user = str(getattr(settings, 'EMAIL_HOST_USER', '') or '').strip()
        password = str(getattr(settings, 'EMAIL_HOST_PASSWORD', '') or '').strip()
        if not (host and user and password):
            return 'missing_smtp_credentials'
    return None


def _is_console_or_local_backend():
    """Return True when the configured email backend is console, locmem, or dummy (not real SMTP)."""
    backend = str(getattr(settings, 'EMAIL_BACKEND', '') or '').lower()
    return any(tok in backend for tok in ('console', 'locmem', 'dummy', 'filebased'))


def _sanitize_error_reason(exc):
    """Build a safe, non-secret delivery error summary for EmailDeliveryLog."""
    exc_type = type(exc).__name__
    if isinstance(exc, ImproperlyConfigured):
        return f"{exc_type}: Email configuration is incomplete or invalid."
    return f"{exc_type}: Mail backend failed to accept message (check server logs)."


def _claim_idempotency_key(idempotency_key, ttl_seconds=300):
    """
    Atomically claim an event-specific idempotency key (SHA-256 hashed so raw tokens/PII
    are never stored in cache). Returns (claimed: bool, cache_key: str).
    """
    if not idempotency_key:
        return True, ''
    digest = hashlib.sha256(str(idempotency_key).encode('utf-8')).hexdigest()
    cache_key = f"aether_mail_idem:{digest}"
    try:
        claimed = cache.add(cache_key, '1', timeout=ttl_seconds)
        return bool(claimed), cache_key
    except Exception as exc:
        logger.warning("Email idempotency cache check failed (%s); proceeding.", type(exc).__name__)
        return True, ''


def _release_idempotency_key(cache_key):
    if not cache_key:
        return
    try:
        cache.delete(cache_key)
    except Exception:
        pass


def is_duplicate_email(recipient_email, event_type, subject, idempotency_key=None):
    """
    Event-scoped duplicate suppression.
    Does NOT suppress distinct legitimate events merely because recipient, event_type,
    and subject happen to match within 60 seconds.
    """
    if not idempotency_key:
        return False
    digest = hashlib.sha256(str(idempotency_key).encode('utf-8')).hexdigest()
    cache_key = f"aether_mail_idem:{digest}"
    try:
        return cache.get(cache_key) is not None
    except Exception:
        return False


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


def _build_default_preheader(event_type, context):
    """Return safe, non-sensitive hidden inbox preheader text to avoid repeated header words."""
    et = str(event_type or '').upper()
    if et == 'EMAIL_DIGEST':
        tc = context.get('total_count', 0)
        wc = context.get('workspace_count', 0)
        return (
            f"You have {tc} new update{'s' if tc != 1 else ''} "
            f"across {wc} workspace{'s' if wc != 1 else ''}."
        )
    mapping = {
        'TASK_ASSIGNED': 'A new task has been assigned to you.',
        'BUG_ASSIGNED': 'A bug has been assigned to you.',
        'MENTION': 'You were mentioned in a team discussion.',
        'COMMENT_REPLY': 'A teammate replied on a discussion you follow.',
        'COMMENT_ADDED': 'A teammate commented on an item you follow.',
        'CODE_REVIEW_REQUEST': 'Your review has been requested on a pull request.',
        'CODE_REVIEW_REQUESTED': 'Your review has been requested on a pull request.',
        'CODE_REVIEW_DECISION': 'A decision has been posted on a code review.',
        'PASSWORD_RESET': 'Use this secure link to reset your password.',
        'EMAIL_VERIFICATION': 'Confirm your email address to activate your account.',
        'ACCOUNT_STATUS': 'There is an update about your AetherSpace account.',
        'ACCOUNT_APPROVED': 'Your AetherSpace account has been approved.',
        'ACCESS_REQUEST': 'There is an update on your access request.',
        'WORKSPACE_INVITE': 'You have been invited to join an AetherSpace workspace.',
    }
    if et in mapping:
        return mapping[et]
    if et.startswith('MEETING') or et.startswith('CALENDAR'):
        return 'You have a schedule update from AetherSpace.'
    return 'You have a new update from AetherSpace.'


def _clamp_field(value, max_len):
    """Safely bound a string value to a database CharField character limit (Unicode-safe)."""
    text = str(value or '')
    return text if len(text) <= max_len else text[:max_len]


def _clamp_subject(subject, max_len=255):
    """
    Strip CR/LF control characters (preventing SMTP header injection) and bound
    subject length to EmailDeliveryLog.subject max_length (255 Unicode chars).
    """
    cleaned = ' '.join(str(subject or '').replace('\r', ' ').replace('\n', ' ').split())
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 3].rstrip() + '...'


def _log_email_delivery(*, recipient_email, event_type, subject, status, error_message='', idempotency_key=''):
    """Centralized EmailDeliveryLog writer enforcing all column length constraints."""
    return EmailDeliveryLog.objects.create(
        recipient_email=_clamp_field(recipient_email, 254),
        event_type=_clamp_field(event_type, 50),
        subject=_clamp_subject(subject, 255),
        idempotency_key=_clamp_field(idempotency_key, 128),
        status=_clamp_field(status, 20),
        error_message=str(error_message or ''),
    )


def _safe_event_log_label(event_type):
    """Map event_type to a fixed non-sensitive category label for safe logging."""
    et = str(event_type or '').upper()
    if et in MANDATORY_TRANSACTIONAL_EVENTS:
        return 'mandatory_transactional'
    if et == 'EMAIL_DIGEST':
        return 'email_digest'
    return 'optional_notification'


def _send_notification_email_with_status(recipient_user, event_type, subject, template_name, context, idempotency_key=None):
    """
    Internal multi-part HTML & text email delivery pipeline returning `(sent_ok, status_reason)`.
    `status_reason` is one of: 'sent', 'quota_deferred', 'backend_unavailable', 'suppressed', 'failed'.
    """
    recipient_email = getattr(recipient_user, 'email', None)
    if not recipient_email:
        return False, 'suppressed'
    subject = _clamp_subject(subject, 255)

    # Check recipient preferences
    if not should_send_email_to_user(recipient_user, event_type):
        _log_email_delivery(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            status=EmailDeliveryStatus.SUPPRESSED,
            error_message="[PREFERENCE] Suppressed by user notification preferences."
        )
        return False, 'suppressed'

    # Event-scoped idempotency check (never blindly suppresses distinct events)
    claimed, idem_cache_key = _claim_idempotency_key(idempotency_key)
    if not claimed:
        _log_email_delivery(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            idempotency_key=idempotency_key,
            status=EmailDeliveryStatus.SUPPRESSED,
            error_message="[DUPLICATE] Identical event already processed."
        )
        return False, 'suppressed'

    # Build context with centralized validated SITE_URL (no localhost fallback)
    site_url = get_canonical_site_url()
    normalized_context = dict(context or {})
    for url_key in ('action_url', 'cta_url', 'reset_url', 'verify_url'):
        if normalized_context.get(url_key):
            normalized_context[url_key] = build_canonical_email_url(normalized_context[url_key])

    is_mandatory_event = event_type in MANDATORY_TRANSACTIONAL_EVENTS
    ctx = {
        'user': recipient_user,
        'app_name': 'AetherSpace',
        'site_url': site_url,
        'year': timezone.now().year,
        'is_mandatory': is_mandatory_event,
        'preheader': normalized_context.get('preheader') or _build_default_preheader(event_type, normalized_context),
        **normalized_context
    }

    safe_log_label = _safe_event_log_label(event_type)

    # Never report live digest delivery as accepted on console/preview or incomplete SMTP backends.
    if event_type == 'EMAIL_DIGEST':
        block_reason = _get_real_smtp_block_reason()
        if block_reason:
            _release_idempotency_key(idem_cache_key)
            err_msg = (
                "[CONSOLE_ONLY] Digest dispatch blocked: local/preview mail backend cannot deliver emails."
                if block_reason == 'console_only'
                else "[SMTP_NOT_CONFIGURED] Digest dispatch blocked: SMTP host/credentials are incomplete."
            )
            _log_email_delivery(
                recipient_email=recipient_email,
                event_type=event_type,
                subject=subject,
                idempotency_key='',
                status=EmailDeliveryStatus.SUPPRESSED,
                error_message=err_msg,
            )
            logger.warning("Blocked digest delivery because real SMTP backend is unavailable (%s).", block_reason)
            return False, 'backend_unavailable'

    def _deliver_prepared_message():
        try:
            html_content = render_to_string(template_name, ctx)

            # Check if matching dedicated plain-text template exists
            text_template = template_name.replace('.html', '.txt')
            try:
                get_template(text_template)
                raw_text = render_to_string(text_template, ctx)
                text_content = html.unescape(raw_text).strip()
            except TemplateDoesNotExist:
                text_content = html_to_plain_text(html_content)
            except Exception as txt_exc:
                logger.warning("Plain-text template render error for %s (%s); falling back to HTML conversion.", text_template, type(txt_exc).__name__)
                text_content = html_to_plain_text(html_content)

            from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', '')
            if not from_email:
                raise ImproperlyConfigured("DEFAULT_FROM_EMAIL is not configured.")
            msg = EmailMultiAlternatives(subject, text_content, from_email, [recipient_email])
            msg.attach_alternative(html_content, "text/html")
            sent_count = msg.send(fail_silently=False) or 0

            if _is_console_or_local_backend():
                _log_email_delivery(
                    recipient_email=recipient_email,
                    event_type=event_type,
                    subject=subject,
                    status=EmailDeliveryStatus.SUPPRESSED,
                    error_message="[CONSOLE_ONLY] Local/preview backend logged message; no external SMTP delivery attempted."
                )
                return True, 'sent'

            if sent_count < 1:
                _release_idempotency_key(idem_cache_key)
                _log_email_delivery(
                    recipient_email=recipient_email,
                    event_type=event_type,
                    subject=subject,
                    status=EmailDeliveryStatus.FAILED,
                    error_message="[ZERO_ACCEPTED] Mail backend accepted zero messages."
                )
                logger.error("Email backend accepted 0 messages for category=%s", safe_log_label)
                return False, 'failed'

            _log_email_delivery(
                recipient_email=recipient_email,
                event_type=event_type,
                subject=subject,
                idempotency_key=idempotency_key,
                status=EmailDeliveryStatus.SENT,
                error_message="[SMTP_ACCEPTED] Accepted by mail server; inbox delivery unconfirmed."
            )
            return True, 'sent'

        except Exception as e:
            _release_idempotency_key(idem_cache_key)
            logger.error("Email delivery failure for category=%s (%s)", safe_log_label, type(e).__name__)
            _log_email_delivery(
                recipient_email=recipient_email,
                event_type=event_type,
                subject=subject,
                status=EmailDeliveryStatus.FAILED,
                error_message=_sanitize_error_reason(e)
            )
            return False, 'failed'

    # Mandatory transactional emails completely bypass optional quota lock and soft cap.
    if is_mandatory_event:
        return _deliver_prepared_message()

    # Shared atomic optional-email quota slot across both immediate and digest sends.
    from .digest_service import optional_email_quota_slot
    with optional_email_quota_slot() as (quota_ok, sent_today, soft_limit):
        if not quota_ok:
            _release_idempotency_key(idem_cache_key)
            _log_email_delivery(
                recipient_email=recipient_email,
                event_type=event_type,
                subject=subject,
                idempotency_key=idempotency_key,
                status=EmailDeliveryStatus.SUPPRESSED,
                error_message=f"[QUOTA_RESERVED] Optional email deferred ({sent_today}/{soft_limit} soft cap); headroom reserved for mandatory emails."
            )
            return False, 'quota_deferred'
        return _deliver_prepared_message()


def send_notification_email(recipient_user, event_type, subject, template_name, context, idempotency_key=None):
    """
    Primary multi-part HTML & text email delivery pipeline.
    - Respects preferences for optional emails; mandatory transactional emails always send.
    - Uses shared atomic optional-email quota reservation across immediate and digest paths.
    - Uses event-scoped idempotency_key (never blind 60s subject/recipient suppression).
    - Validates mail backend return count (0 accepted -> FAILED, never SENT).
    - Never records console/local preview backends as real SMTP SENT delivery.
    - Logs safe sanitized errors without exposing credentials, tokens, or raw event identifiers.
    """
    ok, _ = _send_notification_email_with_status(
        recipient_user=recipient_user,
        event_type=event_type,
        subject=subject,
        template_name=template_name,
        context=context,
        idempotency_key=idempotency_key,
    )
    return ok


def send_aether_email(recipient_email, subject, html_content, text_content=None, event_type='GENERAL', recipient_user=None, idempotency_key=None):
    """
    Direct HTML/text email dispatch with preference checking, event-scoped idempotency,
    backend return-count validation, and safe non-secret logging.
    """
    if not recipient_email:
        return False
    subject = _clamp_subject(subject, 255)
    safe_log_label = _safe_event_log_label(event_type)

    if recipient_user and not should_send_email_to_user(recipient_user, event_type):
        _log_email_delivery(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            status=EmailDeliveryStatus.SUPPRESSED,
            error_message="[PREFERENCE] Skipped by user notification preferences."
        )
        return False

    claimed, idem_cache_key = _claim_idempotency_key(idempotency_key)
    if not claimed:
        _log_email_delivery(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            status=EmailDeliveryStatus.SUPPRESSED,
            error_message="[DUPLICATE] Identical event already processed."
        )
        return False

    try:
        from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', '')
        if not from_email:
            raise ImproperlyConfigured("DEFAULT_FROM_EMAIL is not configured.")
        text = text_content if text_content else html_to_plain_text(html_content)
        msg = EmailMultiAlternatives(subject, text, from_email, [recipient_email])
        msg.attach_alternative(html_content, "text/html")
        sent_count = msg.send(fail_silently=False) or 0

        if _is_console_or_local_backend():
            _log_email_delivery(
                recipient_email=recipient_email,
                event_type=event_type,
                subject=subject,
                status=EmailDeliveryStatus.SUPPRESSED,
                error_message="[CONSOLE_ONLY] Local/preview backend logged message; no external SMTP delivery attempted."
            )
            return True

        if sent_count < 1:
            _release_idempotency_key(idem_cache_key)
            _log_email_delivery(
                recipient_email=recipient_email,
                event_type=event_type,
                subject=subject,
                status=EmailDeliveryStatus.FAILED,
                error_message="[ZERO_ACCEPTED] Mail backend accepted zero messages."
            )
            logger.error("Direct email backend accepted 0 messages for category=%s", safe_log_label)
            return False

        _log_email_delivery(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            idempotency_key=idempotency_key,
            status=EmailDeliveryStatus.SENT,
            error_message="[SMTP_ACCEPTED] Accepted by mail server; inbox delivery unconfirmed."
        )
        return True
    except Exception as e:
        _release_idempotency_key(idem_cache_key)
        logger.error("Failed to send direct email for category=%s (%s)", safe_log_label, type(e).__name__)
        _log_email_delivery(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            status=EmailDeliveryStatus.FAILED,
            error_message=_sanitize_error_reason(e)
        )
        return False


# Specific Event Dispatchers

def _route_optional_email(
    *,
    recipient_user,
    event_type,
    subject,
    template_name,
    context,
    workspace=None,
    title='',
    snippet='',
    action_url='',
    target_type='',
    target_id='',
    event_id='',
    category=None,
    is_private_chat=False,
    actor_name='A teammate',
    idempotency_key=None,
):
    """
    Centralized routing for optional activity emails (MAIL-DIG-01–05):
    - Opt-out ('never' / 'disabled') or disabled category -> suppress immediately.
    - 'instant' / 'immediate' -> send immediately via send_notification_email (shared quota applies).
    - Digest frequency ('15m' / 'hourly' / 'daily' / 'weekly'):
        * When EMAIL_DIGEST_ENABLED=True -> persist EmailDigestItem durably in PostgreSQL.
        * When EMAIL_DIGEST_ENABLED=False -> suppress cleanly with [DIGEST_DISABLED]
          (prevents silent queue accumulation AND unwanted immediate blasts!).
    """
    recipient_email = getattr(recipient_user, 'email', None)
    if not recipient_email:
        return False

    from .digest_service import (
        _category_pref_key,
        _event_type_to_category,
        enqueue_digest_item,
        get_user_notification_prefs,
    )

    prefs = get_user_notification_prefs(recipient_user)
    freq = prefs['email_frequency']
    if freq == 'never':
        _log_email_delivery(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            idempotency_key=idempotency_key,
            status=EmailDeliveryStatus.SUPPRESSED,
            error_message="[PREFERENCE] Suppressed by user opt-out (never/disabled)."
        )
        return False

    cat = category or _event_type_to_category(event_type)
    if not prefs.get(_category_pref_key(cat), True):
        _log_email_delivery(
            recipient_email=recipient_email,
            event_type=event_type,
            subject=subject,
            idempotency_key=idempotency_key,
            status=EmailDeliveryStatus.SUPPRESSED,
            error_message=f"[PREFERENCE] Category {cat} disabled by user."
        )
        return False

    if freq == 'instant':
        return send_notification_email(
            recipient_user=recipient_user,
            event_type=event_type,
            subject=subject,
            template_name=template_name,
            context=context,
            idempotency_key=idempotency_key,
        )

    if not bool(getattr(settings, 'EMAIL_DIGEST_ENABLED', False)):
        # Rollback safety: never blast users who explicitly chose new digest frequencies (15m/hourly)
        # and never discard existing pending EmailDigestItem rows.
        if freq in ('15m', 'hourly'):
            _log_email_delivery(
                recipient_email=recipient_email,
                event_type=event_type,
                subject=subject,
                idempotency_key=idempotency_key,
                status=EmailDeliveryStatus.SUPPRESSED,
                error_message=f"[DIGEST_PAUSED_ROLLBACK] Frequency={freq} paused while EMAIL_DIGEST_ENABLED=False."
            )
            return False
        # Preserve existing pre-release delivery behavior for legacy choices (daily/weekly).
        return send_notification_email(
            recipient_user=recipient_user,
            event_type=event_type,
            subject=subject,
            template_name=template_name,
            context=context,
            idempotency_key=idempotency_key,
        )

    item, reason = enqueue_digest_item(
        recipient=recipient_user,
        workspace=workspace,
        event_type=event_type,
        title=title or subject,
        snippet=snippet,
        action_url=action_url,
        target_type=target_type,
        target_id=target_id,
        event_id=event_id,
        category=cat,
        is_private_chat=is_private_chat,
        actor_name=actor_name,
    )
    return item is not None or reason == 'duplicate'


def send_task_assigned_email(task, assignee, actor=None):
    """Notify contributor that a task (#619347) was assigned to them."""
    if not assignee or (actor and actor.id == assignee.id):
        return False

    subject = f"[AetherSpace] Task Assigned: #{task.task_code} — {task.title}"
    action_url = f"/tasks/w/{task.workspace.slug}/{task.task_code}/"
    context = {
        'task': task,
        'actor': actor,
        'action_url': action_url,
    }
    return _route_optional_email(
        recipient_user=assignee,
        event_type=EmailEventType.TASK_ASSIGNED,
        subject=subject,
        template_name='emails/task_assigned.html',
        context=context,
        workspace=task.workspace,
        title=f"Task #{task.task_code} assigned: {task.title}",
        action_url=action_url,
        target_type='task',
        target_id=str(task.id),
        event_id=f"task_assign:{task.id}:{assignee.id}",
        actor_name=(actor.full_name or actor.email) if actor else 'A teammate',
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
    except Exception as exc:
        logger.warning("Failed to build email RSVP links for %s:%s (%s)", target_type, target_id, type(exc).__name__)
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

    linked_event = meeting.calendar_events.order_by('created_at').first() if hasattr(meeting, 'calendar_events') else None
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
    linked_event = meeting.calendar_events.order_by('created_at').first() if hasattr(meeting, 'calendar_events') else None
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


def send_meeting_rsvp_email(
    organizer,
    responder,
    decision,
    previous_status=None,
    meeting=None,
    event=None,
    workspace=None,
    rsvp_counts=None,
    idempotency_key=None,
):
    """
    Immediately notify a meeting/event organizer when an invitee responds Accepted,
    Maybe (TENTATIVE), or Declined.
    Reuses EmailEventType.MEETING_UPDATED so meeting_reminders preference, global opt-out,
    shared Brevo optional-email soft quota, and EmailDeliveryLog apply with zero migrations.
    CTA links to meeting_detail (or event_detail for standalone calendar events), never /room/.
    """
    if not organizer or not responder or organizer.id == responder.id:
        return False
    if not meeting and not event:
        return False

    label_map = {
        'ACCEPTED': 'Accepted',
        'TENTATIVE': 'Maybe',
        'DECLINED': 'Declined',
        'PENDING': 'Pending',
        'INVITED': 'Pending',
    }
    decision_norm = str(decision or '').strip().upper()
    if decision_norm not in ('ACCEPTED', 'TENTATIVE', 'DECLINED'):
        return False
    decision_label = label_map[decision_norm]
    prev_norm = str(previous_status or '').strip().upper()
    previous_label = label_map.get(prev_norm) if prev_norm in ('ACCEPTED', 'TENTATIVE', 'DECLINED') else ''

    ws = workspace or (meeting.workspace if meeting else event.workspace)
    ws_slug = ws.slug if ws else ''
    item_title = meeting.title if meeting else event.title
    responder_name = (
        getattr(responder, 'full_name', '')
        or (responder.get_full_name() if hasattr(responder, 'get_full_name') else '')
        or getattr(responder, 'username', '')
        or responder.email
    )

    if meeting:
        action_url = reverse('meetings:meeting_detail', kwargs={'slug': ws_slug, 'meeting_code': meeting.meeting_code})
        start_dt = meeting.scheduled_start
        end_dt = meeting.scheduled_end
    else:
        action_url = reverse('calendars:event_detail', kwargs={'slug': ws_slug, 'event_id': event.id})
        start_dt = event.start_at
        end_dt = event.end_at

    if previous_label and previous_label != decision_label:
        preheader = f"{responder_name} changed RSVP from {previous_label} to {decision_label} for {item_title}."
    else:
        preheader = f"{responder_name} responded {decision_label} to {item_title}."

    subject = f"[AetherSpace] RSVP {decision_label}: {item_title} — {responder_name}"
    context = {
        'meeting': meeting,
        'event': event,
        'workspace': ws,
        'item_title': item_title,
        'responder_name': responder_name,
        'decision': decision_norm,
        'decision_label': decision_label,
        'previous_label': previous_label,
        'rsvp_counts': rsvp_counts,
        'start_dt': start_dt,
        'preheader': preheader,
        'action_url': action_url,
        **_format_schedule_context(start_dt, end_dt),
    }
    return send_notification_email(
        recipient_user=organizer,
        event_type=EmailEventType.MEETING_UPDATED,
        subject=subject,
        template_name='emails/meeting_rsvp.html',
        context=context,
        idempotency_key=idempotency_key,
    )


_EMAIL_TONES = {
    'blue': {'badge_class': 'badge-blue', 'tone_color': '#2653c4', 'tone_bg': '#eef2fc', 'tone_border': '#d5e0fa'},
    'amber': {'badge_class': 'badge-amber', 'tone_color': '#905200', 'tone_bg': '#f9f2e8', 'tone_border': '#ebd7b8'},
    'emerald': {'badge_class': 'badge-emerald', 'tone_color': '#08704f', 'tone_bg': '#eaf5f1', 'tone_border': '#c3e4d8'},
    'rose': {'badge_class': 'badge-rose', 'tone_color': '#b13243', 'tone_bg': '#f8edf0', 'tone_border': '#e9c9cf'},
}

_ACCOUNT_STATUS_ALIASES = {
    'pending': 'PENDING_APPROVAL',
    'pending_approval': 'PENDING_APPROVAL',
    'under_review': 'PENDING_APPROVAL',
    'approved': 'APPROVED',
    'approve': 'APPROVED',
    'rejected': 'REJECTED',
    'reject': 'REJECTED',
    'declined': 'REJECTED',
    'suspended': 'SUSPENDED',
    'suspend': 'SUSPENDED',
    'deactivated': 'DEACTIVATED',
    'deactivate': 'DEACTIVATED',
    'disabled': 'DEACTIVATED',
    'inactive': 'DEACTIVATED',
    'reactivated': 'REACTIVATED',
    'reactivate': 'REACTIVATED',
    'activated': 'REACTIVATED',
    'activate': 'REACTIVATED',
    'active': 'REACTIVATED',
    'restored': 'REACTIVATED',
}


def normalize_account_status(raw_status):
    """Normalize account lifecycle status centrally. Unknown values never map to APPROVED."""
    key = re.sub(r'[\s\-]+', '_', str(raw_status or '').strip().lower())
    return _ACCOUNT_STATUS_ALIASES.get(key, 'UNKNOWN')


def _get_account_status_spec(user, normalized_status, reason=''):
    contrib_id = getattr(user, 'contributor_id', '') or '—'
    reg_ref = f"REG-{contrib_id}" if contrib_id and contrib_id != '—' else 'Pending'
    specs = {
        'PENDING_APPROVAL': {
            'tone': 'amber',
            'badge_label': 'PENDING APPROVAL',
            'heading': 'Your account is under review',
            'subject': '[AetherSpace] Your account is under review',
            'body': "Your email is verified. A platform administrator will review your registration. We'll email you when a decision is made.",
            'cta_label': 'Contact support',
            'action_url': '/contact/',
            'event_type': 'ACCOUNT_PENDING_APPROVAL',
            'rows': [('Reference', reg_ref)],
        },
        'APPROVED': {
            'tone': 'emerald',
            'badge_label': 'APPROVED',
            'heading': 'Welcome to AetherSpace',
            'subject': '[AetherSpace] Welcome to AetherSpace',
            'body': 'Your account has been approved. Sign in using your contributor ID to see your assigned workspaces.',
            'cta_label': 'Sign in',
            'action_url': '/auth/login/',
            'event_type': EmailEventType.ACCOUNT_APPROVED,
            'rows': [('Contributor ID', contrib_id)],
        },
        'REJECTED': {
            'tone': 'rose',
            'badge_label': 'REJECTED',
            'heading': 'Your application was declined',
            'subject': '[AetherSpace] Your application was declined',
            'body': 'Your registration was declined. If the information below is incorrect, contact support with your reference number.',
            'cta_label': 'Contact support',
            'action_url': '/contact/',
            'event_type': 'ACCOUNT_REJECTED',
            'rows': [('Reference', reg_ref)] + ([('Reason', reason.strip())] if reason and reason.strip() else []),
        },
        'SUSPENDED': {
            'tone': 'rose',
            'badge_label': 'SUSPENDED',
            'heading': 'Your account is suspended',
            'subject': '[AetherSpace] Your account is suspended',
            'body': 'Your access is on hold while a platform administrator reviews your account. Contact support if you believe this is a mistake.',
            'cta_label': 'Contact support',
            'action_url': '/contact/',
            'event_type': 'ACCOUNT_SUSPENDED',
            'rows': [('Contributor ID', contrib_id)] + ([('Reason', reason.strip())] if reason and reason.strip() else []),
        },
        'DEACTIVATED': {
            'tone': 'rose',
            'badge_label': 'DEACTIVATED',
            'heading': 'Your account was deactivated',
            'subject': '[AetherSpace] Your account was deactivated',
            'body': 'A platform administrator disabled sign-in for this account. To request reactivation, contact support and include your contributor ID.',
            'cta_label': 'Contact support',
            'action_url': '/contact/',
            'event_type': 'ACCOUNT_DEACTIVATED',
            'rows': [('Contributor ID', contrib_id)] + ([('Reason', reason.strip())] if reason and reason.strip() else []),
        },
        'REACTIVATED': {
            'tone': 'emerald',
            'badge_label': 'REACTIVATED',
            'heading': 'Your account access is restored',
            'subject': '[AetherSpace] Your account access is restored',
            'body': "You can sign in again with your existing account. If you didn't expect this change, contact support.",
            'cta_label': 'Sign in',
            'action_url': '/auth/login/',
            'event_type': 'ACCOUNT_REACTIVATED',
            'rows': [('Contributor ID', contrib_id)],
        },
        'UNKNOWN': {
            'tone': 'amber',
            'badge_label': 'ACCOUNT UPDATE',
            'heading': 'Account status updated',
            'subject': '[AetherSpace] Account status updated',
            'body': 'Your AetherSpace account status has been updated. Please contact support if you have questions or did not expect this change.',
            'cta_label': 'Contact support',
            'action_url': '/contact/',
            'event_type': EmailEventType.ACCOUNT_STATUS,
            'rows': [('Contributor ID', contrib_id)],
        },
    }
    return specs.get(normalized_status, specs['UNKNOWN'])


def send_account_pending_approval_email(user):
    """Notify newly verified contributor that their registration is pending administrator approval."""
    return send_account_status_email(user, status='PENDING_APPROVAL')


def send_account_approved_email(user, approved_by=None):
    """Notify contributor that their account was approved and can now sign in."""
    return send_account_status_email(user, status='APPROVED', actor=approved_by)


def send_account_status_email(user, status=None, status_name=None, actor=None, reason=''):
    """
    Notify contributor of an account lifecycle state change using normalized,
    state-specific copy and metadata. Unknown states never render approval wording.
    """
    if not user or not getattr(user, 'email', None):
        return False
    norm = normalize_account_status(status or status_name)
    spec = _get_account_status_spec(user, norm, reason=reason)
    tone = _EMAIL_TONES[spec['tone']]
    context = {
        'user': user,
        'status': norm,
        'actor': actor,
        'reason': (reason or '').strip(),
        'badge_label': spec['badge_label'],
        'heading': spec['heading'],
        'body_message': spec['body'],
        'detail_rows': spec['rows'],
        'cta_label': spec['cta_label'],
        'action_url': spec['action_url'],
        'footer_context': 'your account',
        **tone,
    }
    return send_notification_email(
        recipient_user=user,
        event_type=spec['event_type'],
        subject=spec['subject'],
        template_name='emails/account_status.html',
        context=context,
    )


def _format_expiry_label(expires_at):
    if not expires_at:
        return ''
    local_dt = timezone.localtime(expires_at) if timezone.is_aware(expires_at) else expires_at
    tz_label = timezone.get_current_timezone_name()
    return f"{local_dt.strftime('%d %b %Y, %I:%M %p')} {tz_label}".strip()


def send_access_request_email(access_request, scenario, recipient=None, actor=None, expires_at=None, reason=''):
    """
    Centralized access-request email dispatcher covering all 5 owner-approved scenarios:
    - submitted (requester acknowledgement)
    - admin_alert (authorized approver review notice)
    - approved (access granted confirmation)
    - rejected (access declined notice, never exposing internal admin_note)
    - temp_grant (temporary access grant with expiry)
    """
    target_user = recipient or getattr(access_request, 'user', None)
    if not access_request or not target_user or not getattr(target_user, 'email', None):
        return False

    ws = getattr(access_request, 'workspace', None)
    ws_name = ws.name if ws else 'Global Platform'
    ws_slug = ws.slug if ws else ''
    action_name = getattr(access_request, 'action', 'workspace.access')
    action_label = access_request.get_action_display() if hasattr(access_request, 'get_action_display') else action_name
    req_id_str = f"AR-{str(access_request.id)[:6].upper()}" if getattr(access_request, 'id', None) else 'AR-NEW'
    applicant = getattr(access_request, 'user', None)
    applicant_name = (applicant.full_name or applicant.email) if applicant else 'Contributor'

    is_internal_docs = (action_name == 'docs.internal')
    open_url = '/internal-docs/' if is_internal_docs else (f"/workspaces/w/{ws_slug}/" if ws_slug else '/workspaces/')
    open_label = 'Open internal docs' if is_internal_docs else 'Open workspace'

    rows = [
        ('Request', req_id_str),
        ('Workspace', ws_name),
        ('Permission', action_label),
    ]

    scen = str(scenario or '').strip().lower()
    if scen == 'submitted':
        tone_key = 'blue'
        badge = 'REQUEST RECEIVED'
        heading = 'We received your access request'
        subject = f"[AetherSpace] We received your access request ({req_id_str})"
        body = "Your request has been sent to the authorized reviewers. We'll email you when a decision is made."
        cta_label = 'Contact support'
        action_url = '/contact/'
        event_type = 'ACCESS_REQUEST_SUBMITTED'
    elif scen == 'admin_alert':
        tone_key = 'amber'
        badge = 'APPROVER ALERT'
        heading = 'An access request needs review'
        subject = f"[AetherSpace] Access request needs review ({req_id_str})"
        body = f"{applicant_name} requested {action_label.lower()}. Review the request in the Admin Panel before deciding."
        rows.append(('Applicant', applicant_name))
        cta_label = 'Review request'
        action_url = reverse('admin_panel:workspace_requests')
        event_type = 'ACCESS_REQUEST_ADMIN_ALERT'
    elif scen == 'approved':
        tone_key = 'emerald'
        badge = 'ACCESS APPROVED'
        heading = f"You can now open {ws_name}" if not is_internal_docs else 'Internal docs access approved'
        subject = f"[AetherSpace] Access request approved — {action_label}"
        body = f"Your {action_label.lower()} request was approved. Sign in with the account that submitted the request."
        cta_label = open_label
        action_url = open_url
        event_type = EmailEventType.ACCESS_REQUEST_APPROVED
    elif scen == 'temp_grant':
        tone_key = 'emerald'
        badge = 'TEMPORARY GRANT'
        heading = 'Temporary access granted'
        subject = f"[AetherSpace] Temporary access granted — {action_label}"
        body = f"You have temporary access for {action_label.lower()} in {ws_name} until the time shown below. Your previous permissions will apply after that."
        if expires_at:
            rows.append(('Expires', _format_expiry_label(expires_at)))
        cta_label = open_label
        action_url = open_url
        event_type = 'ACCESS_REQUEST_TEMP_GRANT'
    elif scen == 'rejected':
        tone_key = 'rose'
        badge = 'ACCESS DECLINED'
        heading = 'Your access request was declined'
        subject = f"[AetherSpace] Your access request was declined ({req_id_str})"
        body = 'Your existing permissions are unchanged. Contact support if you need help correcting your request.'
        # Only public rejection reason is ever included — never internal admin_note
        public_reason = (reason or '').strip()
        if public_reason:
            rows.append(('Reason', public_reason))
        cta_label = 'Contact support'
        action_url = '/contact/'
        event_type = EmailEventType.ACCESS_REQUEST_REJECTED
    else:
        return False

    context = {
        'user': target_user,
        'recipient_name': target_user.first_name or target_user.full_name or target_user.email,
        'access_request': access_request,
        'actor': actor,
        'badge_label': badge,
        'heading': heading,
        'body_message': body,
        'detail_rows': rows,
        'cta_label': cta_label,
        'action_url': action_url,
        'footer_context': 'an access request',
        **_EMAIL_TONES[tone_key],
    }
    return send_notification_email(
        recipient_user=target_user,
        event_type=event_type,
        subject=subject,
        template_name='emails/access_request.html',
        context=context,
        idempotency_key=f"access_req:{getattr(access_request, 'id', '')}:{scen}:{getattr(target_user, 'id', target_user.email)}",
    )


def _access_request_email_budget_available():
    """Backward-compatible wrapper delegating to centralized budget check in digest_service."""
    from .digest_service import is_access_request_email_budget_available
    return is_access_request_email_budget_available()


def notify_access_request_submitted(access_request, approvers):
    """
    Send submission acknowledgement to requester and actionable review alerts
    strictly to active Platform Administrators / superusers matching
    `admin_panel.permissions.platform_admin_required`.

    Enforces per-request admin fan-out cap AND an atomic cross-user daily budget
    slot (`access_request_email_budget_slot`) across check + SMTP send + delivery log
    insert. Mandatory access-request emails bypass `optional_email_quota_slot`, so
    the two quota locks are never nested (zero deadlock risk).
    """
    from admin_panel.permissions import is_platform_admin
    from .digest_service import access_request_email_budget_slot

    with access_request_email_budget_slot() as (budget_ok, used, budget):
        if not budget_ok:
            _log_email_delivery(
                recipient_email=getattr(access_request.user, 'email', ''),
                event_type='ACCESS_REQUEST_SUBMITTED',
                subject="[AetherSpace] Access request budget reached",
                status=EmailDeliveryStatus.SUPPRESSED,
                error_message=f"[ACCESS_REQ_EMAIL_BUDGET] Daily access-request email budget reached ({used}/{budget}); mandatory auth emails protected.",
            )
            return False
        sent = send_access_request_email(access_request, 'submitted', recipient=access_request.user)

    fanout_cap = max(1, int(getattr(settings, 'ACCESS_REQUEST_ADMIN_ALERT_CAP', 5)))
    alerted = 0
    for approver in (approvers or []):
        if alerted >= fanout_cap:
            break
        if (
            not approver
            or getattr(approver, 'id', None) == getattr(access_request.user, 'id', None)
            or not is_platform_admin(approver)
        ):
            continue
        with access_request_email_budget_slot() as (budget_ok, used, budget):
            if not budget_ok:
                _log_email_delivery(
                    recipient_email=getattr(approver, 'email', ''),
                    event_type='ACCESS_REQUEST_ADMIN_ALERT',
                    subject="[AetherSpace] Access request alert budget reached",
                    status=EmailDeliveryStatus.SUPPRESSED,
                    error_message=f"[ACCESS_REQ_EMAIL_BUDGET] Daily access-request email budget reached ({used}/{budget}); mandatory auth emails protected.",
                )
                break
            try:
                if send_access_request_email(access_request, 'admin_alert', recipient=approver, actor=access_request.user):
                    alerted += 1
            except Exception as exc:
                logger.warning("Failed sending access-request alert (%s)", type(exc).__name__)
    return sent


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
    action_url = f"/bugs/w/{bug.workspace.slug}/{bug.bug_code}/"
    context = {
        'bug': bug,
        'actor': actor,
        'action_url': action_url,
    }
    return _route_optional_email(
        recipient_user=assignee,
        event_type=EmailEventType.BUG_ASSIGNED,
        subject=subject,
        template_name='emails/bug_assigned.html',
        context=context,
        workspace=bug.workspace,
        title=f"Bug {bug.bug_code} assigned: {bug.title}",
        action_url=action_url,
        target_type='bug',
        target_id=str(bug.id),
        event_id=f"bug_assign:{bug.id}:{assignee.id}",
        actor_name=(actor.full_name or actor.email) if actor else 'A teammate',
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


def send_mention_email(
    user, actor, context_type, context_title, snippet, action_url,
    *, workspace=None, target_type='', target_id='', event_id='', is_private_chat=False,
):
    """Notify user that they were mentioned in a task, bug, chat, or review comment."""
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
    return _route_optional_email(
        recipient_user=user,
        event_type=EmailEventType.MENTION,
        subject=subject,
        template_name='emails/mention_notification.html',
        context=context,
        workspace=workspace,
        title=f"{actor_name} mentioned you in {context_type}: {context_title}",
        snippet=snippet,
        action_url=action_url,
        target_type=target_type,
        target_id=str(target_id) if target_id else '',
        event_id=str(event_id) if event_id else '',
        is_private_chat=is_private_chat,
        actor_name=actor_name,
    )


def send_comment_email(
    user, actor, context_title, snippet, action_url,
    *, workspace=None, target_type='task', target_id='', event_id='', is_reply=False,
):
    """Centralized optional email helper for comments & replies (routed via digest policy)."""
    if not user or not user.email or (actor and actor.id == user.id):
        return False
    actor_name = actor.full_name or actor.email if actor else "A teammate"
    event_type = 'COMMENT_REPLY' if is_reply else 'COMMENT_ADDED'
    label = 'replied on' if is_reply else 'commented on'
    subject = f"[AetherSpace] {actor_name} {label} {context_title}"
    return _route_optional_email(
        recipient_user=user,
        event_type=event_type,
        subject=subject,
        template_name='emails/general_notification.html',
        context={
            'recipient': user, 'actor': actor, 'workspace': workspace,
            'title': f"{actor_name} {label} {context_title}", 'body': snippet, 'action_url': action_url,
        },
        workspace=workspace,
        title=f"{actor_name} {label} {context_title}",
        snippet=snippet,
        action_url=action_url,
        target_type=target_type,
        target_id=str(target_id) if target_id else '',
        event_id=str(event_id) if event_id else '',
        actor_name=actor_name,
    )


def send_code_review_email(
    user, actor, review_code, title, action_url,
    *, workspace=None, target_id='', event_id='', is_decision=False, summary='',
):
    """Centralized optional email helper for code review requests & decisions."""
    if not user or not user.email or (actor and actor.id == user.id):
        return False
    actor_name = actor.full_name or actor.email if actor else "A teammate"
    event_type = 'CODE_REVIEW_DECISION' if is_decision else 'CODE_REVIEW_REQUESTED'
    heading = f"Code Review {review_code} updated" if is_decision else f"Code Review {review_code} requested"
    subject = f"[AetherSpace] {heading}: {title}"
    return _route_optional_email(
        recipient_user=user,
        event_type=event_type,
        subject=subject,
        template_name='emails/general_notification.html',
        context={
            'recipient': user, 'actor': actor, 'workspace': workspace,
            'title': heading, 'body': summary or title, 'action_url': action_url,
        },
        workspace=workspace,
        title=f"{heading}: {title}",
        snippet=summary or title,
        action_url=action_url,
        target_type='code_review',
        target_id=str(target_id) if target_id else '',
        event_id=str(event_id) if event_id else '',
        actor_name=actor_name,
    )


def send_workspace_activity_email(
    user, workspace, title, snippet, action_url,
    *, actor=None, target_type='workspace', target_id='', event_id='',
):
    """Centralized optional email helper for general workspace activity."""
    if not user or not user.email or (actor and actor.id == user.id):
        return False
    ws_name = workspace.name if workspace else 'AetherSpace'
    subject = f"[{ws_name}] {title}"
    return _route_optional_email(
        recipient_user=user,
        event_type='WORKSPACE_ACTIVITY',
        subject=subject,
        template_name='emails/general_notification.html',
        context={
            'recipient': user, 'actor': actor, 'workspace': workspace,
            'title': title, 'body': snippet, 'action_url': action_url,
        },
        workspace=workspace,
        title=title,
        snippet=snippet,
        action_url=action_url,
        target_type=target_type,
        target_id=str(target_id) if target_id else '',
        event_id=str(event_id) if event_id else '',
        actor_name=(actor.full_name or actor.email) if actor else 'System',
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

