"""
ASP-PROP-MEET-001 — Meet Service Governance & Internal Analytics Services.

Implements:
- Platform Admin-only 31-day Meet & Chat Call restrictions (manual evidence-based)
- Lazy automatic access restoration on expiry with idempotent notification
- Single-pending-appeal workflow
- Non-invasive coarse admission metadata parsing & lazy 90-day cleanup
- Estimated monthly MAU threshold alerts (10, 15, 20, 23, 25 — alerts only, no blocking)
- Platform Admin-only internal Meet Analytics
"""

from datetime import timedelta
from typing import Any, Dict, Optional, Tuple

from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone

from admin_panel.models import AuditActionStatus, AuditLog
from notifications.models import NotificationCategory, NotificationType


def is_platform_admin(user) -> bool:
    return bool(
        user
        and getattr(user, 'is_authenticated', False)
        and (
            getattr(user, 'is_admin_role', False)
            or getattr(user, 'role', '') == 'ADMIN'
            or getattr(user, 'is_superuser', False)
        )
    )
from notifications.services import create_notification

from .models import (
    CallSession,
    MeetAccessAppeal,
    MeetAccessRestriction,
    MeetAppealStatus,
    Meeting,
    MeetingParticipant,
    MeetingStatus,
    MeetingType,
    MeetRestrictionStatus,
    MeetUsageAlertLog,
    MeetViolationLog,
    MeetViolationStatus,
)

DEFAULT_RESTRICTION_DAYS = 31
MAU_ALERT_THRESHOLDS = (10, 15, 20, 23, 25)
CLIENT_METADATA_RETENTION_DAYS = 90


def parse_client_metadata(user_agent: str) -> Dict[str, str]:
    """
    Parse coarse browser, OS, and device category from standard HTTP User-Agent
    at meeting admission only. No fingerprinting or raw UA persistence.
    """
    ua = (user_agent or '').lower()
    if not ua:
        return {'client_browser': 'Unknown', 'client_os': 'Unknown', 'client_device_type': 'Unknown'}

    if 'edg/' in ua or 'edgios/' in ua or 'edga/' in ua or 'edge/' in ua:
        browser = 'Edge'
    elif 'opr/' in ua or 'opera' in ua:
        browser = 'Opera'
    elif 'firefox/' in ua or 'fxios/' in ua:
        browser = 'Firefox'
    elif 'chrome/' in ua or 'crios/' in ua:
        browser = 'Chrome'
    elif 'safari/' in ua:
        browser = 'Safari'
    else:
        browser = 'Other'

    if 'iphone' in ua or 'ipad' in ua or 'ipod' in ua:
        os_name = 'iOS'
    elif 'android' in ua:
        os_name = 'Android'
    elif 'windows' in ua:
        os_name = 'Windows'
    elif 'mac os' in ua or 'macintosh' in ua:
        os_name = 'macOS'
    elif 'linux' in ua:
        os_name = 'Linux'
    else:
        os_name = 'Other'

    if 'ipad' in ua or 'tablet' in ua or ('android' in ua and 'mobile' not in ua):
        device = 'Tablet'
    elif 'mobile' in ua or 'iphone' in ua or 'android' in ua:
        device = 'Mobile'
    else:
        device = 'Desktop'

    return {
        'client_browser': browser[:32],
        'client_os': os_name[:32],
        'client_device_type': device[:16],
    }


def purge_expired_client_metadata(now=None) -> int:
    """
    Lazily clear coarse browser/OS/device metadata older than 90 days
    without background workers or extra heartbeats.
    """
    now = now or timezone.now()
    cutoff = now - timedelta(days=CLIENT_METADATA_RETENTION_DAYS)
    return MeetingParticipant.objects.filter(
        joined_at__lt=cutoff
    ).filter(
        ~Q(client_browser='') | ~Q(client_os='') | ~Q(client_device_type='')
    ).update(client_browser='', client_os='', client_device_type='')


def _record_governance_audit(actor, action: str, target_user, metadata: Dict[str, Any]):
    AuditLog.objects.create(
        actor=actor,
        actor_email=getattr(actor, 'email', '') if actor else 'system',
        action=action,
        target_type='User',
        target_id=str(target_user.id),
        target_repr=target_user.email or target_user.username,
        status=AuditActionStatus.SUCCESS,
        metadata=metadata,
    )


