import calendar as py_calendar
import mimetypes
from datetime import datetime, date, time, timedelta
from django.utils import timezone
from django.urls import reverse
from django.core.signing import TimestampSigner, BadSignature, SignatureExpired
from django.db import transaction
from django.db.models import Q

from tasks.models import Task, TaskStatus
from bugs.models import Bug, BugStatus
from meetings.models import Meeting, MeetingStatus
from files.models import StoredFile, FileCategory
from files.services import SupabaseStorageService, compute_sha256, detect_file_category, sanitize_filename
from .models import (
    CalendarEvent, CalendarEventType, CalendarEventAttendee,
    EventStatus, CalendarEventAttachment
)


def get_unified_schedule_items(workspace, start_date, end_date, categories=None, member_id=None):
    """
    Fetches and unifies schedule items across CalendarEvents, Tasks, Bugs, and Meetings
    for a given workspace and date range.
    """
    items = []
    current_tz = timezone.get_current_timezone()

    dt_start = timezone.make_aware(datetime.combine(start_date, time(0, 0, 0)), current_tz)
    dt_end = timezone.make_aware(datetime.combine(end_date, time(23, 59, 59)), current_tz)

    active_cats = categories if categories is not None else ['events', 'tasks', 'bugs', 'meetings', 'milestones']

    # 1. Calendar Events (Events, Milestones, and Meeting-linked CalendarEvents)
    if 'events' in active_cats or 'milestones' in active_cats or 'meetings' in active_cats:
        events_qs = CalendarEvent.objects.filter(
            workspace=workspace,
            start_at__lte=dt_end,
            end_at__gte=dt_start
        ).exclude(status=EventStatus.CANCELLED).select_related('created_by', 'linked_task', 'linked_bug', 'linked_meeting')

        if member_id:
            events_qs = events_qs.filter(Q(created_by_id=member_id) | Q(attendees__user_id=member_id)).distinct()

        for ev in events_qs:
            is_milestone = (ev.event_type == CalendarEventType.MILESTONE)
            is_meeting_event = (ev.event_type == CalendarEventType.MEETING or ev.linked_meeting_id is not None)
            if is_milestone:
                if 'milestones' not in active_cats:
                    continue
                category = 'milestone'
                color = 'amber'
            elif is_meeting_event:
                if 'meetings' not in active_cats:
                    continue
                category = 'meeting'
                color = 'purple'
            else:
                if 'events' not in active_cats:
                    continue
                category = 'event'
                color = 'blue'

            local_start = ev.start_at.astimezone(current_tz)
            local_end = ev.end_at.astimezone(current_tz)

            time_str = "All day" if ev.is_all_day else f"{local_start.strftime('%I:%M %p')} - {local_end.strftime('%I:%M %p')}"
            short_time = "All day" if ev.is_all_day else local_start.strftime('%I:%M %p')

            items.append({
                'id': f"event-{ev.id}",
                'raw_id': str(ev.id),
                'title': ev.title,
                'date': local_start.date(),
                'end_date': local_end.date(),
                'start_time': short_time,
                'time_display': time_str,
                'is_all_day': ev.is_all_day,
                'category': category,
                'category_label': 'Milestone' if is_milestone else ('Meeting' if is_meeting_event else 'Event'),
                'color': color,
                'code': '',
                'priority': '',
                'status': ev.get_status_display(),
                'assignee_name': ev.created_by.get_full_name() or ev.created_by.username if ev.created_by else 'Workspace',
                'assignee_initials': (ev.created_by.get_full_name() or ev.created_by.username)[:2].upper() if ev.created_by else 'WS',
                'detail_url': reverse('calendars:event_detail', kwargs={'slug': workspace.slug, 'event_id': ev.id}),
                'model_obj': ev,
                'dt_sort': ev.start_at
            })

    # 2. Tasks with due dates
    if 'tasks' in active_cats:
        tasks_qs = Task.objects.filter(
            workspace=workspace,
            due_date__gte=start_date,
            due_date__lte=end_date
        ).select_related('assignee')

        if member_id:
            tasks_qs = tasks_qs.filter(assignee_id=member_id)

        for t in tasks_qs:
            items.append({
                'id': f"task-{t.id}",
                'raw_id': str(t.id),
                'title': t.title,
                'date': t.due_date,
                'end_date': t.due_date,
                'start_time': 'Due',
                'time_display': 'Due by End of Day',
                'is_all_day': True,
                'category': 'task',
                'category_label': 'Task',
                'color': 'emerald',
                'code': t.task_code,
                'priority': t.get_priority_display(),
                'status': t.get_status_display(),
                'assignee_name': t.assignee.get_full_name() or t.assignee.username if t.assignee else 'Unassigned',
                'assignee_initials': (t.assignee.get_full_name() or t.assignee.username)[:2].upper() if t.assignee else 'UN',
                'detail_url': reverse('tasks:task_detail', kwargs={'slug': workspace.slug, 'task_code': t.task_code}),
                'model_obj': t,
                'dt_sort': timezone.make_aware(datetime.combine(t.due_date, time(17, 0, 0)), current_tz)
            })

    # 3. Bugs with due dates
    if 'bugs' in active_cats:
        bugs_qs = Bug.objects.filter(
            workspace=workspace,
            due_date__gte=start_date,
            due_date__lte=end_date
        ).select_related('assignee')

        if member_id:
            bugs_qs = bugs_qs.filter(assignee_id=member_id)

        for b in bugs_qs:
            items.append({
                'id': f"bug-{b.id}",
                'raw_id': str(b.id),
                'title': b.title,
                'date': b.due_date,
                'end_date': b.due_date,
                'start_time': 'Due',
                'time_display': 'Due by End of Day',
                'is_all_day': True,
                'category': 'bug',
                'category_label': 'Bug',
                'color': 'rose',
                'code': b.bug_code,
                'priority': b.get_priority_display(),
                'status': b.get_status_display(),
                'assignee_name': b.assignee.get_full_name() or b.assignee.username if b.assignee else 'Unassigned',
                'assignee_initials': (b.assignee.get_full_name() or b.assignee.username)[:2].upper() if b.assignee else 'UN',
                'detail_url': reverse('bugs:bug_detail', kwargs={'slug': workspace.slug, 'bug_code': b.bug_code}),
                'model_obj': b,
                'dt_sort': timezone.make_aware(datetime.combine(b.due_date, time(17, 0, 0)), current_tz)
            })

    # 4. Meetings (excluding private Chat calls & any Meeting already represented by a linked CalendarEvent)
    if 'meetings' in active_cats:
        from meetings.services import get_meethub_meetings_base_queryset
        linked_meeting_ids = CalendarEvent.objects.filter(
            workspace=workspace,
            linked_meeting__isnull=False
        ).values_list('linked_meeting_id', flat=True)
        meets_qs = get_meethub_meetings_base_queryset(workspace=workspace).filter(
            scheduled_start__lte=dt_end,
            scheduled_start__gte=dt_start
        ).exclude(status=MeetingStatus.CANCELLED).exclude(id__in=linked_meeting_ids).select_related('host')

        if member_id:
            meets_qs = meets_qs.filter(
                Q(host_id=member_id) | Q(participants__user_id=member_id) | Q(invites__user_id=member_id)
            ).distinct()

        for m in meets_qs:
            local_start = m.scheduled_start.astimezone(current_tz)
            local_end = m.scheduled_end.astimezone(current_tz) if m.scheduled_end else local_start + timedelta(minutes=30)
            time_str = f"{local_start.strftime('%I:%M %p')} - {local_end.strftime('%I:%M %p')}"
            short_time = local_start.strftime('%I:%M %p')

            items.append({
                'id': f"meeting-{m.id}",
                'raw_id': str(m.id),
                'title': m.title,
                'date': local_start.date(),
                'end_date': local_end.date(),
                'start_time': short_time,
                'time_display': time_str,
                'is_all_day': False,
                'category': 'meeting',
                'category_label': 'Meeting',
                'color': 'purple',
                'code': m.meeting_code,
                'priority': '',
                'status': m.get_status_display(),
                'assignee_name': m.host.get_full_name() or m.host.username if m.host else 'Host',
                'assignee_initials': (m.host.get_full_name() or m.host.username)[:2].upper() if m.host else 'MT',
                'detail_url': reverse('meetings:meeting_detail', kwargs={'slug': workspace.slug, 'meeting_code': m.meeting_code}),
                'model_obj': m,
                'dt_sort': m.scheduled_start
            })

    # Sort chronological
    items.sort(key=lambda x: x['dt_sort'])
    return items


