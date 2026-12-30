import logging
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.urls import reverse
from django.db.models import Q, Count
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.core.exceptions import PermissionDenied

from workspaces.permissions import workspace_member_required, can_user_perform_action
from core.utils import safe_redirect
from workspaces.models import Workspace, WorkspaceMembership, MembershipStatus, WorkspaceRole, WorkspaceModule
from accounts.models import User
from .models import (
    Bug, BugActivity, BugComment, BugStatus, BugPriority,
    BugSeverity, BugEnvironment, BugAttachment
)
from .forms import BugForm, BugFilterForm
from .services import create_bug, update_bug, change_bug_status
from files.models import StoredFile
from files.services import (
    SupabaseStorageService, compute_sha256, detect_file_category, MAX_FILE_SIZE_BYTES
)

logger = logging.getLogger(__name__)


@login_required
def bugs_redirect_router(request):
    """
    Intelligent routing for /bugs/ root endpoint:
    Redirects to the user's active workspace bug list if available,
    or falls back to the cross-workspace 'My Bugs' view.
    """
    first_membership = WorkspaceMembership.objects.filter(
        user=request.user,
        status=MembershipStatus.ACTIVE,
        workspace__status='ACTIVE'
    ).select_related('workspace').first()

    if first_membership:
        return redirect('bugs:bug_list', slug=first_membership.workspace.slug)
    return redirect('bugs:my_bugs')


@workspace_member_required
def bug_dashboard_view(request, slug):
    """
    Visual Bug Tracking Dashboard matching Panel 1 of mockup:
    Metric cards, Bugs by Status donut breakdown, Bugs by Priority,
    Recent Bugs list, and Top Modules breakdown.
    """
    workspace = request.workspace
    membership = request.membership

    bugs_qs = Bug.objects.filter(workspace=workspace).select_related('assignee', 'reporter', 'module', 'linked_task')

    total_bugs = bugs_qs.count()
    open_count = bugs_qs.filter(status=BugStatus.OPEN).count()
    in_progress_count = bugs_qs.filter(status=BugStatus.IN_PROGRESS).count()
    resolved_count = bugs_qs.filter(status=BugStatus.RESOLVED).count()
    closed_count = bugs_qs.filter(status=BugStatus.CLOSED).count()

    # Calculate status percentages and accurate SVG donut segments (circumference = 100)
    raw_segments = [
        ('open', 'Open', open_count, '#ef4444'),
        ('in_progress', 'In Progress', in_progress_count, '#3b82f6'),
        ('resolved', 'Resolved', resolved_count, '#10b981'),
        ('closed', 'Closed', closed_count, '#a855f7'),
    ]

    status_breakdown = {}
    chart_segments = []
    accumulated_offset = 0.0

    for key, label, count, color in raw_segments:
        pct_val = round((count / total_bugs * 100), 1) if total_bugs > 0 else 0.0
        length_val = (count / total_bugs * 100.0) if total_bugs > 0 else 0.0

        status_breakdown[key] = {
            'count': count,
            'pct': pct_val,
            'label': label,
            'color': color,
        }

        if count > 0:
            chart_segments.append({
                'key': key,
                'label': label,
                'count': count,
                'color': color,
                'pct': pct_val,
                'dasharray': f"{length_val:.2f} 100",
                'dashoffset': f"-{accumulated_offset:.2f}",
            })
            accumulated_offset += length_val

    # Priority counts & open estimated defect effort
    from decimal import Decimal
    from django.db.models import Sum
    priority_counts = {
        'critical': bugs_qs.filter(priority=BugPriority.CRITICAL).count(),
        'high': bugs_qs.filter(priority=BugPriority.HIGH).count(),
        'medium': bugs_qs.filter(priority=BugPriority.MEDIUM).count(),
        'low': bugs_qs.filter(priority=BugPriority.LOW).count(),
    }
    open_estimated_hours = bugs_qs.filter(
        status__in=[BugStatus.OPEN, BugStatus.IN_PROGRESS]
    ).aggregate(total=Sum('estimated_hours'))['total'] or Decimal('0')

    # Top modules with bugs
    module_counts = bugs_qs.exclude(module__isnull=True).values('module__id', 'module__name').annotate(count=Count('id')).order_by('-count')[:5]
    top_modules = []
    for item in module_counts:
        c = item['count']
        mod_pct = round((c / total_bugs * 100), 1) if total_bugs > 0 else 0
        top_modules.append({
            'module': item['module__name'],
            'module_id': item['module__id'],
            'count': c,
            'pct': mod_pct
        })

    # Recent 6 bugs
    recent_bugs = bugs_qs.order_by('-created_at')[:6]

    context = {
        'workspace': workspace,
        'membership': membership,
        'total_bugs': total_bugs,
        'open_count': open_count,
        'in_progress_count': in_progress_count,
        'resolved_count': resolved_count,
        'closed_count': closed_count,
        'status_breakdown': status_breakdown,
        'chart_segments': chart_segments,
        'priority_counts': priority_counts,
        'open_estimated_hours': open_estimated_hours,
        'top_modules': top_modules,
        'recent_bugs': recent_bugs,
    }
    return render(request, 'bugs/bug_dashboard.html', context)