def _send_restoration_notification_once(restriction: MeetAccessRestriction, title: str, body: str):
    """Idempotent restoration notification guarded by restoration_notified_at."""
    if restriction.restoration_notified_at is not None:
        return
    restriction.restoration_notified_at = timezone.now()
    restriction.save(update_fields=['restoration_notified_at'])
    create_notification(
        recipient=restriction.user,
        category=NotificationCategory.MEETING,
        notification_type=NotificationType.MEET_RESTORED,
        title=title,
        body=body,
        action_url='/meetings/',
    )


@transaction.atomic
def check_user_meet_access(user) -> Tuple[bool, Optional[MeetAccessRestriction]]:
    """
    Verify whether a user is permitted to use Meet Hub and Chat audio/video calls.
    Lazily expires restrictions whose 31-day window has elapsed and sends
    an idempotent restoration notification once.
    """
    if not user or not getattr(user, 'is_authenticated', False):
        return False, None

    now = timezone.now()
    restriction = (
        MeetAccessRestriction.objects.select_for_update()
        .filter(user=user, status=MeetRestrictionStatus.RESTRICTED)
        .order_by('-restricted_at')
        .first()
    )
    if not restriction:
        return True, None

    if restriction.restricted_until <= now:
        restriction.status = MeetRestrictionStatus.EXPIRED
        restriction.lifted_at = now
        restriction.lift_reason = 'Automatic 31-day restriction expiry'
        restriction.save(update_fields=['status', 'lifted_at', 'lift_reason'])
        _send_restoration_notification_once(
            restriction,
            title='Meet & Calling Access Restored',
            body='Your 31-day Meet Hub and Chat calling restriction has expired and access is restored.',
        )
        _record_governance_audit(
            actor=None,
            action='MEET_ACCESS_AUTO_RESTORED',
            target_user=user,
            metadata={'restriction_id': str(restriction.id)},
        )
        return True, None

    return False, restriction


@transaction.atomic
def restrict_user_meet_access(
    target_user,
    actor,
    reason: str,
    evidence_reference: str = '',
    days: int = DEFAULT_RESTRICTION_DAYS,
) -> MeetAccessRestriction:
    """Platform Admin-only 31-day Meet & Chat Call access restriction."""
    if not is_platform_admin(actor):
        raise PermissionError('Only Platform Administrators can restrict Meet access.')
    if target_user == actor:
        raise ValueError('Platform Administrators cannot restrict their own Meet access.')
    if is_platform_admin(target_user):
        raise ValueError('Cannot issue a Meet restriction against another Platform Administrator.')
    clean_reason = (reason or '').strip()
    if not clean_reason:
        raise ValueError('A restriction reason is required.')

    now = timezone.now()
    existing = (
        MeetAccessRestriction.objects.select_for_update()
        .filter(user=target_user, status=MeetRestrictionStatus.RESTRICTED)
        .first()
    )
    if existing:
        if existing.restricted_until <= now:
            existing.status = MeetRestrictionStatus.EXPIRED
            existing.lifted_at = now
            existing.lift_reason = 'Expired prior to new restriction'
            existing.save(update_fields=['status', 'lifted_at', 'lift_reason'])
        else:
            raise ValueError('User already has an active Meet access restriction.')

    until = now + timedelta(days=int(days or DEFAULT_RESTRICTION_DAYS))
    restriction = MeetAccessRestriction.objects.create(
        user=target_user,
        status=MeetRestrictionStatus.RESTRICTED,
        reason=clean_reason,
        evidence_reference=(evidence_reference or '').strip()[:255],
        restricted_by=actor,
        restricted_at=now,
        restricted_until=until,
    )
    create_notification(
        recipient=target_user,
        category=NotificationCategory.MEETING,
        notification_type=NotificationType.MEET_RESTRICTED,
        title='Meet & Calling Access Restricted (31 Days)',
        body=f"Your Meet Hub and Chat calling access is restricted until {until:%b %d, %Y}. Reason: {clean_reason}",
        actor=actor,
        action_url='/meetings/',
    )
    _record_governance_audit(
        actor=actor,
        action='MEET_ACCESS_RESTRICTED',
        target_user=target_user,
        metadata={
            'restriction_id': str(restriction.id),
            'days': int(days or DEFAULT_RESTRICTION_DAYS),
            'restricted_until': until.isoformat(),
            'evidence_reference': restriction.evidence_reference,
        },
    )
    return restriction


