import calendar as py_calendar
from datetime import datetime, date, timedelta
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.urls import reverse
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.signing import SignatureExpired, BadSignature
from django.db import transaction
from django.http import JsonResponse, HttpResponseBadRequest, HttpResponseForbidden
from django.utils import timezone
from django.views.decorators.http import require_POST

from workspaces.permissions import workspace_member_required, resolve_user_active_workspace_or_raise
from workspaces.models import Workspace, WorkspaceMembership, MembershipStatus
from .models import (
    CalendarEvent, CalendarEventType, CalendarCategory, EventStatus,
    CalendarEventAttendee, AttendeeStatus, CalendarEventAttachment
)
from .forms import CalendarEventForm
from .services import (
    build_month_calendar_matrix, build_week_calendar_matrix,
    build_day_calendar_matrix, build_agenda_stream,
    build_upcoming_deadlines, create_calendar_event, attach_file_to_event,
    get_upcoming_schedule_items, sync_calendar_event_to_meeting,
    verify_email_rsvp_token, apply_rsvp_decision,
)
from meetings.governance import check_user_meet_access
from meetings.models import Meeting, MeetingInvite, MeetingStatus
from meetings.services import generate_unique_meeting_code, user_can_access_meeting, cancel_meeting



@login_required
def calendar_router(request):
    """
    Global entry router: redirects user to their active workspace's calendar,
    to workspace creation for unassigned Admins/Managers, or 403 for unassigned Contributors.
    """
    ws = resolve_user_active_workspace_or_raise(request, module_label="Calendar")
    if ws:
        return redirect('calendars:calendar_view', slug=ws.slug)

    messages.info(request, "Please create a workspace to access the Calendar.")
    return redirect('workspaces:create')