@workspace_member_required
def bug_list_view(request, slug):
    """
    Filterable, searchable, and paginated Bug List matching Panel 2 of mockup.
    Includes status filter tabs, search toolbar, multi-select criteria, and quick actions.
    """
    workspace = request.workspace
    membership = request.membership

    bugs_qs = Bug.objects.filter(workspace=workspace).select_related(
        'assignee', 'assignee__profile', 'reporter', 'reporter__profile', 'module', 'linked_task'
    )

    # Status counts for tabs (single conditional aggregate)
    bug_tab_agg = Bug.objects.filter(workspace=workspace).aggregate(
        all=Count('id'),
        open=Count('id', filter=Q(status=BugStatus.OPEN)),
        in_progress=Count('id', filter=Q(status=BugStatus.IN_PROGRESS)),
        resolved=Count('id', filter=Q(status=BugStatus.RESOLVED)),
        closed=Count('id', filter=Q(status=BugStatus.CLOSED)),
        my_bugs=Count('id', filter=Q(assignee=request.user)),
    )
    status_counts = {
        'all': bug_tab_agg['all'] or 0,
        'open': bug_tab_agg['open'] or 0,
        'in_progress': bug_tab_agg['in_progress'] or 0,
        'resolved': bug_tab_agg['resolved'] or 0,
        'closed': bug_tab_agg['closed'] or 0,
        'my_bugs': bug_tab_agg['my_bugs'] or 0,
    }

    # Filters
    q = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()
    priority_filter = request.GET.get('priority', '').strip()
    severity_filter = request.GET.get('severity', '').strip()
    module_filter = request.GET.get('module', '').strip()
    environment_filter = request.GET.get('environment', '').strip()
    assignee_filter = request.GET.get('assignee', '').strip()

    if q:
        clean_q = q.lstrip('#')
        bugs_qs = bugs_qs.filter(
            Q(title__icontains=q) |
            Q(bug_code__icontains=clean_q) |
            Q(description__icontains=q) |
            Q(labels__icontains=q)
        )

    if status_filter:
        if status_filter.upper() == 'MY_BUGS':
            bugs_qs = bugs_qs.filter(assignee=request.user)
        elif status_filter in dict(BugStatus.choices):
            bugs_qs = bugs_qs.filter(status=status_filter)

    if priority_filter and priority_filter in dict(BugPriority.choices):
        bugs_qs = bugs_qs.filter(priority=priority_filter)

    if severity_filter and severity_filter in dict(BugSeverity.choices):
        bugs_qs = bugs_qs.filter(severity=severity_filter)

    if module_filter:
        bugs_qs = bugs_qs.filter(Q(module__id__iexact=module_filter) | Q(module__name__iexact=module_filter))

    if environment_filter and environment_filter in dict(BugEnvironment.choices):
        bugs_qs = bugs_qs.filter(environment=environment_filter)

    if assignee_filter:
        if assignee_filter == 'unassigned':
            bugs_qs = bugs_qs.filter(assignee__isnull=True)
        elif assignee_filter == 'me':
            bugs_qs = bugs_qs.filter(assignee=request.user)
        else:
            bugs_qs = bugs_qs.filter(assignee_id=assignee_filter)

    # Order by creation date
    bugs_qs = bugs_qs.order_by('-created_at')

    # Pagination: 10 per page matching mockup
    paginator = Paginator(bugs_qs, 10)
    page_num = request.GET.get('page', 1)
    try:
        page_obj = paginator.page(page_num)
    except PageNotAnInteger:
        page_obj = paginator.page(1)
    except EmptyPage:
        page_obj = paginator.page(paginator.num_pages)

    # Active workspace members for assignee dropdown & hover cards
    active_members = list(
        WorkspaceMembership.objects.filter(
            workspace=workspace,
            status=MembershipStatus.ACTIVE
        ).select_related('user', 'user__profile')
    )
    page_bugs = list(page_obj.object_list)

    from core.cache_utils import attach_users_availability
    bug_page_users = [request.user] + [m.user for m in active_members]
    for b in page_bugs:
        bug_page_users.extend([b.assignee, b.reporter])
    attach_users_availability(bug_page_users)

    workspace_modules = WorkspaceModule.objects.filter(workspace=workspace).order_by('name')

    context = {
        'workspace': workspace,
        'membership': membership,
        'page_obj': page_obj,
        'total_filtered': paginator.count,
        'status_counts': status_counts,
        'active_members': active_members,
        'workspace_modules': workspace_modules,
        'current_q': q,
        'current_status': status_filter,
        'current_priority': priority_filter,
        'current_severity': severity_filter,
        'current_module': module_filter,
        'current_environment': environment_filter,
        'current_assignee': assignee_filter,
        'BugStatus': BugStatus,
        'BugPriority': BugPriority,
        'BugSeverity': BugSeverity,
        'BugEnvironment': BugEnvironment,
    }
    return render(request, 'bugs/bug_list.html', context)