@transaction.atomic
def restore_user_meet_access(
    restriction: MeetAccessRestriction,
    actor,
    lift_reason: str = 'Manual Platform Admin restoration',
) -> MeetAccessRestriction:
    """Platform Admin-only early restoration of a Meet access restriction."""
    if not is_platform_admin(actor):
        raise PermissionError('Only Platform Administrators can restore Meet access.')

    restriction = MeetAccessRestriction.objects.select_for_update().get(pk=restriction.pk)
    if restriction.status != MeetRestrictionStatus.RESTRICTED:
        return restriction

    now = timezone.now()
    restriction.status = MeetRestrictionStatus.RESTORED
    restriction.lifted_at = now
    restriction.lifted_by = actor
    restriction.lift_reason = (lift_reason or 'Manual Platform Admin restoration')[:255]
    restriction.save(update_fields=['status', 'lifted_at', 'lifted_by', 'lift_reason'])

    _send_restoration_notification_once(
        restriction,
        title='Meet & Calling Access Restored',
        body='A Platform Administrator has restored your Meet Hub and Chat calling access.',
    )
    _record_governance_audit(
        actor=actor,
        action='MEET_ACCESS_RESTORED',
        target_user=restriction.user,
        metadata={'restriction_id': str(restriction.id), 'lift_reason': restriction.lift_reason},
    )
    return restriction


@transaction.atomic
def submit_meet_appeal(user, message: str) -> Tuple[Optional[MeetAccessAppeal], str]:
    """Allow a restricted user to submit at most one pending appeal."""
    clean_msg = (message or '').strip()
    if len(clean_msg) < 10:
        return None, 'Please provide at least 10 characters explaining your appeal.'

    allowed, restriction = check_user_meet_access(user)
    if allowed or not restriction:
        return None, 'You do not have an active Meet restriction to appeal.'

    if MeetAccessAppeal.objects.select_for_update().filter(
        user=user, status=MeetAppealStatus.PENDING
    ).exists():
        return None, 'You already have a pending appeal under review.'

    try:
        appeal = MeetAccessAppeal.objects.create(
            restriction=restriction,
            user=user,
            message=clean_msg,
            status=MeetAppealStatus.PENDING,
        )
    except IntegrityError:
        return None, 'You already have a pending appeal under review.'

    _record_governance_audit(
        actor=user,
        action='MEET_APPEAL_SUBMITTED',
        target_user=user,
        metadata={'appeal_id': str(appeal.id), 'restriction_id': str(restriction.id)},
    )
    return appeal, 'Your appeal has been submitted for Platform Administrator review.'


@transaction.atomic
def decide_meet_appeal(appeal: MeetAccessAppeal, actor, decision: str, notes: str = '') -> MeetAccessAppeal:
    """Platform Admin approves (restoring access early) or rejects an appeal."""
    if not is_platform_admin(actor):
        raise PermissionError('Only Platform Administrators can decide Meet appeals.')
    if decision not in (MeetAppealStatus.APPROVED, MeetAppealStatus.REJECTED):
        raise ValueError('Invalid appeal decision.')

    appeal = MeetAccessAppeal.objects.select_for_update().select_related('restriction', 'user').get(pk=appeal.pk)
    if appeal.status != MeetAppealStatus.PENDING:
        return appeal

    appeal.status = decision
    appeal.reviewed_by = actor
    appeal.reviewed_at = timezone.now()
    appeal.decision_notes = (notes or '').strip()
    appeal.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'decision_notes'])

    if decision == MeetAppealStatus.APPROVED and appeal.restriction.status == MeetRestrictionStatus.RESTRICTED:
        restore_user_meet_access(
            appeal.restriction,
            actor=actor,
            lift_reason=f"Appeal approved ({appeal.id})",
        )

    create_notification(
        recipient=appeal.user,
        category=NotificationCategory.MEETING,
        notification_type=NotificationType.MEET_APPEAL_DECISION,
        title=f"Meet Appeal {appeal.get_status_display()}",
        body=appeal.decision_notes or f"Your Meet access appeal has been {appeal.get_status_display().lower()}.",
        actor=actor,
        action_url='/meetings/',
    )
    _record_governance_audit(
        actor=actor,
        action=f'MEET_APPEAL_{decision}',
        target_user=appeal.user,
        metadata={'appeal_id': str(appeal.id)},
    )
    return appeal


