"""
Centralized atomic timer lifecycle, daily accumulation, availability auto-pause/auto-resume,
and local midnight rollover services for AetherSpace Time Tracking (TIME-FINAL-01).
"""

from datetime import datetime, time
import uuid as _uuid

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from bugs.models import Bug
from tasks.models import Task
from .models import PauseReason, TimeEntry, TimeEntryType, TimerStatus

User = get_user_model()

AUTO_AVAILABILITY_PAUSE_REASONS = (
    PauseReason.AUTO_AWAY,
    PauseReason.AUTO_OFFLINE,
    PauseReason.AUTO_OOO,
)

AVAILABILITY_TO_PAUSE_REASON = {
    'away': PauseReason.AUTO_AWAY,
    'offline': PauseReason.AUTO_OFFLINE,
    'ooo': PauseReason.AUTO_OOO,
}


def get_local_date_for_dt(dt):
    """Return the contributor's local calendar date for an aware or naive datetime."""
    if dt is None:
        return timezone.localdate()
    return timezone.localtime(dt).date() if timezone.is_aware(dt) else dt.date()


def get_local_today():
    return timezone.localdate()


def work_item_key(task_id=None, bug_code=''):
    """Stable key identifying a work item for daily consolidation and resumption."""
    clean_bug = (bug_code or '').strip()
    if clean_bug:
        return f"bug:{clean_bug}"
    if task_id:
        return f"task:{task_id}"
    return "general"


def work_item_key_for_entry(entry):
    return work_item_key(task_id=entry.task_id, bug_code=entry.linked_bug_code)


def _compute_local_end_of_day(work_date):
    tz = timezone.get_current_timezone()
    naive_eod = datetime.combine(work_date, time(23, 59, 59))
    return timezone.make_aware(naive_eod, tz)


def rollover_stale_timers_for_user(user, *, now=None):
    """
    Close any RUNNING or PAUSED timers belonging to a previous local calendar date.
    Preserves historical duration cleanly without modifying lifetime task estimates.
    Must be called inside transaction.atomic() when combined with other mutations.
    """
    ref_now = now or timezone.now()
    today = get_local_date_for_dt(ref_now)
    open_timers = list(
        TimeEntry.objects.filter(
            user=user,
            status__in=[TimerStatus.RUNNING, TimerStatus.PAUSED],
        ).order_by('started_at')
    )
    rolled = []
    for timer in open_timers:
        t_date = timer.work_date or get_local_date_for_dt(timer.started_at)
        if t_date < today:
            eod = _compute_local_end_of_day(t_date)
            if timer.status == TimerStatus.RUNNING or timer.is_running:
                resumed_ref = timer.last_resumed_at or timer.started_at
                cap_end = min(ref_now, eod) if eod >= resumed_ref else ref_now
                active_interval = max(0, int((cap_end - resumed_ref).total_seconds()))
                timer.accumulated_seconds += active_interval
                timer.ended_at = cap_end
            else:
                timer.ended_at = timer.paused_at or min(ref_now, eod)
            timer.work_date = t_date
            timer.duration_seconds = max(1, timer.accumulated_seconds)
            timer.status = TimerStatus.COMPLETED
            timer.pause_reason = PauseReason.AUTO_ROLLOVER
            timer.is_running = False
            timer.save(update_fields=[
                'work_date', 'ended_at', 'accumulated_seconds', 'duration_seconds',
                'status', 'pause_reason', 'is_running', 'updated_at',
            ])
            rolled.append(timer)
    return rolled


def get_prior_daily_seconds(workspace, user, target_date, *, task_id=None, bug_code='', exclude_entry_id=None):
    """
    Sum all persisted duration_seconds on `target_date` for the given (workspace, user, work_item).
    Excludes `exclude_entry_id` (usually the live RUNNING row) to prevent duplicate counting.
    """
    qs = TimeEntry.objects.filter(
        workspace=workspace,
        user=user,
        work_date=target_date,
    ).exclude(status=TimerStatus.RUNNING)
    if exclude_entry_id:
        qs = qs.exclude(id=exclude_entry_id)

    clean_bug = (bug_code or '').strip()
    if clean_bug:
        qs = qs.filter(description__contains=f"[Bug: {clean_bug}]")
    elif task_id:
        qs = qs.filter(task_id=task_id).exclude(description__contains="[Bug: ")
    else:
        qs = qs.filter(task__isnull=True).exclude(description__contains="[Bug: ")

    return int(qs.aggregate(total=Sum('duration_seconds'))['total'] or 0)