@workspace_member_required
def bug_detail_view(request, slug, bug_code):
    """
    Detailed Bug View matching Panel 3 & 7 of mockup:
    Left tabs (Overview, Comments, Attachments, Activity),
    Steps to Reproduce, Expected vs Actual results, and Sidebar metadata.
    """
    workspace = request.workspace
    membership = request.membership

    # Strip potential prefix variations
    clean_code = bug_code.strip()
    if not clean_code.startswith('B-'):
        clean_code = f"B-{clean_code.lstrip('#')}"

    bug = get_object_or_404(
        Bug.objects.select_related('workspace', 'assignee', 'reporter', 'module', 'linked_task').prefetch_related(
            'attachments__file',
            'attachments__file__uploaded_by'
        ),
        workspace=workspace,
        bug_code=clean_code
    )

    activities = list(bug.activities.select_related('actor').order_by('-created_at'))
    comments = list(bug.comments.select_related('author').order_by('created_at'))
    attachments = list(bug.attachments.select_related('file', 'file__uploaded_by').all())

    # Pre-fetch membership map for activity actors for universal hover card
    activity_actor_ids = {a.actor_id for a in activities if a.actor_id}
    if activity_actor_ids:
        activity_memberships = {
            m.user_id: m for m in WorkspaceMembership.objects.filter(
                workspace=workspace,
                user_id__in=activity_actor_ids
            ).select_related('user')
        }
        for a in activities:
            if a.actor_id and a.actor_id in activity_memberships:
                a.actor_member = activity_memberships[a.actor_id]
                a.actor_role = a.actor_member.functional_role or a.actor_member.get_role_display()
            else:
                a.actor_member = None
                a.actor_role = "Member"
    else:
        for a in activities:
            a.actor_member = None
            a.actor_role = "Member"

    # Pre-fetch membership map for attachment uploaders for people_hover_card
    uploader_user_ids = {att.file.uploaded_by_id for att in attachments if att.file and att.file.uploaded_by_id}
    if uploader_user_ids:
        uploader_memberships = {
            m.user_id: m for m in WorkspaceMembership.objects.filter(
                workspace=workspace,
                user_id__in=uploader_user_ids
            ).select_related('user')
        }
        for att in attachments:
            if att.file and att.file.uploaded_by_id in uploader_memberships:
                mem = uploader_memberships[att.file.uploaded_by_id]
                att.uploader_member = mem
                att.uploader_role = mem.functional_role or mem.get_role_display()
            else:
                att.uploader_member = None
                att.uploader_role = "Member"
    else:
        for att in attachments:
            att.uploader_member = None
            att.uploader_role = "Member"

    # Pre-calculate date groupings and time display for chronological activity stream
    import datetime
    from django.utils import timezone
    now_local = timezone.localtime(timezone.now())
    today_date = now_local.date()
    yesterday_date = today_date - datetime.timedelta(days=1)

    prev_date_label = None
    for a in activities:
        local_dt = timezone.localtime(a.created_at)
        act_date = local_dt.date()
        if act_date == today_date:
            date_label = "Today"
        elif act_date == yesterday_date:
            date_label = "Yesterday"
        else:
            date_label = local_dt.strftime("%b %d, %Y")

        a.date_group_label = date_label
        a.show_date_header = (date_label != prev_date_label)
        prev_date_label = date_label
        a.time_display = local_dt.strftime("%I:%M %p")

    # Activity category counts for filter bar
    activity_counts = {
        'all': len(activities),
        'status': sum(1 for a in activities if a.event_category == 'status'),
        'assignment': sum(1 for a in activities if a.event_category == 'assignment'),
        'comment': sum(1 for a in activities if a.event_category == 'comment'),
        'attachment': sum(1 for a in activities if a.event_category == 'attachment'),
        'priority_severity': sum(1 for a in activities if a.event_category == 'priority_severity'),
        'update': sum(1 for a in activities if a.event_category == 'update'),
    }
    activity_hidden_count = max(0, len(activities) - 8)

    # System events (filter out pure COMMENTED action from system list since comments has its own rich card)
    system_events = [a for a in activities if a.action != BugActivity.Action.COMMENTED]

    # Assign item types for template timeline filtering
    for c in comments:
        c.timeline_type = 'comment'
    for a in system_events:
        a.timeline_type = 'system'

    # Interleaved unified timeline sorted chronologically
    timeline_items = sorted(
        comments + system_events,
        key=lambda x: x.created_at,
        reverse=False
    )

    # Separated Planned Effort vs Actual Time Logged (Task Detail parity)
    estimated_hours = float(bug.estimated_hours) if bug.estimated_hours is not None else None
    logged_seconds = bug.total_logged_seconds
    logged_hours = round(logged_seconds / 3600.0, 1)

    def _fmt_hours(val):
        if val == 0:
            return "0h"
        if float(val).is_integer():
            return f"{int(val)}h"
        return f"{val:g}h"

    if estimated_hours is not None and estimated_hours > 0:
        remaining_hours = max(0.0, round(estimated_hours - (logged_seconds / 3600.0), 1))
        time_progress_pct = min(100, int(round(((logged_seconds / 3600.0) / estimated_hours) * 100)))
    elif estimated_hours == 0:
        remaining_hours = 0.0
        time_progress_pct = 100 if logged_seconds > 0 else 0
    else:
        remaining_hours = None
        time_progress_pct = 0

    time_stats = {
        'estimated_hours': estimated_hours,
        'logged_seconds': logged_seconds,
        'logged_hours': logged_hours,
        'remaining_hours': remaining_hours,
        'estimated_display': _fmt_hours(estimated_hours) if estimated_hours is not None else "—",
        'logged_display': _fmt_hours(logged_hours),
        'remaining_display': _fmt_hours(remaining_hours) if remaining_hours is not None else "—",
        'progress_pct': time_progress_pct,
    }

    context = {
        'workspace': workspace,
        'membership': membership,
        'bug': bug,
        'time_stats': time_stats,
        'activities': activities,
        'activity_counts': activity_counts,
        'activity_hidden_count': activity_hidden_count,
        'system_events': system_events,
        'comments': comments,
        'timeline_items': timeline_items,
        'comments_count': len(comments),
        'system_events_count': len(system_events),
        'all_activity_count': len(timeline_items),
        'attachments': attachments,
        'initial_tab': request.GET.get('tab', 'overview'),
        'BugStatus': BugStatus,
        'BugPriority': BugPriority,
        'BugSeverity': BugSeverity,
    }
    return render(request, 'bugs/bug_detail.html', context)


