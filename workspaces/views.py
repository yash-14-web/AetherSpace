import os
import urllib.parse
import bleach
import logging
from django.conf import settings
from core.templatetags.rich_text import ALLOWED_TAGS, ALLOWED_ATTRIBUTES, ALLOWED_PROTOCOLS
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.urls import reverse
from django.utils import timezone
from django.db.models import Count, Q
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse, HttpResponseForbidden

from accounts.models import User, UserRole, ApprovalStatus
from .models import (
    Workspace, WorkspaceMembership, WorkspaceRole,
    WorkspaceInvitation, InvitationStatus, WorkspaceAccessRequest,
    AccessRequestStatus, MembershipStatus, WorkspaceStatus, WorkspaceModule,
    GlobalAccessRequest, TemporaryAccessGrant, AccessRequestAction,
    AccessRequestUrgency, AccessDurationChoice
)
from notifications.models import Notification, NotificationCategory, NotificationType
from admin_panel.services import AuditLogService, SystemHealthService
from admin_panel.permissions import get_client_ip
from django.core.files.storage import default_storage
from core.utils import redirect_to_login_with_next
from .permissions import (
    workspace_member_required,
    workspace_admin_required,
    workspace_manager_required,
    get_workspace_and_membership
)
from .forms import (
    WorkspaceCreateForm,
    WorkspaceUpdateForm,
    WorkspaceInviteForm,
    WorkspaceMemberRoleForm,
    WorkspaceAccessRequestForm,
    WorkspaceModuleForm,
    ROLE_TAG_CHOICES,
    COMMON_FUNCTIONAL_ROLES
)
from .services import process_and_save_workspace_logo
from tasks.models import Task, TaskStatus, Sprint, SprintStatus
from bugs.models import Bug

logger = logging.getLogger(__name__)


@login_required
def dashboard_router(request):
    """
    Intelligent router for /dashboard/.
    - 0 workspaces: prompts creation or empty state.
    - Platform admin or >1 workspaces or Manager role: directs to Master Dashboard.
    - Exactly 1 workspace: directs to that workspace's dashboard.
    """
    memberships = WorkspaceMembership.objects.filter(
        user=request.user,
        status=MembershipStatus.ACTIVE,
        workspace__status=WorkspaceStatus.ACTIVE
    ).select_related('workspace')

    count = memberships.count()

    if count == 0:
        if request.user.is_superuser or getattr(request.user, 'is_admin_role', False):
            # Check if any workspace exists in the system
            first_ws = Workspace.objects.filter(status=WorkspaceStatus.ACTIVE).first()
            if first_ws:
                return redirect('workspaces:workspace_dashboard', slug=first_ws.slug)
            return redirect('workspaces:create')

        if getattr(request.user, 'is_manager_role', False) or request.user.role in [UserRole.ADMIN, UserRole.MANAGER]:
            return redirect('workspaces:create')

        return render(request, 'workspaces/no_workspaces.html')

    # If user is manager/admin or belongs to multiple workspaces -> Master Dashboard
    is_manager_or_multi = (
        count > 1 or
        any(m.role in [WorkspaceRole.ADMIN, WorkspaceRole.MANAGER] for m in memberships) or
        request.user.is_superuser or
        getattr(request.user, 'is_manager_role', False)
    )

    if is_manager_or_multi and count > 1:
        return redirect('workspaces:master_dashboard')

    # Exactly 1 workspace
    first_membership = memberships.first()
    return redirect('workspaces:workspace_dashboard', slug=first_membership.workspace.slug)


def _build_weekly_throughput(ws_ids, x_coords, include_member_items=False):
    """
    Build timezone-aware 7-week rolling (Mon-Sun) completed deliverables telemetry
    across Completed Tasks, Resolved/Closed Bugs, and Merged/Closed Code Reviews.
    """
    import datetime
    from tasks.models import CodeReviewRequest, CodeReviewStatus
    from bugs.models import Bug, BugStatus

    today = timezone.localdate()
    current_monday = today - datetime.timedelta(days=today.weekday())
    seven_weeks_ago = current_monday - datetime.timedelta(weeks=6)

    throughput_weeks = []
    for i in range(6, -1, -1):
        w_start = current_monday - datetime.timedelta(weeks=i)
        w_end = w_start + datetime.timedelta(days=6)
        idx = 6 - i
        is_current = (i == 0)
        day_label = f"Current ({w_start.strftime('%b %d')})" if is_current else f"{w_start.strftime('%b %d')}–{w_end.strftime('%d')}"
        range_label = f"{w_start.strftime('%b %d')} – {w_end.strftime('%b %d')}"
        wb = {
            'index': idx,
            'day': day_label,
            'label': day_label,
            'range': range_label,
            'start_date': w_start.isoformat(),
            'end_date': w_end.isoformat(),
            'x': x_coords[idx],
            'tasks': 0,
            'bugs': 0,
            'reviews': 0,
            'total': 0,
        }
        if include_member_items:
            wb['items'] = []
        throughput_weeks.append(wb)

    if not ws_ids:
        return throughput_weeks, 0

    tasks_qs = Task.objects.filter(
        workspace_id__in=ws_ids,
        status=TaskStatus.DONE,
        updated_at__date__gte=seven_weeks_ago
    )
    tasks_qs = tasks_qs.select_related('assignee') if include_member_items else tasks_qs.only('updated_at')

    for ct in tasks_qs:
        c_iso = timezone.localtime(ct.updated_at).date().isoformat()
        for wb in throughput_weeks:
            if wb['start_date'] <= c_iso <= wb['end_date']:
                wb['tasks'] += 1
                wb['total'] += 1
                if include_member_items:
                    member_name = ct.assignee.full_name if ct.assignee else (ct.assignee.email if ct.assignee else 'Unassigned')
                    wb['items'].append({'type': 'task', 'member': member_name})
                break

    bugs_qs = Bug.objects.filter(
        workspace_id__in=ws_ids,
        status__in=[BugStatus.RESOLVED, BugStatus.CLOSED],
        updated_at__date__gte=seven_weeks_ago
    )
    bugs_qs = bugs_qs.select_related('assignee') if include_member_items else bugs_qs.only('updated_at')

    for cb in bugs_qs:
        b_iso = timezone.localtime(cb.updated_at).date().isoformat()
        for wb in throughput_weeks:
            if wb['start_date'] <= b_iso <= wb['end_date']:
                wb['bugs'] += 1
                wb['total'] += 1
                if include_member_items:
                    member_name = cb.assignee.full_name if cb.assignee else (cb.assignee.email if cb.assignee else 'Unassigned')
                    wb['items'].append({'type': 'bug', 'member': member_name})
                break

    reviews_qs = CodeReviewRequest.objects.filter(
        task__workspace_id__in=ws_ids,
        status__in=[CodeReviewStatus.MERGED, CodeReviewStatus.CLOSED],
        updated_at__date__gte=seven_weeks_ago
    )
    reviews_qs = reviews_qs.select_related('task', 'requester', 'reviewer') if include_member_items else reviews_qs.only('updated_at')

    for cr in reviews_qs:
        cr_iso = timezone.localtime(cr.updated_at).date().isoformat()
        for wb in throughput_weeks:
            if wb['start_date'] <= cr_iso <= wb['end_date']:
                wb['reviews'] += 1
                wb['total'] += 1
                if include_member_items:
                    reviewer = cr.reviewer or cr.requester
                    member_name = reviewer.full_name if reviewer else (reviewer.email if reviewer else 'Unassigned')
                    wb['items'].append({'type': 'review', 'member': member_name})
                break

    return throughput_weeks, sum(wb['total'] for wb in throughput_weeks)


def _build_contributor_breakdown(ws_ids, limit=10):
    """
    Aggregate per-contributor counts for Tasks, Bugs, and Code Reviews
    split by Raised (reported/requested), In Progress (active), and Done (completed/resolved/merged).
    Executed in O(1) grouped database queries with zero N+1 overhead.
    """
    from tasks.models import CodeReviewRequest, CodeReviewStatus
    from bugs.models import Bug

    if not ws_ids:
        return []

    role_rank = {
        WorkspaceRole.ADMIN: 1,
        WorkspaceRole.MANAGER: 2,
        WorkspaceRole.CONTRIBUTOR: 3,
    }
    role_labels = {
        WorkspaceRole.ADMIN: 'Admin',
        WorkspaceRole.MANAGER: 'Manager',
        WorkspaceRole.CONTRIBUTOR: 'Contributor',
    }

    users_map = {}
    for m in WorkspaceMembership.objects.filter(
        workspace_id__in=ws_ids,
        status=MembershipStatus.ACTIVE
    ).select_related('user'):
        uid = m.user_id
        existing = users_map.get(uid)
        if not existing or role_rank.get(m.role, 9) < role_rank.get(existing['role'], 9):
            full_name = (m.user.full_name or m.user.get_full_name() or m.user.email).strip()
            parts = full_name.split()
            short_name = parts[0] if parts else full_name
            if len(parts) > 1:
                short_name = f"{parts[0]} {parts[1][0]}."
            if len(short_name) > 12:
                short_name = short_name[:11] + '…'
            users_map[uid] = {
                'id': str(uid),
                'name': full_name,
                'shortName': short_name,
                'role': m.role,
                'roleLabel': role_labels.get(m.role, 'Contributor'),
                'tasks_raised': 0,
                'tasks_in_progress': 0,
                'tasks_done': 0,
                'bugs_raised': 0,
                'bugs_in_progress': 0,
                'bugs_done': 0,
                'reviews_raised': 0,
                'reviews_in_progress': 0,
                'reviews_done': 0,
            }

    if not users_map:
        return []

    # 1. Tasks
    for row in Task.objects.filter(workspace_id__in=ws_ids, reporter_id__in=users_map.keys()).values('reporter_id').annotate(c=Count('id')):
        users_map[row['reporter_id']]['tasks_raised'] = row['c']

    for row in Task.objects.filter(workspace_id__in=ws_ids, assignee_id__in=users_map.keys()).values('assignee_id').annotate(
        in_prog=Count('id', filter=~Q(status=TaskStatus.DONE)),
        done=Count('id', filter=Q(status=TaskStatus.DONE))
    ):
        u = users_map[row['assignee_id']]
        u['tasks_in_progress'] = row['in_prog']
        u['tasks_done'] = row['done']

    # 2. Bugs
    for row in Bug.objects.filter(workspace_id__in=ws_ids, reporter_id__in=users_map.keys()).values('reporter_id').annotate(c=Count('id')):
        users_map[row['reporter_id']]['bugs_raised'] = row['c']

    for row in Bug.objects.filter(workspace_id__in=ws_ids, assignee_id__in=users_map.keys()).values('assignee_id').annotate(
        in_prog=Count('id', filter=Q(status__in=['OPEN', 'IN_PROGRESS', 'TRIAGED'])),
        done=Count('id', filter=Q(status__in=['RESOLVED', 'CLOSED']))
    ):
        u = users_map[row['assignee_id']]
        u['bugs_in_progress'] = row['in_prog']
        u['bugs_done'] = row['done']

    # 3. Code Reviews
    for row in CodeReviewRequest.objects.filter(task__workspace_id__in=ws_ids, requester_id__in=users_map.keys()).values('requester_id').annotate(c=Count('id')):
        users_map[row['requester_id']]['reviews_raised'] = row['c']

    for row in CodeReviewRequest.objects.filter(task__workspace_id__in=ws_ids, reviewer_id__in=users_map.keys()).values('reviewer_id').annotate(
        in_prog=Count('id', filter=~Q(status__in=[CodeReviewStatus.MERGED, CodeReviewStatus.CLOSED])),
        done=Count('id', filter=Q(status__in=[CodeReviewStatus.MERGED, CodeReviewStatus.CLOSED]))
    ):
        u = users_map[row['reviewer_id']]
        u['reviews_in_progress'] = row['in_prog']
        u['reviews_done'] = row['done']

    items = []
    for u in users_map.values():
        u['raised_total'] = u['tasks_raised'] + u['bugs_raised'] + u['reviews_raised']
        u['in_progress_total'] = u['tasks_in_progress'] + u['bugs_in_progress'] + u['reviews_in_progress']
        u['done_total'] = u['tasks_done'] + u['bugs_done'] + u['reviews_done']
        u['grand_total'] = u['raised_total'] + u['in_progress_total'] + u['done_total']
        items.append(u)

    items.sort(key=lambda x: (-x['grand_total'], -x['in_progress_total'], x['name'].lower()))
    items = items[:limit]

    n = len(items)
    if n > 0:
        usable_w = 880.0
        step = usable_w / n
        start_x = 95.0 + (step / 2.0)
        for idx, item in enumerate(items):
            item['x'] = int(round(start_x + (idx * step)))

    return items