def resolve_and_validate_destination(workspace, user, *, task_id='', bug_code='', is_privileged=False):
    """
    Validate destination task/bug and RBAC BEFORE mutating any existing timer.
    Raises ValidationError (404-style missing) or PermissionDenied (403).
    """
    task = None
    clean_task = (task_id or '').strip()
    if clean_task:
        try:
            _uuid.UUID(str(clean_task))
            task = Task.objects.filter(workspace=workspace, id=clean_task).first()
        except (ValueError, TypeError, AttributeError):
            task = Task.objects.filter(workspace=workspace, task_code=clean_task).first()

        if not task:
            raise ValidationError("Selected task was not found.")
        if not is_privileged and task.assignee and task.assignee != user:
            raise PermissionDenied("You can only track time on tasks assigned to you.")

    validated_bug = None
    clean_bug = (bug_code or '').strip()
    if clean_bug:
        validated_bug = Bug.objects.filter(workspace=workspace, bug_code=clean_bug).first()
        if not validated_bug:
            raise ValidationError("Selected defect was not found.")
        if not is_privileged and validated_bug.assignee and validated_bug.assignee != user:
            raise PermissionDenied("You can only track time on bugs assigned to you.")
        if not task and validated_bug.linked_task:
            task = validated_bug.linked_task

    return task, validated_bug


def _set_user_available_if_needed(user):
    user_availability = getattr(user, 'availability_status', 'available')
    if user_availability in ['away', 'ooo', 'offline']:
        profile = getattr(user, 'profile', None)
        if profile:
            pref = profile.preferences or {}
            pref['status'] = 'available'
            profile.preferences = pref
            profile.save(update_fields=['preferences', 'updated_at'])
            user.__dict__.pop('_availability_status_cache', None)
            user_availability = 'available'
    return user_availability


def start_or_switch_timer(workspace, user, *, task_id='', bug_code='', category='', description='', is_privileged=False):
    """
    Validate destination FIRST, then atomically pause any active RUNNING timer
    (`AUTO_SWITCH`) and start a new RUNNING session for the target work item.
    Returns (new_entry, prior_daily_seconds, previous_timer, user_availability).
    """
    # 1. Validate BEFORE acquiring locks or mutating any existing timer
    task, validated_bug = resolve_and_validate_destination(
        workspace, user, task_id=task_id, bug_code=bug_code, is_privileged=is_privileged
    )

    tags = []
    final_category = (category or '').strip()
    if validated_bug:
        tags.append(f"[Bug: {validated_bug.bug_code}]")
        if not final_category or final_category == 'Development':
            final_category = 'Bug fixes'
    if final_category:
        tags.append(f"[{final_category}]")
    full_description = f"{' '.join(tags)} {(description or '').strip()}".strip() if tags else (description or '').strip()

    with transaction.atomic():
        # Serialize concurrent timer mutations per user
        User.objects.select_for_update().get(pk=user.pk)
        now = timezone.now()
        today = get_local_date_for_dt(now)

        # Roll over any stale timers from previous local days first
        rollover_stale_timers_for_user(user, now=now)

        # Pause any currently RUNNING timer (preserve its session history & accumulated seconds)
        previous_timer = None
        running_timers = list(
            TimeEntry.objects.select_for_update().filter(
                user=user,
                status=TimerStatus.RUNNING,
            )
        )
        for rt in running_timers:
            rt.pause(reason=PauseReason.AUTO_SWITCH)
            previous_timer = rt

        # Also clean up any legacy mismatched is_running=True rows
        legacy_running = TimeEntry.objects.select_for_update().filter(user=user, is_running=True)
        for lt in legacy_running:
            lt.pause(reason=PauseReason.AUTO_SWITCH)
            if previous_timer is None:
                previous_timer = lt

        # Calculate accumulated daily duration for the target work item BEFORE creating the new session
        prior_daily_seconds = get_prior_daily_seconds(
            workspace,
            user,
            today,
            task_id=task.id if task else None,
            bug_code=validated_bug.bug_code if validated_bug else '',
        )

        entry = TimeEntry.objects.create(
            workspace=workspace,
            user=user,
            task=task,
            description=full_description,
            started_at=now,
            last_resumed_at=now,
            work_date=today,
            status=TimerStatus.RUNNING,
            pause_reason='',
            is_running=True,
            entry_type=TimeEntryType.TIMER,
        )

        user_availability = _set_user_available_if_needed(user)

    return entry, prior_daily_seconds, previous_timer, user_availability


def pause_active_timer(workspace, user, reason=PauseReason.MANUAL):
    """Atomically pause the user's running timer in the workspace."""
    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.pk)
        rollover_stale_timers_for_user(user)
        active_timer = TimeEntry.objects.select_for_update().filter(
            workspace=workspace,
            user=user,
            status=TimerStatus.RUNNING,
        ).first()
        if not active_timer:
            active_timer = TimeEntry.objects.select_for_update().filter(
                workspace=workspace,
                user=user,
                is_running=True,
            ).first()
        if not active_timer:
            return None, 0
        active_timer.pause(reason=reason)
        prior_daily_seconds = get_prior_daily_seconds(
            workspace,
            user,
            active_timer.work_date or get_local_today(),
            task_id=active_timer.task_id,
            bug_code=active_timer.linked_bug_code,
            exclude_entry_id=active_timer.id,
        )
        return active_timer, prior_daily_seconds