@workspace_member_required
def bug_create_view(request, slug):
    """
    Raise New Bug form matching Panel 4 of mockup.
    Saves new bug with automatic collision-safe B-###### code.
    """
    workspace = request.workspace
    membership = request.membership

    assignee_user = None
    reporter_user = request.user
    if request.method == 'POST':
        form = BugForm(request.POST, request.FILES, workspace=workspace)
        assignee_id = request.POST.get('assignee')
        if assignee_id:
            assignee_user = User.objects.filter(
                id=assignee_id,
                workspace_memberships__workspace=workspace,
                workspace_memberships__status=MembershipStatus.ACTIVE
            ).first()

        reporter_id = request.POST.get('reporter')
        if reporter_id:
            reporter_user = User.objects.filter(
                id=reporter_id,
                workspace_memberships__workspace=workspace,
                workspace_memberships__status=MembershipStatus.ACTIVE
            ).first()
        elif 'reporter' in request.POST:
            # Explicitly cleared or empty
            reporter_user = None
        else:
            reporter_user = request.user

        if form.is_valid():
            final_reporter = form.cleaned_data.get('reporter') or request.user
            can_allocate_sprint = can_user_perform_action(
                request.user, workspace, 'sprint.manage', membership=membership
            )
            final_sprint = form.cleaned_data.get('sprint', '') if can_allocate_sprint else ''
            bug = create_bug(
                workspace=workspace,
                reporter=final_reporter,
                title=form.cleaned_data['title'],
                description=form.cleaned_data.get('description', ''),
                steps_to_reproduce=form.cleaned_data.get('steps_to_reproduce', ''),
                expected_result=form.cleaned_data.get('expected_result', ''),
                actual_result=form.cleaned_data.get('actual_result', ''),
                status=form.cleaned_data.get('status', BugStatus.OPEN),
                priority=form.cleaned_data.get('priority', BugPriority.MEDIUM),
                severity=form.cleaned_data.get('severity', BugSeverity.SEV3),
                environment=form.cleaned_data.get('environment', BugEnvironment.STAGING),
                module=form.cleaned_data.get('module'),
                linked_task=form.cleaned_data.get('linked_task'),
                browser_device=form.cleaned_data.get('browser_device', ''),
                sprint=final_sprint,
                assignee=form.cleaned_data.get('assignee'),
                due_date=form.cleaned_data.get('due_date'),
                estimated_hours=form.cleaned_data.get('estimated_hours'),
                labels=form.cleaned_data.get('labels', ''),
            )

            # Handle file upload attachment
            attached_file = request.FILES.get('attachment_file') or form.cleaned_data.get('attachment_file')
            if attached_file:
                try:
                    from .services import attach_file_to_bug
                    attach_file_to_bug(bug=bug, actor=request.user, file_obj=attached_file)
                except Exception as e:
                    messages.warning(request, f"Bug was reported, but file attachment failed: {e}")

            # Handle external URL attachment
            attached_url = form.cleaned_data.get('attachment_url')
            if attached_url:
                try:
                    from .services import attach_url_to_bug
                    url_name = form.cleaned_data.get('attachment_url_name')
                    attach_url_to_bug(bug=bug, actor=request.user, url=attached_url, name=url_name)
                except Exception as e:
                    messages.warning(request, f"Bug was reported, but link attachment failed: {e}")

            messages.success(request, f"Bug {bug.bug_code} was successfully reported.")
            return redirect('bugs:bug_detail', slug=workspace.slug, bug_code=bug.bug_code)
    else:
        initial_data = {
            'status': BugStatus.OPEN,
            'priority': BugPriority.MEDIUM,
            'severity': BugSeverity.SEV3,
            'environment': BugEnvironment.STAGING,
            'reporter': request.user,
        }
        # Pre-select linked_task if passed via query string (e.g. from task detail)
        linked_task_id = request.GET.get('linked_task')
        if linked_task_id:
            from tasks.models import Task
            task_obj = Task.objects.filter(workspace=workspace, id=linked_task_id).first()
            if task_obj:
                initial_data['linked_task'] = task_obj

        form = BugForm(workspace=workspace, initial=initial_data)

    context = {
        'workspace': workspace,
        'membership': membership,
        'form': form,
        'assignee_user': assignee_user,
        'selected_assignee_id': str(assignee_user.id) if assignee_user else '',
        'reporter_user': reporter_user,
        'selected_reporter_id': str(reporter_user.id) if reporter_user else '',
        'is_create': True,
    }
    return render(request, 'bugs/bug_form.html', context)