@workspace_member_required
def calendar_view(request, slug):
    """
    Main Calendar Dashboard (Month / Week / Day view) with mini-calendar picker,
    multi-category filters (Events, Tasks, Bugs, Meetings, Milestones),
    and quick add shortcuts matching Screen 1.
    """
    workspace = request.workspace
    membership = request.membership

    today = timezone.localdate()

    # Parse target month and year
    try:
        year = int(request.GET.get('year', today.year))
        month = int(request.GET.get('month', today.month))
        if not (1 <= month <= 12):
            year, month = today.year, today.month
    except (ValueError, TypeError):
        year, month = today.year, today.month

    # Active view switcher: month, week, day, agenda
    active_view = request.GET.get('view', 'month').lower()
    if active_view == 'agenda':
        return redirect(f"{reverse('calendars:agenda_view', kwargs={'slug': workspace.slug})}?date={year}-{month:02d}-01")

    # Target date for week / day views
    date_str = request.GET.get('date', '').strip()
    if date_str:
        try:
            target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            target_date = today
    else:
        if year == today.year and month == today.month:
            target_date = today
        else:
            target_date = date(year, month, 1)

    # Categories filter
    cats_param = request.GET.get('cats')
    all_categories = ['events', 'tasks', 'bugs', 'meetings', 'milestones']
    if cats_param is not None and cats_param.strip().lower() != 'all':
        raw_list = [c.strip().lower() for c in cats_param.split(',') if c.strip()]
        normalized = []
        for c in raw_list:
            if c in ['custom_events', 'custom', 'event']:
                normalized.append('events')
            elif c in ['milestone']:
                normalized.append('milestones')
            elif c in ['task']:
                normalized.append('tasks')
            elif c in ['bug']:
                normalized.append('bugs')
            elif c in ['meeting']:
                normalized.append('meetings')
            elif c in all_categories:
                normalized.append(c)
        active_cats = normalized if normalized else all_categories
    else:
        active_cats = all_categories

    if set(active_cats) == set(all_categories):
        selected_cat = 'all'
    elif len(active_cats) == 1:
        selected_cat = active_cats[0]
    else:
        selected_cat = 'multiple'

    # Member filter
    member_id = request.GET.get('member')
    if member_id in ['', 'all', None]:
        member_id = None

    calendar_data = build_month_calendar_matrix(
        workspace=workspace,
        year=year,
        month=month,
        target_date=target_date,
        categories=active_cats,
        member_id=member_id
    )

    upcoming_events = get_upcoming_schedule_items(
        workspace=workspace,
        limit=5,
        categories=active_cats,
        member_id=member_id
    )

    week_data = None
    day_data = None
    if active_view == 'week':
        week_data = build_week_calendar_matrix(
            workspace=workspace,
            target_date=target_date,
            categories=active_cats,
            member_id=member_id
        )
        prev_date = target_date - timedelta(days=7)
        next_date = target_date + timedelta(days=7)
    elif active_view == 'day':
        day_data = build_day_calendar_matrix(
            workspace=workspace,
            target_date=target_date,
            categories=active_cats,
            member_id=member_id
        )
        prev_date = target_date - timedelta(days=1)
        next_date = target_date + timedelta(days=1)
    else:
        prev_date = None
        next_date = None

    # Compute prev and next month
    if month == 1:
        prev_month, prev_year = 12, year - 1
        next_month, next_year = 2, year
    elif month == 12:
        prev_month, prev_year = 11, year
        next_month, next_year = 1, year + 1
    else:
        prev_month, prev_year = month - 1, year
        next_month, next_year = month + 1, year

    workspace_members = WorkspaceMembership.objects.filter(
        workspace=workspace,
        status=MembershipStatus.ACTIVE
    ).select_related('user').order_by('user__first_name', 'user__username')

    context = {
        'workspace': workspace,
        'membership': membership,
        'year': year,
        'month': month,
        'target_date': target_date,
        'prev_date': prev_date,
        'next_date': next_date,
        'month_name': py_calendar.month_name[month],
        'weeks': calendar_data['weeks'],
        'week_data': week_data,
        'day_data': day_data,
        'mini_calendar': calendar_data['mini_calendar'],
        'total_items_count': calendar_data['total_items_count'],
        'active_view': active_view,
        'active_cats': active_cats,
        'selected_cat': selected_cat,
        'upcoming_events': upcoming_events,
        'selected_member': member_id,
        'workspace_members': workspace_members,
        'prev_year': prev_year,
        'prev_month': prev_month,
        'next_year': next_year,
        'next_month': next_month,
        'today': today,
    }
    return render(request, 'calendars/calendar_view.html', context)


@workspace_member_required
def agenda_view(request, slug):
    """
    Chronological Agenda timeline stream grouped by date with category filters,
    Today's Summary metric chips, and Upcoming list matching Screen 2.
    """
    workspace = request.workspace
    membership = request.membership

    today = timezone.localdate()

    # Parse target date
    date_str = request.GET.get('date', '').strip()
    if date_str:
        try:
            target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            target_date = today
    else:
        target_date = today

    # Category filter: all, tasks, bugs, meetings, milestones, events
    cat_filter = request.GET.get('cat', 'all').lower()
    if cat_filter != 'all':
        active_cats = [cat_filter]
    else:
        active_cats = ['events', 'tasks', 'bugs', 'meetings', 'milestones']

    member_id = request.GET.get('member')
    if member_id in ['', 'all', None]:
        member_id = None

    agenda_data = build_agenda_stream(
        workspace=workspace,
        target_date=target_date,
        categories=active_cats,
        member_id=member_id,
        days_ahead=21
    )

    prev_day = target_date - timedelta(days=1)
    next_day = target_date + timedelta(days=1)

    context = {
        'workspace': workspace,
        'membership': membership,
        'target_date': target_date,
        'prev_day': prev_day,
        'next_day': next_day,
        'today': today,
        'cat_filter': cat_filter,
        'date_groups': agenda_data['date_groups'],
        'today_summary': agenda_data['today_summary'],
        'upcoming_items': agenda_data['upcoming_items'],
        'total_count': agenda_data['total_count'],
    }
    return render(request, 'calendars/agenda_view.html', context)