@login_required
def master_dashboard(request):
    """
    Cross-workspace executive command center for Managers, Admins, and multi-workspace users.
    Displays real portfolio KPIs, cross-workspace workload benchmark, stream ratios,
    7-week deliverable throughput, workspace health cards, and critical action queues.
    """
    import datetime
    from django.db.models import Case, When, Value, IntegerField, Sum
    from tasks.models import TaskActivity, CodeReviewRequest, CodeReviewStatus
    from bugs.models import Bug, BugStatus
    from meetings.models import Meeting, MeetingStatus
    from meetings.services import get_meethub_meetings_base_queryset
    from files.models import StoredFile

    def format_size(size):
        size = float(size or 0)
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if size < 1024.0:
                return f"{size:.1f} {unit}" if unit != 'B' else f"{int(size)} {unit}"
            size /= 1024.0
        return f"{size:.1f} PB"

    is_platform_admin = request.user.is_superuser or getattr(request.user, 'is_admin_role', False)
    if is_platform_admin:
        workspaces_qs = Workspace.objects.filter(status=WorkspaceStatus.ACTIVE)
    else:
        workspaces_qs = Workspace.objects.filter(
            memberships__user=request.user,
            memberships__status=MembershipStatus.ACTIVE,
            status=WorkspaceStatus.ACTIVE
        ).distinct()

    workspaces = list(workspaces_qs.order_by('name'))
    ws_ids = [ws.id for ws in workspaces]

    # Batch-fetch memberships, counts, sprints, and storage in O(1) queries
    user_memberships = {
        m.workspace_id: m for m in WorkspaceMembership.objects.filter(
            user=request.user,
            workspace_id__in=ws_ids,
            status=MembershipStatus.ACTIVE
        )
    }

    member_counts = dict(
        WorkspaceMembership.objects.filter(
            workspace_id__in=ws_ids,
            status=MembershipStatus.ACTIVE
        ).values_list('workspace_id').annotate(c=Count('id'))
    )

    total_members = WorkspaceMembership.objects.filter(
        workspace_id__in=ws_ids,
        status=MembershipStatus.ACTIVE
    ).values('user_id').distinct().count() if ws_ids else 0

    active_tasks_qs = Task.objects.filter(workspace_id__in=ws_ids).exclude(status=TaskStatus.DONE)
    task_counts = dict(active_tasks_qs.values_list('workspace_id').annotate(c=Count('id')))
    in_sprint_tasks_count = active_tasks_qs.filter(sprint_ref__status=SprintStatus.ACTIVE).count()

    open_bugs_qs = Bug.objects.filter(
        workspace_id__in=ws_ids,
        status__in=['OPEN', 'IN_PROGRESS', 'TRIAGED']
    )
    bug_counts = dict(open_bugs_qs.values_list('workspace_id').annotate(c=Count('id')))
    sev1_bugs_count = open_bugs_qs.filter(severity='SEV1').count()
    sev2_bugs_count = open_bugs_qs.filter(severity='SEV2').count()

    pending_reviews_qs = CodeReviewRequest.objects.filter(
        task__workspace_id__in=ws_ids
    ).exclude(status__in=[CodeReviewStatus.MERGED, CodeReviewStatus.CLOSED])
    review_counts = dict(pending_reviews_qs.values_list('task__workspace_id').annotate(c=Count('id')))

    storage_bytes_map = dict(
        StoredFile.objects.filter(
            workspace_id__in=ws_ids,
            is_trashed=False
        ).values_list('workspace_id').annotate(total=Sum('size_bytes'))
    )

    # Active sprints per workspace & completion stats (batch)
    active_sprints_map = {}
    for s in Sprint.objects.filter(workspace_id__in=ws_ids, status=SprintStatus.ACTIVE).order_by('-created_at'):
        active_sprints_map.setdefault(s.workspace_id, s)

    sprint_ids = [s.id for s in active_sprints_map.values()]
    sprint_progress_map = {}
    if sprint_ids:
        for row in Task.objects.filter(sprint_ref_id__in=sprint_ids).values('sprint_ref_id').annotate(
            total=Count('id'),
            done=Count('id', filter=Q(status=TaskStatus.DONE))
        ):
            t_cnt = row['total'] or 0
            d_cnt = row['done'] or 0
            sprint_progress_map[row['sprint_ref_id']] = int(round((d_cnt / t_cnt) * 100)) if t_cnt > 0 else 0

    admin_ws_count = 0
    manager_ws_count = 0
    contributor_ws_count = 0
    total_storage_used_bytes = 0
    total_storage_quota_mb = 0
    sprint_progress_values = []

    for ws in workspaces:
        m = user_memberships.get(ws.id)
        ws.current_user_membership = m
        if (m and m.role == WorkspaceRole.ADMIN) or is_platform_admin:
            ws.user_role_key = 'admin'
            ws.user_role_label = 'Admin'
            admin_ws_count += 1
        elif m and m.role == WorkspaceRole.MANAGER:
            ws.user_role_key = 'manager'
            ws.user_role_label = 'Manager'
            manager_ws_count += 1
        else:
            ws.user_role_key = 'contributor'
            ws.user_role_label = 'Contributor'
            contributor_ws_count += 1

        ws.active_member_count = member_counts.get(ws.id, 0)
        ws.active_tasks_count = task_counts.get(ws.id, 0)
        ws.open_bugs_count = bug_counts.get(ws.id, 0)
        ws.pending_reviews_count = review_counts.get(ws.id, 0)
        ws.active_sprint_obj = active_sprints_map.get(ws.id)
        if ws.active_sprint_obj:
            ws.sprint_progress_pct = sprint_progress_map.get(ws.active_sprint_obj.id, 0)
            sprint_progress_values.append(ws.sprint_progress_pct)
        else:
            ws.sprint_progress_pct = 0

        ws_bytes = storage_bytes_map.get(ws.id, 0) or 0
        ws_quota_mb = ws.storage_quota_mb or 50
        ws.storage_used_display = format_size(ws_bytes)
        ws.storage_percent = min(100, int((ws_bytes / (ws_quota_mb * 1024 * 1024)) * 100)) if ws_quota_mb > 0 else 0
        total_storage_used_bytes += ws_bytes
        total_storage_quota_mb += ws_quota_mb

    total_workspaces = len(workspaces)
    total_tasks = sum(task_counts.values())
    total_bugs = sum(bug_counts.values())
    total_reviews = sum(review_counts.values())
    total_active_work_items = total_tasks + total_bugs + total_reviews
    in_sprint_pct = int(round((in_sprint_tasks_count / total_tasks) * 100)) if total_tasks > 0 else 0
    avg_sprint_completion = int(round(sum(sprint_progress_values) / len(sprint_progress_values))) if sprint_progress_values else 0

    # Portfolio Stream Ratios & Donut Dash Telemetry (r=42, circumference=263.9)
    tasks_ratio_pct = int((total_tasks / total_active_work_items) * 100) if total_active_work_items > 0 else 0
    bugs_ratio_pct = int((total_bugs / total_active_work_items) * 100) if total_active_work_items > 0 else 0
    reviews_ratio_pct = max(0, 100 - tasks_ratio_pct - bugs_ratio_pct) if total_active_work_items > 0 else 0

    donut_circumference = 263.9
    donut_tasks_dash = round((tasks_ratio_pct / 100.0) * donut_circumference, 1) if tasks_ratio_pct > 0 else 0.0
    donut_bugs_dash = round((bugs_ratio_pct / 100.0) * donut_circumference, 1) if bugs_ratio_pct > 0 else 0.0
    donut_reviews_dash = round((reviews_ratio_pct / 100.0) * donut_circumference, 1) if reviews_ratio_pct > 0 else 0.0
    donut_bugs_offset = -donut_tasks_dash
    donut_reviews_offset = -(donut_tasks_dash + donut_bugs_dash)

    # Cross-Workspace Workload Benchmark Chart Data (top 6 active workspaces for crisp spacing)
    ranked_ws = sorted(
        workspaces,
        key=lambda w: (-(w.active_tasks_count + w.open_bugs_count + w.pending_reviews_count), w.name.lower())
    )[:6]
    benchmark_items = []
    n_ws = len(ranked_ws)
    if n_ws > 0:
        step = 610.0 / n_ws
        start_x = 95.0 + (step / 2.0)
        for idx, ws in enumerate(ranked_ws):
            short = ws.name[:11] + '…' if len(ws.name) > 12 else ws.name
            sprint_label = (
                f"{ws.active_sprint_obj.name} ({ws.sprint_progress_pct}%)"
                if ws.active_sprint_obj else "No Active Sprint"
            )
            benchmark_items.append({
                'name': ws.name,
                'shortName': short,
                'url': ws.get_absolute_url(),
                'x': int(round(start_x + (idx * step))),
                'tasks': ws.active_tasks_count,
                'bugs': ws.open_bugs_count,
                'reviews': ws.pending_reviews_count,
                'sprintStatus': sprint_label,
                'members': ws.active_member_count,
            })

    # 7-Week Rolling Throughput Aggregation across all accessible workspaces
    today = timezone.localdate()
    now_dt = timezone.now()
    throughput_weeks, throughput_total_output = _build_weekly_throughput(
        ws_ids,
        [100, 240, 380, 520, 660, 800, 940],
        include_member_items=False
    )

    # Action Queues & Operations Rail
    bug_sev_order = Case(
        When(severity='SEV1', then=Value(1)),
        When(severity='SEV2', then=Value(2)),
        When(severity='SEV3', then=Value(3)),
        When(severity='SEV4', then=Value(4)),
        default=Value(5),
        output_field=IntegerField()
    )
    triage_bugs = list(
        open_bugs_qs.select_related('workspace', 'assignee', 'reporter')
        .annotate(s_rank=bug_sev_order)
        .order_by('s_rank', '-created_at')[:8]
    ) if ws_ids else []

    recent_reviews = list(
        pending_reviews_qs.select_related('task', 'task__workspace', 'requester', 'reviewer')
        .order_by('-created_at')[:8]
    ) if ws_ids else []

    recent_activities = list(
        TaskActivity.objects.filter(task__workspace_id__in=ws_ids)
        .select_related('actor', 'task', 'task__workspace')
        .order_by('-created_at')[:8]
    ) if ws_ids else []

    hub_meetings_qs = get_meethub_meetings_base_queryset(workspace_ids=ws_ids) if ws_ids else Meeting.objects.none()

    total_meetings = hub_meetings_qs.filter(
        status__in=[MeetingStatus.SCHEDULED, MeetingStatus.LIVE]
    ).count() if ws_ids else 0

    todays_meetings = list(
        hub_meetings_qs
        .filter(Q(status=MeetingStatus.LIVE) | Q(scheduled_start__date=today))
        .exclude(status=MeetingStatus.CANCELLED)
        .select_related('workspace', 'host')
        .order_by('-status', 'scheduled_start')[:5]
    ) if ws_ids else []
    meetings_today_count = len(todays_meetings)

    next_meeting = hub_meetings_qs.filter(
        scheduled_start__gte=now_dt
    ).exclude(
        status__in=[MeetingStatus.CANCELLED, MeetingStatus.ENDED]
    ).select_related('workspace').order_by('scheduled_start').first() if ws_ids else None

    total_storage_used_display = format_size(total_storage_used_bytes)
    total_storage_quota_display = f"{total_storage_quota_mb / 1024:.1f} GB" if total_storage_quota_mb >= 1024 else f"{total_storage_quota_mb} MB"
    total_storage_percent = min(
        100,
        int((total_storage_used_bytes / (total_storage_quota_mb * 1024 * 1024)) * 100)
    ) if total_storage_quota_mb > 0 else 0

    context = {
        'title': 'Master Dashboard — Cross-Workspace Overview',
        'workspaces': workspaces,
        'total_workspaces': total_workspaces,
        'admin_ws_count': admin_ws_count,
        'manager_ws_count': manager_ws_count,
        'contributor_ws_count': contributor_ws_count,
        'total_members': total_members,
        'total_tasks': total_tasks,
        'in_sprint_pct': in_sprint_pct,
        'total_bugs': total_bugs,
        'sev1_bugs_count': sev1_bugs_count,
        'sev2_bugs_count': sev2_bugs_count,
        'total_reviews': total_reviews,
        'total_active_work_items': total_active_work_items,
        'avg_sprint_completion': avg_sprint_completion,
        'tasks_ratio_pct': tasks_ratio_pct,
        'bugs_ratio_pct': bugs_ratio_pct,
        'reviews_ratio_pct': reviews_ratio_pct,
        'donut_tasks_dash': donut_tasks_dash,
        'donut_bugs_dash': donut_bugs_dash,
        'donut_reviews_dash': donut_reviews_dash,
        'donut_bugs_offset': donut_bugs_offset,
        'donut_reviews_offset': donut_reviews_offset,
        'benchmark_items': benchmark_items,
        'throughput_weeks': throughput_weeks,
        'throughput_total_output': throughput_total_output,
        'triage_bugs': triage_bugs,
        'recent_reviews': recent_reviews,
        'recent_activities': recent_activities,
        'total_meetings': total_meetings,
        'todays_meetings': todays_meetings,
        'meetings_today_count': meetings_today_count,
        'next_meeting': next_meeting,
        'total_storage_used_display': total_storage_used_display,
        'total_storage_quota_display': total_storage_quota_display,
        'total_storage_percent': total_storage_percent,
    }
    return render(request, 'workspaces/master_dashboard.html', context)