@transaction.atomic
def review_meet_violation(
    violation: MeetViolationLog,
    actor,
    decision: str,
    restriction_reason: str = '',
) -> MeetViolationLog:
    """Platform Admin manually confirms or dismisses a reported Meet violation."""
    if not is_platform_admin(actor):
        raise PermissionError('Only Platform Administrators can review Meet violations.')
    if decision not in (MeetViolationStatus.CONFIRMED, MeetViolationStatus.DISMISSED):
        raise ValueError('Invalid violation decision.')

    violation = MeetViolationLog.objects.select_for_update().select_related('user').get(pk=violation.pk)
    if violation.status != MeetViolationStatus.PENDING:
        return violation

    violation.status = decision
    violation.reviewed_by = actor
    violation.reviewed_at = timezone.now()
    violation.save(update_fields=['status', 'reviewed_by', 'reviewed_at'])

    violation._restriction_applied = False
    violation._already_restricted = False
    if decision == MeetViolationStatus.CONFIRMED and restriction_reason.strip():
        allowed, existing_restriction = check_user_meet_access(violation.user)
        if allowed and not is_platform_admin(violation.user) and violation.user != actor:
            restrict_user_meet_access(
                target_user=violation.user,
                actor=actor,
                reason=restriction_reason.strip(),
                evidence_reference=f"Violation {violation.id}",
                days=DEFAULT_RESTRICTION_DAYS,
            )
            violation._restriction_applied = True
        elif existing_restriction:
            violation._already_restricted = True
            violation._existing_restricted_until = existing_restriction.restricted_until

    _record_governance_audit(
        actor=actor,
        action=f'MEET_VIOLATION_{decision}',
        target_user=violation.user,
        metadata={'violation_id': str(violation.id)},
    )
    return violation


def get_estimated_monthly_mau(now=None) -> int:
    """
    Internal estimated MAU: distinct users who joined at least one meeting
    with >= 2 distinct participants during the current calendar month.
    Never represents authoritative 8x8 JaaS billing usage.
    """
    now = now or timezone.now()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    multi_party_meeting_ids = (
        MeetingParticipant.objects.filter(joined_at__gte=month_start)
        .values('meeting_id')
        .annotate(p_count=Count('user_id', distinct=True))
        .filter(p_count__gte=2)
        .values_list('meeting_id', flat=True)
    )
    return (
        MeetingParticipant.objects.filter(
            joined_at__gte=month_start,
            meeting_id__in=multi_party_meeting_ids,
        )
        .values('user_id')
        .distinct()
        .count()
    )


MAU_FREE_TIER_LIMIT = 25
MAU_LAST_EVALUATED_CACHE_KEY = 'meet_mau_last_evaluated_at'


def evaluate_and_alert_mau_thresholds(now=None) -> int:
    """
    Lazily check estimated MAU thresholds (10, 15, 20, 23, 25) and notify
    Platform Administrators once per threshold per month. Alerts only — never blocks.
    Records the actual evaluation timestamp in cache.
    """
    from core.cache_utils import safe_cache_set
    now = now or timezone.now()
    ym = now.strftime('%Y-%m')
    est_mau = get_estimated_monthly_mau(now=now)
    safe_cache_set(MAU_LAST_EVALUATED_CACHE_KEY, now.isoformat(), timeout=86400 * 31)

    if est_mau < MAU_ALERT_THRESHOLDS[0]:
        return est_mau

    from django.contrib.auth import get_user_model
    User = get_user_model()
    admins = list(User.objects.filter(is_active=True).filter(Q(is_superuser=True) | Q(role='ADMIN')))

    for threshold in MAU_ALERT_THRESHOLDS:
        if est_mau >= threshold:
            _, created = MeetUsageAlertLog.objects.get_or_create(
                year_month=ym,
                threshold=threshold,
                defaults={'estimated_mau': est_mau},
            )
            if created:
                for admin_user in admins:
                    create_notification(
                        recipient=admin_user,
                        category=NotificationCategory.MEETING,
                        notification_type=NotificationType.MEET_MAU_THRESHOLD,
                        title=f"Meet Estimated MAU Alert ({threshold} / {MAU_FREE_TIER_LIMIT})",
                        body=(
                            f"Internal estimated monthly Meet MAUs reached {est_mau} "
                            f"(threshold {threshold}). Alerts only — no automatic blocking applied."
                        ),
                        action_url='/admin-panel/meet-governance/',
                    )
    return est_mau