@workspace_member_required
def bug_edit_view(request, slug, bug_code):
    """
    Edit Bug view matching Panel 5 of mockup.
    Modifies attributes and records granular audit history.
    """
    workspace = request.workspace
    membership = request.membership

    clean_code = bug_code.strip()
    if not clean_code.startswith('B-'):
        clean_code = f"B-{clean_code.lstrip('#')}"

    bug = get_object_or_404(
        Bug.objects.select_related('workspace', 'assignee', 'reporter', 'module', 'linked_task'),
        workspace=workspace,
        bug_code=clean_code
    )

    # BUG-01 RBAC: Contributors may only edit bugs they reported or are assigned to
    can_edit = (
        membership.can_manage_content or
        (bug.reporter_id == request.user.id) or
        (bug.assignee_id == request.user.id)
    )
    if not can_edit:
        raise PermissionDenied("You do not have permission to edit this defect.")

    assignee_user = bug.assignee
    reporter_user = bug.reporter
    if request.method == 'POST':
        form = BugForm(request.POST, request.FILES, instance=bug, workspace=workspace)
        assignee_id = request.POST.get('assignee')
        if assignee_id:
            assignee_user = User.objects.filter(
                id=assignee_id,
                workspace_memberships__workspace=workspace,
                workspace_memberships__status=MembershipStatus.ACTIVE
            ).first()
        elif 'assignee' in request.POST:
            # Explicitly cleared by user
            assignee_user = None

        reporter_id = request.POST.get('reporter')
        if reporter_id:
            reporter_user = User.objects.filter(
                id=reporter_id,
                workspace_memberships__workspace=workspace,
                workspace_memberships__status=MembershipStatus.ACTIVE
            ).first()
        elif 'reporter' in request.POST:
            # Explicitly cleared by user
            reporter_user = None
        else:
            reporter_user = bug.reporter

        if form.is_valid():
            final_reporter = form.cleaned_data.get('reporter') or bug.reporter
            can_allocate_sprint = can_user_perform_action(
                request.user, workspace, 'sprint.manage', membership=membership
            )
            final_sprint = form.cleaned_data.get('sprint', '') if can_allocate_sprint else (bug.sprint or '')
            update_bug(
                bug=bug,
                actor=request.user,
                title=form.cleaned_data['title'],
                reporter=final_reporter,
                description=form.cleaned_data.get('description', ''),
                steps_to_reproduce=form.cleaned_data.get('steps_to_reproduce', ''),
                expected_result=form.cleaned_data.get('expected_result', ''),
                actual_result=form.cleaned_data.get('actual_result', ''),
                status=form.cleaned_data.get('status'),
                priority=form.cleaned_data.get('priority'),
                severity=form.cleaned_data.get('severity'),
                environment=form.cleaned_data.get('environment'),
                module=form.cleaned_data.get('module'),
                linked_task=form.cleaned_data.get('linked_task'),
                browser_device=form.cleaned_data.get('browser_device', ''),
                sprint=final_sprint,
                assignee=form.cleaned_data.get('assignee'),
                due_date=form.cleaned_data.get('due_date'),
                estimated_hours=form.cleaned_data.get('estimated_hours'),
                labels=form.cleaned_data.get('labels', ''),
            )

            # Handle file upload attachment
            attached_file = request.FILES.get('attachment_file') or form.cleaned_data.get('attachment_file')
            if attached_file:
                try:
                    from .services import attach_file_to_bug
                    attach_file_to_bug(bug=bug, actor=request.user, file_obj=attached_file)
                except Exception as e:
                    messages.warning(request, f"Bug was updated, but file attachment failed: {e}")

            # Handle external URL attachment
            attached_url = form.cleaned_data.get('attachment_url')
            if attached_url:
                try:
                    from .services import attach_url_to_bug
                    url_name = form.cleaned_data.get('attachment_url_name')
                    attach_url_to_bug(bug=bug, actor=request.user, url=attached_url, name=url_name)
                except Exception as e:
                    messages.warning(request, f"Bug was updated, but link attachment failed: {e}")

            messages.success(request, f"Bug {bug.bug_code} was successfully updated.")
            return redirect('bugs:bug_detail', slug=workspace.slug, bug_code=bug.bug_code)
    else:
        form = BugForm(instance=bug, workspace=workspace)

    attachments = bug.attachments.select_related('file', 'file__uploaded_by').all()

    context = {
        'workspace': workspace,
        'membership': membership,
        'form': form,
        'bug': bug,
        'attachments': attachments,
        'assignee_user': assignee_user,
        'selected_assignee_id': str(assignee_user.id) if assignee_user else '',
        'reporter_user': reporter_user,
        'selected_reporter_id': str(reporter_user.id) if reporter_user else '',
        'is_create': False,
    }
    return render(request, 'bugs/bug_form.html', context)


@workspace_member_required
def bug_status_update_view(request, slug, bug_code):
    """
    Quick status transition via sidebar select dropdown or Kanban board.
    Supports traditional POST with optional 'next' redirect and JSON/AJAX.
    """
    workspace = request.workspace
    clean_code = bug_code.strip()
    if not clean_code.startswith('B-'):
        clean_code = f"B-{clean_code.lstrip('#')}"

    bug = get_object_or_404(Bug, workspace=workspace, bug_code=clean_code)

    if request.method != 'POST':
        return redirect('bugs:bug_detail', slug=slug, bug_code=bug.bug_code)

    is_ajax = (
        request.headers.get('x-requested-with') == 'XMLHttpRequest' or
        request.content_type == 'application/json' or
        request.GET.get('format') == 'json'
    )

    new_status = request.POST.get('status')
    if is_ajax and not new_status:
        import json
        try:
            data = json.loads(request.body.decode('utf-8'))
            new_status = data.get('status')
        except Exception:
            pass

    if new_status in dict(BugStatus.choices):
        change_bug_status(bug, new_status, request.user)
        if is_ajax:
            from django.http import JsonResponse
            return JsonResponse({
                'success': True,
                'bug_code': bug.bug_code,
                'status': new_status,
                'status_display': bug.get_status_display()
            })
        messages.success(request, f"Status updated to '{bug.get_status_display()}'.")
    else:
        if is_ajax:
            from django.http import JsonResponse
            return JsonResponse({'success': False, 'error': 'Invalid status choice.'}, status=400)
        messages.error(request, "Invalid status choice.")

    next_url = request.POST.get('next') or request.GET.get('next')
    return safe_redirect(
        request,
        next_url,
        fallback=reverse('bugs:bug_detail', kwargs={'slug': workspace.slug, 'bug_code': bug.bug_code}),
    )