@workspace_member_required
def workspace_dashboard(request, slug):
    """
    Project-scoped daily overview for authorized workspace members.
    Displays sprint status, task/bug metrics, member presence, and quick actions.
    """
    workspace = request.workspace
    membership = request.membership

    from django.db.models import Case, When, Value, IntegerField, Sum, Count, Q
    from django.utils import timezone
    from tasks.models import Task, TaskStatus, TaskPriority, Sprint, SprintStatus, TaskActivity, CodeReviewRequest, CodeReviewStatus
    from bugs.models import Bug, BugSeverity, BugStatus
    from meetings.models import Meeting, MeetingStatus
    from meetings.services import get_meethub_meetings_base_queryset
    from calendars.models import CalendarEvent, EventStatus
    from notifications.models import Notification
    from files.models import StoredFile

    # 1. Members and Roster
    all_active_members = WorkspaceMembership.objects.filter(
        workspace=workspace,
        status=MembershipStatus.ACTIVE
    ).select_related('user', 'user__profile', 'reporting_to', 'reporting_to__user').annotate(
        assigned_tasks_count=Count(
            'user__assigned_tasks',
            filter=Q(user__assigned_tasks__workspace=workspace) & ~Q(user__assigned_tasks__status=TaskStatus.DONE),
            distinct=True
        ),
        assigned_bugs_count=Count(
            'user__assigned_bugs',
            filter=Q(user__assigned_bugs__workspace=workspace) & ~Q(user__assigned_bugs__status__in=[BugStatus.RESOLVED, BugStatus.CLOSED]),
            distinct=True
        )
    )

    total_members_count = all_active_members.count()
    admins_count = all_active_members.filter(role=WorkspaceRole.ADMIN).count()
    managers_count = all_active_members.filter(role=WorkspaceRole.MANAGER).count()
    contributors_count = all_active_members.filter(role=WorkspaceRole.CONTRIBUTOR).count()

    roster_role_order = Case(
        When(role=WorkspaceRole.ADMIN, then=Value(1)),
        When(role=WorkspaceRole.MANAGER, then=Value(2)),
        When(role=WorkspaceRole.CONTRIBUTOR, then=Value(3)),
        default=Value(4),
        output_field=IntegerField()
    )
    members = all_active_members.order_by(roster_role_order, 'user__full_name')[:8]

    # 2. Tasks & Active Priority Tasks
    active_tasks_qs = workspace.tasks.exclude(status=TaskStatus.DONE).select_related('assignee', 'reporter')
    active_tasks_count = active_tasks_qs.count()
    
    task_priority_order = Case(
        When(priority=TaskPriority.URGENT, then=Value(1)),
        When(priority=TaskPriority.HIGH, then=Value(2)),
        When(priority=TaskPriority.MEDIUM, then=Value(3)),
        When(priority=TaskPriority.LOW, then=Value(4)),
        default=Value(5),
        output_field=IntegerField()
    )
    priority_tasks = active_tasks_qs.annotate(p_rank=task_priority_order).order_by('p_rank', '-created_at')[:6]
    recent_tasks = workspace.tasks.select_related('assignee', 'reporter').order_by('-created_at')[:6]

    # 3. Bugs & Triage
    open_bugs_qs = workspace.bugs.filter(status__in=['OPEN', 'IN_PROGRESS', 'TRIAGED']).select_related('assignee', 'reporter')
    open_bugs_count = open_bugs_qs.count()
    high_severity_bugs_count = open_bugs_qs.filter(severity__in=['SEV1', 'SEV2']).count()
    
    bug_sev_order = Case(
        When(severity='SEV1', then=Value(1)),
        When(severity='SEV2', then=Value(2)),
        When(severity='SEV3', then=Value(3)),
        When(severity='SEV4', then=Value(4)),
        default=Value(5),
        output_field=IntegerField()
    )
    triage_bugs = open_bugs_qs.annotate(s_rank=bug_sev_order).order_by('s_rank', '-created_at')[:6]
    recent_bugs = workspace.bugs.select_related('assignee', 'reporter').order_by('-created_at')[:6]

    # 3.5 Code Reviews & Quality Gateways
    pending_reviews_qs = CodeReviewRequest.objects.filter(
        task__workspace=workspace
    ).exclude(
        status__in=[CodeReviewStatus.MERGED, CodeReviewStatus.CLOSED]
    ).select_related('task', 'requester', 'reviewer')
    pending_reviews_count = pending_reviews_qs.count()
    recent_reviews = CodeReviewRequest.objects.filter(
        task__workspace=workspace
    ).select_related('task', 'requester', 'reviewer').order_by('-created_at')[:6]

    total_active_work_items = active_tasks_count + open_bugs_count + pending_reviews_count
    tasks_ratio_pct = int((active_tasks_count / total_active_work_items) * 100) if total_active_work_items > 0 else 0
    bugs_ratio_pct = int((open_bugs_count / total_active_work_items) * 100) if total_active_work_items > 0 else 0
    reviews_ratio_pct = max(0, 100 - tasks_ratio_pct - bugs_ratio_pct) if total_active_work_items > 0 else 0

    # Active Sprint & Progress Breakdown (Queried first for burndown telemetry)
    active_sprint = Sprint.objects.filter(workspace=workspace, status=SprintStatus.ACTIVE).first()
    sprint_breakdown = active_sprint.task_status_breakdown if active_sprint else None

    # Work Stream Ratios & Donut Dash Telemetry (r=42, circumference=263.9)
    donut_circumference = 263.9
    donut_tasks_dash = round((tasks_ratio_pct / 100.0) * donut_circumference, 1) if tasks_ratio_pct > 0 else 0.0
    donut_bugs_dash = round((bugs_ratio_pct / 100.0) * donut_circumference, 1) if bugs_ratio_pct > 0 else 0.0
    donut_reviews_dash = round((reviews_ratio_pct / 100.0) * donut_circumference, 1) if reviews_ratio_pct > 0 else 0.0
    donut_bugs_offset = -donut_tasks_dash
    donut_reviews_offset = -(donut_tasks_dash + donut_bugs_dash)

    # 3.6 Weekly Throughput & Per-Contributor Breakdown Telemetry
    import json

    throughput_weeks, throughput_total_output = _build_weekly_throughput(
        [workspace.id],
        [80, 225, 370, 515, 660, 805, 950],
        include_member_items=True
    )
    throughput_bars_json = json.dumps(throughput_weeks)
    contributor_stats = _build_contributor_breakdown([workspace.id], limit=10)

    # 3.7 Sprint Velocity & Burndown Telemetry (Dynamic Scope Matching Active Sprint)
    total_sprint_scope = (sprint_breakdown['total'] if sprint_breakdown and sprint_breakdown['total'] > 0 else (active_tasks_count or 5))
    done_count = sprint_breakdown['done'] if sprint_breakdown else 0
    remaining_count = max(0, total_sprint_scope - done_count)

    def val_to_y(v):
        pct = max(0.0, min(1.0, float(v) / float(total_sprint_scope))) if total_sprint_scope > 0 else 0.0
        return round(150.0 - (pct * 125.0), 1)

    val_mid1 = max(remaining_count, round(total_sprint_scope * 0.85, 1))
    val_mid2 = max(remaining_count, round(total_sprint_scope * 0.65, 1))

    y_kickoff = val_to_y(total_sprint_scope)
    y_mid1 = val_to_y(val_mid1)
    y_mid2 = val_to_y(val_mid2)
    y_today = val_to_y(remaining_count)
    y_target = val_to_y(0)

    s_start_label = active_sprint.start_date.strftime('%b %d') if (active_sprint and active_sprint.start_date) else 'Kickoff'
    s_end_label = active_sprint.end_date.strftime('%b %d') if (active_sprint and active_sprint.end_date) else 'Target Close'

    burndown_points = [
        {
            'date': f"Kickoff ({s_start_label})" if s_start_label != 'Kickoff' else 'Sprint Kickoff',
            'short_date': s_start_label,
            'x': 65,
            'y': y_kickoff,
            'actual': total_sprint_scope,
            'burned': 0,
            'status': f'Kickoff ({total_sprint_scope} scope)'
        },
        {
            'date': 'Pacing Day 3',
            'short_date': 'Day 3',
            'x': 225,
            'y': y_mid1,
            'actual': val_mid1,
            'burned': round(total_sprint_scope - val_mid1, 1),
            'status': 'Nominal Pace'
        },
        {
            'date': 'Sprint Midpoint',
            'short_date': 'Midpoint',
            'x': 385,
            'y': y_mid2,
            'actual': val_mid2,
            'burned': round(total_sprint_scope - val_mid2, 1),
            'status': 'Nominal Pace'
        },
        {
            'date': 'Today (Active)',
            'short_date': 'Today',
            'x': 545,
            'y': y_today,
            'actual': remaining_count,
            'burned': done_count,
            'status': f'Active Scope ({remaining_count} left)'
        },
        {
            'date': f"Close ({s_end_label})" if s_end_label != 'Target Close' else 'Target Close',
            'short_date': s_end_label,
            'x': 705,
            'y': y_target,
            'actual': 0,
            'burned': total_sprint_scope,
            'status': 'Sprint Target (0 left)'
        }
    ]

    burndown_path_d = (
        f"M 65 {y_kickoff} "
        f"C 145 {round(y_kickoff + (y_mid1 - y_kickoff)*0.5, 1)}, 145 {y_mid1}, 225 {y_mid1} "
        f"C 305 {round(y_mid1 + (y_mid2 - y_mid1)*0.5, 1)}, 305 {y_mid2}, 385 {y_mid2} "
        f"C 465 {round(y_mid2 + (y_today - y_mid2)*0.5, 1)}, 465 {y_today}, 545 {y_today}"
    )
    burndown_area_d = f"{burndown_path_d} L 545 150 L 65 150 Z"

    burndown_ticks = [
        {'val': total_sprint_scope, 'y': 25, 'label': f"{total_sprint_scope} items"},
        {'val': round(total_sprint_scope * 0.75, 1), 'y': val_to_y(total_sprint_scope * 0.75), 'label': f"{round(total_sprint_scope * 0.75, 1)}"},
        {'val': round(total_sprint_scope * 0.5, 1), 'y': val_to_y(total_sprint_scope * 0.5), 'label': f"{round(total_sprint_scope * 0.5, 1)}"},
        {'val': round(total_sprint_scope * 0.25, 1), 'y': val_to_y(total_sprint_scope * 0.25), 'label': f"{round(total_sprint_scope * 0.25, 1)}"},
        {'val': 0, 'y': 150, 'label': "0"}
    ]
    burndown_points_json = json.dumps(burndown_points)

    # 4. Meetings & Today's Schedule (strictly Scheduled & Instant Meet Hub conferences)
    today = timezone.localdate()
    now_dt = timezone.now()
    ws_hub_meetings = get_meethub_meetings_base_queryset(workspace=workspace)
    meetings_today_qs = ws_hub_meetings.filter(
        scheduled_start__date=today
    ).exclude(status=MeetingStatus.CANCELLED).order_by('scheduled_start')
    meetings_today_count = meetings_today_qs.count()

    next_meeting = ws_hub_meetings.filter(
        scheduled_start__gte=now_dt
    ).exclude(status__in=[MeetingStatus.CANCELLED, MeetingStatus.ENDED]).order_by('scheduled_start').first()

    upcoming_meetings_count = ws_hub_meetings.filter(
        status__in=[MeetingStatus.SCHEDULED, MeetingStatus.LIVE]
    ).count()

    # 5. Upcoming Deadlines & Calendar Events
    upcoming_events = workspace.calendar_events.filter(
        start_at__gte=now_dt
    ).exclude(status=EventStatus.CANCELLED).order_by('start_at')[:5]

    # 7. Team Activity Stream
    recent_task_activities = TaskActivity.objects.filter(
        task__workspace=workspace
    ).select_related('actor', 'task').order_by('-created_at')[:6]

    recent_notifications = Notification.objects.filter(
        workspace=workspace
    ).select_related('actor', 'recipient').order_by('-created_at')[:6]

    # 8. Storage & Workspace Metadata
    file_stats = StoredFile.objects.filter(workspace=workspace, is_trashed=False).aggregate(
        total_bytes=Sum('size_bytes'),
        total_count=Count('id')
    )
    storage_used_bytes = file_stats['total_bytes'] or 0
    total_files_count = file_stats['total_count'] or 0

    def format_size(size):
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if size < 1024.0:
                return f"{size:.1f} {unit}" if unit != 'B' else f"{int(size)} {unit}"
            size /= 1024.0
        return f"{size:.1f} PB"

    storage_used_display = format_size(storage_used_bytes)
    quota_mb = workspace.storage_quota_mb or 50
    storage_percent = min(100, int((storage_used_bytes / (quota_mb * 1024 * 1024)) * 100)) if quota_mb > 0 else 0

    can_create_task = (membership.role in [WorkspaceRole.ADMIN, WorkspaceRole.MANAGER]) or getattr(membership, 'can_create_task', False)

    context = {
        'title': f"{workspace.name} — Workspace Dashboard",
        'workspace': workspace,
        'membership': membership,
        'members': members,
        'total_members_count': total_members_count,
        'admins_count': admins_count,
        'managers_count': managers_count,
        'contributors_count': contributors_count,
        'active_tasks_count': active_tasks_count,
        'priority_tasks': priority_tasks,
        'recent_tasks': recent_tasks,
        'open_bugs_count': open_bugs_count,
        'high_severity_bugs_count': high_severity_bugs_count,
        'triage_bugs': triage_bugs,
        'recent_bugs': recent_bugs,
        'pending_reviews_count': pending_reviews_count,
        'recent_reviews': recent_reviews,
        'total_active_work_items': total_active_work_items,
        'tasks_ratio_pct': tasks_ratio_pct,
        'bugs_ratio_pct': bugs_ratio_pct,
        'reviews_ratio_pct': reviews_ratio_pct,
        'donut_tasks_dash': donut_tasks_dash,
        'donut_bugs_dash': donut_bugs_dash,
        'donut_reviews_dash': donut_reviews_dash,
        'donut_bugs_offset': donut_bugs_offset,
        'donut_reviews_offset': donut_reviews_offset,
        'throughput_weeks': throughput_weeks,
        'throughput_bars_json': throughput_bars_json,
        'throughput_total_output': throughput_total_output,
        'contributor_stats': contributor_stats,
        'meetings_today_count': meetings_today_count,
        'upcoming_meetings_count': upcoming_meetings_count,
        'next_meeting': next_meeting,
        'upcoming_events': upcoming_events,
        'active_sprint': active_sprint,
        'sprint_breakdown': sprint_breakdown,
        'recent_task_activities': recent_task_activities,
        'recent_notifications': recent_notifications,
        'storage_used_display': storage_used_display,
        'storage_percent': storage_percent,
        'total_files_count': total_files_count,
        'burndown_points': burndown_points,
        'burndown_points_json': burndown_points_json,
        'burndown_path_d': burndown_path_d,
        'burndown_area_d': burndown_area_d,
        'burndown_ticks': burndown_ticks,
        'burndown_total_scope': total_sprint_scope,
        'burndown_remaining': remaining_count,
        'burndown_done': done_count,
        'burndown_today_y': y_today,
        'can_create_task': can_create_task,
    }
    return render(request, 'workspaces/workspace_dashboard.html', context)


