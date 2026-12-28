"""
Durable PostgreSQL-backed Consolidated Email Digest service (MAIL-DIG-01–05).

Reliability & Honesty Guarantees:
- Pending items live in PostgreSQL (`EmailDigestItem`), never Redis cache alone.
- Overlapping workers claim whole recipients atomically via `User.select_for_update(skip_locked=True)`
  so a recipient's digest is never split across two workers or double-claimed.
- Crash window between SMTP 250 OK and DB commit is mitigated with `EmailDeliveryLog.idempotency_key`
  during stale-claim recovery (> 15 min `PROCESSING`). True exactly-once SMTP delivery is NOT
  guaranteed across a hard crash between SMTP acceptance and DB commit (bounded at-least-once).
- Shared daily Brevo soft quota (`BREVO_DAILY_SOFT_LIMIT`, default 270 of 300) preserves headroom
  for mandatory security, verification, account lifecycle, and access decision emails.
"""

from collections import OrderedDict, defaultdict
from contextlib import contextmanager
from datetime import datetime, time, timedelta
import hashlib
import logging
import threading
import uuid
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import Count, Q
from django.utils import timezone

from .models import (
    EmailDeliveryLog,
    EmailDeliveryStatus,
    EmailDigestCategory,
    EmailDigestItem,
    EmailDigestRun,
    EmailDigestStatus,
)

logger = logging.getLogger(__name__)
User = get_user_model()

MAX_DIGEST_ITEMS = 25
MAX_RETRY_ATTEMPTS = 5
STALE_CLAIM_MINUTES = 15
BACKOFF_MINUTES = (5, 15, 60, 360)

BREVO_DAILY_LIMIT = 300
BREVO_DAILY_SOFT_LIMIT = 270  # Reserves 30 emails/day strictly for mandatory transactional emails
_OPTIONAL_QUOTA_LOCK = threading.Lock()


def normalize_email_frequency(raw_value):
    """
    Normalize legacy and new email frequency preference values.
    Preserves backward compatibility with existing 'immediate', 'daily', 'weekly', 'disabled'.
    """
    val = str(raw_value or '').strip().lower()
    if val in ('', 'immediate', 'instant'):
        return 'instant'
    if val in ('15m', 'every_15m', '15min', '15_minutes'):
        return '15m'
    if val in ('hourly', '1h'):
        return 'hourly'
    if val == 'daily':
        return 'daily'
    if val == 'weekly':
        return 'weekly'
    if val in ('disabled', 'never', 'none', 'off'):
        return 'never'
    return 'instant'


WEEKDAY_NAME_TO_INDEX = {
    'monday': 0, 'mon': 0, '0': 0,
    'tuesday': 1, 'tue': 1, '1': 1,
    'wednesday': 2, 'wed': 2, '2': 2,
    'thursday': 3, 'thu': 3, '3': 3,
    'friday': 4, 'fri': 4, '4': 4,
    'saturday': 5, 'sat': 5, '5': 5,
    'sunday': 6, 'sun': 6, '6': 6,
}
WEEKDAY_CANONICAL_NAMES = (
    'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'
)


def normalize_weekly_digest_day(raw_value):
    """Normalize weekly digest weekday name, defaulting to 'monday'."""
    val = str(raw_value or '').strip().lower()
    idx = WEEKDAY_NAME_TO_INDEX.get(val, 0)
    return WEEKDAY_CANONICAL_NAMES[idx]


def get_user_notification_prefs(user):
    """Read normalized notification preferences from UserProfile.preferences without loading unused columns."""
    from accounts.models import UserProfile
    profile = UserProfile.objects.only('id', 'user_id', 'preferences').filter(user_id=user.id).first() if user and getattr(user, 'id', None) else None
    raw = ((getattr(profile, 'preferences', None) or {}).get('notifications', {})) if profile else {}
    return {
        'email_frequency': normalize_email_frequency(raw.get('email_frequency', 'instant')),
        'daily_digest_time': str(raw.get('daily_digest_time', '09:00') or '09:00').strip(),
        'weekly_digest_day': normalize_weekly_digest_day(raw.get('weekly_digest_day', 'monday')),
        'task_alerts': bool(raw.get('task_alerts', True)),
        'bug_alerts': bool(raw.get('bug_alerts', True)),
        'chat_mentions': bool(raw.get('chat_mentions', True)),
        'meeting_reminders': bool(raw.get('meeting_reminders', True)),
        'comment_alerts': bool(raw.get('comment_alerts', True)),
        'code_review_alerts': bool(raw.get('code_review_alerts', True)),
        'workspace_activity_alerts': bool(raw.get('workspace_activity_alerts', False)),
    }


def _category_pref_key(category):
    return {
        EmailDigestCategory.MENTION: 'chat_mentions',
        EmailDigestCategory.TASK: 'task_alerts',
        EmailDigestCategory.BUG: 'bug_alerts',
        EmailDigestCategory.COMMENT: 'comment_alerts',
        EmailDigestCategory.CODE_REVIEW: 'code_review_alerts',
        EmailDigestCategory.WORKSPACE: 'workspace_activity_alerts',
    }.get(category, 'task_alerts')


def _event_type_to_category(event_type):
    et = str(event_type or '').upper()
    if 'MENTION' in et or et == 'CHAT_DM':
        return EmailDigestCategory.MENTION
    if 'BUG' in et:
        return EmailDigestCategory.BUG
    if 'CODE_REVIEW' in et:
        return EmailDigestCategory.CODE_REVIEW
    if 'COMMENT' in et or 'REPLY' in et:
        return EmailDigestCategory.COMMENT
    if 'WORKSPACE' in et:
        return EmailDigestCategory.WORKSPACE
    return EmailDigestCategory.TASK