@workspace_member_required
def upcoming_deadlines_view(request, slug):
    """
    Unified Upcoming Deadlines dashboard with filter pills, timeframe filter,
    overdue item tracking, and summary cards matching Screen 5.
    """
    workspace = request.workspace
    membership = request.membership

    cat_filter = request.GET.get('cat', 'all').lower()
    try:
        timeframe_days = int(request.GET.get('days', 30))
    except (ValueError, TypeError):
        timeframe_days = 30

    deadlines_data = build_upcoming_deadlines(
        workspace=workspace,
        timeframe_days=timeframe_days,
        category_filter=cat_filter
    )

    context = {
        'workspace': workspace,
        'membership': membership,
        'cat_filter': cat_filter,
        'timeframe_days': timeframe_days,
        'today_items': deadlines_data['today'],
        'tomorrow_items': deadlines_data['tomorrow'],
        'next_7_items': deadlines_data['next_7_days'],
        'next_14_items': deadlines_data['next_14_days'],
        'next_30_items': deadlines_data['next_30_days'],
        'later_items': deadlines_data['later'],
        'overdue_items': deadlines_data['overdue_items'],
        'deadline_summary': deadlines_data['deadline_summary'],
        'total_deadlines': deadlines_data['total_deadlines'],
    }
    return render(request, 'calendars/upcoming_deadlines.html', context)


@workspace_member_required
def event_create_view(request, slug):
    """
    Create New Event page with formatted Agenda toolbar, Documents upload,
    Reference Links, and quick connects matching Screen 3.
    """
    workspace = request.workspace
    membership = request.membership

    today = timezone.localdate()
    now = timezone.now()
    next_hour = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    auto_meet_code = generate_unique_meeting_code()

    if request.method == 'POST':
        form = CalendarEventForm(request.POST, workspace=workspace)
        if form.is_valid():
            invitees = form.cleaned_data.get('invitees')
            uploaded_files = request.FILES.getlist('document_files')
            event = create_calendar_event(
                workspace=workspace,
                user=request.user,
                data=form.cleaned_data,
                invitees=invitees,
                uploaded_files=uploaded_files
            )
            messages.success(request, f"Event '{event.title}' scheduled successfully.")
            return redirect('calendars:event_detail', slug=workspace.slug, event_id=event.id)
    else:
        # Check pre-filled date or type from query params
        pre_date_str = request.GET.get('date')
        if pre_date_str:
            try:
                pre_date = datetime.strptime(pre_date_str, '%Y-%m-%d').date()
            except ValueError:
                pre_date = today
        else:
            pre_date = today

        pre_type = request.GET.get('type', CalendarEventType.GENERAL).upper()
        if pre_type not in CalendarEventType.values:
            pre_type = CalendarEventType.GENERAL

        form = CalendarEventForm(
            workspace=workspace,
            initial={
                'start_date': pre_date,
                'start_time': next_hour.time().strftime('%H:%M'),
                'end_date': pre_date,
                'end_time': (next_hour + timedelta(hours=1)).time().strftime('%H:%M'),
                'event_type': pre_type,
                'calendar_category': CalendarCategory.WORKSPACE
            }
        )

    workspace_members = WorkspaceMembership.objects.filter(
        workspace=workspace,
        status=MembershipStatus.ACTIVE
    ).select_related('user').order_by('user__first_name', 'user__username')

    context = {
        'workspace': workspace,
        'membership': membership,
        'form': form,
        'workspace_members': workspace_members,
        'today': today,
        'auto_meet_code': auto_meet_code,
    }
    return render(request, 'calendars/event_create.html', context)