def build_month_calendar_matrix(workspace, year, month, target_date=None, categories=None, member_id=None):
    """
    Builds a 7-column grid matrix for Sunday to Saturday with all padding days
    and attached schedule items.
    """
    today = timezone.localdate()
    if target_date is None:
        target_date = today

    # Determine first day and number of days in the month
    # py_calendar.monthrange returns (weekday_of_first_day, number_of_days)
    # Note: in Python calendar, Monday is 0, Sunday is 6.
    first_weekday, num_days = py_calendar.monthrange(year, month)
    # Convert to Sunday = 0
    first_sunday_col = (first_weekday + 1) % 7

    # Calculate grid boundaries
    first_date_of_month = date(year, month, 1)
    last_date_of_month = date(year, month, num_days)

    grid_start_date = first_date_of_month - timedelta(days=first_sunday_col)

    # 42 days total (6 rows of 7 days) to ensure consistent card heights
    total_cells = 42
    grid_end_date = grid_start_date + timedelta(days=total_cells - 1)

    # Fetch all items across this grid range
    all_items = get_unified_schedule_items(
        workspace=workspace,
        start_date=grid_start_date,
        end_date=grid_end_date,
        categories=categories,
        member_id=member_id
    )

    # Map items by date for fast lookup
    items_by_date = {}
    for item in all_items:
        d = item['date']
        items_by_date.setdefault(d, []).append(item)

    # Construct calendar day objects
    matrix = []
    curr_date = grid_start_date
    while curr_date <= grid_end_date:
        matrix.append({
            'date': curr_date,
            'day_number': curr_date.day,
            'is_current_month': (curr_date.month == month),
            'is_today': (curr_date == today),
            'is_selected': (curr_date == target_date),
            'is_past': (curr_date < today),
            'has_items': bool(items_by_date.get(curr_date)),
            'items': items_by_date.get(curr_date, [])
        })
        curr_date += timedelta(days=1)

    # Chunk into rows of 7 days
    weeks = [matrix[i:i + 7] for i in range(0, len(matrix), 7)]

    # Mini calendar for right sidebar (current month view)
    mini_calendar = {
        'year': year,
        'month': month,
        'month_name': py_calendar.month_name[month],
        'weeks': weeks,
        'target_date': target_date,
    }

    return {
        'year': year,
        'month': month,
        'month_name': py_calendar.month_name[month],
        'weeks': weeks,
        'grid_start': grid_start_date,
        'grid_end': grid_end_date,
        'total_items_count': len(all_items),
        'mini_calendar': mini_calendar
    }


def build_week_calendar_matrix(workspace, target_date, categories=None, member_id=None):
    """
    Builds a 7-day week column matrix (Sunday through Saturday) containing all events and schedule items.
    """
    today = timezone.localdate()
    days_since_sunday = (target_date.weekday() + 1) % 7
    start_of_week = target_date - timedelta(days=days_since_sunday)
    end_of_week = start_of_week + timedelta(days=6)

    items = get_unified_schedule_items(
        workspace=workspace,
        start_date=start_of_week,
        end_date=end_of_week,
        categories=categories,
        member_id=member_id
    )

    days = []
    for i in range(7):
        cur_date = start_of_week + timedelta(days=i)
        day_items = [it for it in items if it['date'] == cur_date]
        days.append({
            'date': cur_date,
            'day_name': cur_date.strftime('%a'),
            'day_full_name': cur_date.strftime('%A'),
            'day_number': cur_date.day,
            'is_today': (cur_date == today),
            'items': day_items,
            'items_count': len(day_items),
        })

    prev_week_date = target_date - timedelta(days=7)
    next_week_date = target_date + timedelta(days=7)

    return {
        'days': days,
        'start_of_week': start_of_week,
        'end_of_week': end_of_week,
        'target_date': target_date,
        'prev_week_date': prev_week_date,
        'next_week_date': next_week_date,
        'total_items_count': len(items),
    }