@workspace_member_required
def bug_board_view(request, slug):
    """
    Kanban Board view grouping bugs into 4 triage columns:
    Open -> In Progress -> Resolved -> Closed.
    Matches design-previews/bug-management/index.html.
    """
    workspace = request.workspace
    membership = request.membership

    bugs_qs = Bug.objects.filter(workspace=workspace).select_related(
        'assignee', 'reporter', 'module', 'linked_task'
    )

    # Search filter
    q = request.GET.get('q', '').strip()
    if q:
        clean_code_q = q.lstrip('#')
        bugs_qs = bugs_qs.filter(
            Q(bug_code__icontains=clean_code_q) |
            Q(title__icontains=q) |
            Q(description__icontains=q)
        )

    # Priority filter
    priority_filter = request.GET.get('priority', '').strip()
    if priority_filter:
        bugs_qs = bugs_qs.filter(priority=priority_filter)

    # Severity filter
    severity_filter = request.GET.get('severity', '').strip()
    if severity_filter:
        bugs_qs = bugs_qs.filter(severity=severity_filter)

    # Module filter
    module_filter = request.GET.get('module', '').strip()
    if module_filter:
        bugs_qs = bugs_qs.filter(module_id=module_filter)

    # Assignee filter
    assignee_filter = request.GET.get('assignee', '').strip()
    if assignee_filter == 'me':
        bugs_qs = bugs_qs.filter(assignee=request.user)
    elif assignee_filter == 'unassigned':
        bugs_qs = bugs_qs.filter(assignee__isnull=True)
    elif assignee_filter and assignee_filter != 'all':
        bugs_qs = bugs_qs.filter(assignee_id=assignee_filter)

    # Sprint filter
    sprint_filter = request.GET.get('sprint', '').strip()
    if sprint_filter:
        if sprint_filter.lower() == 'backlog':
            bugs_qs = bugs_qs.filter(Q(sprint='') | Q(sprint__isnull=True) | Q(sprint__iexact='backlog'))
        else:
            bugs_qs = bugs_qs.filter(sprint=sprint_filter)

    all_bugs = list(bugs_qs.order_by('-created_at'))

    open_bugs = [b for b in all_bugs if b.status == BugStatus.OPEN]
    in_progress_bugs = [b for b in all_bugs if b.status == BugStatus.IN_PROGRESS]
    resolved_bugs = [b for b in all_bugs if b.status == BugStatus.RESOLVED]
    closed_bugs = [b for b in all_bugs if b.status == BugStatus.CLOSED]

    columns = [
        {
            'status': BugStatus.OPEN,
            'name': 'Open',
            'color_class': 'bg-rose-500',
            'badge_class': 'text-rose-600 bg-rose-500/10 border-rose-500/20',
            'bugs': open_bugs,
            'count': len(open_bugs),
        },
        {
            'status': BugStatus.IN_PROGRESS,
            'name': 'In Progress',
            'color_class': 'bg-blue-500',
            'badge_class': 'text-blue-600 bg-blue-500/10 border-blue-500/20',
            'bugs': in_progress_bugs,
            'count': len(in_progress_bugs),
        },
        {
            'status': BugStatus.RESOLVED,
            'name': 'Resolved',
            'color_class': 'bg-emerald-500',
            'badge_class': 'text-emerald-600 bg-emerald-500/10 border-emerald-500/20',
            'bugs': resolved_bugs,
            'count': len(resolved_bugs),
        },
        {
            'status': BugStatus.CLOSED,
            'name': 'Closed',
            'color_class': 'bg-purple-500',
            'badge_class': 'text-purple-600 bg-purple-500/10 border-purple-500/20',
            'bugs': closed_bugs,
            'count': len(closed_bugs),
        },
    ]

    active_members = WorkspaceMembership.objects.filter(
        workspace=workspace,
        status=MembershipStatus.ACTIVE
    ).select_related('user')

    workspace_modules = WorkspaceModule.objects.filter(workspace=workspace, is_active=True).order_by('name')

    from tasks.models import Sprint, SprintStatus
    workspace_sprints = Sprint.objects.filter(workspace=workspace).exclude(status=SprintStatus.CANCELLED).order_by('-created_at')

    total_count = len(all_bugs)
    critical_count = sum(1 for b in all_bugs if b.priority == BugPriority.CRITICAL or b.severity == BugSeverity.SEV1)

    context = {
        'workspace': workspace,
        'membership': membership,
        'columns': columns,
        'total_bugs': total_count,
        'critical_count': critical_count,
        'active_members': active_members,
        'workspace_modules': workspace_modules,
        'workspace_sprints': workspace_sprints,
        'current_q': q,
        'current_priority': priority_filter,
        'current_severity': severity_filter,
        'current_module': module_filter,
        'current_assignee': assignee_filter,
        'current_sprint': sprint_filter,
        'BugStatus': BugStatus,
        'BugPriority': BugPriority,
        'BugSeverity': BugSeverity,
    }
    return render(request, 'bugs/bug_board.html', context)


@workspace_member_required
def bug_activity_view(request, slug, bug_code):
    """
    Dedicated Bug Activity & Audit timeline matching Panel 7 of mockup.
    """
    workspace = request.workspace
    membership = request.membership

    clean_code = bug_code.strip()
    if not clean_code.startswith('B-'):
        clean_code = f"B-{clean_code.lstrip('#')}"

    bug = get_object_or_404(Bug, workspace=workspace, bug_code=clean_code)
    activities = bug.activities.select_related('actor').order_by('-created_at')

    context = {
        'workspace': workspace,
        'membership': membership,
        'bug': bug,
        'activities': activities,
    }
    return redirect(f"{reverse('bugs:bug_detail', kwargs={'slug': slug, 'bug_code': bug.bug_code})}?tab=activity")