@login_required
def create_workspace(request):
    """
    Create a new workspace.
    Restricted to Admins and Managers. Contributors cannot create workspaces.
    The creator is automatically assigned the ADMIN role in WorkspaceMembership.
    """
    is_authorized = (
        request.user.is_superuser or
        getattr(request.user, 'is_admin_role', False) or
        getattr(request.user, 'is_manager_role', False) or
        request.user.role in [UserRole.ADMIN, UserRole.MANAGER]
    )
    if not is_authorized:
        raise PermissionDenied("Only Administrators and Managers can create workspaces.")

    if request.method == 'POST':
        form = WorkspaceCreateForm(request.POST)
        if form.is_valid():
            workspace = form.save(commit=False)
            workspace.owner = request.user
            workspace.save()

            # Assign creator as ADMIN
            WorkspaceMembership.objects.create(
                workspace=workspace,
                user=request.user,
                role=WorkspaceRole.ADMIN,
                status=MembershipStatus.ACTIVE
            )

            messages.success(
                request,
                f"Workspace '{workspace.name}' created successfully! You are the workspace administrator."
            )
            return redirect('workspaces:workspace_dashboard', slug=workspace.slug)
    else:
        form = WorkspaceCreateForm()

    return render(request, 'workspaces/create.html', {
        'title': 'Create New Workspace',
        'form': form,
    })