def build_day_calendar_matrix(workspace, target_date, categories=None, member_id=None):
    """
    Builds a single-day timeline schedule with all-day items banner and hourly time slots (8:00 AM - 8:00 PM).
    """
    today = timezone.localdate()
    items = get_unified_schedule_items(
        workspace=workspace,
        start_date=target_date,
        end_date=target_date,
        categories=categories,
        member_id=member_id
    )

    all_day_items = [it for it in items if it.get('is_all_day')]
    timed_items = [it for it in items if not it.get('is_all_day')]

    hourly_slots = []
    for h in range(8, 21):
        slot_label = datetime(2000, 1, 1, h, 0).strftime('%I:00 %p')
        slot_items = []
        for it in timed_items:
            dt = it.get('dt_sort')
            if dt and dt.hour == h:
                slot_items.append(it)
        hourly_slots.append({
            'hour': h,
            'label': slot_label,
            'time_label': slot_label,
            'items': slot_items
        })

    prev_day = target_date - timedelta(days=1)
    next_day = target_date + timedelta(days=1)

    return {
        'target_date': target_date,
        'date': target_date,
        'day_name': target_date.strftime('%A'),
        'day_short_name': target_date.strftime('%a'),
        'prev_day': prev_day,
        'next_day': next_day,
        'is_today': (target_date == today),
        'all_items': items,
        'all_day_items': all_day_items,
        'timed_items': timed_items,
        'hourly_slots': hourly_slots,
        'total_items_count': len(items),
    }