@workspace_member_required
def event_detail_view(request, slug, event_id):
    """
    Event Details Page matching Screen 4:
    Hero card, status badges, summary mini-table, tabs (Overview, People, Connected Items, Activity),
    and bottom action buttons.
    """
    workspace = request.workspace
    membership = request.membership

    event = get_object_or_404(
        CalendarEvent.objects.select_related(
            'workspace', 'created_by', 'linked_task', 'linked_bug', 'linked_meeting'
        ).prefetch_related('attendees__user', 'attachments__file'),
        workspace=workspace,
        id=event_id
    )

    attendees = list(event.attendees.select_related('user').all())
    attachments = event.attachments.select_related('file').all()
    can_manage = (event.created_by == request.user or membership.can_manage_content)
    user_attendee = next((a for a in attendees if a.user_id == request.user.id), None)
    rsvp_counts = {
        'accepted': sum(1 for a in attendees if a.status == AttendeeStatus.ACCEPTED),
        'tentative': sum(1 for a in attendees if a.status == AttendeeStatus.TENTATIVE),
        'declined': sum(1 for a in attendees if a.status == AttendeeStatus.DECLINED),
        'invited': sum(1 for a in attendees if a.status == AttendeeStatus.INVITED),
    }

    meet_allowed, meet_restriction = check_user_meet_access(request.user)
    can_join_linked_meeting = False
    linked_meeting_accessible = True
    if event.linked_meeting:
        linked_meeting_accessible, _ = user_can_access_meeting(event.linked_meeting, request.user)
        can_join_linked_meeting = (
            meet_allowed
            and linked_meeting_accessible
            and event.status != EventStatus.CANCELLED
            and event.linked_meeting.status in (MeetingStatus.SCHEDULED, MeetingStatus.LIVE)
        )

    can_rsvp = (
        event.status != EventStatus.CANCELLED
        and (
            user_attendee is not None
            or event.created_by_id == request.user.id
            or event.calendar_category == CalendarCategory.WORKSPACE
        )
    )
    if event.linked_meeting and not linked_meeting_accessible:
        can_rsvp = False

    context = {
        'workspace': workspace,
        'membership': membership,
        'event': event,
        'attendees': attendees,
        'attachments': attachments,
        'attendee_count': len(attendees),
        'rsvp_counts': rsvp_counts,
        'attachment_count': attachments.count(),
        'can_manage': can_manage,
        'user_attendee': user_attendee,
        'can_rsvp': can_rsvp,
        'meet_allowed': meet_allowed,
        'meet_restriction': meet_restriction,
        'can_join_linked_meeting': can_join_linked_meeting,
        'linked_meeting_accessible': linked_meeting_accessible,
    }
    return render(request, 'calendars/event_detail.html', context)


@workspace_member_required
@require_POST
def event_rsvp_view(request, slug, event_id):
    """
    Authorized POST-only RSVP endpoint for Calendar events.
    Updates CalendarEventAttendee and bidirectionally synchronizes linked MeetingInvite
    without overwriting TENTATIVE with INVITED.
    """
    workspace = request.workspace
    event = get_object_or_404(
        CalendarEvent.objects.select_related('linked_meeting'),
        workspace=workspace,
        id=event_id,
    )

    if event.status == EventStatus.CANCELLED:
        messages.error(request, "Cannot RSVP to a cancelled event.")
        return redirect('calendars:event_detail', slug=workspace.slug, event_id=event.id)

    attendee = CalendarEventAttendee.objects.filter(event=event, user=request.user).first()
    if event.calendar_category == CalendarCategory.PERSONAL and attendee is None and event.created_by_id != request.user.id:
        return HttpResponseForbidden("You do not have access to RSVP to this personal event.")

    if event.linked_meeting:
        meet_allowed, _ = check_user_meet_access(request.user)
        if not meet_allowed:
            return HttpResponseForbidden("Your Meet access is currently restricted.")
        allowed, denial_reason = user_can_access_meeting(event.linked_meeting, request.user)
        if not allowed:
            raise PermissionDenied(denial_reason)

    decision = (request.POST.get('status') or '').strip().upper()
    if decision not in (AttendeeStatus.ACCEPTED, AttendeeStatus.DECLINED, AttendeeStatus.TENTATIVE):
        messages.error(request, "Invalid RSVP choice.")
        return redirect('calendars:event_detail', slug=workspace.slug, event_id=event.id)

    apply_rsvp_decision(event, request.user, decision)

    label = dict(AttendeeStatus.choices).get(decision, decision)
    messages.success(request, f"RSVP updated to {label} for '{event.title}'.")
    return redirect('calendars:event_detail', slug=workspace.slug, event_id=event.id)