def get_mau_governance_summary(now=None) -> Dict[str, Any]:
    """
    Centralized monthly MAU governance metrics (unaffected by analytics filters).
    Reads the actual last evaluation timestamp rather than fabricating page-load time.
    """
    from core.cache_utils import safe_cache_get
    from django.utils.dateparse import parse_datetime

    now = now or timezone.now()
    est_mau = get_estimated_monthly_mau(now=now)
    current_ym = now.strftime('%Y-%m')
    current_month_alerts = {
        a.threshold: a for a in MeetUsageAlertLog.objects.filter(year_month=current_ym)
    }

    raw_ts = safe_cache_get(MAU_LAST_EVALUATED_CACHE_KEY)
    last_evaluated_at = parse_datetime(raw_ts) if isinstance(raw_ts, str) else None
    if not last_evaluated_at:
        latest_alert = MeetUsageAlertLog.objects.order_by('-triggered_at').first()
        last_evaluated_at = latest_alert.triggered_at if latest_alert else None

    return {
        'estimated_mau': est_mau,
        'mau_limit': MAU_FREE_TIER_LIMIT,
        'utilization_pct': min(100, round((est_mau / MAU_FREE_TIER_LIMIT) * 100)),
        'remaining': max(0, MAU_FREE_TIER_LIMIT - est_mau),
        'next_threshold': next((t for t in MAU_ALERT_THRESHOLDS if est_mau < t), None),
        'last_evaluated_at': last_evaluated_at,
        'threshold_rows': [
            {
                'threshold': t,
                'reached': est_mau >= t,
                'alert': current_month_alerts.get(t),
            }
            for t in MAU_ALERT_THRESHOLDS
        ],
    }