def get_upcoming_schedule_items(workspace, limit=6, categories=None, member_id=None):
    """
    Returns only future or currently ongoing schedule items (CalendarEvents, Meetings, Tasks, Bugs)
    strictly ordered by start/sort datetime ASC.
    CRITICAL INVARIANTS:
    - Never include meetings that have ended (status == ENDED, or actual_end < now, or scheduled_end < now if not live).
    - Never include cancelled events or completed tasks/closed bugs.
    - Ongoing live events are included only while now <= scheduled_end (or within grace period).
    """
    now = timezone.now()
    today = timezone.localdate()
    current_tz = timezone.get_current_timezone()

    active_cats = categories if categories is not None else ['events', 'tasks', 'bugs', 'meetings', 'milestones']
    items = []

    # 1. Calendar Events (Events, Milestones, and Meeting-linked CalendarEvents)
    if 'events' in active_cats or 'milestones' in active_cats or 'meetings' in active_cats:
        events_qs = CalendarEvent.objects.filter(
            workspace=workspace,
            end_at__gte=now,
        ).exclude(
            status__in=[EventStatus.CANCELLED, EventStatus.COMPLETED]
        ).select_related('created_by')

        if member_id:
            events_qs = events_qs.filter(Q(created_by_id=member_id) | Q(attendees__user_id=member_id)).distinct()

        for ev in events_qs:
            is_milestone = (ev.event_type == CalendarEventType.MILESTONE)
            is_meeting_event = (ev.event_type == CalendarEventType.MEETING or ev.linked_meeting_id is not None)
            if is_milestone and 'milestones' not in active_cats:
                continue
            if is_meeting_event and 'meetings' not in active_cats:
                continue
            if not is_milestone and not is_meeting_event and 'events' not in active_cats:
                continue

            local_start = ev.start_at.astimezone(current_tz)
            local_end = ev.end_at.astimezone(current_tz)
            time_str = "All day" if ev.is_all_day else f"{local_start.strftime('%I:%M %p')} - {local_end.strftime('%I:%M %p')}"
            short_time = "All day" if ev.is_all_day else local_start.strftime('%I:%M %p')

            if local_start.date() == today:
                date_label = "Today"
            elif local_start.date() == today + timedelta(days=1):
                date_label = "Tomorrow"
            else:
                date_label = local_start.strftime("%b %d")

            items.append({
                'id': f"event-{ev.id}",
                'raw_id': str(ev.id),
                'title': ev.title,
                'date': local_start.date(),
                'date_label': date_label,
                'start_time': short_time,
                'time_display': time_str,
                'is_all_day': ev.is_all_day,
                'category': 'milestone' if is_milestone else ('meeting' if is_meeting_event else 'event'),
                'category_label': 'Milestone' if is_milestone else ('Meeting' if is_meeting_event else 'Event'),
                'color': 'amber' if is_milestone else ('purple' if is_meeting_event else 'blue'),
                'detail_url': reverse('calendars:event_detail', kwargs={'slug': workspace.slug, 'event_id': ev.id}),
                'dt_sort': ev.start_at,
                'is_live': (ev.start_at <= now <= ev.end_at),
            })

    # 2. Meetings: strictly future or live Meet Hub conferences (excluding private Chat calls, ended, cancelled, passed, or CalendarEvent-linked)
    if 'meetings' in active_cats:
        from meetings.services import get_meethub_meetings_base_queryset
        linked_meeting_ids = CalendarEvent.objects.filter(
            workspace=workspace,
            linked_meeting__isnull=False
        ).values_list('linked_meeting_id', flat=True)
        meets_qs = get_meethub_meetings_base_queryset(workspace=workspace).exclude(
            status__in=[MeetingStatus.ENDED, MeetingStatus.CANCELLED]
        ).exclude(
            id__in=linked_meeting_ids
        ).filter(
            # Live meeting that has not recorded an actual_end
            Q(status=MeetingStatus.LIVE, actual_end__isnull=True) |
            # Scheduled meeting in the future
            Q(status=MeetingStatus.SCHEDULED, scheduled_start__gte=now) |
            # Scheduled meeting currently within its scheduled window
            Q(status=MeetingStatus.SCHEDULED, scheduled_start__lt=now, scheduled_end__gte=now)
        ).select_related('host')

        if member_id:
            meets_qs = meets_qs.filter(
                Q(host_id=member_id) | Q(participants__user_id=member_id) | Q(invites__user_id=member_id)
            ).distinct()

        for m in meets_qs:
            if m.actual_end and m.actual_end < now:
                continue
            if m.status != MeetingStatus.LIVE and m.scheduled_end and m.scheduled_end < now:
                continue

            start_dt = m.scheduled_start or m.actual_start or m.created_at
            local_start = start_dt.astimezone(current_tz)
            local_end = m.scheduled_end.astimezone(current_tz) if m.scheduled_end else local_start + timedelta(minutes=30)
            time_str = f"{local_start.strftime('%I:%M %p')} - {local_end.strftime('%I:%M %p')}"
            short_time = local_start.strftime('%I:%M %p')

            if local_start.date() == today:
                date_label = "Today"
            elif local_start.date() == today + timedelta(days=1):
                date_label = "Tomorrow"
            else:
                date_label = local_start.strftime("%b %d")

            items.append({
                'id': f"meeting-{m.id}",
                'raw_id': str(m.id),
                'title': m.title,
                'date': local_start.date(),
                'date_label': date_label,
                'start_time': short_time,
                'time_display': time_str,
                'is_all_day': False,
                'category': 'meeting',
                'category_label': 'Meeting',
                'color': 'purple',
                'code': m.meeting_code,
                'detail_url': reverse('meetings:meeting_detail', kwargs={'slug': workspace.slug, 'meeting_code': m.meeting_code}),
                'dt_sort': start_dt,
                'is_live': (m.status == MeetingStatus.LIVE),
            })

    # 3. Tasks due in future or today (excluding completed)
    if 'tasks' in active_cats:
        tasks_qs = Task.objects.filter(
            workspace=workspace,
            due_date__gte=today,
        ).exclude(
            status=TaskStatus.DONE
        ).select_related('assignee')

        if member_id:
            tasks_qs = tasks_qs.filter(assignee_id=member_id)

        for t in tasks_qs:
            if t.due_date == today:
                date_label = "Today"
            elif t.due_date == today + timedelta(days=1):
                date_label = "Tomorrow"
            else:
                date_label = t.due_date.strftime("%b %d")

            sort_dt = timezone.make_aware(datetime.combine(t.due_date, time(17, 0, 0)), current_tz)
            items.append({
                'id': f"task-{t.id}",
                'raw_id': str(t.id),
                'title': t.title,
                'date': t.due_date,
                'date_label': date_label,
                'start_time': 'Due 5 PM',
                'time_display': 'Due by End of Day',
                'is_all_day': True,
                'category': 'task',
                'category_label': 'Task',
                'color': 'emerald',
                'code': t.task_code,
                'detail_url': reverse('tasks:task_detail', kwargs={'slug': workspace.slug, 'task_code': t.task_code}),
                'dt_sort': sort_dt,
                'is_live': False,
            })

    # 4. Bugs due in future or today (excluding closed / resolved)
    if 'bugs' in active_cats:
        bugs_qs = Bug.objects.filter(
            workspace=workspace,
            due_date__gte=today,
        ).exclude(
            status__in=[BugStatus.CLOSED, BugStatus.RESOLVED]
        ).select_related('assignee')

        if member_id:
            bugs_qs = bugs_qs.filter(assignee_id=member_id)

        for b in bugs_qs:
            if b.due_date == today:
                date_label = "Today"
            elif b.due_date == today + timedelta(days=1):
                date_label = "Tomorrow"
            else:
                date_label = b.due_date.strftime("%b %d")

            sort_dt = timezone.make_aware(datetime.combine(b.due_date, time(17, 0, 0)), current_tz)
            items.append({
                'id': f"bug-{b.id}",
                'raw_id': str(b.id),
                'title': b.title,
                'date': b.due_date,
                'date_label': date_label,
                'start_time': 'Due 5 PM',
                'time_display': 'Due by End of Day',
                'is_all_day': True,
                'category': 'bug',
                'category_label': 'Bug',
                'color': 'rose',
                'code': b.bug_code,
                'detail_url': reverse('bugs:bug_detail', kwargs={'slug': workspace.slug, 'bug_code': b.bug_code}),
                'dt_sort': sort_dt,
                'is_live': False,
            })

    # Sort chronological by start time ASC
    items.sort(key=lambda x: x['dt_sort'])
    if limit:
        return items[:limit]
    return items


def build_agenda_stream(workspace, target_date, categories=None, member_id=None, days_ahead=14):
    """
    Builds a chronological agenda stream grouped by date starting from target_date.
    """
    end_date = target_date + timedelta(days=days_ahead)
    items = get_unified_schedule_items(
        workspace=workspace,
        start_date=target_date,
        end_date=end_date,
        categories=categories,
        member_id=member_id
    )

    today = timezone.localdate()

    # Group by date
    grouped = {}
    for it in items:
        d = it['date']
        grouped.setdefault(d, []).append(it)

    date_groups = []
    for d, group_items in sorted(grouped.items()):
        if d == today:
            group_label = f"Today, {d.strftime('%A, %b %d, %Y')}"
        elif d == today + timedelta(days=1):
            group_label = f"Tomorrow, {d.strftime('%A, %b %d, %Y')}"
        else:
            group_label = d.strftime('%A, %B %d, %Y')

        date_groups.append({
            'date': d,
            'label': group_label,
            'is_today': (d == today),
            'items': group_items
        })

    # Compute Today's summary counts
    today_items = [it for it in items if it['date'] == today]
    today_summary = {
        'tasks': sum(1 for it in today_items if it['category'] == 'task'),
        'bugs': sum(1 for it in today_items if it['category'] == 'bug'),
        'meetings': sum(1 for it in today_items if it['category'] == 'meeting'),
        'milestones': sum(1 for it in today_items if it['category'] == 'milestone'),
        'events': sum(1 for it in today_items if it['category'] == 'event'),
    }

    # Strictly future and ongoing schedule items (excluding past ended events)
    upcoming_items = get_upcoming_schedule_items(
        workspace=workspace,
        limit=6,
        categories=categories,
        member_id=member_id
    )

    return {
        'date_groups': date_groups,
        'today_summary': today_summary,
        'upcoming_items': upcoming_items,
        'total_count': len(items),
    }