@workspace_member_required
def bug_comment_add_view(request, slug, bug_code):
    """
    Post a new discussion comment on a bug.
    """
    if request.method != 'POST':
        return redirect('bugs:bug_detail', slug=slug, bug_code=bug_code)

    workspace = request.workspace
    clean_code = bug_code.strip()
    if not clean_code.startswith('B-'):
        clean_code = f"B-{clean_code.lstrip('#')}"

    bug = get_object_or_404(Bug, workspace=workspace, bug_code=clean_code)

    content = request.POST.get('content', '').strip()
    if content:
        comment = BugComment.objects.create(
            bug=bug,
            author=request.user,
            content=content
        )
        snippet = content[:60] + ('...' if len(content) > 60 else '')
        BugActivity.objects.create(
            bug=bug,
            actor=request.user,
            action=BugActivity.Action.COMMENTED,
            message=f'Added a comment: "{snippet}"'
        )

        # Scan for mentions and notify (ReDoS-hardened deterministic parser)
        from accounts.models import User
        from notifications.services import create_notification
        from notifications.models import NotificationCategory, NotificationType
        from notifications.email_service import send_mention_email
        from core.templatetags.rich_text import extract_mention_cids

        active_members = [
            m.user for m in WorkspaceMembership.objects.filter(
                workspace=workspace,
                status=MembershipStatus.ACTIVE
            ).select_related('user').exclude(user=request.user)
        ]

        active_members_by_cid = {u.contributor_id: u for u in active_members if u.contributor_id}
        mentioned_users = set()

        for cid in extract_mention_cids(content):
            if cid in active_members_by_cid:
                mentioned_users.add(active_members_by_cid[cid])

        for u in active_members:
            if u.full_name and f"@{u.full_name}" in content:
                mentioned_users.add(u)
            elif u.username and f"@{u.username}" in content:
                mentioned_users.add(u)
            elif u.contributor_id and f"@{u.contributor_id}" in content:
                mentioned_users.add(u)

        if mentioned_users:
            actor_name = request.user.full_name or request.user.email
            for u in mentioned_users:
                try:
                    create_notification(
                        recipient=u,
                        category=NotificationCategory.BUG,
                        notification_type=NotificationType.BUG_ASSIGNED,
                        title=f"{actor_name} mentioned you in Bug {bug.bug_code}",
                        body=f"{actor_name} mentioned you in a comment on '{bug.title}'",
                        workspace=workspace,
                        actor=request.user,
                        action_url=f"/bugs/w/{workspace.slug}/{bug.bug_code}/?tab=comments"
                    )
                except Exception:
                    pass

                try:
                    send_mention_email(
                        user=u,
                        actor=request.user,
                        context_type="Defect",
                        context_title=f"{bug.bug_code} - {bug.title}",
                        snippet=snippet,
                        action_url=f"/bugs/w/{workspace.slug}/{bug.bug_code}/?tab=comments",
                        workspace=workspace,
                        target_type='bug',
                        target_id=str(bug.id),
                        event_id=f"bug_comment_mention:{comment.id}:{u.id}",
                    )
                except Exception:
                    pass

        messages.success(request, "Comment posted successfully.")
    else:
        messages.error(request, "Comment cannot be empty.")

    return redirect(f"{reverse('bugs:bug_detail', kwargs={'slug': slug, 'bug_code': bug.bug_code})}?tab=comments")


@workspace_member_required
def bug_comment_edit_view(request, slug, bug_code, comment_id):
    """
    Edit a bug discussion comment (author or Admin/Manager only).
    """
    workspace = request.workspace
    membership = request.membership

    clean_code = bug_code.strip()
    if not clean_code.startswith('B-'):
        clean_code = f"B-{clean_code.lstrip('#')}"

    bug = get_object_or_404(Bug, workspace=workspace, bug_code=clean_code)
    comment = get_object_or_404(BugComment, id=comment_id, bug=bug)

    if request.user != comment.author and not membership.can_manage_content:
        raise PermissionDenied("You do not have permission to edit this comment.")

    if request.method == 'POST':
        content = request.POST.get('content', '').strip()
        if not content:
            messages.error(request, "Comment content cannot be empty.")
        else:
            comment.content = content
            comment.save(update_fields=['content', 'updated_at'])
            snippet = content[:100] + ('...' if len(content) > 100 else '')
            BugActivity.objects.create(
                bug=bug,
                actor=request.user,
                action=BugActivity.Action.UPDATED,
                message=f'Edited comment: "{snippet}"'
            )
            messages.success(request, "Comment updated successfully.")

    return redirect(f"{reverse('bugs:bug_detail', kwargs={'slug': slug, 'bug_code': bug.bug_code})}?tab=comments")


@workspace_member_required
def bug_comment_delete_view(request, slug, bug_code, comment_id):
    """
    Delete a bug discussion comment (author or Admin/Manager only).
    """
    workspace = request.workspace
    membership = request.membership

    clean_code = bug_code.strip()
    if not clean_code.startswith('B-'):
        clean_code = f"B-{clean_code.lstrip('#')}"

    bug = get_object_or_404(Bug, workspace=workspace, bug_code=clean_code)
    comment = get_object_or_404(BugComment, id=comment_id, bug=bug)

    if request.user != comment.author and not membership.can_manage_content:
        raise PermissionDenied("You do not have permission to delete this comment.")

    if request.method == 'POST':
        comment.delete()
        messages.success(request, "Comment removed.")

    return redirect(f"{reverse('bugs:bug_detail', kwargs={'slug': slug, 'bug_code': bug.bug_code})}?tab=comments")