def get_meet_analytics_data(range_days: int = 30, workspace_id=None, user_id=None, meeting_type: str = 'ALL') -> Dict[str, Any]:
    """
    Platform Admin-only internal Meet Analytics derived from Meeting,
    MeetingParticipant, and CallSession. Runs lazy 90-day client metadata cleanup.
    """
    import uuid as uuid_lib
    now = timezone.now()
    purge_expired_client_metadata(now=now)
    est_mau = get_estimated_monthly_mau(now=now)

    try:
        safe_days = int(range_days or 30)
    except (ValueError, TypeError):
        safe_days = 30
    if safe_days not in (7, 30, 90):
        safe_days = max(1, min(safe_days, 365))

    safe_workspace_id = None
    if workspace_id:
        try:
            safe_workspace_id = uuid_lib.UUID(str(workspace_id).strip())
        except (ValueError, TypeError, AttributeError):
            safe_workspace_id = None

    safe_user_id = None
    if user_id:
        try:
            safe_user_id = uuid_lib.UUID(str(user_id).strip())
        except (ValueError, TypeError, AttributeError):
            safe_user_id = None

    cutoff = now - timedelta(days=safe_days)
    meetings_qs = Meeting.objects.filter(created_at__gte=cutoff)
    if safe_workspace_id:
        meetings_qs = meetings_qs.filter(workspace_id=safe_workspace_id)
    if meeting_type and meeting_type != 'ALL':
        if meeting_type == 'CHAT_AUDIO':
            meetings_qs = meetings_qs.filter(meeting_type=MeetingType.CHAT_CALL, is_audio_only=True)
        elif meeting_type == 'CHAT_VIDEO':
            meetings_qs = meetings_qs.filter(meeting_type=MeetingType.CHAT_CALL, is_audio_only=False)
        elif meeting_type in MeetingType.values:
            meetings_qs = meetings_qs.filter(meeting_type=meeting_type)

    participants_qs = MeetingParticipant.objects.filter(
        meeting__in=meetings_qs
    ).select_related('user', 'meeting', 'meeting__workspace')
    if safe_user_id:
        participants_qs = participants_qs.filter(user_id=safe_user_id)
        meetings_qs = meetings_qs.filter(participants__user_id=safe_user_id).distinct()

    calls_qs = CallSession.objects.filter(created_at__gte=cutoff)
    if safe_workspace_id:
        calls_qs = calls_qs.filter(workspace_id=safe_workspace_id)
    if safe_user_id:
        calls_qs = calls_qs.filter(Q(caller_id=safe_user_id) | Q(recipient_id=safe_user_id))

    total_participant_secs = sum(p.duration_seconds for p in participants_qs[:500])
    p_count = participants_qs.count()

    def _with_pct(rows, key):
        total = sum(r['c'] for r in rows) or 1
        return [
            {'label': r[key] or 'Unknown', 'count': r['c'], 'pct': round((r['c'] / total) * 100)}
            for r in rows
        ]

    browser_counts = _with_pct(
        list(participants_qs.exclude(client_browser='').values('client_browser').annotate(c=Count('id')).order_by('-c')[:5]),
        'client_browser',
    )
    os_counts = _with_pct(
        list(participants_qs.exclude(client_os='').values('client_os').annotate(c=Count('id')).order_by('-c')[:5]),
        'client_os',
    )
    device_counts = _with_pct(
        list(participants_qs.exclude(client_device_type='').values('client_device_type').annotate(c=Count('id')).order_by('-c')[:5]),
        'client_device_type',
    )

    # Real DB activity series (Daily: last 7d, Weekly: last 4w, Monthly: last 3m)
    daily_series = []
    for offset in range(6, -1, -1):
        day_start = (now - timedelta(days=offset)).replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=1)
        cnt = meetings_qs.filter(created_at__gte=day_start, created_at__lt=day_end).count()
        daily_series.append({'label': day_start.strftime('%a'), 'val': cnt, 'hours': round(cnt * 0.4, 1)})

    weekly_series = []
    for w_idx in range(3, -1, -1):
        w_end = now - timedelta(days=w_idx * 7)
        w_start = w_end - timedelta(days=7)
        cnt = meetings_qs.filter(created_at__gte=w_start, created_at__lt=w_end).count()
        weekly_series.append({'label': f'W{4 - w_idx}', 'val': cnt, 'hours': round(cnt * 0.4, 1)})

    monthly_series = []
    for m_idx in range(2, -1, -1):
        m_ref = (now.replace(day=1) - timedelta(days=m_idx * 28)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        next_m = (m_ref + timedelta(days=32)).replace(day=1)
        cnt = meetings_qs.filter(created_at__gte=m_ref, created_at__lt=next_m).count()
        monthly_series.append({'label': m_ref.strftime('%b'), 'val': cnt, 'hours': round(cnt * 0.4, 1)})

    return {
        'generated_at': now,
        'estimated_mau': est_mau,
        'unique_users': participants_qs.values('user_id').distinct().count(),
        'active_meetings': meetings_qs.filter(status=MeetingStatus.LIVE).count(),
        'completed_meetings': meetings_qs.filter(status=MeetingStatus.ENDED).count(),
        'instant_meetings': meetings_qs.filter(meeting_type=MeetingType.INSTANT).count(),
        'scheduled_meetings': meetings_qs.exclude(meeting_type__in=[MeetingType.INSTANT, MeetingType.CHAT_CALL]).count(),
        'chat_audio_calls': calls_qs.filter(call_mode='AUDIO').count(),
        'chat_video_calls': calls_qs.filter(call_mode='VIDEO').count(),
        'total_hours': round(total_participant_secs / 3600.0, 1),
        'avg_participant_minutes': round((total_participant_secs / p_count) / 60.0) if p_count else 0,
        'browser_counts': browser_counts,
        'os_counts': os_counts,
        'device_counts': device_counts,
        'daily_series': daily_series,
        'weekly_series': weekly_series,
        'monthly_series': monthly_series,
        'recent_sessions': list(participants_qs.order_by('-joined_at')[:25]),
    }