def build_upcoming_deadlines(workspace, timeframe_days=30, category_filter='all'):
    """
    Aggregates all deadlines and scheduled items into Today, Tomorrow, Next 7 Days,
    Next 14 Days, Next 30 Days, and Later sections with overdue calculation and summary chips.
    """
    today = timezone.localdate()
    end_date = today + timedelta(days=timeframe_days)

    cats = None
    if category_filter and category_filter != 'all':
        cats = [category_filter.lower()]

    items = get_unified_schedule_items(
        workspace=workspace,
        start_date=today,
        end_date=end_date,
        categories=cats
    )

    # Group into Today, Tomorrow, Next 7 Days, Next 14 Days, Next 30 Days, and Later
    group_today = []
    group_tomorrow = []
    group_next_7 = []
    group_next_14 = []
    group_next_30 = []
    group_later = []

    tomorrow = today + timedelta(days=1)
    day_7 = today + timedelta(days=7)
    day_14 = today + timedelta(days=14)
    day_30 = today + timedelta(days=30)

    for it in items:
        d = it['date']
        if d == today:
            group_today.append(it)
        elif d == tomorrow:
            group_tomorrow.append(it)
        elif today < d <= day_7:
            group_next_7.append(it)
        elif day_7 < d <= day_14:
            group_next_14.append(it)
        elif day_14 < d <= day_30:
            group_next_30.append(it)
        else:
            group_later.append(it)

    # Compute Overdue Items (Tasks and Bugs with due_date < today not yet resolved)
    overdue_items = []
    overdue_tasks = Task.objects.filter(
        workspace=workspace,
        due_date__lt=today
    ).exclude(status__in=[TaskStatus.DONE]).select_related('assignee').order_by('due_date')

    for t in overdue_tasks:
        days_overdue = (today - t.due_date).days
        overdue_items.append({
            'title': t.title,
            'code': t.task_code,
            'category': 'Task',
            'days_overdue': days_overdue,
            'overdue_label': f"{days_overdue} day{'s' if days_overdue != 1 else ''} overdue",
            'detail_url': reverse('tasks:task_detail', kwargs={'slug': workspace.slug, 'task_code': t.task_code}),
            'assignee': t.assignee
        })

    overdue_bugs = Bug.objects.filter(
        workspace=workspace,
        due_date__lt=today
    ).exclude(status__in=[BugStatus.RESOLVED, BugStatus.CLOSED]).select_related('assignee').order_by('due_date')

    for b in overdue_bugs:
        days_overdue = (today - b.due_date).days
        overdue_items.append({
            'title': b.title,
            'code': b.bug_code,
            'category': 'Bug',
            'days_overdue': days_overdue,
            'overdue_label': f"{days_overdue} day{'s' if days_overdue != 1 else ''} overdue",
            'detail_url': reverse('bugs:bug_detail', kwargs={'slug': workspace.slug, 'bug_code': b.bug_code}),
            'assignee': b.assignee
        })

    # Sort overdue most severe first
    overdue_items.sort(key=lambda x: x['days_overdue'], reverse=True)

    # Metric counts
    deadline_summary = {
        'tasks_due_soon': sum(1 for it in items if it['category'] == 'task'),
        'bugs_due_soon': sum(1 for it in items if it['category'] == 'bug'),
        'meetings_upcoming': sum(1 for it in items if it['category'] == 'meeting'),
        'milestones_upcoming': sum(1 for it in items if it['category'] == 'milestone'),
        'overdue_total': len(overdue_items)
    }

    return {
        'today': group_today,
        'tomorrow': group_tomorrow,
        'next_7_days': group_next_7,
        'next_14_days': group_next_14,
        'next_30_days': group_next_30,
        'later': group_later,
        'overdue_items': overdue_items,
        'deadline_summary': deadline_summary,
        'total_deadlines': len(items)
    }


def attach_file_to_event(event, file_obj, user):
    """
    Saves an uploaded document attachment and links it to CalendarEvent.
    """
    original_name = sanitize_filename(file_obj.name)
    checksum = compute_sha256(file_obj)
    mime_type, _ = mimetypes.guess_type(original_name)
    mime_type = mime_type or getattr(file_obj, 'content_type', 'application/octet-stream')
    category = detect_file_category(original_name, mime_type)

    storage_path = SupabaseStorageService.upload_file(
        file_obj=file_obj,
        workspace_id=event.workspace_id,
        filename=original_name,
        content_type=mime_type
    )

    stored_file = StoredFile.objects.create(
        workspace=event.workspace,
        uploaded_by=user,
        name=original_name,
        original_name=original_name,
        storage_path=storage_path,
        mime_type=mime_type,
        category=category,
        size_bytes=file_obj.size,
        checksum=checksum,
        description=f"Attached to event '{event.title}'"
    )

    return CalendarEventAttachment.objects.create(event=event, file=stored_file)