@workspace_member_required
def bug_delete_view(request, slug, bug_code):
    """
    Delete bug endpoint: strictly restricted to Workspace Managers and Admins.
    Raises PermissionDenied (403) for Contributors.
    """
    workspace = request.workspace
    membership = request.membership

    if not membership.can_manage_content:
        raise PermissionDenied("Only workspace Managers and Administrators can delete bugs.")

    clean_code = bug_code.strip()
    if not clean_code.startswith('B-'):
        clean_code = f"B-{clean_code.lstrip('#')}"

    bug = get_object_or_404(Bug, workspace=workspace, bug_code=clean_code)

    if request.method == 'POST':
        title = bug.title
        code = bug.bug_code
        bug.delete()
        messages.success(request, f"Bug {code} '{title}' was permanently deleted.")
        return redirect('bugs:bug_list', slug=workspace.slug)

    context = {
        'workspace': workspace,
        'membership': membership,
        'bug': bug,
    }
    return render(request, 'bugs/bug_confirm_delete.html', context)


@login_required
def my_bugs_view(request):
    """
    Global personal bugs tracker across all user workspaces matching Panel 6 of mockup:
    Tabs for 'Assigned to Me' and 'Reported by Me'.
    """
    filter_type = request.GET.get('tab', 'assigned')

    base_qs = Bug.objects.filter(
        workspace__memberships__user=request.user,
        workspace__memberships__status=MembershipStatus.ACTIVE,
        workspace__status='ACTIVE'
    ).select_related('workspace', 'assignee', 'reporter').distinct()

    if filter_type == 'reported':
        bugs_qs = base_qs.filter(reporter=request.user)
    else:
        bugs_qs = base_qs.filter(assignee=request.user)

    assigned_count = base_qs.filter(assignee=request.user).count()
    reported_count = base_qs.filter(reporter=request.user).count()

    context = {
        'bugs': bugs_qs.order_by('-created_at'),
        'filter_type': filter_type,
        'assigned_count': assigned_count,
        'reported_count': reported_count,
        'BugStatus': BugStatus,
        'BugPriority': BugPriority,
    }
    return render(request, 'bugs/my_bugs.html', context)


@workspace_member_required
def bug_attachment_upload_view(request, slug, bug_code):
    """
    Handle defect attachments.
    Uploads to Supabase Storage (with local fallback), persists metadata in StoredFile & BugAttachment,
    and logs activity.
    """
    workspace = request.workspace
    clean_code = bug_code.strip()
    if not clean_code.startswith('B-'):
        clean_code = f"B-{clean_code.lstrip('#')}"
    bug = get_object_or_404(Bug, workspace=workspace, bug_code=clean_code)

    if request.method != 'POST':
        from django.http import HttpResponseBadRequest
        return HttpResponseBadRequest("POST required")

    file_obj = request.FILES.get('file')
    url_val = request.POST.get('url') or request.POST.get('attachment_url') or request.POST.get('external_url')
    if not file_obj and not url_val:
        messages.error(request, "Please select a file to upload or provide an external URL.")
        return redirect(f"{reverse('bugs:bug_detail', kwargs={'slug': slug, 'bug_code': bug.bug_code})}?tab=attachments")

    if url_val:
        try:
            from .services import attach_url_to_bug
            url_name = request.POST.get('name') or request.POST.get('attachment_url_name') or request.POST.get('title')
            attach_url_to_bug(bug=bug, actor=request.user, url=url_val, name=url_name)
            messages.success(request, "Link attached successfully.")
        except Exception as e:
            messages.error(request, f"Link attachment failed: {e}")
        return redirect(f"{reverse('bugs:bug_detail', kwargs={'slug': slug, 'bug_code': bug.bug_code})}?tab=attachments")

    try:
        from .services import attach_file_to_bug
        attach_file_to_bug(bug=bug, actor=request.user, file_obj=file_obj)
        messages.success(request, f"File '{file_obj.name}' uploaded successfully.")
    except ValueError as e:
        messages.error(request, str(e))
    except Exception:
        logger.exception("File upload failed for bug %s", getattr(bug, 'id', None))
        messages.error(request, "File upload failed. An unexpected error occurred.")

    return redirect(f"{reverse('bugs:bug_detail', kwargs={'slug': slug, 'bug_code': bug.bug_code})}?tab=attachments")


@workspace_member_required
def bug_attachment_delete_view(request, slug, bug_code, attachment_id):
    """
    Remove an attachment from a defect.
    """
    if request.method != 'POST':
        from django.http import HttpResponseBadRequest
        return HttpResponseBadRequest("POST required")

    workspace = request.workspace
    membership = request.membership
    clean_code = bug_code.strip()
    if not clean_code.startswith('B-'):
        clean_code = f"B-{clean_code.lstrip('#')}"
    bug = get_object_or_404(Bug, workspace=workspace, bug_code=clean_code)
    attachment = get_object_or_404(BugAttachment, id=attachment_id, bug=bug)

    can_delete = (request.user == attachment.file.uploaded_by) or membership.can_manage_content
    if not can_delete:
        raise PermissionDenied("You do not have permission to delete this attachment.")

    from django.db import transaction
    from files.services import cleanup_unreferenced_attachment_file

    stored_file = attachment.file
    file_name = stored_file.name
    with transaction.atomic():
        attachment.delete()
        cleanup_unreferenced_attachment_file(stored_file)

        BugActivity.objects.create(
            bug=bug,
            actor=request.user,
            action=BugActivity.Action.UPDATED,
            message=f"Removed attachment '{file_name}'"
        )

    messages.success(request, f"Attachment '{file_name}' removed.")
    return redirect(f"{reverse('bugs:bug_detail', kwargs={'slug': slug, 'bug_code': bug.bug_code})}?tab=attachments")