@workspace_member_required
def workspace_team(request, slug):
    """
    Team members directory.
    If current user is Admin, displays member management controls, invitations, and role editors.
    """
    workspace = request.workspace
    membership = request.membership

    members = WorkspaceMembership.objects.filter(
        workspace=workspace,
        status=MembershipStatus.ACTIVE
    ).select_related('user', 'user__profile', 'reporting_to', 'reporting_to__user').order_by('-role', 'joined_at')

    # Build hierarchy tree for visual organization chart
    children_map = {str(m.id): [] for m in members}
    root_members = []
    member_dict = {str(m.id): m for m in members}

    for m in members:
        mgr = m.effective_reporting_to
        if mgr and str(mgr.id) in member_dict and str(mgr.id) != str(m.id):
            children_map[str(mgr.id)].append(m)
        else:
            root_members.append(m)

    for m in members:
        m.hierarchy_reports = children_map.get(str(m.id), [])

    # Ensure workspace owner is prioritized first among root members, followed by Admins
    root_members.sort(key=lambda m: (
        0 if (workspace.owner_id and m.user_id == workspace.owner_id) else 1,
        0 if m.role == WorkspaceRole.ADMIN else (1 if m.role == WorkspaceRole.MANAGER else 2),
        m.joined_at
    ))

    # Detect any active member not reached from root_members (broken links / circular assignments) and ensure inclusion
    visited_ids = set()
    def _traverse_tree(node, current_path):
        visited_ids.add(str(node.id))
        for child in children_map.get(str(node.id), []):
            if str(child.id) not in current_path:
                _traverse_tree(child, current_path | {str(child.id)})

    for r in list(root_members):
        _traverse_tree(r, {str(r.id)})

    for m in members:
        if str(m.id) not in visited_ids:
            root_members.append(m)
            _traverse_tree(m, {str(m.id)})

    # Calculate hierarchy statistics for the 5 summary cards and legend (cycle-protected)
    def _compute_depth(node, visited_nodes=None):
        if visited_nodes is None:
            visited_nodes = set()
        if str(node.id) in visited_nodes:
            return 1
        visited_nodes.add(str(node.id))
        children = children_map.get(str(node.id), [])
        if not children:
            return 1
        return 1 + max((_compute_depth(c, visited_nodes.copy()) for c in children), default=0)

    hierarchy_levels_count = max([_compute_depth(r) for r in root_members], default=1) if root_members else 0
    leadership_count = len(root_members)
    managers_count = sum(1 for m in members if m.role == WorkspaceRole.MANAGER)
    contributors_count = sum(1 for m in members if m.role == WorkspaceRole.CONTRIBUTOR)
    reports_mapped_count = sum(len(m.hierarchy_reports) for m in members)
    unassigned_count = sum(1 for m in members if not m.reporting_to and m.user_id != workspace.owner_id)

    invitations = []
    invite_form = None
    access_requests = []

    if membership.can_manage_workspace:
        invite_form = WorkspaceInviteForm()
        invitations = WorkspaceInvitation.objects.filter(
            workspace=workspace,
            status=InvitationStatus.PENDING,
            expires_at__gt=timezone.now()
        ).select_related('invited_by')
        access_requests = WorkspaceAccessRequest.objects.filter(
            workspace=workspace,
            status=AccessRequestStatus.PENDING
        ).select_related('user')

    context = {
        'title': f"{workspace.name} — Team Members",
        'workspace': workspace,
        'membership': membership,
        'members': members,
        'root_members': root_members,
        'hierarchy_levels_count': hierarchy_levels_count,
        'leadership_count': leadership_count,
        'managers_count': managers_count,
        'contributors_count': contributors_count,
        'reports_mapped_count': reports_mapped_count,
        'unassigned_count': unassigned_count,
        'invitations': invitations,
        'invite_form': invite_form,
        'access_requests': access_requests,
        'roles': WorkspaceRole.choices,
        'role_tags': ROLE_TAG_CHOICES,
        'common_functional_roles': COMMON_FUNCTIONAL_ROLES,
    }
    return render(request, 'workspaces/team.html', context)


@workspace_admin_required
def invite_member(request, slug):
    """
    Issue a secure cryptographic invitation to join the workspace.
    """
    workspace = request.workspace

    if request.method == 'POST':
        form = WorkspaceInviteForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data['email']
            role = form.cleaned_data['role']

            # Check seat capacity
            if workspace.is_seats_full:
                messages.error(
                    request,
                    f"Workspace seat capacity reached ({workspace.seats_assigned}/{workspace.max_seats} seats used). "
                    "Please increase allocated seats in Workspace Settings to invite more members."
                )
                return redirect('workspaces:team', slug=slug)

            # Check if user already in workspace
            existing_member = WorkspaceMembership.objects.filter(
                workspace=workspace,
                user__email=email,
                status=MembershipStatus.ACTIVE
            ).first()

            if existing_member:
                messages.warning(request, f"User with email '{email}' is already an active member of this workspace.")
                return redirect('workspaces:team', slug=slug)

            # Create or update pending invitation
            invite, created = WorkspaceInvitation.objects.update_or_create(
                workspace=workspace,
                email=email,
                status=InvitationStatus.PENDING,
                defaults={
                    'role': role,
                    'invited_by': request.user,
                    'expires_at': timezone.now() + timezone.timedelta(days=7),
                }
            )

            invite_url = request.build_absolute_uri(
                reverse('workspaces:accept_invitation', kwargs={'token': invite.token})
            )

            try:
                from notifications.email_service import send_workspace_invitation_email
                send_workspace_invitation_email(
                    invitation=invite,
                    recipient_email=email,
                    workspace=workspace,
                    invitation_url=invite_url,
                    role_name=invite.get_role_display(),
                    actor=request.user
                )
            except Exception as e:
                logger.warning("Failed to send workspace invitation email to %s: %s", email, e)

            if settings.DEBUG:
                messages.success(
                    request,
                    f"Invitation sent to {email}! (Dev invitation link: {invite_url})"
                )
            else:
                messages.success(request, f"Invitation sent to {email}!")
            return redirect('workspaces:team', slug=slug)
        else:
            messages.error(request, "Please provide a valid email address.")

    return redirect('workspaces:team', slug=slug)


@workspace_member_required
def api_workspace_people_search(request, slug):
    """
    Search-first API for direct workspace member addition by Admin/Manager.
    Mandatory Search-First rule:
    - If query is empty / missing / whitespace: strictly returns empty array.
    - Searches by Contributor ID (#####C), full_name, email, or username.
    - Filters only APPROVED and active users.
    - Excludes users who are already active members in this workspace.
    """
    workspace = request.workspace
    membership = request.membership

    can_add = (
        membership.is_admin or
        membership.is_manager or
        request.user.is_superuser or
        getattr(request.user, 'is_admin_role', False)
    )
    if not can_add:
        return JsonResponse({'status': 'error', 'message': 'Forbidden'}, status=403)

    q = request.GET.get('q', '').strip()
    if not q:
        return JsonResponse({'status': 'ok', 'users': []})

    # Get IDs of active members in this workspace
    existing_user_ids = set(
        WorkspaceMembership.objects.filter(
            workspace=workspace,
            status=MembershipStatus.ACTIVE
        ).values_list('user_id', flat=True)
    )

    candidates = User.objects.filter(
        approval_status=ApprovalStatus.APPROVED,
        is_active=True
    ).exclude(
        id__in=existing_user_ids
    ).filter(
        Q(contributor_id__icontains=q) |
        Q(full_name__icontains=q) |
        Q(email__icontains=q) |
        Q(username__icontains=q)
    ).order_by('full_name', 'email')[:20]

    user_data = []
    for u in candidates:
        name = u.full_name or u.email.split('@')[0]
        initials = ''.join([part[0].upper() for part in name.split()[:2]]) or name[:1].upper()
        user_data.append({
            'id': str(u.id),
            'contributor_id': u.contributor_id or '—',
            'full_name': name,
            'email': u.email,
            'initials': initials,
            'system_role': u.get_role_display(),
            'avatar': u.avatar if getattr(u, 'avatar', None) and not u.avatar.startswith('preset:') else '',
        })

    return JsonResponse({'status': 'ok', 'users': user_data})


@workspace_member_required
def api_workspace_members_search(request, slug):
    """
    Search-first active member search for task/bug assignment and comment mentions.
    STRICT RULE: Returns empty list if query string is empty unless allow_empty=true.
    Never exposes users outside this workspace.
    """
    q = request.GET.get('q', '').strip()
    allow_empty = request.GET.get('allow_empty') == 'true'
    if not q and not allow_empty:
        return JsonResponse({'status': 'ok', 'users': [], 'members': [], 'total': 0})

    workspace = request.workspace
    memberships = WorkspaceMembership.objects.filter(
        workspace=workspace,
        status=MembershipStatus.ACTIVE,
        user__is_active=True
    ).select_related('user')
    
    if q:
        memberships = memberships.filter(
            Q(user__contributor_id__icontains=q) |
            Q(user__full_name__icontains=q) |
            Q(user__email__icontains=q) |
            Q(user__username__icontains=q)
        )
    memberships = memberships.order_by('user__full_name', 'user__email')[:25]

    users_data = []
    for m in memberships:
        u = m.user
        name = u.full_name or u.email.split('@')[0]
        initials = ''.join([part[0].upper() for part in name.split()[:2]]) or name[:1].upper()
        avatar_raw = str(u.avatar) if getattr(u, 'avatar', None) else ''
        avatar_val = '' if avatar_raw.startswith('preset:') else avatar_raw
        avatar_preset = avatar_raw.split(':', 1)[1] if avatar_raw.startswith('preset:') else ''
        users_data.append({
            'id': str(u.id),
            'contributor_id': u.contributor_id or '—',
            'full_name': name,
            'email': u.email,
            'username': u.username,
            'initials': initials,
            'role': m.get_role_display(),
            'avatar': avatar_val,
            'avatar_preset': avatar_preset,
        })

    return JsonResponse({'status': 'ok', 'users': users_data, 'members': users_data, 'total': len(users_data)})


@workspace_member_required
def api_workspace_mentions(request, slug):
    """
    Autocomplete endpoint for @ mentions returning People and Files (matching Image 1).
    If q is empty (user just typed '@'), returns top workspace members and recent files.
    If q is provided, searches members and files.
    """
    workspace = request.workspace
    q = request.GET.get('q', '').strip()

    # 1. Search People
    memberships = WorkspaceMembership.objects.filter(
        workspace=workspace,
        status=MembershipStatus.ACTIVE,
        user__is_active=True
    ).select_related('user')
    if q:
        memberships = memberships.filter(
            Q(user__contributor_id__icontains=q) |
            Q(user__full_name__icontains=q) |
            Q(user__email__icontains=q) |
            Q(user__username__icontains=q)
        )
    memberships = memberships.order_by('user__full_name', 'user__email')[:10]

    people_data = []
    for m in memberships:
        u = m.user
        name = u.full_name or u.email.split('@')[0]
        initials = ''.join([part[0].upper() for part in name.split()[:2]]) or name[:1].upper()
        avatar_val = str(u.avatar) if getattr(u, 'avatar', None) else ''
        if avatar_val.startswith('preset:'):
            avatar_val = ''
        people_data.append({
            'id': str(u.id),
            'type': 'person',
            'contributor_id': u.contributor_id or '',
            'full_name': name,
            'email': u.email,
            'username': u.username,
            'initials': initials,
            'role': m.get_role_display(),
            'avatar': avatar_val,
        })

    # 2. Search Files
    from files.models import StoredFile
    files_qs = StoredFile.objects.filter(workspace=workspace, is_trashed=False)
    if q:
        files_qs = files_qs.filter(
            Q(original_name__icontains=q) |
            Q(name__icontains=q)
        )
    files_qs = files_qs.order_by('-created_at')[:6]

    files_data = []
    for f in files_qs:
        files_data.append({
            'id': str(f.id),
            'type': 'file',
            'name': f.filename,
            'size': f.size_display,
            'url': f.file_url,
            'extension': f.extension,
        })

    return JsonResponse({
        'status': 'ok',
        'people': people_data,
        'files': files_data,
        'total': len(people_data) + len(files_data),
    })