def create_calendar_event(workspace, user, data, invitees=None, uploaded_files=None):
    """
    Creates a new CalendarEvent and registers attendee relationships.
    """
    linked_meeting = data.get('linked_meeting')
    meeting_link = data.get('meeting_link', '')

    # Auto-link or create Meeting in Meet Hub if an internal AetherSpace room link is provided
    if meeting_link and ('/meetings/w/' in meeting_link or '/meetings/room/' in meeting_link) and not linked_meeting:
        import re
        code_match = re.search(r'meet-[a-z0-9]{4}-[a-z0-9]{4}', meeting_link, re.IGNORECASE)
        if code_match:
            meet_code = code_match.group(0).lower()
            from meetings.models import Meeting, MeetingStatus, MeetingType, MeetingInvite
            existing_m = Meeting.objects.filter(workspace=workspace, meeting_code__iexact=meet_code).first()
            if not existing_m:
                existing_m = Meeting.objects.create(
                    workspace=workspace,
                    meeting_code=meet_code,
                    title=data['title'],
                    description=data.get('description', ''),
                    host=user,
                    meeting_type=MeetingType.GENERAL,
                    status=MeetingStatus.SCHEDULED,
                    scheduled_start=data['computed_start_at'],
                    scheduled_end=data['computed_end_at'],
                )
                if invitees:
                    for inv_u in invitees:
                        if inv_u != user:
                            MeetingInvite.objects.get_or_create(
                                meeting=existing_m,
                                user=inv_u,
                                defaults={'status': 'PENDING'}
                            )
            linked_meeting = existing_m
            meeting_link = f"/meetings/room/{existing_m.meeting_code}/"

    event = CalendarEvent(
        workspace=workspace,
        title=data['title'],
        description=data.get('description', ''),
        agenda=data.get('agenda', ''),
        reference_links=data.get('reference_links', []),
        event_type=data.get('event_type', CalendarEventType.GENERAL),
        calendar_category=data.get('calendar_category', 'WORKSPACE'),
        start_at=data['computed_start_at'],
        end_at=data['computed_end_at'],
        is_all_day=data.get('is_all_day', False),
        repeat=data.get('repeat') or 'NONE',
        location=data.get('location', ''),
        meeting_link=meeting_link,
        linked_task=data.get('linked_task'),
        linked_bug=data.get('linked_bug'),
        linked_meeting=linked_meeting,
        created_by=user
    )
    event.save()

    # Process file attachments if provided
    if uploaded_files:
        for f in uploaded_files:
            try:
                attach_file_to_event(event, f, user)
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning(f"Error attaching file to event: {e}")

    # Add creator as accepted attendee
    CalendarEventAttendee.objects.create(
        event=event,
        user=user,
        status='ACCEPTED'
    )

    # Add invited users
    invited_recipients = []
    if invitees:
        for u in invitees:
            if u != user:
                CalendarEventAttendee.objects.get_or_create(
                    event=event,
                    user=u,
                    defaults={'status': 'INVITED'}
                )
                invited_recipients.append(u)

    if invited_recipients:
        def _dispatch_created_emails():
            from notifications.email_service import send_calendar_event_email
            for recipient in invited_recipients:
                send_calendar_event_email(
                    event=event,
                    recipient=recipient,
                    action='invited',
                    actor=user,
                )

        transaction.on_commit(_dispatch_created_emails)

    return event


RSVP_SIGNER_SALT = "aetherspace.calendar_meet.rsvp.v1"
RSVP_TOKEN_MAX_AGE_SECONDS = 72 * 3600


def generate_email_rsvp_token(user_id, workspace_slug, target_type, target_id, decision):
    """
    Generate a signed, expiring, recipient-bound RSVP token for email links.
    """
    signer = TimestampSigner(salt=RSVP_SIGNER_SALT)
    payload = {
        'uid': str(user_id),
        'ws': str(workspace_slug),
        'tt': str(target_type),
        'tid': str(target_id),
        'dec': str(decision).upper(),
    }
    return signer.sign_object(payload)


def verify_email_rsvp_token(token, max_age=RSVP_TOKEN_MAX_AGE_SECONDS):
    """
    Verify and decode a signed email RSVP token.
    Raises SignatureExpired or BadSignature on invalid/expired tokens.
    """
    signer = TimestampSigner(salt=RSVP_SIGNER_SALT)
    return signer.unsign_object(token, max_age=max_age)


def build_email_rsvp_links(user, workspace_slug, target_type, target_id, site_url=''):
    """
    Build signed Yes / Maybe / No RSVP landing URLs for a specific recipient
    using the canonical configured SITE_URL.
    """
    if site_url:
        base = str(site_url).strip().rstrip('/')
    else:
        from notifications.email_service import get_canonical_site_url
        base = get_canonical_site_url()
    links = {}
    for key, decision in (('yes_url', 'ACCEPTED'), ('maybe_url', 'TENTATIVE'), ('no_url', 'DECLINED')):
        token = generate_email_rsvp_token(user.id, workspace_slug, target_type, target_id, decision)
        path = reverse('calendars:email_rsvp', kwargs={'token': token})
        links[key] = f"{base}{path}"
    return links