def _get_user_tz(user):
    tz_name = str(getattr(user, 'timezone', '') or '').strip() or getattr(settings, 'TIME_ZONE', 'Asia/Kolkata')
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return ZoneInfo('Asia/Kolkata')


def compute_next_scheduled_for(user, frequency, *, now=None):
    """
    Compute the next UTC dispatch window for an optional digest item.
    Handles 15m, hourly, daily (user timezone + daily_digest_time), and weekly (Monday 09:00 local).
    """
    ref_now = now or timezone.now()
    if frequency == '15m':
        # Next 15-minute boundary strictly in the future
        minute = ((ref_now.minute // 15) + 1) * 15
        if minute >= 60:
            return ref_now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        return ref_now.replace(minute=minute, second=0, microsecond=0)

    if frequency == 'hourly':
        return ref_now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)

    prefs = get_user_notification_prefs(user)
    try:
        hh, mm = [int(p) for p in prefs['daily_digest_time'].split(':', 1)]
        hh = max(0, min(23, hh))
        mm = max(0, min(59, mm))
    except Exception:
        hh, mm = 9, 0

    user_tz = _get_user_tz(user)
    local_now = ref_now.astimezone(user_tz)

    if frequency == 'weekly':
        # Next occurrence of user's preferred weekday (defaults to Monday) at preferred local time
        target_weekday = WEEKDAY_NAME_TO_INDEX.get(prefs['weekly_digest_day'], 0)
        days_ahead = (target_weekday - local_now.weekday()) % 7
        candidate_date = local_now.date() + timedelta(days=days_ahead)
        candidate = datetime.combine(candidate_date, time(hh, mm), tzinfo=user_tz)
        if candidate <= local_now:
            candidate += timedelta(days=7)
        return candidate.astimezone(ZoneInfo('UTC'))

    # daily
    candidate = datetime.combine(local_now.date(), time(hh, mm), tzinfo=user_tz)
    if candidate <= local_now:
        candidate += timedelta(days=1)
    return candidate.astimezone(ZoneInfo('UTC'))


def build_digest_dedup_key(*, event_type, target_type='', target_id='', event_id=''):
    """
    Stable SHA-256 deduplication key.
    Include `event_id` (e.g., comment ID, message ID, mention ID) whenever available
    so distinct mentions on the same entity are preserved separately!
    """
    raw = f"{event_type}:{target_type}:{target_id}:{event_id or uuid.uuid4().hex}"
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def is_optional_quota_available(*, now=None):
    """
    Enforce shared optional-email daily quota (270/300 soft cap) so at least
    30 emails/day remain strictly reserved for mandatory security/account/access emails.
    """
    ref_now = now or timezone.now()
    day_start = ref_now.replace(hour=0, minute=0, second=0, microsecond=0)
    sent_today = EmailDeliveryLog.objects.filter(
        status=EmailDeliveryStatus.SENT,
        sent_at__gte=day_start,
    ).count()
    soft_limit = int(getattr(settings, 'BREVO_DAILY_SOFT_LIMIT', BREVO_DAILY_SOFT_LIMIT))
    return sent_today < soft_limit, sent_today, soft_limit


def is_access_request_email_budget_available(*, now=None):
    """
    Protect password-reset and email-verification headroom by bounding aggregate
    daily access-request submission/alert emails across all users.
    """
    ref_now = now or timezone.now()
    budget = max(1, int(getattr(settings, 'ACCESS_REQUEST_DAILY_EMAIL_BUDGET', 15)))
    day_start = ref_now.replace(hour=0, minute=0, second=0, microsecond=0)
    used = EmailDeliveryLog.objects.filter(
        event_type__in=('ACCESS_REQUEST_SUBMITTED', 'ACCESS_REQUEST_ADMIN_ALERT'),
        status=EmailDeliveryStatus.SENT,
        sent_at__gte=day_start,
    ).count()
    return used < budget, used, budget


_ACCESS_REQUEST_QUOTA_LOCK = threading.Lock()


@contextmanager
def _daily_quota_slot(lock_namespace, check_fn, *, local_lock, now=None):
    """
    Centralized transaction-scoped PostgreSQL advisory lock (or process-local
    threading.Lock on SQLite) serializing daily quota check + SMTP send +
    EmailDeliveryLog insert across users and worker processes.
    """
    ref_now = now or timezone.now()
    day_start = ref_now.replace(hour=0, minute=0, second=0, microsecond=0)
    if connection.vendor == 'postgresql':
        lock_key = f"{lock_namespace}:{day_start.date().isoformat()}"
        with transaction.atomic():
            with connection.cursor() as cur:
                cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', [lock_key])
            yield check_fn(now=ref_now)
    else:
        with local_lock:
            yield check_fn(now=ref_now)


@contextmanager
def optional_email_quota_slot(*, now=None):
    """
    Serialize optional-email quota check + SMTP send + EmailDeliveryLog insert across
    concurrent immediate and digest workers without schema migrations or elevated DB grants.
    Uses namespace `brevo_optional_quota` (never nested with access-request budget lock).
    """
    with _daily_quota_slot(
        'brevo_optional_quota',
        is_optional_quota_available,
        local_lock=_OPTIONAL_QUOTA_LOCK,
        now=now,
    ) as slot:
        yield slot


@contextmanager
def access_request_email_budget_slot(*, now=None):
    """
    Serialize aggregate daily access-request email budget check + SMTP send +
    EmailDeliveryLog insert across different users and processes.
    Uses a distinct namespace (`access_request_email_budget`) and is never nested
    with `optional_email_quota_slot` (mandatory events bypass optional quota),
    eliminating any risk of nested-lock deadlock while protecting password-reset
    and email-verification capacity.
    """
    with _daily_quota_slot(
        'access_request_email_budget',
        is_access_request_email_budget_available,
        local_lock=_ACCESS_REQUEST_QUOTA_LOCK,
        now=now,
    ) as slot:
        yield slot


def _sanitize_snippet(text, *, is_private_chat=False, actor_name='A teammate'):
    """Never embed raw private DM bodies or sensitive attachment details inside digest rows."""
    if is_private_chat:
        return f"New private message from {actor_name}."
    cleaned = ' '.join(str(text or '').split())
    return cleaned[:277] + '...' if len(cleaned) > 280 else cleaned


def enqueue_digest_item(
    *,
    recipient,
    workspace=None,
    event_type,
    title,
    snippet='',
    action_url='',
    target_type='',
    target_id='',
    event_id='',
    category=None,
    is_private_chat=False,
    actor_name='A teammate',
    now=None,
):
    """
    Persist an optional notification into the durable PostgreSQL digest queue.
    Safe to call inside the originating DB transaction.
    Returns (item_or_None, status_reason).
    """
    if not recipient or not getattr(recipient, 'email', None) or not getattr(recipient, 'is_active', True):
        return None, 'inactive_or_no_email'

    prefs = get_user_notification_prefs(recipient)
    freq = prefs['email_frequency']
    if freq == 'never':
        return None, 'opted_out'
    if freq == 'instant':
        return None, 'instant'

    cat = category or _event_type_to_category(event_type)
    pref_key = _category_pref_key(cat)
    if not prefs.get(pref_key, True):
        return None, 'category_disabled'

    dedup_key = build_digest_dedup_key(
        event_type=event_type,
        target_type=target_type,
        target_id=target_id,
        event_id=event_id,
    )
    scheduled_for = compute_next_scheduled_for(recipient, freq, now=now)
    safe_snippet = _sanitize_snippet(snippet, is_private_chat=is_private_chat, actor_name=actor_name)
    safe_title = str(title or 'Activity update')[:255]

    try:
        item, created = EmailDigestItem.objects.get_or_create(
            recipient=recipient,
            dedup_key=dedup_key,
            status__in=[EmailDigestStatus.PENDING, EmailDigestStatus.PROCESSING],
            defaults={
                'workspace': workspace,
                'event_type': str(event_type)[:50],
                'category': cat,
                'title': safe_title,
                'snippet': safe_snippet,
                'action_url': str(action_url or '')[:500],
                'target_type': str(target_type or '')[:40],
                'target_id': str(target_id or '')[:64],
                'status': EmailDigestStatus.PENDING,
                'scheduled_for': scheduled_for,
            },
        )
        return item, ('queued' if created else 'duplicate')
    except IntegrityError:
        return None, 'duplicate'


@contextmanager
def digest_recipient_lock(user_id):
    """
    Serialize digest preference/timezone updates and scheduler claims for a recipient
    using the exact same transaction-scoped PostgreSQL advisory lock key
    (`email_digest:<user_id>`). Re-entrant within the same PostgreSQL transaction.
    """
    with transaction.atomic():
        if connection.vendor == 'postgresql' and user_id:
            with connection.cursor() as cur:
                cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', [f'email_digest:{user_id}'])
        yield


def reschedule_pending_digests(user, *, previous_frequency=None, now=None):
    """
    Reconcile already-queued PENDING digest items when a user updates their
    email_frequency, daily_digest_time, weekly_digest_day, or timezone.

    Concurrency & Safety Guarantees:
    - Acquires the same per-recipient PostgreSQL advisory lock
      (`pg_advisory_xact_lock(hashtext('email_digest:<user_id>'))`) used by
      `_claim_next_recipient_batch()` so preference/timezone saves never race claims.
    - Updates ONLY `PENDING` rows; `SENT`, `FAILED`, `SKIPPED`, and `PROCESSING`
      rows (along with `attempts`, `dedup_key`, and historical records) are untouched.
    - Transitioning to `instant` sets `scheduled_for = ref_now` so queued items go out
      as one consolidated digest on the next run (zero duplicate blasts / zero loss).
    - Transitioning to `never` preserves `PENDING` rows un-emailed; `process_due_digests()`
      skips them with `[OPTED_OUT]` while `never` remains active, preventing silent
      permanent data loss if the user toggles back.
    """
    if not user or not getattr(user, 'id', None):
        return 0
    ref_now = now or timezone.now()
    with digest_recipient_lock(user.id):
        prefs = get_user_notification_prefs(user)
        new_freq = prefs['email_frequency']
        if new_freq == 'never':
            return 0
        if new_freq == 'instant':
            next_time = ref_now
        else:
            next_time = compute_next_scheduled_for(user, new_freq, now=ref_now)
        return EmailDigestItem.objects.filter(
            recipient_id=user.id,
            status=EmailDigestStatus.PENDING,
        ).update(scheduled_for=next_time)


def _parse_uuid(raw_id):
    """Safely parse a UUID string without triggering DB DataError/ValidationError on batches."""
    if not raw_id:
        return None
    try:
        return uuid.UUID(str(raw_id).strip())
    except (ValueError, TypeError, AttributeError):
        return None


def _build_batch_access_context(items, recipient):
    """
    Batch-load workspace memberships and target existence/access ONCE per recipient batch.
    Preserves exact authorization semantics of `has_active_workspace_access()` while keeping
    every query strictly within columns granted to the least-privilege PostgreSQL worker role.
    """
    recipient_active = bool(recipient and recipient.is_active and recipient.email)
    recipient_approved = bool(recipient and getattr(recipient, 'approval_status', 'APPROVED') == 'APPROVED')
    is_plat_admin = bool(
        recipient and (getattr(recipient, 'is_superuser', False) or getattr(recipient, 'is_admin_role', False))
    )

    ctx = {
        'recipient_active': recipient_active,
        'recipient_approved': recipient_approved,
        'is_plat_admin': is_plat_admin,
        'ws_access': {},          # workspace_id -> (allowed: bool, role: str|None)
        'tasks': {},              # str(task_id) -> workspace_id
        'bugs': {},               # str(bug_id) -> workspace_id
        'code_reviews': {},       # str(cr_id) -> task.workspace_id
        'channels': {},           # str(channel_id) -> (workspace_id, is_private)
        'channel_memberships': set(),  # set[str(channel_id)]
        'dms': {},                # str(dm_id) -> (participant1_id, participant2_id)
        'invalid_targets': set(), # set[(t_type, raw_t_id)]
    }
    if not recipient_active or not recipient_approved or not items:
        return ctx

    ws_ids = {item.workspace_id for item in items if item.workspace_id}
    if ws_ids:
        from workspaces.models import MembershipStatus, WorkspaceMembership
        ws_rows = WorkspaceMembership.objects.filter(
            workspace_id__in=ws_ids,
            user_id=recipient.id,
        ).order_by().values_list('workspace_id', 'status', 'role')
        membership_map = {ws_id: (status, role) for ws_id, status, role in ws_rows}
        for ws_id in ws_ids:
            row = membership_map.get(ws_id)
            if is_plat_admin:
                if row is None:
                    ctx['ws_access'][ws_id] = (True, None)
                else:
                    ctx['ws_access'][ws_id] = (row[0] == MembershipStatus.ACTIVE, row[1])
            else:
                ctx['ws_access'][ws_id] = (bool(row and row[0] == MembershipStatus.ACTIVE), row[1] if row else None)

    task_ids = set()
    bug_ids = set()
    cr_ids = set()
    ch_ids = set()
    dm_ids = set()

    for item in items:
        if item.workspace_id:
            if not item.workspace or not ctx['ws_access'].get(item.workspace_id, (False, None))[0]:
                continue
        t_type = (item.target_type or '').lower()
        t_id = (item.target_id or '').strip()
        if not t_id:
            continue
        parsed = _parse_uuid(t_id)
        if t_type in ('task', 'bug', 'code_review', 'chat_channel', 'chat_dm') and parsed is None:
            ctx['invalid_targets'].add((t_type, t_id))
            continue
        if t_type == 'task':
            task_ids.add(parsed)
        elif t_type == 'bug':
            bug_ids.add(parsed)
        elif t_type == 'code_review':
            cr_ids.add(parsed)
        elif t_type == 'chat_channel':
            ch_ids.add(parsed)
        elif t_type == 'chat_dm':
            dm_ids.add(parsed)

    if task_ids:
        from tasks.models import Task
        for tid, ws_id in Task.objects.filter(id__in=task_ids).order_by().values_list('id', 'workspace_id'):
            ctx['tasks'][str(tid)] = ws_id

    if bug_ids:
        from bugs.models import Bug
        for bid, ws_id in Bug.objects.filter(id__in=bug_ids).order_by().values_list('id', 'workspace_id'):
            ctx['bugs'][str(bid)] = ws_id

    if cr_ids:
        from tasks.models import CodeReviewRequest
        for cid, ws_id in CodeReviewRequest.objects.filter(id__in=cr_ids).order_by().values_list('id', 'task__workspace_id'):
            ctx['code_reviews'][str(cid)] = ws_id

    if ch_ids:
        from chat.models import Channel, ChannelMembership
        from workspaces.models import WorkspaceRole
        need_ch_membership = set()
        for cid, ws_id, is_private in Channel.objects.filter(id__in=ch_ids).order_by().values_list('id', 'workspace_id', 'is_private'):
            cid_str = str(cid)
            ctx['channels'][cid_str] = (ws_id, bool(is_private))
            if is_private and not is_plat_admin:
                allowed, role = ctx['ws_access'].get(ws_id, (False, None))
                if not (allowed and role in (WorkspaceRole.ADMIN, WorkspaceRole.MANAGER)):
                    need_ch_membership.add(cid)
        if need_ch_membership:
            cm_rows = ChannelMembership.objects.filter(
                channel_id__in=need_ch_membership,
                user_id=recipient.id,
            ).order_by().values_list('channel_id', flat=True)
            ctx['channel_memberships'] = {str(cid) for cid in cm_rows}

    if dm_ids:
        from chat.models import DirectMessageConversation
        for did, p1, p2 in DirectMessageConversation.objects.filter(id__in=dm_ids).order_by().values_list('id', 'participant1_id', 'participant2_id'):
            ctx['dms'][str(did)] = (p1, p2)

    return ctx


def _revalidate_item_access(item, recipient, access_ctx=None):
    """
    Revalidate recipient status, workspace membership (preserving Platform Admin /
    superuser semantics while rejecting suspended/removed/inactive/unapproved users),
    private channel & DM boundaries, and target entity existence/access immediately
    before compiling the digest email.
    When `access_ctx` is provided (from `_build_batch_access_context`), performs O(1)
    in-memory lookups with zero additional database queries.
    Returns (allowed: bool, skip_reason: str).
    """
    ctx = access_ctx if access_ctx is not None else _build_batch_access_context([item], recipient)
    if not ctx['recipient_active']:
        return False, '[RECIPIENT_INACTIVE]'
    if not ctx['recipient_approved']:
        return False, '[RECIPIENT_UNAPPROVED]'

    if item.workspace_id:
        if not item.workspace or not ctx['ws_access'].get(item.workspace_id, (False, None))[0]:
            return False, '[REVOKED_MEMBERSHIP]'

    t_type = (item.target_type or '').lower()
    t_id = (item.target_id or '').strip()
    if not t_id:
        return True, ''

    if (t_type, t_id) in ctx['invalid_targets']:
        return False, '[TARGET_INVALID]'

    parsed = _parse_uuid(t_id)
    if t_type in ('task', 'bug', 'code_review', 'chat_channel', 'chat_dm') and parsed is None:
        return False, '[TARGET_INVALID]'
    norm_id = str(parsed) if parsed is not None else t_id

    if t_type == 'task':
        if ctx['tasks'].get(norm_id) != item.workspace_id:
            return False, '[TARGET_DELETED]'
    elif t_type == 'bug':
        if ctx['bugs'].get(norm_id) != item.workspace_id:
            return False, '[TARGET_DELETED]'
    elif t_type == 'code_review':
        if ctx['code_reviews'].get(norm_id) != item.workspace_id:
            return False, '[TARGET_DELETED]'
    elif t_type == 'chat_channel':
        ch_info = ctx['channels'].get(norm_id)
        if not ch_info or ch_info[0] != item.workspace_id:
            return False, '[CHANNEL_ACCESS_REVOKED]'
        if ch_info[1]:
            if norm_id not in ctx['channel_memberships']:
                from workspaces.models import WorkspaceRole
                allowed, role = ctx['ws_access'].get(item.workspace_id, (False, None))
                is_ws_priv = ctx['is_plat_admin'] or (allowed and role in (WorkspaceRole.ADMIN, WorkspaceRole.MANAGER))
                if not is_ws_priv:
                    return False, '[CHANNEL_ACCESS_REVOKED]'
    elif t_type == 'chat_dm':
        # Strict participant boundary — Platform Admins never bypass private DM checks
        dm_info = ctx['dms'].get(norm_id)
        if not dm_info or recipient.id not in dm_info:
            return False, '[DM_ACCESS_REVOKED]'

    return True, ''


def _validate_recipient_uuid(recipient_id):
    """Strictly validate an optional recipient UUID filter, rejecting malformed values."""
    if recipient_id is None:
        return None
    if isinstance(recipient_id, uuid.UUID):
        return recipient_id
    raw = str(recipient_id).strip()
    if not raw:
        raise ValueError("recipient_id must be a valid non-empty UUID.")
    return uuid.UUID(raw)


def recover_stale_claims(*, now=None, recipient_id=None):
    """
    Recover PROCESSING items older than STALE_CLAIM_MINUTES (e.g. crashed worker).
    Uses durable `EmailDeliveryLog.idempotency_key` to avoid double-sending when
    SMTP already accepted the batch before the crash.
    When `recipient_id` is supplied, strictly scopes recovery to that recipient's rows only.
    """
    target_rid = _validate_recipient_uuid(recipient_id)
    ref_now = now or timezone.now()
    cutoff = ref_now - timedelta(minutes=STALE_CLAIM_MINUTES)
    stale_qs = EmailDigestItem.objects.filter(
        status=EmailDigestStatus.PROCESSING,
        claimed_at__lt=cutoff,
    )
    if target_rid is not None:
        stale_qs = stale_qs.filter(recipient_id=target_rid)

    batch_ids = list(stale_qs.exclude(batch_id__isnull=True).values_list('batch_id', flat=True).distinct())
    recovered_sent = 0
    requeued = 0

    for bid in batch_ids:
        idem_key = f"digest:{bid}"
        already_accepted = EmailDeliveryLog.objects.filter(
            idempotency_key=idem_key,
            status=EmailDeliveryStatus.SENT,
        ).exists()
        batch_qs = EmailDigestItem.objects.filter(batch_id=bid, status=EmailDigestStatus.PROCESSING)
        if target_rid is not None:
            batch_qs = batch_qs.filter(recipient_id=target_rid)
        if already_accepted:
            recovered_sent += batch_qs.update(
                status=EmailDigestStatus.SENT, sent_at=ref_now, last_error='[RECOVERED_SENT]'
            )
        else:
            requeued += batch_qs.update(
                status=EmailDigestStatus.PENDING,
                batch_id=None,
                claimed_at=None,
                scheduled_for=ref_now,
                last_error='[STALE_CLAIM_REQUEUED]',
            )

    # Also recover any stale PROCESSING rows without a batch_id
    requeued += stale_qs.filter(batch_id__isnull=True).update(
        status=EmailDigestStatus.PENDING,
        claimed_at=None,
        scheduled_for=ref_now,
        last_error='[STALE_CLAIM_REQUEUED]',
    )
    return recovered_sent, requeued


def _claim_next_recipient_batch(recipient_id, *, now=None):
    """
    Atomically lock the recipient using a transaction-scoped PostgreSQL advisory lock
    (`pg_try_advisory_xact_lock`, requiring ZERO UPDATE privilege on accounts_user!)
    and claim ALL due PENDING items for that recipient under a single `batch_id`.
    Uses `.only(...)` so restricted columns like accounts_user.password are never requested.
    """
    from django.db import connection
    ref_now = now or timezone.now()
    batch_id = uuid.uuid4()
    user_cols = (
        'id', 'email', 'full_name', 'first_name', 'last_name',
        'timezone', 'is_active', 'approval_status', 'role', 'is_superuser',
    )
    with transaction.atomic():
        if connection.vendor == 'postgresql':
            with connection.cursor() as cur:
                cur.execute('SELECT pg_try_advisory_xact_lock(hashtext(%s))', [f'email_digest:{recipient_id}'])
                if not cur.fetchone()[0]:
                    return None, None, []
            locked_user = User.objects.only(*user_cols).filter(pk=recipient_id).order_by().first()
        else:
            locked_user = User.objects.select_for_update(skip_locked=True).only(*user_cols).filter(pk=recipient_id).order_by().first()
        if not locked_user:
            return None, None, []
        due_items = list(
            EmailDigestItem.objects.filter(
                recipient_id=locked_user.id,
                status=EmailDigestStatus.PENDING,
                scheduled_for__lte=ref_now,
            ).select_related('workspace').only(
                'id', 'recipient_id', 'workspace_id', 'event_type', 'category',
                'title', 'snippet', 'action_url', 'target_type', 'target_id',
                'status', 'scheduled_for', 'attempts', 'batch_id', 'claimed_at',
                'last_error', 'created_at',
                'workspace__id', 'workspace__name', 'workspace__slug', 'workspace__owner_id',
            ).order_by('created_at')
        )
        if not due_items:
            return locked_user, None, []
        item_ids = [i.id for i in due_items]
        EmailDigestItem.objects.filter(id__in=item_ids).update(
            status=EmailDigestStatus.PROCESSING,
            batch_id=batch_id,
            claimed_at=ref_now,
        )
        for item in due_items:
            item.status = EmailDigestStatus.PROCESSING
            item.batch_id = batch_id
            item.claimed_at = ref_now
        return locked_user, batch_id, due_items


def _group_items_for_template(items):
    """
    Group digest items by workspace, then collapse repeated updates for the same
    (category, target_type, target_id) entity under one heading while preserving
    every individual comment/snippet, chronological order, and action link.
    Unrelated entities or workspaces are never merged.
    """
    from .email_service import build_canonical_email_url
    ws_groups = OrderedDict()
    for item in items:
        ws_key = str(item.workspace_id or 'general')
        ws_name = item.workspace.name if item.workspace else 'General'
        if ws_key not in ws_groups:
            ws_groups[ws_key] = {
                'workspace_name': ws_name,
                'item_count': 0,
                'entities': OrderedDict(),
            }
        ws_entry = ws_groups[ws_key]
        ws_entry['item_count'] += 1

        t_id = (item.target_id or '').strip()
        if t_id:
            ent_key = (item.category, (item.target_type or '').lower(), t_id)
        else:
            # Never merge items without a stable entity ID
            ent_key = ('single', str(item.id), '')

        if ent_key not in ws_entry['entities']:
            ws_entry['entities'][ent_key] = {
                'category': item.category,
                'category_label': item.get_category_display(),
                'title': item.title,
                'action_url': build_canonical_email_url(item.action_url) if item.action_url else '',
                'entries': [],
            }
        ws_entry['entities'][ent_key]['entries'].append({
            'title': item.title,
            'snippet': item.snippet,
            'action_url': build_canonical_email_url(item.action_url) if item.action_url else '',
        })

    result = []
    for ws_entry in ws_groups.values():
        entities = []
        for ent in ws_entry['entities'].values():
            count = len(ent['entries'])
            label_unit = 'mention' if ent['category'] == EmailDigestCategory.MENTION else 'update'
            ent['count'] = count
            ent['count_label'] = f"{count} {label_unit}{'s' if count != 1 else ''}"
            entities.append(ent)
        result.append({
            'workspace_name': ws_entry['workspace_name'],
            'item_count': ws_entry['item_count'],
            'items': entities,
        })
    return result


def process_due_digests(*, limit_recipients=50, dry_run=False, cleanup_days=30, mode='scheduled', now=None, recipient_id=None):
    """
    Main scheduler entrypoint:
    1. Strictly validate optional `recipient_id` UUID filter (when supplied, stale-claim
       recovery, due selection, and dispatch apply strictly to that recipient, and global
       retention cleanup is skipped so zero non-owner records are ever touched).
    2. Recover stale PROCESSING claims.
    3. Identify due recipients.
    4. Claim each recipient atomically (no digest splitting / double-sending).
    5. Revalidate preferences, membership, and target permissions.
    6. Check shared Brevo optional daily quota (preserving 30/day for mandatory emails).
    7. Render & dispatch consolidated digest email and record EmailDigestRun ledger.
    8. Run bounded retention cleanup (only on unscoped runs).
    """
    target_rid = _validate_recipient_uuid(recipient_id)

    from .email_service import (
        _get_real_smtp_block_reason,
        _send_notification_email_with_status,
        get_canonical_site_url,
    )

    ref_now = now or timezone.now()
    run = None
    if not dry_run:
        run = EmailDigestRun.objects.create(started_at=ref_now, mode=mode, status='RUNNING')

    stats = {
        'recovered_sent': 0,
        'requeued': 0,
        'recipients_processed': 0,
        'digests_sent': 0,
        'items_sent': 0,
        'items_skipped': 0,
        'items_failed': 0,
        'quota_deferred': 0,
        'cleaned_items': 0,
        'cleaned_runs': 0,
        'backend_unavailable': False,
        'backend_block_reason': '',
        'recipient_scoped': target_rid is not None,
    }

    try:
        if not dry_run:
            block_reason = _get_real_smtp_block_reason()
            if block_reason:
                stats['backend_unavailable'] = True
                stats['backend_block_reason'] = block_reason
                msg = (
                    '[CONSOLE_ONLY] Real SMTP backend is not configured; queued items preserved as PENDING.'
                    if block_reason == 'console_only'
                    else '[SMTP_NOT_CONFIGURED] SMTP host/credentials are incomplete; queued items preserved as PENDING.'
                )
                logger.warning("Aborting live digest dispatch before claiming items (%s).", block_reason)
                if run:
                    run.finished_at = timezone.now()
                    run.status = 'ABORTED'
                    run.error_summary = msg
                    run.save()
                return stats

            r_sent, r_req = recover_stale_claims(now=ref_now, recipient_id=target_rid)
            stats['recovered_sent'] = r_sent
            stats['requeued'] = r_req

        due_qs = EmailDigestItem.objects.filter(
            status=EmailDigestStatus.PENDING,
            scheduled_for__lte=ref_now,
        )
        if target_rid is not None:
            due_qs = due_qs.filter(recipient_id=target_rid)
        due_recipient_ids = list(
            due_qs.order_by('recipient_id').values_list('recipient_id', flat=True).distinct()[:limit_recipients]
        )

        for rid in due_recipient_ids:
            if target_rid is not None and rid != target_rid:
                continue
            if dry_run:
                stats['recipients_processed'] += 1
                continue

            quota_ok, _, _ = is_optional_quota_available(now=ref_now)
            if not quota_ok:
                stats['quota_deferred'] += 1
                continue

            recipient, batch_id, claimed_items = _claim_next_recipient_batch(rid, now=ref_now)
            if not recipient or not claimed_items:
                continue

            stats['recipients_processed'] += 1
            prefs = get_user_notification_prefs(recipient)
            if prefs['email_frequency'] == 'never':
                EmailDigestItem.objects.filter(batch_id=batch_id).update(
                    status=EmailDigestStatus.SKIPPED, last_error='[OPTED_OUT]'
                )
                stats['items_skipped'] += len(claimed_items)
                continue

            access_ctx = _build_batch_access_context(claimed_items, recipient)
            valid_items = []
            skip_buckets = defaultdict(list)
            for item in claimed_items:
                cat_key = _category_pref_key(item.category)
                if not prefs.get(cat_key, True):
                    skip_buckets['[CATEGORY_DISABLED]'].append(item.pk)
                    stats['items_skipped'] += 1
                    continue
                allowed, skip_reason = _revalidate_item_access(item, recipient, access_ctx=access_ctx)
                if not allowed:
                    skip_buckets[skip_reason].append(item.pk)
                    stats['items_skipped'] += 1
                    continue
                valid_items.append(item)

            for skip_reason, skip_ids in skip_buckets.items():
                EmailDigestItem.objects.filter(id__in=skip_ids).update(
                    status=EmailDigestStatus.SKIPPED, last_error=skip_reason
                )

            if not valid_items:
                continue

            capped_items = valid_items[:MAX_DIGEST_ITEMS]
            overflow_count = max(0, len(valid_items) - MAX_DIGEST_ITEMS)
            ws_groups = _group_items_for_template(capped_items)
            ws_count = len(ws_groups)
            total_count = len(valid_items)
            freq_label = {
                '15m': '15-Minute Digest',
                'hourly': 'Hourly Digest',
                'daily': 'Daily Digest',
                'weekly': 'Weekly Digest',
            }.get(prefs['email_frequency'], 'Activity Digest')

            site_url = get_canonical_site_url()
            subject = f"[AetherSpace] Your {freq_label} — {total_count} new update{'s' if total_count != 1 else ''}"
            if ws_count > 1:
                subject += f" across {ws_count} workspaces"

            idem_key = f"digest:{batch_id}"
            ok, send_status = _send_notification_email_with_status(
                recipient_user=recipient,
                event_type='EMAIL_DIGEST',
                subject=subject,
                template_name='emails/digest_email.html',
                context={
                    'recipient_name': recipient.first_name or recipient.full_name or recipient.email,
                    'freq_label': freq_label,
                    'total_count': total_count,
                    'workspace_count': ws_count,
                    'emails_saved': max(0, total_count - 1),
                    'overflow_count': overflow_count,
                    'workspace_groups': ws_groups,
                    'notifications_url': f"{site_url}/notifications/",
                    'preferences_url': f"{site_url}/settings/notifications/",
                    'footer_context': 'your email digest',
                },
                idempotency_key=idem_key,
            )

            valid_ids = [i.id for i in valid_items]
            if ok:
                EmailDigestItem.objects.filter(id__in=valid_ids).update(
                    status=EmailDigestStatus.SENT, sent_at=timezone.now(), last_error=''
                )
                stats['digests_sent'] += 1
                stats['items_sent'] += len(valid_items)
            elif send_status == 'backend_unavailable':
                # Defense-in-depth: release items back to PENDING with unchanged attempts
                EmailDigestItem.objects.filter(id__in=valid_ids).update(
                    status=EmailDigestStatus.PENDING,
                    batch_id=None,
                    claimed_at=None,
                    last_error='[BACKEND_UNAVAILABLE]',
                )
                stats['backend_unavailable'] = True
            elif send_status == 'quota_deferred':
                # Concurrent worker filled daily optional quota after claim; release without burning retries
                EmailDigestItem.objects.filter(id__in=valid_ids).update(
                    status=EmailDigestStatus.PENDING,
                    batch_id=None,
                    claimed_at=None,
                    last_error='[QUOTA_DEFERRED]',
                )
                stats['quota_deferred'] += 1
            else:
                # Bounded retry with exponential backoff (batched by attempt count)
                failed_by_attempts = defaultdict(list)
                retry_by_attempts = defaultdict(list)
                for item in valid_items:
                    new_attempts = item.attempts + 1
                    if new_attempts >= MAX_RETRY_ATTEMPTS:
                        failed_by_attempts[new_attempts].append(item.pk)
                        stats['items_failed'] += 1
                    else:
                        retry_by_attempts[new_attempts].append(item.pk)
                for new_attempts, ids in failed_by_attempts.items():
                    EmailDigestItem.objects.filter(id__in=ids).update(
                        status=EmailDigestStatus.FAILED,
                        attempts=new_attempts,
                        batch_id=None,
                        claimed_at=None,
                        last_error='[MAX_RETRIES_EXCEEDED]',
                    )
                for new_attempts, ids in retry_by_attempts.items():
                    delay_min = BACKOFF_MINUTES[min(new_attempts - 1, len(BACKOFF_MINUTES) - 1)]
                    EmailDigestItem.objects.filter(id__in=ids).update(
                        status=EmailDigestStatus.PENDING,
                        attempts=new_attempts,
                        batch_id=None,
                        claimed_at=None,
                        scheduled_for=ref_now + timedelta(minutes=delay_min),
                        last_error='[RETRY_SCHEDULED]',
                    )

        # Skip global retention cleanup on recipient-scoped runs so non-owner records are never touched
        if not dry_run and not stats['backend_unavailable'] and target_rid is None and cleanup_days > 0:
            c_items, c_runs = cleanup_old_digest_records(days=cleanup_days, now=ref_now)
            stats['cleaned_items'] = c_items
            stats['cleaned_runs'] = c_runs

        if run:
            run.finished_at = timezone.now()
            run.recipients_processed = stats['recipients_processed']
            run.digests_sent = stats['digests_sent']
            run.items_sent = stats['items_sent']
            run.items_skipped = stats['items_skipped']
            run.items_failed = stats['items_failed']
            if stats['backend_unavailable']:
                run.status = 'ABORTED'
                run.error_summary = '[BACKEND_UNAVAILABLE] Real SMTP backend is not configured; queued items preserved as PENDING.'
            else:
                run.status = 'PARTIAL' if stats['items_failed'] > 0 else 'OK'
            run.save()

    except Exception as exc:
        logger.error("Email digest run failed (%s)", type(exc).__name__)
        if run:
            run.finished_at = timezone.now()
            run.status = 'FAILED'
            run.error_summary = f"{type(exc).__name__}: Digest run interrupted."
            run.save()
        raise

    return stats


def cleanup_old_digest_records(*, days=30, now=None):
    """Batched retention cleanup keeping database size minimal on Free Tier."""
    ref_now = now or timezone.now()
    sent_cutoff = ref_now - timedelta(days=days)
    failed_cutoff = ref_now - timedelta(days=max(days * 2, 60))
    run_cutoff = ref_now - timedelta(days=90)

    old_item_ids = list(
        EmailDigestItem.objects.filter(
            Q(status__in=[EmailDigestStatus.SENT, EmailDigestStatus.SKIPPED], created_at__lt=sent_cutoff) |
            Q(status=EmailDigestStatus.FAILED, created_at__lt=failed_cutoff)
        ).values_list('id', flat=True)[:500]
    )
    cleaned_items = 0
    if old_item_ids:
        cleaned_items, _ = EmailDigestItem.objects.filter(id__in=old_item_ids).delete()

    old_run_ids = list(EmailDigestRun.objects.filter(started_at__lt=run_cutoff).values_list('id', flat=True)[:500])
    cleaned_runs = 0
    if old_run_ids:
        cleaned_runs, _ = EmailDigestRun.objects.filter(id__in=old_run_ids).delete()

    return cleaned_items, cleaned_runs


def get_email_admin_telemetry(*, now=None):
    """Read-only telemetry for Platform Admin monitoring inside /admin-panel/integrations/."""
    ref_now = now or timezone.now()
    day_ago = ref_now - timedelta(hours=24)
    day_start = ref_now.replace(hour=0, minute=0, second=0, microsecond=0)

    logs_24h = EmailDeliveryLog.objects.filter(sent_at__gte=day_ago)
    smtp_accepted_24h = logs_24h.filter(status=EmailDeliveryStatus.SENT).count()
    failed_24h = logs_24h.filter(status=EmailDeliveryStatus.FAILED).count()
    suppressed_24h = logs_24h.filter(status=EmailDeliveryStatus.SUPPRESSED).count()
    attempted_24h = smtp_accepted_24h + failed_24h + suppressed_24h

    quota_used_today = EmailDeliveryLog.objects.filter(
        status=EmailDeliveryStatus.SENT, sent_at__gte=day_start
    ).count()
    soft_limit = int(getattr(settings, 'BREVO_DAILY_SOFT_LIMIT', BREVO_DAILY_SOFT_LIMIT))

    pending_items = EmailDigestItem.objects.filter(status=EmailDigestStatus.PENDING).count()
    processing_items = EmailDigestItem.objects.filter(status=EmailDigestStatus.PROCESSING).count()
    runs_24h = EmailDigestRun.objects.filter(started_at__gte=day_ago)
    digests_24h = sum(r.digests_sent for r in runs_24h)
    items_sent_24h = sum(r.items_sent for r in runs_24h)
    emails_saved_24h = max(0, items_sent_24h - digests_24h)
    last_run = EmailDigestRun.objects.order_by('-started_at').first()

    return {
        'attempted_24h': attempted_24h,
        'smtp_accepted_24h': smtp_accepted_24h,
        'failed_24h': failed_24h,
        'suppressed_24h': suppressed_24h,
        'pending_items': pending_items,
        'processing_items': processing_items,
        'digests_24h': digests_24h,
        'emails_saved_24h': emails_saved_24h,
        'avg_batch_size': round(items_sent_24h / digests_24h, 1) if digests_24h else 0.0,
        'quota_used_today': quota_used_today,
        'quota_soft_limit': soft_limit,
        'quota_daily_limit': BREVO_DAILY_LIMIT,
        'quota_pct': min(100, round((quota_used_today / BREVO_DAILY_LIMIT) * 100)) if BREVO_DAILY_LIMIT else 0,
        'last_run': last_run,
    }