@login_required
def email_rsvp_view(request, token):
    """
    Signed, expiring, recipient-bound email RSVP landing & confirmation endpoint.
    GET never mutates RSVP state (protects against email security scanners/prefetchers).
    POST (CSRF-protected) applies the RSVP decision atomically with full RBAC & Meet Governance checks.
    """
    try:
        payload = verify_email_rsvp_token(token)
    except SignatureExpired:
        return render(
            request,
            'calendars/email_rsvp_confirm.html',
            {'rsvp_state': 'expired', 'reason': 'This RSVP link has expired (72-hour validity window elapsed).'},
            status=410,
        )
    except BadSignature:
        return render(
            request,
            'calendars/email_rsvp_confirm.html',
            {'rsvp_state': 'invalid', 'reason': 'This RSVP link is invalid or has been tampered with.'},
            status=400,
        )

    token_uid = str(payload.get('uid') or '')
    ws_slug = str(payload.get('ws') or '')
    target_type = str(payload.get('tt') or '')
    target_id = str(payload.get('tid') or '')
    token_decision = str(payload.get('dec') or 'ACCEPTED').upper()
    if token_decision not in (AttendeeStatus.ACCEPTED, AttendeeStatus.TENTATIVE, AttendeeStatus.DECLINED):
        token_decision = AttendeeStatus.ACCEPTED

    if str(request.user.id) != token_uid:
        return render(
            request,
            'calendars/email_rsvp_confirm.html',
            {
                'rsvp_state': 'unauthorized',
                'reason': 'This RSVP link was issued for a different AetherSpace account.',
            },
            status=403,
        )

    membership = WorkspaceMembership.objects.select_related('workspace').filter(
        workspace__slug=ws_slug,
        user=request.user,
        status=MembershipStatus.ACTIVE,
    ).first()
    if not membership:
        return render(
            request,
            'calendars/email_rsvp_confirm.html',
            {
                'rsvp_state': 'unauthorized',
                'reason': 'You are no longer an active member of this workspace.',
            },
            status=403,
        )
    workspace = membership.workspace

    event = None
    meeting = None
    if target_type == 'calendar_event':
        event = CalendarEvent.objects.select_related('linked_meeting', 'created_by').filter(
            workspace=workspace,
            id=target_id,
        ).first()
        meeting = event.linked_meeting if event else None
    elif target_type == 'meeting':
        meeting = Meeting.objects.select_related('host').filter(
            workspace=workspace,
            id=target_id,
        ).first()
        if meeting:
            event = meeting.calendar_events.order_by('created_at').first()

    if not event and not meeting:
        return render(
            request,
            'calendars/email_rsvp_confirm.html',
            {'rsvp_state': 'invalid', 'reason': 'The referenced event or meeting could not be found.'},
            status=404,
        )

    if (event and event.status == EventStatus.CANCELLED) or (meeting and meeting.status in (MeetingStatus.CANCELLED, MeetingStatus.ENDED)):
        return render(
            request,
            'calendars/email_rsvp_confirm.html',
            {
                'rsvp_state': 'expired',
                'workspace': workspace,
                'event': event,
                'meeting': meeting,
                'reason': 'This event or meeting has already been cancelled or ended.',
            },
            status=410,
        )

    end_dt = (event.end_at if event else None) or (meeting.scheduled_end if meeting else None)
    if end_dt and timezone.now() > end_dt:
        return render(
            request,
            'calendars/email_rsvp_confirm.html',
            {
                'rsvp_state': 'expired',
                'workspace': workspace,
                'event': event,
                'meeting': meeting,
                'reason': 'This event has already ended.',
            },
            status=410,
        )

    attendee = CalendarEventAttendee.objects.filter(event=event, user=request.user).first() if event else None
    if event and event.calendar_category == CalendarCategory.PERSONAL and attendee is None and event.created_by_id != request.user.id:
        return render(
            request,
            'calendars/email_rsvp_confirm.html',
            {'rsvp_state': 'unauthorized', 'reason': 'You do not have permission to RSVP to this personal event.'},
            status=403,
        )

    if meeting:
        meet_allowed, restriction = check_user_meet_access(request.user)
        if not meet_allowed:
            return render(
                request,
                'calendars/email_rsvp_confirm.html',
                {
                    'rsvp_state': 'unauthorized',
                    'reason': (
                        f"Your Meet access is restricted until {restriction.restricted_until:%b %d, %Y}."
                        if restriction else "Your Meet access is currently restricted."
                    ),
                },
                status=403,
            )
        allowed, denial_reason = user_can_access_meeting(meeting, request.user)
        if not allowed:
            return render(
                request,
                'calendars/email_rsvp_confirm.html',
                {'rsvp_state': 'unauthorized', 'reason': denial_reason or 'You are not invited to this meeting.'},
                status=403,
            )

    if request.method == 'POST':
        chosen = (request.POST.get('status') or token_decision).strip().upper()
        if chosen not in (AttendeeStatus.ACCEPTED, AttendeeStatus.TENTATIVE, AttendeeStatus.DECLINED):
            chosen = token_decision

        from .services import apply_meeting_or_event_rsvp
        apply_meeting_or_event_rsvp(request.user, chosen, meeting=meeting, event=event)

        decision_label = dict(AttendeeStatus.choices).get(chosen, chosen)
        return render(
            request,
            'calendars/email_rsvp_confirm.html',
            {
                'rsvp_state': 'success',
                'workspace': workspace,
                'event': event,
                'meeting': meeting,
                'decision': chosen,
                'decision_label': decision_label,
                'token': token,
            },
        )

    decision_label = dict(AttendeeStatus.choices).get(token_decision, token_decision)
    return render(
        request,
        'calendars/email_rsvp_confirm.html',
        {
            'rsvp_state': 'confirm',
            'workspace': workspace,
            'event': event,
            'meeting': meeting,
            'decision': token_decision,
            'decision_label': decision_label,
            'current_status': attendee.status if attendee else None,
            'token': token,
        },
    )