def _dispatch_organizer_rsvp_notification(
    *,
    organizer_id,
    responder_id,
    workspace_id,
    meeting_id,
    event_id,
    previous_status,
    decision,
    transition_id,
):
    """
    Post-commit organizer RSVP notification dispatcher (MEET-RSVP-02).
    Revalidates state, authorization, and workspace membership before creating
    the in-app notification and sending the immediate email.
    """
    import logging
    from django.contrib.auth import get_user_model
    from django.urls import reverse
    from .models import AttendeeStatus
    from workspaces.models import Workspace
    from workspaces.permissions import has_active_workspace_access
    from meetings.models import Meeting, MeetingStatus
    from notifications.models import NotificationCategory, NotificationType
    from notifications.services import create_notification
    from notifications.email_service import send_meeting_rsvp_email

    logger = logging.getLogger(__name__)
    if not organizer_id or not responder_id or str(organizer_id) == str(responder_id):
        return

    User = get_user_model()
    organizer = User.objects.filter(id=organizer_id).first()
    responder = User.objects.filter(id=responder_id).first()
    workspace = Workspace.objects.filter(id=workspace_id).first()
    if not organizer or not responder or not workspace:
        return
    if not has_active_workspace_access(organizer, workspace):
        return

    meeting = Meeting.objects.select_related('workspace', 'channel').filter(id=meeting_id).first() if meeting_id else None
    event = CalendarEvent.objects.select_related('workspace', 'linked_meeting').filter(id=event_id).first() if event_id else None
    if not meeting and not event:
        return

    if meeting and meeting.status in (MeetingStatus.CANCELLED, MeetingStatus.ENDED):
        return
    if event and event.status == EventStatus.CANCELLED:
        return
    if meeting and meeting.channel_id and not meeting.channel.has_member(organizer):
        return

    if meeting:
        non_host_invites = list(meeting.invites.exclude(user_id=meeting.host_id).values_list('status', flat=True))
        rsvp_counts = {
            'accepted': sum(1 for s in non_host_invites if s == 'ACCEPTED'),
            'tentative': sum(1 for s in non_host_invites if s == 'TENTATIVE'),
            'declined': sum(1 for s in non_host_invites if s == 'DECLINED'),
            'pending': sum(1 for s in non_host_invites if s not in ('ACCEPTED', 'TENTATIVE', 'DECLINED')),
        }
        action_url = reverse('meetings:meeting_detail', kwargs={'slug': workspace.slug, 'meeting_code': meeting.meeting_code})
        item_title = meeting.title
        target_type, target_id = 'meeting', meeting.id
    else:
        ev_statuses = list(event.attendees.exclude(user_id=event.created_by_id).values_list('status', flat=True))
        rsvp_counts = {
            'accepted': sum(1 for s in ev_statuses if s == AttendeeStatus.ACCEPTED),
            'tentative': sum(1 for s in ev_statuses if s == AttendeeStatus.TENTATIVE),
            'declined': sum(1 for s in ev_statuses if s == AttendeeStatus.DECLINED),
            'pending': sum(1 for s in ev_statuses if s not in (AttendeeStatus.ACCEPTED, AttendeeStatus.TENTATIVE, AttendeeStatus.DECLINED)),
        }
        action_url = reverse('calendars:event_detail', kwargs={'slug': workspace.slug, 'event_id': event.id})
        item_title = event.title
        target_type, target_id = 'calendar_event', event.id

    label_map = {'ACCEPTED': 'Accepted', 'TENTATIVE': 'Maybe', 'DECLINED': 'Declined'}
    decision_label = label_map.get(decision, decision)
    prev_label = label_map.get(previous_status) if previous_status in label_map else ''
    responder_name = (
        getattr(responder, 'full_name', '')
        or (responder.get_full_name() if hasattr(responder, 'get_full_name') else '')
        or getattr(responder, 'username', '')
        or responder.email
    )

    if prev_label and prev_label != decision_label:
        body = f"{responder_name} updated their RSVP from {prev_label} to {decision_label} for '{item_title}'."
    else:
        body = f"{responder_name} responded {decision_label} to '{item_title}'."

    try:
        create_notification(
            recipient=organizer,
            actor=responder,
            workspace=workspace,
            category=NotificationCategory.MEETING,
            notification_type=NotificationType.GENERAL,
            title=f"RSVP {decision_label}: {item_title}",
            body=body,
            action_url=action_url,
        )
    except Exception as exc:
        logger.warning("Organizer RSVP in-app notification failed (%s)", type(exc).__name__)

    idem_key = f"meeting_rsvp:{target_type}:{target_id}:{responder.id}:{previous_status or 'NONE'}->{decision}:{transition_id}"
    try:
        send_meeting_rsvp_email(
            organizer=organizer,
            responder=responder,
            decision=decision,
            previous_status=previous_status,
            meeting=meeting,
            event=event,
            workspace=workspace,
            rsvp_counts=rsvp_counts,
            idempotency_key=idem_key,
        )
    except Exception as exc:
        logger.warning("Organizer RSVP email dispatch failed (%s)", type(exc).__name__)