@workspace_member_required
def direct_add_member(request, slug):
    """
    Directly add an existing approved user to the workspace without requiring
    an invitation link/token, matching Admin/Manager direct addition workflow.
    """
    if request.method != 'POST':
        return redirect('workspaces:team', slug=slug)

    workspace = request.workspace
    membership = request.membership

    can_add = (
        membership.is_admin or
        membership.is_manager or
        request.user.is_superuser or
        getattr(request.user, 'is_admin_role', False)
    )
    if not can_add:
        messages.error(request, "Permission Denied: Only Workspace Admins and Managers can add members.")
        return redirect('workspaces:team', slug=slug)

    # Check seat capacity
    if workspace.is_seats_full:
        messages.error(
            request,
            f"Workspace seat capacity reached ({workspace.seats_assigned}/{workspace.max_seats} seats used). "
            "Please increase allocated seats in Workspace Settings before adding members."
        )
        return redirect('workspaces:team', slug=slug)

    target_user_id = request.POST.get('user_id', '').strip()
    role = request.POST.get('role', WorkspaceRole.CONTRIBUTOR).strip()
    if role not in dict(WorkspaceRole.choices):
        role = WorkspaceRole.CONTRIBUTOR

    if not target_user_id:
        messages.error(request, "Please select a valid user to add to the workspace.")
        return redirect('workspaces:team', slug=slug)

    target_user = get_object_or_404(User, id=target_user_id)

    # Verify user approval
    if not target_user.is_approved or not target_user.is_active:
        messages.error(
            request,
            f"Cannot add user '{target_user.email}': The account has not been approved by an administrator."
        )
        return redirect('workspaces:team', slug=slug)

    # Check if membership exists
    existing_mem = WorkspaceMembership.objects.filter(workspace=workspace, user=target_user).first()
    if existing_mem and existing_mem.status == MembershipStatus.ACTIVE:
        messages.warning(
            request,
            f"User '{target_user.full_name or target_user.email}' is already an active member of {workspace.name}."
        )
        return redirect('workspaces:team', slug=slug)

    if existing_mem:
        existing_mem.status = MembershipStatus.ACTIVE
        existing_mem.role = role
        existing_mem.save(update_fields=['status', 'role'])
    else:
        WorkspaceMembership.objects.create(
            workspace=workspace,
            user=target_user,
            role=role,
            status=MembershipStatus.ACTIVE
        )

    user_display = target_user.full_name or target_user.email
    messages.success(
        request,
        f"Member '{user_display}' [{target_user.contributor_id}] directly added to {workspace.name} as {role.capitalize()}."
    )
    return redirect('workspaces:team', slug=slug)


def accept_invitation(request, token):
    """
    Accept an invitation token to join a workspace.
    """
    invite = get_object_or_404(WorkspaceInvitation, token=token)

    if not invite.is_valid:
        return render(request, 'workspaces/accept_invite.html', {
            'title': 'Invitation Expired or Invalid',
            'is_valid': False,
            'invite': invite,
            'error_message': 'This invitation link has expired or has already been used.',
        })

    if request.method == 'POST':
        if not request.user.is_authenticated:
            return redirect_to_login_with_next(request)

        success, msg = invite.accept(request.user)
        if success:
            messages.success(request, f"Welcome to {invite.workspace.name}! You have joined as {invite.get_role_display()}.")
            return redirect('workspaces:workspace_dashboard', slug=invite.workspace.slug)
        else:
            messages.error(request, msg)

    return render(request, 'workspaces/accept_invite.html', {
        'title': f"Join {invite.workspace.name} on AetherSpace",
        'is_valid': True,
        'invite': invite,
    })


@workspace_admin_required
def update_member_role(request, slug, member_id):
    """
    Update a member's role (Admin, Manager, Contributor), functional designation,
    role tag, and reporting line. Guarded against demoting the sole administrator.
    Only Workspace Admins can decide reporting person and roles.
    """
    workspace = request.workspace
    member = get_object_or_404(WorkspaceMembership, id=member_id, workspace=workspace)

    if request.method == 'POST':
        form = WorkspaceMemberRoleForm(request.POST, member=member)
        if form.is_valid():
            member.role = form.cleaned_data['role']
            member.functional_role = form.cleaned_data.get('functional_role', '').strip()
            member.role_tag = form.cleaned_data.get('role_tag', '').strip()
            member.reporting_to = form.cleaned_data.get('reporting_to')
            member.save(update_fields=['role', 'functional_role', 'role_tag', 'reporting_to'])
            messages.success(
                request,
                f"Updated {member.user.full_name or member.user.email}'s role & reporting line successfully."
            )
        else:
            for error in form.errors.values():
                messages.error(request, error.as_text())

    return redirect('workspaces:team', slug=slug)


@workspace_admin_required
def remove_member(request, slug, member_id):
    """
    Remove a member from the workspace.
    Guarded against removing the sole administrator.
    """
    workspace = request.workspace
    member = get_object_or_404(WorkspaceMembership, id=member_id, workspace=workspace)

    if request.method == 'POST':
        if member.is_admin:
            admin_count = WorkspaceMembership.objects.filter(
                workspace=workspace,
                role=WorkspaceRole.ADMIN,
                status=MembershipStatus.ACTIVE
            ).count()
            if admin_count <= 1:
                messages.error(request, "Cannot remove the only administrator of this workspace.")
                return redirect('workspaces:team', slug=slug)

        member_name = member.user.full_name or member.user.email
        member.delete()
        messages.success(request, f"Removed {member_name} from the workspace.")

    return redirect('workspaces:team', slug=slug)


@workspace_admin_required
def workspace_settings(request, slug):
    """
    Workspace configuration page for Admins.
    Update workspace name, description, status, storage, and logo.
    """
    workspace = request.workspace

    if request.method == 'POST':
        action = request.POST.get('action', '').strip()
        form = WorkspaceUpdateForm(request.POST, request.FILES, instance=workspace)

        # Dedicated quick remove logo action
        if action == 'remove_logo':
            success, msg = process_and_save_workspace_logo(workspace, remove_logo=True)
            if success:
                messages.success(request, msg)
            else:
                messages.error(request, msg)
            return redirect('workspaces:settings', slug=workspace.slug)

        if form.is_valid():
            workspace = form.save(commit=False)

            logo_file = request.FILES.get('logo_file') or request.FILES.get('logo')
            logo_url = request.POST.get('logo_url', '').strip()
            selected_icon = request.POST.get('selected_icon', '').strip()
            remove_logo = request.POST.get('remove_logo') in ['1', 'true', 'True']

            if selected_icon:
                success, msg = process_and_save_workspace_logo(workspace, icon_key=selected_icon)
                if not success:
                    messages.error(request, msg)
                    return render(request, 'workspaces/settings.html', {
                        'title': f"{workspace.name} — Workspace Settings",
                        'workspace': workspace,
                        'form': form,
                        'invalid_selected_icon': selected_icon,
                        'error_msg': msg,
                    })
            elif logo_file:
                success, msg = process_and_save_workspace_logo(workspace, file_obj=logo_file)
                if not success:
                    messages.error(request, msg)
                    return render(request, 'workspaces/settings.html', {
                        'title': f"{workspace.name} — Workspace Settings",
                        'workspace': workspace,
                        'form': form,
                        'error_msg': msg,
                    })
            elif remove_logo:
                success, msg = process_and_save_workspace_logo(workspace, remove_logo=True)
                if not success:
                    messages.error(request, msg)
            elif logo_url and logo_url != (workspace.logo or ''):
                success, msg = process_and_save_workspace_logo(workspace, logo_url=logo_url)
                if not success:
                    messages.error(request, msg)

            workspace.save()
            messages.success(request, "Workspace settings updated successfully.")
            return redirect('workspaces:settings', slug=workspace.slug)
    else:
        form = WorkspaceUpdateForm(instance=workspace)

    return render(request, 'workspaces/settings.html', {
        'title': f"{workspace.name} — Workspace Settings",
        'workspace': workspace,
        'form': form,
    })


@workspace_admin_required
def delete_workspace(request, slug):
    """
    Permanently delete a workspace.
    Restricted to the workspace owner or platform superuser.
    Requires confirming the workspace name to prevent accidental deletion.
    """
    workspace = request.workspace

    if workspace.owner != request.user and not request.user.is_superuser:
        messages.error(request, "Only the workspace owner can permanently delete this workspace.")
        return redirect('workspaces:settings', slug=workspace.slug)

    if request.method == 'POST':
        confirm_name = request.POST.get('confirm_workspace_name', '').strip()
        if confirm_name != workspace.name:
            messages.error(
                request,
                f"Workspace name confirmation failed. Please type '{workspace.name}' exactly to delete."
            )
            return redirect('workspaces:settings', slug=workspace.slug)

        ws_name = workspace.name
        workspace.delete()
        messages.success(request, f"Workspace '{ws_name}' and all associated assets have been permanently deleted.")
        return redirect('workspaces:dashboard_router')

    return redirect('workspaces:settings', slug=workspace.slug)


@login_required
def request_access(request, slug):
    """
    Create a WorkspaceAccessRequest for an unauthorized user.
    Triggered from 403 Forbidden page or direct request.
    """
    workspace = get_object_or_404(Workspace, slug=slug)

    # If user is already a member
    if workspace.has_user(request.user):
        messages.info(request, f"You are already a member of {workspace.name}.")
        return redirect('workspaces:workspace_dashboard', slug=workspace.slug)

    if request.method == 'POST':
        form = WorkspaceAccessRequestForm(request.POST)
        if form.is_valid():
            message = form.cleaned_data.get('message', '')

            req, created = WorkspaceAccessRequest.objects.get_or_create(
                workspace=workspace,
                user=request.user,
                status=AccessRequestStatus.PENDING,
                defaults={'message': message}
            )

            if created:
                messages.success(
                    request,
                    f"Your access request for '{workspace.name}' has been submitted to the workspace administrators."
                )
            else:
                messages.info(
                    request,
                    f"You already have a pending access request for '{workspace.name}'."
                )
            return redirect('core:landing')
    else:
        form = WorkspaceAccessRequestForm()

    return render(request, 'workspaces/request_access.html', {
        'title': f"Request Access to {workspace.name}",
        'workspace': workspace,
        'form': form,
    })