@workspace_member_required
def event_edit_view(request, slug, event_id):
    """
    Edit existing event details with RBAC authorization check.
    """
    workspace = request.workspace
    membership = request.membership

    event = get_object_or_404(CalendarEvent, workspace=workspace, id=event_id)

    # Permission check: creator or workspace manager/admin only
    if event.created_by != request.user and not membership.can_manage_content:
        return HttpResponseForbidden("You do not have permission to edit this event.")

    if request.method == 'POST':
        old_start = event.start_at
        old_end = event.end_at
        old_status = event.status
        old_attendee_map = {
            att.user_id: att.user
            for att in event.attendees.select_related('user')
        }
        form = CalendarEventForm(request.POST, instance=event, workspace=workspace)
        if form.is_valid():
            added_users = []
            removed_users = []
            remaining_users = []
            try:
                with transaction.atomic():
                    # Maintain consistent lock order across RSVP & Calendar edits:
                    # always lock linked Meeting row(s) BEFORE locking/saving CalendarEvent.
                    new_linked = form.cleaned_data.get('linked_meeting')
                    meeting_ids_to_lock = sorted(
                        {
                            mid for mid in (
                                event.linked_meeting_id,
                                new_linked.id if new_linked else None,
                            ) if mid
                        },
                        key=lambda x: str(x),
                    )
                    if meeting_ids_to_lock:
                        list(
                            Meeting.objects.select_for_update()
                            .filter(id__in=meeting_ids_to_lock)
                            .order_by('id')
                        )
                    CalendarEvent.objects.select_for_update().filter(id=event.id).first()

                    event = form.save(commit=False)
                    event.start_at = form.cleaned_data['computed_start_at']
                    event.end_at = form.cleaned_data['computed_end_at']
                    event.agenda = form.cleaned_data.get('agenda', '')
                    event.reference_links = form.cleaned_data.get('reference_links', [])
                    event.save()

                    # Upload new files if provided
                    for f in request.FILES.getlist('document_files'):
                        attach_file_to_event(event, f, request.user)

                    # Sync attendees (preserving existing RSVP statuses such as TENTATIVE)
                    invitees = form.cleaned_data.get('invitees')
                    if invitees is not None:
                        invitee_list = list(invitees)
                        current_user_ids = {u.id for u in invitee_list}
                        if event.created_by_id:
                            current_user_ids.add(event.created_by_id)
                        removed_ids = set(old_attendee_map.keys()) - current_user_ids
                        removed_users = [old_attendee_map[uid] for uid in removed_ids if uid != request.user.id]
                        CalendarEventAttendee.objects.filter(event=event).exclude(user_id__in=current_user_ids).delete()
                        for u in invitee_list:
                            _, created = CalendarEventAttendee.objects.get_or_create(
                                event=event,
                                user=u,
                                defaults={'status': AttendeeStatus.INVITED}
                            )
                            if u.id != request.user.id:
                                if created and u.id not in old_attendee_map:
                                    added_users.append(u)
                                else:
                                    remaining_users.append(u)
                    else:
                        remaining_users = [u for uid, u in old_attendee_map.items() if uid != request.user.id]

                    if event.linked_meeting_id:
                        sync_calendar_event_to_meeting(event, actor=request.user)

                    schedule_changed = (event.start_at != old_start or event.end_at != old_end)
                    if event.status == EventStatus.CANCELLED and old_status != EventStatus.CANCELLED:
                        edit_action = 'cancelled'
                    elif schedule_changed:
                        edit_action = 'rescheduled'
                    else:
                        edit_action = 'updated'

                    def _dispatch_edit_emails():
                        from notifications.email_service import send_calendar_event_email
                        for u in removed_users:
                            send_calendar_event_email(event, u, action='removed', actor=request.user)
                        if edit_action != 'cancelled':
                            for u in added_users:
                                send_calendar_event_email(event, u, action='added', actor=request.user)
                        for u in remaining_users:
                            send_calendar_event_email(
                                event,
                                u,
                                action=edit_action,
                                actor=request.user,
                                old_start=old_start if schedule_changed else None,
                                old_end=old_end if schedule_changed else None,
                            )

                    transaction.on_commit(_dispatch_edit_emails)
            except PermissionDenied as exc:
                return HttpResponseForbidden(str(exc))
            except ValidationError as exc:
                messages.error(request, exc.message if hasattr(exc, 'message') else str(exc))
                return redirect('calendars:event_edit', slug=workspace.slug, event_id=event.id)

            messages.success(request, f"Event '{event.title}' updated successfully.")
            return redirect('calendars:event_detail', slug=workspace.slug, event_id=event.id)
    else:
        form = CalendarEventForm(instance=event, workspace=workspace)

    workspace_members = WorkspaceMembership.objects.filter(
        workspace=workspace,
        status=MembershipStatus.ACTIVE
    ).select_related('user').order_by('user__first_name', 'user__username')

    attachments = event.attachments.select_related('file').all()

    if event.linked_meeting:
        auto_meet_code = event.linked_meeting.meeting_code
    elif event.meeting_link and 'meet-' in event.meeting_link:
        import re
        m_code = re.search(r'meet-[a-z0-9]{4}-[a-z0-9]{4}', event.meeting_link)
        auto_meet_code = m_code.group(0) if m_code else generate_unique_meeting_code()
    else:
        auto_meet_code = generate_unique_meeting_code()

    context = {
        'workspace': workspace,
        'membership': membership,
        'event': event,
        'form': form,
        'attachments': attachments,
        'workspace_members': workspace_members,
        'auto_meet_code': auto_meet_code,
    }
    return render(request, 'calendars/event_edit.html', context)