def resume_paused_timer(workspace, user):
    """Atomically resume the most recent same-day paused timer in the workspace."""
    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.pk)
        rollover_stale_timers_for_user(user)
        today = get_local_today()
        # Refuse if another timer is already RUNNING across any workspace
        if TimeEntry.objects.filter(user=user, status=TimerStatus.RUNNING).exists():
            return None, 0, None

        paused_timer = TimeEntry.objects.select_for_update().filter(
            workspace=workspace,
            user=user,
            status=TimerStatus.PAUSED,
            work_date=today,
        ).exclude(
            pause_reason=PauseReason.AUTO_SWITCH,
        ).order_by('-paused_at', '-updated_at').first()
        if not paused_timer:
            return None, 0, None

        paused_timer.resume()
        prior_daily_seconds = get_prior_daily_seconds(
            workspace,
            user,
            today,
            task_id=paused_timer.task_id,
            bug_code=paused_timer.linked_bug_code,
            exclude_entry_id=paused_timer.id,
        )
        user_availability = _set_user_available_if_needed(user)
        return paused_timer, prior_daily_seconds, user_availability


def stop_active_timer(workspace, user):
    """
    Atomically stop and finalize the user's running or most recent paused timer,
    and finalize any previously switched/superseded (`AUTO_SWITCH`) paused timers
    in the same workspace so they cannot reappear as active after an explicit Stop.
    """
    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.pk)
        now = timezone.now()
        rollover_stale_timers_for_user(user, now=now)
        active_timer = TimeEntry.objects.select_for_update().filter(
            workspace=workspace,
            user=user,
            status=TimerStatus.RUNNING,
        ).first()
        if not active_timer:
            active_timer = TimeEntry.objects.select_for_update().filter(
                workspace=workspace,
                user=user,
                status=TimerStatus.PAUSED,
            ).exclude(
                pause_reason=PauseReason.AUTO_SWITCH,
            ).order_by('-paused_at', '-updated_at').first()
        if not active_timer:
            active_timer = TimeEntry.objects.select_for_update().filter(
                workspace=workspace,
                user=user,
                status=TimerStatus.PAUSED,
                pause_reason=PauseReason.AUTO_SWITCH,
            ).order_by('-paused_at', '-updated_at').first()
        if not active_timer:
            active_timer = TimeEntry.objects.select_for_update().filter(
                workspace=workspace,
                user=user,
                is_running=True,
            ).first()
        if not active_timer:
            return None
        active_timer.stop()

        # Finalize any previously switched/superseded paused timers in this workspace
        superseded_timers = list(
            TimeEntry.objects.select_for_update().filter(
                workspace=workspace,
                user=user,
                status=TimerStatus.PAUSED,
                pause_reason=PauseReason.AUTO_SWITCH,
            ).exclude(id=active_timer.id)
        )
        for st in superseded_timers:
            st.ended_at = st.paused_at or now
            st.duration_seconds = max(1, st.accumulated_seconds)
            st.status = TimerStatus.COMPLETED
            st.is_running = False
            st.save(update_fields=[
                'ended_at', 'duration_seconds', 'status', 'is_running', 'updated_at',
            ])
        return active_timer


def handle_availability_change_timers(user, new_status):
    """
    Availability-driven timer transitions:
    - Away / Offline / Out of Office: auto-pause any RUNNING timer with explicit AUTO_* reason.
    - Available: auto-resume ONLY the most recent same-day timer paused by AUTO_AWAY/AUTO_OFFLINE/AUTO_OOO.
      MANUAL pauses are strictly preserved.
    """
    with transaction.atomic():
        User.objects.select_for_update().get(pk=user.pk)
        now = timezone.now()
        today = get_local_date_for_dt(now)
        rollover_stale_timers_for_user(user, now=now)

        if new_status in AVAILABILITY_TO_PAUSE_REASON:
            reason = AVAILABILITY_TO_PAUSE_REASON[new_status]
            running = list(
                TimeEntry.objects.select_for_update().filter(
                    user=user,
                    status=TimerStatus.RUNNING,
                )
            )
            for timer in running:
                timer.pause(reason=reason)
            return {'action': 'auto_paused', 'count': len(running), 'reason': reason}

        if new_status == 'available':
            if TimeEntry.objects.filter(user=user, status=TimerStatus.RUNNING).exists():
                return {'action': 'none', 'count': 0, 'reason': 'already_running'}
            auto_paused = TimeEntry.objects.select_for_update().filter(
                user=user,
                status=TimerStatus.PAUSED,
                work_date=today,
                pause_reason__in=AUTO_AVAILABILITY_PAUSE_REASONS,
            ).order_by('-paused_at', '-updated_at').first()
            if auto_paused:
                auto_paused.resume()
                return {'action': 'auto_resumed', 'count': 1, 'timer_id': str(auto_paused.id)}
            return {'action': 'none', 'count': 0, 'reason': 'manual_or_none'}

    return {'action': 'none', 'count': 0}