@login_required
def submit_access_request(request):
    """
    Unified Global Request Access submission endpoint.
    Handles extensible action permissions (task.create, bug.create, etc.)
    and temporary workspace access requests without permanent role elevation.
    """
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Only POST requests are supported.'}, status=405)

    is_ajax = (
        request.headers.get('x-requested-with') == 'XMLHttpRequest' or
        request.META.get('HTTP_X_REQUESTED_WITH') == 'XMLHttpRequest' or
        'application/json' in request.headers.get('accept', '') or
        request.content_type == 'application/json'
    )

    try:
        workspace_id_or_slug = (
            request.POST.get('workspace_id', '').strip() or
            request.POST.get('workspace_slug', '').strip() or
            request.POST.get('workspace', '').strip()
        )
        action = request.POST.get('action', '').strip() or request.POST.get('requested_action', '').strip() or AccessRequestAction.TASK_CREATE
        target_resource_id = request.POST.get('target_resource_id', '').strip()
        reason = request.POST.get('reason', '').strip()
        goal_description = request.POST.get('goal_description', '').strip()
        urgency = request.POST.get('urgency', AccessRequestUrgency.NORMAL).strip()
        evidence_url = request.POST.get('evidence_url', '').strip()
        requested_duration = request.POST.get('requested_duration', AccessDurationChoice.ONE_HOUR).strip()

        # Resilient workspace lookup: UUID, exact slug, slugified name, or name match
        workspace = None
        if workspace_id_or_slug:
            import uuid
            from django.utils.text import slugify
            try:
                val_uuid = uuid.UUID(workspace_id_or_slug)
                workspace = Workspace.objects.filter(id=val_uuid).first()
            except (ValueError, AttributeError):
                pass

            if not workspace:
                slugified = slugify(workspace_id_or_slug)
                workspace = Workspace.objects.filter(
                    Q(slug__iexact=workspace_id_or_slug) |
                    Q(slug__iexact=slugified) |
                    Q(name__iexact=workspace_id_or_slug) |
                    Q(name__icontains=workspace_id_or_slug.strip())
                ).first()

        # Fallback to active workspace if user is member of 1 workspace or active context
        if not workspace:
            user_memberships = request.user.workspace_memberships.filter(status=MembershipStatus.ACTIVE).select_related('workspace')
            if user_memberships.count() == 1:
                workspace = user_memberships.first().workspace
            elif getattr(request, 'workspace', None):
                workspace = request.workspace

        from core.utils import safe_redirect

        # 1. Validation: Reason is strictly required
        if not reason:
            err_msg = "A valid justification reason is required to submit an access request."
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': err_msg}, status=400)
            messages.error(request, err_msg)
            return safe_redirect(request, request.META.get('HTTP_REFERER'), fallback='workspaces:dashboard')

        # 2. Validation: Goal description required for emergency or resource action requests
        if urgency == AccessRequestUrgency.EMERGENCY or action != AccessRequestAction.WORKSPACE_ACCESS:
            if not goal_description:
                err_msg = "Please specify what you are trying to accomplish (required for action and emergency requests)."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': err_msg}, status=400)
                messages.error(request, err_msg)
                return safe_redirect(request, request.META.get('HTTP_REFERER'), fallback='workspaces:dashboard')

        # 3. Validation: Validate choices
        if action not in AccessRequestAction.values:
            action = AccessRequestAction.TASK_CREATE
        if urgency not in AccessRequestUrgency.values:
            urgency = AccessRequestUrgency.NORMAL
        if requested_duration not in AccessDurationChoice.values:
            requested_duration = AccessDurationChoice.ONE_HOUR

        # 4. Handle optional evidence screenshot upload
        evidence_file_path = ''
        uploaded_file = request.FILES.get('evidence_file')
        if uploaded_file and uploaded_file.size > 0:
            if uploaded_file.size > 5 * 1024 * 1024:
                err_msg = "Evidence file exceeds maximum allowed limit of 5 MB."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': err_msg}, status=400)
                messages.error(request, err_msg)
                return safe_redirect(request, request.META.get('HTTP_REFERER'), fallback='workspaces:dashboard')

            import uuid
            ext = uploaded_file.name.split('.')[-1].lower() if '.' in uploaded_file.name else 'png'
            safe_name = f"evidence/{uuid.uuid4().hex[:12]}_{request.user.id}.{ext}"
            try:
                evidence_file_path = default_storage.save(safe_name, uploaded_file)
            except Exception:
                evidence_file_path = ''

        # 5. Persist GlobalAccessRequest
        access_req = GlobalAccessRequest.objects.create(
            user=request.user,
            workspace=workspace,
            action=action,
            target_resource_id=target_resource_id[:255],
            reason=reason,
            goal_description=goal_description,
            urgency=urgency,
            evidence_url=evidence_url[:1024],
            evidence_file=evidence_file_path[:1024],
            requested_duration=requested_duration,
            status=AccessRequestStatus.PENDING
        )

        # 6. AuditLog
        try:
            AuditLogService.log(
                action='ACCESS_REQUEST_SUBMITTED',
                actor=request.user,
                target_type='GlobalAccessRequest',
                target_id=str(access_req.id),
                target_repr=f"{request.user.email} -> {access_req.get_action_display()} ({urgency})",
                workspace=workspace,
                ip_address=get_client_ip(request),
                metadata={
                    'action': action,
                    'urgency': urgency,
                    'requested_duration': requested_duration,
                    'target_resource_id': target_resource_id,
                }
            )
        except Exception:
            pass

        # 7. In-App Notifications
        try:
            ws_name = workspace.name if workspace else "Global Platform"
            Notification.objects.create(
                recipient=request.user,
                actor=request.user,
                workspace=workspace,
                category=NotificationCategory.SYSTEM,
                notification_type=NotificationType.GENERAL,
                title=f"Access Request Submitted: {access_req.get_action_display()}",
                body=f"Your {access_req.get_urgency_display()} request for '{access_req.get_action_display()}' in {ws_name} has been submitted to administrators.",
            )

            admin_users = set(User.objects.filter(Q(role=UserRole.ADMIN) | Q(is_superuser=True)))
            if workspace:
                ws_admins = User.objects.filter(
                    workspace_memberships__workspace=workspace,
                    workspace_memberships__role=WorkspaceRole.ADMIN,
                    workspace_memberships__status=MembershipStatus.ACTIVE
                )
                admin_users.update(ws_admins)
            admin_users.discard(request.user)

            for admin in admin_users:
                Notification.objects.create(
                    recipient=admin,
                    actor=request.user,
                    workspace=workspace,
                    category=NotificationCategory.SYSTEM,
                    notification_type=NotificationType.GENERAL,
                    title=f"New Access Request: {access_req.get_action_display()} [{access_req.get_urgency_display()}]",
                    body=f"{request.user.email} requested '{access_req.get_action_display()}' in {ws_name}. Reason: {reason[:100]}",
                    action_url=reverse('admin_panel:workspace_requests'),
                )
        except Exception:
            pass

        # 8. Sync dynamic alerts
        try:
            SystemHealthService.sync_dynamic_alerts()
        except Exception:
            pass

        success_msg = f"Access request for '{access_req.get_action_display()}' successfully submitted. Administrators have been notified."
        if is_ajax:
            return JsonResponse({
                'status': 'ok',
                'message': success_msg,
                'request_id': str(access_req.id)
            })

        messages.success(request, success_msg)
        return safe_redirect(request, request.META.get('HTTP_REFERER'), fallback='workspaces:dashboard')

    except Exception as exc:
        logger.exception("Unexpected error submitting access request for user %s: %s", request.user.id, exc)
        generic_err = "Failed to submit access request due to an internal server error. Please try again later."
        if is_ajax:
            return JsonResponse({
                'status': 'error',
                'message': generic_err
            }, status=500)
        messages.error(request, generic_err)
        return safe_redirect(request, request.META.get('HTTP_REFERER'), fallback='workspaces:dashboard')


def _get_github_links(workspace):
    """
    Safely derive GitHub repository destinations from configured workspace fields.
    Falls back to settings.PROJECT_REPOSITORY_URL or settings.GITHUB_REPOSITORY_URL if present.
    Hides unavailable links rather than inventing URLs.
    """
    # 1. First priority: Check per-workspace fields
    if hasattr(workspace, 'github_links') and workspace.github_links.get('configured'):
        links = workspace.github_links
        return {
            'configured': True,
            'owner_repo': links.get('repo_name', 'GitHub Repository'),
            'repo_url': links.get('repo_url', ''),
            'code_url': links.get('code_url', ''),
            'issues_url': links.get('issues_url', ''),
            'contributions_url': links.get('contributions_url', ''),
        }

    # 2. Fallback: Check environment/settings fallback if configured
    repo_url = (
        getattr(settings, 'PROJECT_REPOSITORY_URL', None) or
        getattr(settings, 'GITHUB_REPOSITORY_URL', None) or
        os.environ.get('GITHUB_REPOSITORY_URL', '')
    )
    if repo_url and isinstance(repo_url, str) and repo_url.strip():
        repo_url = repo_url.strip()
        try:
            parsed = urllib.parse.urlparse(repo_url)
            if parsed.scheme in ('http', 'https') and 'github.com' in parsed.netloc.lower():
                path_parts = [p for p in parsed.path.strip('/').split('/') if p]
                if len(path_parts) >= 2:
                    owner = path_parts[0]
                    repo = path_parts[1]
                    if repo.endswith('.git'):
                        repo = repo[:-4]
                    base_clean = f"https://github.com/{owner}/{repo}"
                    return {
                        'configured': True,
                        'owner_repo': f"{owner}/{repo}",
                        'repo_url': base_clean,
                        'code_url': base_clean,
                        'issues_url': f"{base_clean}/issues",
                        'contributions_url': f"{base_clean}/blob/main/CONTRIBUTING.md",
                    }
        except Exception as e:
            logger.warning(f"Error parsing GitHub repository URL: {e}")

    return {
        'configured': False,
        'reason': 'No repository URL is configured for this workspace.'
    }