def apply_meeting_or_event_rsvp(user, decision, meeting=None, event=None):
    """
    Centralized, concurrency-safe RSVP writer for Meet Hub, Calendar, and Email RSVP flows.
    Uses consistent row-level locking order (Meeting -> CalendarEvent(s)) inside an atomic
    transaction to detect duplicate/unchanged submissions accurately, preserve TENTATIVE
    bidirectionally, and dispatch organizer notifications strictly on commit.
    Returns (invite_or_attendee, status_changed).
    """
    import uuid
    from .models import AttendeeStatus
    from meetings.models import Meeting, MeetingInvite

    decision_norm = str(decision or '').strip().upper()
    if decision_norm not in (AttendeeStatus.ACCEPTED, AttendeeStatus.TENTATIVE, AttendeeStatus.DECLINED):
        raise ValueError(f"Unsupported RSVP decision: {decision}")

    with transaction.atomic():
        locked_meeting = None
        locked_events = []

        # Deterministic lock ordering: always lock Meeting before CalendarEvent(s).
        target_meeting_id = meeting.id if meeting is not None else (event.linked_meeting_id if event is not None else None)
        if target_meeting_id:
            locked_meeting = Meeting.objects.select_for_update().select_related('workspace').filter(id=target_meeting_id).first()

        if locked_meeting is not None:
            locked_events = list(
                CalendarEvent.objects.select_for_update()
                .filter(linked_meeting_id=locked_meeting.id)
                .order_by('id')
            )
            if event is not None and all(ev.id != event.id for ev in locked_events):
                extra_ev = CalendarEvent.objects.select_for_update().filter(id=event.id).first()
                if extra_ev:
                    locked_events.append(extra_ev)
        elif event is not None:
            ev = CalendarEvent.objects.select_for_update().filter(id=event.id).first()
            if ev:
                locked_events = [ev]

        previous_status = None
        primary_record = None

        if locked_meeting is not None:
            invite = MeetingInvite.objects.filter(meeting=locked_meeting, user=user).first()
            if invite is not None:
                previous_status = (invite.status or '').strip().upper()
                if previous_status != decision_norm:
                    invite.status = decision_norm
                    invite.save(update_fields=['status'])
            else:
                invite = MeetingInvite.objects.create(
                    meeting=locked_meeting,
                    user=user,
                    status=decision_norm,
                )
            primary_record = invite

        for ev in locked_events:
            att = CalendarEventAttendee.objects.filter(event=ev, user=user).first()
            if att is not None:
                if previous_status is None:
                    previous_status = (att.status or '').strip().upper()
                if att.status != decision_norm:
                    att.status = decision_norm
                    att.save(update_fields=['status'])
            else:
                att = CalendarEventAttendee.objects.create(
                    event=ev,
                    user=user,
                    status=decision_norm,
                )
            if primary_record is None:
                primary_record = att

        status_changed = (previous_status != decision_norm)
        organizer_id = (
            locked_meeting.host_id
            if locked_meeting is not None
            else (locked_events[0].created_by_id if locked_events else None)
        )
        workspace_id = (
            locked_meeting.workspace_id
            if locked_meeting is not None
            else (locked_events[0].workspace_id if locked_events else None)
        )

        if status_changed and organizer_id and str(organizer_id) != str(user.id):
            notify_kwargs = {
                'organizer_id': organizer_id,
                'responder_id': user.id,
                'workspace_id': workspace_id,
                'meeting_id': locked_meeting.id if locked_meeting is not None else None,
                'event_id': locked_events[0].id if locked_events else None,
                'previous_status': previous_status,
                'decision': decision_norm,
                'transition_id': uuid.uuid4().hex,
            }
            transaction.on_commit(lambda kw=notify_kwargs: _dispatch_organizer_rsvp_notification(**kw))

    return primary_record, status_changed


def apply_rsvp_decision(event, user, decision):
    """
    Atomically persist CalendarEventAttendee RSVP decision, bidirectionally
    synchronize linked MeetingInvite (preserving TENTATIVE), and notify the
    organizer on commit when status changes.
    """
    _, _ = apply_meeting_or_event_rsvp(
        user=user,
        decision=decision,
        meeting=event.linked_meeting if getattr(event, 'linked_meeting_id', None) else None,
        event=event,
    )
    return CalendarEventAttendee.objects.filter(event=event, user=user).first()


def sync_calendar_event_to_meeting(event, actor=None):
    """
    Synchronize CalendarEvent edits (title, description, schedule, status, and invitees)
    back to its linked Meet Hub Meeting atomically, with recursion guards and
    preservation of existing attendee RSVP states (never converting TENTATIVE to INVITED).
    """
    if not event or not event.linked_meeting_id:
        return None
    if getattr(event, '_syncing_from_meeting', False):
        return None

    from django.core.exceptions import PermissionDenied, ValidationError
    from django.db import transaction
    from meetings.models import MeetingStatus, MeetingType, MeetingInvite
    from meetings.services import cancel_meeting

    with transaction.atomic():
        from meetings.models import Meeting
        meeting = (
            Meeting.objects.select_for_update()
            .filter(pk=event.linked_meeting_id)
            .first()
        )
        if not meeting:
            return None
        if meeting.workspace_id != event.workspace_id:
            raise ValidationError("Linked meeting does not belong to this workspace.")
        if meeting.meeting_type in (MeetingType.INSTANT, MeetingType.CHAT_CALL):
            return None

        if actor is not None:
            from workspaces.models import WorkspaceMembership, MembershipStatus
            is_host = (meeting.host_id == actor.id)
            membership = WorkspaceMembership.objects.filter(
                workspace=event.workspace,
                user=actor,
                status=MembershipStatus.ACTIVE,
            ).first()
            can_manage = bool(membership and membership.can_manage_content) or actor.is_superuser or getattr(actor, 'is_admin_role', False)
            if not (is_host or can_manage):
                raise PermissionDenied("You do not have permission to modify the linked meeting.")

        meeting._syncing_from_calendar = True

        if event.status == EventStatus.CANCELLED and meeting.status != MeetingStatus.CANCELLED:
            cancel_meeting(meeting, actor or meeting.host)
            return meeting

        update_fields = []
        if meeting.title != event.title:
            meeting.title = event.title
            update_fields.append('title')
        new_desc = event.description or ''
        if meeting.description != new_desc:
            meeting.description = new_desc
            update_fields.append('description')
        if event.start_at and meeting.scheduled_start != event.start_at:
            meeting.scheduled_start = event.start_at
            update_fields.append('scheduled_start')
        if event.end_at and meeting.scheduled_end != event.end_at:
            meeting.scheduled_end = event.end_at
            update_fields.append('scheduled_end')

        if update_fields:
            update_fields.append('updated_at')
            meeting.save(update_fields=update_fields)

        # Sync invitees from CalendarEventAttendee -> MeetingInvite without losing RSVP states
        attendees = list(event.attendees.all())
        attendee_user_ids = {att.user_id for att in attendees if att.user_id != meeting.host_id}
        meeting.invites.exclude(user_id__in=attendee_user_ids).delete()
        for att in attendees:
            if att.user_id == meeting.host_id:
                continue
            mapped_status = (
                'ACCEPTED' if att.status == 'ACCEPTED'
                else ('DECLINED' if att.status == 'DECLINED'
                      else ('TENTATIVE' if att.status == 'TENTATIVE' else 'PENDING'))
            )
            invite, created = MeetingInvite.objects.get_or_create(
                meeting=meeting,
                user_id=att.user_id,
                defaults={'status': mapped_status},
            )
            if not created and invite.status != mapped_status:
                invite.status = mapped_status
                invite.save(update_fields=['status'])

        return meeting