@workspace_member_required
def event_delete_view(request, slug, event_id):
    """
    Delete event with RBAC authorization check.
    """
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    workspace = request.workspace
    membership = request.membership

    event = get_object_or_404(CalendarEvent, workspace=workspace, id=event_id)

    # Permission check: creator or workspace manager/admin only
    if event.created_by != request.user and not membership.can_manage_content:
        return HttpResponseForbidden("You do not have permission to delete this event.")

    linked_meeting = event.linked_meeting
    if linked_meeting and linked_meeting.status in (MeetingStatus.SCHEDULED, MeetingStatus.LIVE):
        if linked_meeting.host != request.user and not membership.can_manage_content:
            return HttpResponseForbidden("You do not have permission to cancel the linked meeting.")
        if request.POST.get('confirm_cancel_meeting') != '1':
            messages.error(request, "Please confirm cancellation of the linked meeting before deleting this event.")
            return redirect('calendars:event_detail', slug=workspace.slug, event_id=event.id)

    title = event.title
    recipients = [att.user for att in event.attendees.select_related('user') if att.user_id != request.user.id]
    from types import SimpleNamespace
    event_snapshot = SimpleNamespace(
        id=event.id,
        title=event.title,
        workspace=workspace,
        workspace_id=workspace.id,
        start_at=event.start_at,
        end_at=event.end_at,
        agenda=event.agenda,
        description=event.description,
        linked_meeting=linked_meeting,
        created_by=event.created_by,
    )
    with transaction.atomic():
        if linked_meeting and linked_meeting.status in (MeetingStatus.SCHEDULED, MeetingStatus.LIVE):
            linked_meeting._syncing_from_calendar = True
            cancel_meeting(linked_meeting, request.user)
        event.delete()

        if recipients:
            def _dispatch_delete_emails():
                from notifications.email_service import send_calendar_event_email
                for u in recipients:
                    send_calendar_event_email(event_snapshot, u, action='cancelled', actor=request.user)

            transaction.on_commit(_dispatch_delete_emails)

    messages.success(request, f"Event '{title}' was deleted.")
    return redirect('calendars:calendar_view', slug=workspace.slug)


@workspace_member_required
def calendar_feed_api(request, slug):
    """
    JSON feed endpoint for asynchronous calendar loading or client mini-calendars.
    """
    workspace = request.workspace
    today = timezone.localdate()

    try:
        year = int(request.GET.get('year', today.year))
        month = int(request.GET.get('month', today.month))
    except (ValueError, TypeError):
        year, month = today.year, today.month

    data = build_month_calendar_matrix(workspace, year, month)
    # Strip non-serializable objects
    simplified_weeks = []
    for week in data['weeks']:
        simplified_days = []
        for day in week:
            simplified_days.append({
                'date': day['date'].isoformat(),
                'day_number': day['day_number'],
                'is_current_month': day['is_current_month'],
                'is_today': day['is_today'],
                'items_count': len(day['items']),
                'items': [{
                    'id': it['id'],
                    'title': it['title'],
                    'category': it['category'],
                    'color': it['color'],
                    'start_time': it['start_time'],
                    'detail_url': it['detail_url']
                } for it in day['items'][:5]]
            })
        simplified_weeks.append(simplified_days)

    return JsonResponse({
        'year': year,
        'month': month,
        'month_name': data['month_name'],
        'weeks': simplified_weeks,
        'total_items': data['total_items_count']
    })