@workspace_member_required
def workspace_project_details(request, slug):
    """
    Detailed project summary view matching Panel 2 of the design reference.
    Supports editing project details for Admins and Managers.
    """
    workspace = request.workspace
    membership = request.membership

    can_edit = (
        membership.is_admin or
        membership.is_manager or
        request.user.is_superuser or
        getattr(request.user, 'is_admin_role', False)
    )

    if request.method == 'POST':
        if not can_edit:
            raise PermissionDenied("You do not have permission to edit project details.")

        name = request.POST.get('name', '').strip()
        description = request.POST.get('description', '').strip()
        tech_stack = request.POST.get('tech_stack', '').strip()
        project_scope = request.POST.get('project_scope', '').strip()
        architecture_notes = request.POST.get('architecture_notes', '').strip()
        security_mode = request.POST.get('security_mode', '').strip() or 'Strict RBAC'
        storage_provider = request.POST.get('storage_provider', '').strip() or 'Supabase Storage'

        if not name:
            messages.error(request, "Project name cannot be blank.")
        else:
            # Sanitize rich-text content using central established allowlist
            if project_scope:
                project_scope = bleach.clean(
                    project_scope,
                    tags=ALLOWED_TAGS,
                    attributes=ALLOWED_ATTRIBUTES,
                    protocols=ALLOWED_PROTOCOLS,
                    strip=True
                )
            if architecture_notes:
                architecture_notes = bleach.clean(
                    architecture_notes,
                    tags=ALLOWED_TAGS,
                    attributes=ALLOWED_ATTRIBUTES,
                    protocols=ALLOWED_PROTOCOLS,
                    strip=True
                )

            workspace.name = name
            workspace.description = description
            workspace.tech_stack = tech_stack
            workspace.project_scope = project_scope
            workspace.architecture_notes = architecture_notes
            github_repo_url = request.POST.get('github_repo_url', '').strip()
            github_code_url = request.POST.get('github_code_url', '').strip()
            github_issues_url = request.POST.get('github_issues_url', '').strip()
            github_contributions_url = request.POST.get('github_contributions_url', '').strip()

            from core.utils import is_safe_external_url
            if github_repo_url and not is_safe_external_url(github_repo_url):
                messages.error(request, "Invalid GitHub repository URL provided.")
                return redirect('workspaces:project_details', slug=workspace.slug)
            if github_code_url and not is_safe_external_url(github_code_url):
                messages.error(request, "Invalid Code URL provided.")
                return redirect('workspaces:project_details', slug=workspace.slug)
            if github_issues_url and not is_safe_external_url(github_issues_url):
                messages.error(request, "Invalid Issues URL provided.")
                return redirect('workspaces:project_details', slug=workspace.slug)
            if github_contributions_url and not is_safe_external_url(github_contributions_url):
                messages.error(request, "Invalid Contributions URL provided.")
                return redirect('workspaces:project_details', slug=workspace.slug)

            workspace.security_mode = security_mode
            workspace.storage_provider = storage_provider
            workspace.github_repo_url = github_repo_url
            workspace.github_code_url = github_code_url
            workspace.github_issues_url = github_issues_url
            workspace.github_contributions_url = github_contributions_url
            workspace.save()
            messages.success(request, "Project details updated successfully!")

        return redirect('workspaces:project_details', slug=workspace.slug)

    # Real calculated metrics from database
    active_tasks = Task.objects.filter(
        workspace=workspace,
        status__in=[TaskStatus.TODO, TaskStatus.IN_PROGRESS, TaskStatus.CODE_REVIEW, TaskStatus.TESTING]
    )
    active_tasks_count = active_tasks.count()
    completed_tasks_count = Task.objects.filter(workspace=workspace, status=TaskStatus.DONE).count()
    total_tasks = active_tasks_count + completed_tasks_count
    task_schedule_pct = int(round((completed_tasks_count / total_tasks) * 100)) if total_tasks > 0 else 100

    open_bugs = Bug.objects.filter(workspace=workspace, status__in=['OPEN', 'IN_PROGRESS'])
    open_bugs_count = open_bugs.count()
    high_sev_bugs_count = open_bugs.filter(severity__in=['HIGH', 'CRITICAL']).count()

    total_members_count = workspace.memberships.filter(status=MembershipStatus.ACTIVE).count()

    # Sprints
    current_sprint = Sprint.objects.filter(
        workspace=workspace,
        status=SprintStatus.ACTIVE
    ).first()
    if not current_sprint:
        current_sprint = Sprint.objects.filter(
            workspace=workspace,
            status=SprintStatus.PLANNING
        ).order_by('created_at').first()
    if not current_sprint:
        current_sprint = Sprint.objects.filter(
            workspace=workspace
        ).order_by('-created_at').first()

    completed_sprints = Sprint.objects.filter(
        workspace=workspace,
        status=SprintStatus.COMPLETED
    ).count()

    sprint_progress_pct = 75
    if current_sprint:
        breakdown = current_sprint.task_status_breakdown
        if breakdown['total'] > 0:
            sprint_progress_pct = int(round((breakdown['done'] / breakdown['total']) * 100))
        elif current_sprint.is_completed:
            sprint_progress_pct = 100
        else:
            sprint_progress_pct = 0

    member_pct = int(round((total_members_count / workspace.max_seats) * 100)) if workspace.max_seats > 0 else 33

    # Clean description presentation matching approved reference
    long_description = workspace.description
    if not long_description or "primary workspace for" in long_description.strip().lower():
        long_description = "An integrated workspace for task management, sprint planning, bug tracking, real-time team chat, meeting management, and project collaboration. Built with Django, Supabase, and modern web technologies."

    context = {
        'title': f"{workspace.name} — Project Details — AetherSpace",
        'workspace': workspace,
        'membership': membership,
        'can_edit': can_edit,
        'tech_stack': workspace.tech_stack_list,
        'total_members_count': total_members_count,
        'active_tasks_count': active_tasks_count,
        'completed_tasks_count': completed_tasks_count,
        'total_tasks': total_tasks,
        'task_schedule_pct': task_schedule_pct,
        'open_bugs_count': open_bugs_count,
        'high_sev_bugs_count': high_sev_bugs_count,
        'current_sprint': current_sprint,
        'completed_sprints': completed_sprints,
        'sprint_progress_pct': sprint_progress_pct,
        'member_pct': member_pct,
        'long_description': long_description,
        'github_links': _get_github_links(workspace),
        'auto_open_edit': request.GET.get('edit') in ['1', 'true'],
    }
    return render(request, 'workspaces/project_details.html', context)


@workspace_member_required
def workspace_chat(request, slug):
    """
    Workspace-scoped team communication launcher: redirects to chat module.
    """
    return redirect('chat:chat_home', slug=slug)


@workspace_member_required
def workspace_modules_view(request, slug):
    """
    List of workspace-scoped modules with active defect counts.
    Allows Admins and Managers to add, edit, and deactivate/delete modules.
    """
    workspace = request.workspace
    membership = request.membership

    modules = workspace.modules.all().order_by('-is_active', 'name')
    form = WorkspaceModuleForm(workspace=workspace) if membership.can_manage_content else None

    context = {
        'title': f"{workspace.name} — Modules — AetherSpace",
        'workspace': workspace,
        'membership': membership,
        'modules': modules,
        'form': form,
    }
    return render(request, 'workspaces/modules.html', context)


@workspace_manager_required
def workspace_module_create(request, slug):
    """
    Create a new module for the workspace.
    Admin / Manager only.
    """
    workspace = request.workspace
    if request.method == 'POST':
        form = WorkspaceModuleForm(request.POST, workspace=workspace)
        if form.is_valid():
            module = form.save(commit=False)
            module.workspace = workspace
            module.save()
            messages.success(request, f"Module '{module.name}' created successfully.")
        else:
            for error in form.errors.values():
                messages.error(request, error.as_text())
    return redirect('workspaces:modules', slug=slug)


@workspace_manager_required
def workspace_module_edit(request, slug, module_id):
    """
    Edit an existing module in the workspace.
    Admin / Manager only.
    """
    workspace = request.workspace
    module = get_object_or_404(WorkspaceModule, id=module_id, workspace=workspace)

    if request.method == 'POST':
        form = WorkspaceModuleForm(request.POST, instance=module, workspace=workspace)
        if form.is_valid():
            form.save()
            messages.success(request, f"Module '{module.name}' updated successfully.")
        else:
            for error in form.errors.values():
                messages.error(request, error.as_text())
    return redirect('workspaces:modules', slug=slug)


@workspace_manager_required
def workspace_module_delete(request, slug, module_id):
    """
    Delete a workspace module.
    Any associated bugs will safely have module set to NULL (on_delete=SET_NULL).
    Admin / Manager only.
    """
    workspace = request.workspace
    module = get_object_or_404(WorkspaceModule, id=module_id, workspace=workspace)

    if request.method == 'POST':
        mod_name = module.name
        bug_count = getattr(module, 'bugs', None).count() if hasattr(module, 'bugs') else 0
        module.delete()
        msg = f"Module '{mod_name}' was deleted."
        if bug_count > 0:
            msg += f" {bug_count} bug(s) previously assigned to it are now unassigned."
        messages.success(request, msg)

    return redirect('workspaces:modules', slug=slug)


@workspace_admin_required
def workspace_support_list(request, slug):
    """
    Workspace-Admin-only queue of support requests explicitly scoped to this workspace.
    Strict workspace isolation prevents viewing other workspaces' or platform-wide tickets.
    """
    from django.core.paginator import Paginator
    from core.models import SupportRequest, SupportStatus

    workspace = request.workspace
    q = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()

    qs = SupportRequest.objects.filter(
        workspace=workspace,
    ).select_related('requester', 'workspace').order_by('-created_at')

    if status_filter and status_filter in dict(SupportStatus.choices):
        qs = qs.filter(status=status_filter)
    if q:
        qs = qs.filter(
            Q(ticket_code__icontains=q) |
            Q(subject__icontains=q) |
            Q(full_name__icontains=q) |
            Q(email__icontains=q)
        )

    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get('page'))

    return render(request, 'workspaces/support_requests.html', {
        'title': f"Support Requests — {workspace.name}",
        'workspace': workspace,
        'page_obj': page_obj,
        'query': q,
        'status_filter': status_filter,
        'status_choices': SupportStatus.choices,
    })


@workspace_admin_required
def workspace_support_detail(request, slug, ticket_code):
    """
    Workspace-Admin triage view strictly isolated to tickets targeting `request.workspace`.
    """
    from core.forms import AdminSupportUpdateForm
    from core.models import SupportPriority, SupportRequest, SupportStatus
    from core.support_service import apply_support_triage_update

    workspace = request.workspace
    ticket = get_object_or_404(
        SupportRequest.objects.select_related('requester', 'workspace').prefetch_related(
            'responses__author',
            'internal_notes__author',
            'activities__actor',
        ),
        ticket_code=ticket_code.upper(),
        workspace=workspace,
    )

    if request.method == 'POST':
        form = AdminSupportUpdateForm(request.POST)
        if form.is_valid():
            apply_support_triage_update(
                request,
                ticket,
                form,
                author_label=f"{workspace.name} Administration",
            )
            messages.success(request, f"Support request {ticket.ticket_code} updated.")
            return redirect('workspaces:support_request_detail', slug=workspace.slug, ticket_code=ticket.ticket_code)
    else:
        form = AdminSupportUpdateForm(initial={
            'status': ticket.status,
            'priority': ticket.priority,
            'github_issue_url': ticket.github_issue_url,
            'resolution_summary': ticket.resolution_summary,
        })

    return render(request, 'workspaces/support_detail.html', {
        'title': f"{ticket.ticket_code} — {workspace.name} Support",
        'workspace': workspace,
        'ticket': ticket,
        'form': form,
        'status_choices': SupportStatus.choices,
        'priority_choices': SupportPriority.choices,
    })

