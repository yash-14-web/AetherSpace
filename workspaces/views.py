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
from core.utils import redirect_to_login_with_next, is_domain_match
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
import threading
_ACCESS_REQUEST_LOCK = threading.Lock()


def _user_can_access_master_dashboard(user, active_memberships=None):
    """
    Canonical eligibility check for Master Dashboard:
    Platform Admins, Superusers, Global Managers, multi-workspace members (>1),
    or users holding ADMIN/MANAGER role in at least one active workspace (M3.3).
    """
    if user.is_superuser or getattr(user, 'is_admin_role', False) or getattr(user, 'is_manager_role', False):
        return True
    if getattr(user, 'role', None) in (UserRole.ADMIN, UserRole.MANAGER):
        return True
    if active_memberships is None:
        active_memberships = list(
            WorkspaceMembership.objects.filter(
                user=user,
                status=MembershipStatus.ACTIVE,
                workspace__status=WorkspaceStatus.ACTIVE,
            ).select_related('workspace')
        )
    if len(active_memberships) > 1:
        return True
    return any(m.role in (WorkspaceRole.ADMIN, WorkspaceRole.MANAGER) for m in active_memberships)


def _build_unified_activity_feed(ws_ids, meetings_qs=None, limit=8):
    """
    Build a unified, chronological multi-module activity stream across authorized
    workspace IDs (TaskActivity, BugActivity, FileActivity, and Meet Hub Meetings).
    """
    if not ws_ids:
        return []

    from django.urls import reverse
    from tasks.models import TaskActivity
    from bugs.models import BugActivity
    from files.models import FileActivity
    from meetings.models import MeetingStatus
    from meetings.services import get_meethub_meetings_base_queryset

    file_action_labels = {
        'UPLOADED': 'uploaded',
        'LINK_CREATED': 'added link',
        'DOWNLOADED': 'downloaded',
        'STARRED': 'starred',
        'UNSTARRED': 'unstarred',
        'RENAMED': 'renamed',
        'MOVED': 'moved',
        'TRASHED': 'moved to trash',
        'RESTORED': 'restored',
        'SHARED': 'shared',
        'UNSHARED': 'revoked access on',
        'COMMENTED': 'commented on',
        'VERSION_ADDED': 'added a version to',
    }

    per_source = max(4, min(limit, 6))
    recent_task_activities = list(
        TaskActivity.objects.filter(task__workspace_id__in=ws_ids)
        .select_related('actor', 'actor__profile', 'task', 'task__workspace')
        .order_by('-created_at')[:per_source]
    )
    recent_bug_activities = list(
        BugActivity.objects.filter(bug__workspace_id__in=ws_ids)
        .select_related('actor', 'actor__profile', 'bug', 'bug__workspace')
        .order_by('-created_at')[:per_source]
    )
    recent_file_activities = list(
        FileActivity.objects.filter(file__workspace_id__in=ws_ids, file__is_trashed=False)
        .select_related('actor', 'actor__profile', 'file', 'file__workspace')
        .order_by('-created_at')[:per_source]
    )
    base_meetings = meetings_qs if meetings_qs is not None else get_meethub_meetings_base_queryset(workspace_ids=ws_ids)
    recent_hub_meetings = list(
        base_meetings.exclude(status=MeetingStatus.CANCELLED)
        .select_related('host', 'host__profile', 'workspace')
        .order_by('-created_at')[:per_source]
    )

    items = []
    for act in recent_task_activities:
        ws = act.task.workspace if act.task else None
        items.append({
            'actor': act.actor,
            'module': 'Task',
            'badge_cls': 'bg-blue-500/10 text-blue-600 dark:text-blue-400 border-blue-500/20',
            'workspace_name': ws.name if ws else '',
            'action_text': act.get_action_display().lower(),
            'target_label': f"#{act.task.task_code}" if act.task else '',
            'target_url': reverse('tasks:task_detail', kwargs={'slug': ws.slug, 'task_code': act.task.task_code}) if (act.task and ws) else '',
            'created_at': act.created_at,
        })
    for bact in recent_bug_activities:
        ws = bact.bug.workspace if bact.bug else None
        items.append({
            'actor': bact.actor,
            'module': 'Bug',
            'badge_cls': 'bg-rose-500/10 text-rose-600 dark:text-rose-400 border-rose-500/20',
            'workspace_name': ws.name if ws else '',
            'action_text': bact.get_action_display().lower(),
            'target_label': bact.bug.bug_code if bact.bug else '',
            'target_url': reverse('bugs:bug_detail', kwargs={'slug': ws.slug, 'bug_code': bact.bug.bug_code}) if (bact.bug and ws) else '',
            'created_at': bact.created_at,
        })
    for fact in recent_file_activities:
        ws = fact.file.workspace if fact.file else None
        raw_action = (fact.action or 'UPDATED').strip().upper()
        action_label = file_action_labels.get(raw_action, raw_action.replace('_', ' ').lower())
        items.append({
            'actor': fact.actor,
            'module': 'File',
            'badge_cls': 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border-emerald-500/20',
            'workspace_name': ws.name if ws else '',
            'action_text': action_label,
            'target_label': fact.file.name if fact.file else '',
            'target_url': reverse('files:file_detail', kwargs={'slug': ws.slug, 'file_id': fact.file.id}) if (fact.file and ws) else '',
            'created_at': fact.created_at,
        })
    for mtg in recent_hub_meetings:
        ws = mtg.workspace
        items.append({
            'actor': mtg.host,
            'module': 'Meet',
            'badge_cls': 'bg-purple-500/10 text-purple-600 dark:text-purple-400 border-purple-500/20',
            'workspace_name': ws.name if ws else '',
            'action_text': f"{mtg.get_status_display().lower()} meeting",
            'target_label': mtg.title,
            'target_url': reverse('meetings:meeting_detail', kwargs={'slug': ws.slug, 'meeting_code': mtg.meeting_code}) if ws else '',
            'created_at': mtg.created_at,
        })

    items.sort(key=lambda item: item['created_at'], reverse=True)
    return items[:limit]


@login_required
def dashboard_router(request):
    """
    Intelligent router for /dashboard/.
    - 0 workspaces: Platform Admins -> Master Dashboard (if active workspaces exist) or Create; Managers -> Create; Contributors -> Empty State.
    - Eligible Manager/Admin/Multi-workspace user (including single-workspace Managers under M3.3): directs to Master Dashboard.
    - Single-workspace Contributor: directs to that workspace's dashboard.
    """
    memberships = list(
        WorkspaceMembership.objects.filter(
            user=request.user,
            status=MembershipStatus.ACTIVE,
            workspace__status=WorkspaceStatus.ACTIVE
        ).select_related('workspace')
    )
    count = len(memberships)

    if count == 0:
        if request.user.is_superuser or getattr(request.user, 'is_admin_role', False):
            if Workspace.objects.filter(status=WorkspaceStatus.ACTIVE).exists():
                return redirect('workspaces:master_dashboard')
            return redirect('workspaces:create')

        if getattr(request.user, 'is_manager_role', False) or request.user.role in [UserRole.ADMIN, UserRole.MANAGER]:
            return redirect('workspaces:create')

        return render(request, 'workspaces/no_workspaces.html')

    if _user_can_access_master_dashboard(request.user, active_memberships=memberships):
        return redirect('workspaces:master_dashboard')

    return redirect('workspaces:workspace_dashboard', slug=memberships[0].workspace.slug)


def _resolve_task_completion_timestamps(task_ids):
    """
    Resolve genuine completion timestamps for currently DONE tasks from TaskActivity.
    Never fabricates completion dates from mutable Task.updated_at.
    Returns dict {task_id: datetime}.
    """
    if not task_ids:
        return {}
    from django.db.models import Max, Min
    from tasks.models import TaskActivity

    rows = TaskActivity.objects.filter(task_id__in=task_ids).values('task_id').annotate(
        done_at=Max(
            'created_at',
            filter=Q(
                action=TaskActivity.Action.STATUS_CHANGED,
                new_value__in=['Done', 'DONE']
            )
        ),
        status_change_count=Count('id', filter=Q(action=TaskActivity.Action.STATUS_CHANGED)),
        created_evt_at=Min('created_at', filter=Q(action=TaskActivity.Action.CREATED)),
    )
    resolved = {}
    for row in rows:
        if row['done_at']:
            resolved[row['task_id']] = row['done_at']
        elif row['status_change_count'] == 0 and row['created_evt_at']:
            resolved[row['task_id']] = row['created_evt_at']
    return resolved


def _resolve_bug_completion_timestamps(bug_ids):
    """
    Resolve genuine resolution/closure timestamps for currently RESOLVED/CLOSED bugs
    from BugActivity. Never fabricates dates from mutable Bug.updated_at.
    Returns dict {bug_id: datetime}.
    """
    if not bug_ids:
        return {}
    from django.db.models import Max, Min
    from bugs.models import BugActivity

    rows = BugActivity.objects.filter(bug_id__in=bug_ids).values('bug_id').annotate(
        done_at=Max(
            'created_at',
            filter=Q(
                action=BugActivity.Action.STATUS_CHANGED,
                new_value__in=['Resolved', 'Closed', 'RESOLVED', 'CLOSED']
            )
        ),
        status_change_count=Count('id', filter=Q(action=BugActivity.Action.STATUS_CHANGED)),
        created_evt_at=Min('created_at', filter=Q(action=BugActivity.Action.CREATED)),
    )
    resolved = {}
    for row in rows:
        if row['done_at']:
            resolved[row['bug_id']] = row['done_at']
        elif row['status_change_count'] == 0 and row['created_evt_at']:
            resolved[row['bug_id']] = row['created_evt_at']
    return resolved


def _resolve_review_merge_timestamps(review_ids):
    """
    Resolve genuine merge timestamps for currently MERGED CodeReviewRequest records
    from TaskComment system lifecycle events. Never fabricates dates from updated_at.
    Returns dict {code_review_id: datetime}.
    """
    if not review_ids:
        return {}
    from tasks.models import TaskComment

    comments = TaskComment.objects.filter(
        code_review_id__in=review_ids,
        comment_type=TaskComment.CommentType.SYSTEM,
        system_event_type__in=[
            TaskComment.SystemEventType.CODE_REVIEW_STATUS_CHANGED,
            TaskComment.SystemEventType.CODE_REVIEW_REQUESTED,
        ],
    ).values('code_review_id', 'system_event_type', 'metadata', 'content', 'created_at')

    merged_at_map = {}
    status_change_counts = {}
    requested_at_map = {}

    for row in comments:
        cid = row['code_review_id']
        ev_type = row['system_event_type']
        ts = row['created_at']
        if ev_type == TaskComment.SystemEventType.CODE_REVIEW_STATUS_CHANGED:
            status_change_counts[cid] = status_change_counts.get(cid, 0) + 1
            meta = row['metadata'] if isinstance(row['metadata'], dict) else {}
            new_st = str(meta.get('new_status', '')).strip().upper()
            ev_kind = str(meta.get('event', '')).strip().lower()
            content = row['content'] or ''
            is_merge_evt = (
                new_st == 'MERGED'
                or ev_kind == 'merged'
                or 'marked as Merged' in content
                or '→ Merged' in content
            )
            if is_merge_evt and (cid not in merged_at_map or ts > merged_at_map[cid]):
                merged_at_map[cid] = ts
        elif ev_type == TaskComment.SystemEventType.CODE_REVIEW_REQUESTED:
            if cid not in requested_at_map or ts < requested_at_map[cid]:
                requested_at_map[cid] = ts

    resolved = {}
    for cid in review_ids:
        if cid in merged_at_map:
            resolved[cid] = merged_at_map[cid]
        elif status_change_counts.get(cid, 0) == 0 and cid in requested_at_map:
            resolved[cid] = requested_at_map[cid]
    return resolved


def _attach_member_hierarchy_cache(workspace, members):
    """
    Precompute reporting hierarchy and active direct-report counts in O(N) Python
    from an already-fetched active memberships list, preventing N+1 queries inside
    centralized people_hover_card.html.
    """
    if not members:
        return

    by_id = {m.id: m for m in members}
    owner_member = next(
        (m for m in members if workspace.owner_id and m.user_id == workspace.owner_id),
        None
    )
    admins_by_join = sorted(
        (m for m in members if m.role == WorkspaceRole.ADMIN),
        key=lambda m: m.joined_at
    )
    managers_by_join = sorted(
        (m for m in members if m.role == WorkspaceRole.MANAGER),
        key=lambda m: m.joined_at
    )

    children_map = {m.id: [] for m in members}
    for m in members:
        eff = None
        if m.reporting_to_id and m.reporting_to_id in by_id:
            eff = by_id[m.reporting_to_id]
        elif workspace.owner_id and m.user_id == workspace.owner_id:
            eff = None
        elif owner_member and owner_member.id != m.id:
            eff = owner_member
        else:
            lead_admin = next((a for a in admins_by_join if a.id != m.id), None)
            if lead_admin:
                eff = lead_admin
            elif m.role == WorkspaceRole.CONTRIBUTOR:
                lead_mgr = next((mg for mg in managers_by_join if mg.id != m.id), None)
                if lead_mgr:
                    eff = lead_mgr

        m._effective_reporting_to_cache = eff
        if eff and eff.id in children_map and eff.id != m.id:
            children_map[eff.id].append(m)

    direct_counts = {m.id: 0 for m in members}
    for m in members:
        if m.reporting_to_id and m.reporting_to_id in direct_counts:
            direct_counts[m.reporting_to_id] += 1

    for m in members:
        m.hierarchy_reports = children_map.get(m.id, [])
        m._direct_reports_count_cache = direct_counts.get(m.id, 0)


def _build_weekly_throughput(ws_ids, x_coords, include_member_items=False):
    """
    Build timezone-aware 7-week rolling (Mon-Sun) completed deliverables telemetry
    across Completed Tasks, Resolved/Closed Bugs, and Merged Code Reviews using
    genuine recorded status-transition events (never fabricating historical dates).
    Uses stable member UUIDs ('unassigned' when None) for per-member filtering.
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

    done_tasks = list(
        Task.objects.filter(
            workspace_id__in=ws_ids,
            status=TaskStatus.DONE,
            updated_at__date__gte=seven_weeks_ago,
        ).only('id', 'assignee_id')
    )
    task_done_ts = _resolve_task_completion_timestamps([t.id for t in done_tasks])
    for ct in done_tasks:
        ts = task_done_ts.get(ct.id)
        if not ts:
            continue
        c_iso = timezone.localtime(ts).date().isoformat()
        for wb in throughput_weeks:
            if wb['start_date'] <= c_iso <= wb['end_date']:
                wb['tasks'] += 1
                wb['total'] += 1
                if include_member_items:
                    member_id = str(ct.assignee_id) if ct.assignee_id else 'unassigned'
                    wb['items'].append({'type': 'task', 'member_id': member_id})
                break

    done_bugs = list(
        Bug.objects.filter(
            workspace_id__in=ws_ids,
            status__in=[BugStatus.RESOLVED, BugStatus.CLOSED],
            updated_at__date__gte=seven_weeks_ago,
        ).only('id', 'assignee_id')
    )
    bug_done_ts = _resolve_bug_completion_timestamps([b.id for b in done_bugs])
    for cb in done_bugs:
        ts = bug_done_ts.get(cb.id)
        if not ts:
            continue
        b_iso = timezone.localtime(ts).date().isoformat()
        for wb in throughput_weeks:
            if wb['start_date'] <= b_iso <= wb['end_date']:
                wb['bugs'] += 1
                wb['total'] += 1
                if include_member_items:
                    member_id = str(cb.assignee_id) if cb.assignee_id else 'unassigned'
                    wb['items'].append({'type': 'bug', 'member_id': member_id})
                break

    merged_reviews = list(
        CodeReviewRequest.objects.filter(
            task__workspace_id__in=ws_ids,
            status=CodeReviewStatus.MERGED,
            updated_at__date__gte=seven_weeks_ago,
        ).only('id', 'reviewer_id', 'requester_id')
    )
    review_merged_ts = _resolve_review_merge_timestamps([cr.id for cr in merged_reviews])
    for cr in merged_reviews:
        ts = review_merged_ts.get(cr.id)
        if not ts:
            continue
        cr_iso = timezone.localtime(ts).date().isoformat()
        for wb in throughput_weeks:
            if wb['start_date'] <= cr_iso <= wb['end_date']:
                wb['reviews'] += 1
                wb['total'] += 1
                if include_member_items:
                    owner_uid = cr.reviewer_id or cr.requester_id
                    member_id = str(owner_uid) if owner_uid else 'unassigned'
                    wb['items'].append({'type': 'review', 'member_id': member_id})
                break

    return throughput_weeks, sum(wb['total'] for wb in throughput_weeks)


def _build_contributor_breakdown(ws_ids, limit=10, prefetched_members=None):
    """
    Aggregate per-member counts for Tasks, Bugs, and Code Reviews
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

    membership_iter = prefetched_members if prefetched_members is not None else WorkspaceMembership.objects.filter(
        workspace_id__in=ws_ids,
        status=MembershipStatus.ACTIVE
    ).select_related('user')

    users_map = {}
    for m in membership_iter:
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

    # 3. Code Reviews (aligned with CodeReviewRequest.is_open & MERGED deliverables)
    for row in CodeReviewRequest.objects.filter(task__workspace_id__in=ws_ids, requester_id__in=users_map.keys()).values('requester_id').annotate(c=Count('id')):
        users_map[row['requester_id']]['reviews_raised'] = row['c']

    for row in CodeReviewRequest.objects.filter(task__workspace_id__in=ws_ids, reviewer_id__in=users_map.keys()).values('reviewer_id').annotate(
        in_prog=Count('id', filter=~Q(status__in=[CodeReviewStatus.MERGED, CodeReviewStatus.CLOSED, CodeReviewStatus.REJECTED])),
        done=Count('id', filter=Q(status=CodeReviewStatus.MERGED))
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
    if limit is not None:
        items = items[:limit]

    n = len(items)
    if n > 0:
        svg_w = max(1030, 150 + (n * 64))
        usable_w = float(svg_w - 150)
        step = usable_w / n
        start_x = 95.0 + (step / 2.0)
        for idx, item in enumerate(items):
            item['x'] = int(round(start_x + (idx * step)))

    return items


@login_required
def master_dashboard(request):
    """
    Cross-workspace executive command center for Managers, Admins, and multi-workspace users.
    Enforces server-side eligibility, batched storage/aggregate queries, verified throughput,
    and unified multi-module activity across accessible workspaces.
    """
    from django.db.models import Case, When, Value, IntegerField
    from tasks.models import CodeReviewRequest, CodeReviewStatus
    from bugs.models import Bug, BugStatus
    from meetings.models import Meeting, MeetingStatus
    from meetings.services import get_meethub_meetings_base_queryset
    from files.services import get_workspaces_storage_bytes_map

    def format_size(size):
        size = float(size or 0)
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if size < 1024.0:
                return f"{size:.1f} {unit}" if unit != 'B' else f"{int(size)} {unit}"
            size /= 1024.0
        return f"{size:.1f} PB"

    is_platform_admin = request.user.is_superuser or getattr(request.user, 'is_admin_role', False)
    user_memberships_list = list(
        WorkspaceMembership.objects.filter(
            user=request.user,
            status=MembershipStatus.ACTIVE,
            workspace__status=WorkspaceStatus.ACTIVE,
        ).select_related('workspace')
    )
    if not _user_can_access_master_dashboard(request.user, active_memberships=user_memberships_list):
        if len(user_memberships_list) == 1:
            return redirect('workspaces:workspace_dashboard', slug=user_memberships_list[0].workspace.slug)
        return render(request, 'workspaces/no_workspaces.html')

    if is_platform_admin:
        workspaces = list(Workspace.objects.filter(status=WorkspaceStatus.ACTIVE).order_by('name'))
    else:
        workspaces = sorted(
            [m.workspace for m in user_memberships_list],
            key=lambda w: w.name.lower()
        )
    request._user_memberships = user_memberships_list
    request._user_workspaces = workspaces
    ws_ids = [ws.id for ws in workspaces]
    user_memberships = {m.workspace_id: m for m in user_memberships_list}

    member_counts = dict(
        WorkspaceMembership.objects.filter(
            workspace_id__in=ws_ids,
            status=MembershipStatus.ACTIVE
        ).values_list('workspace_id').annotate(c=Count('id'))
    ) if ws_ids else {}

    total_members = WorkspaceMembership.objects.filter(
        workspace_id__in=ws_ids,
        status=MembershipStatus.ACTIVE
    ).values('user_id').distinct().count() if ws_ids else 0

    active_tasks_qs = Task.objects.filter(workspace_id__in=ws_ids).exclude(status=TaskStatus.DONE)
    task_counts = {}
    in_sprint_tasks_count = 0
    if ws_ids:
        for row in active_tasks_qs.values('workspace_id').annotate(
            c=Count('id'),
            in_sprint=Count('id', filter=Q(sprint_ref__status=SprintStatus.ACTIVE)),
        ):
            task_counts[row['workspace_id']] = row['c'] or 0
            in_sprint_tasks_count += row['in_sprint'] or 0

    open_bug_statuses = ['OPEN', 'IN_PROGRESS', 'TRIAGED']
    resolved_bug_statuses = [BugStatus.RESOLVED, BugStatus.CLOSED]
    open_bugs_qs = Bug.objects.filter(
        workspace_id__in=ws_ids,
        status__in=open_bug_statuses
    )
    bug_counts = {}
    sev1_bugs_count = 0
    sev2_bugs_count = 0
    total_all_bugs_count = 0
    resolved_bugs_count = 0
    if ws_ids:
        for row in Bug.objects.filter(workspace_id__in=ws_ids).values('workspace_id').annotate(
            total=Count('id'),
            open_cnt=Count('id', filter=Q(status__in=open_bug_statuses)),
            resolved=Count('id', filter=Q(status__in=resolved_bug_statuses)),
            sev1=Count('id', filter=Q(status__in=open_bug_statuses, severity='SEV1')),
            sev2=Count('id', filter=Q(status__in=open_bug_statuses, severity='SEV2')),
        ):
            bug_counts[row['workspace_id']] = row['open_cnt'] or 0
            total_all_bugs_count += row['total'] or 0
            resolved_bugs_count += row['resolved'] or 0
            sev1_bugs_count += row['sev1'] or 0
            sev2_bugs_count += row['sev2'] or 0
    bug_resolution_pct = int(round((resolved_bugs_count / total_all_bugs_count) * 100)) if total_all_bugs_count > 0 else 0

    terminal_review_statuses = [CodeReviewStatus.MERGED, CodeReviewStatus.CLOSED, CodeReviewStatus.REJECTED]
    reviews_all_qs = CodeReviewRequest.objects.filter(task__workspace_id__in=ws_ids)
    pending_reviews_qs = reviews_all_qs.exclude(status__in=terminal_review_statuses)
    review_counts = {}
    total_all_reviews_count = 0
    merged_reviews_count = 0
    if ws_ids:
        for row in reviews_all_qs.values('task__workspace_id').annotate(
            total=Count('id'),
            pending=Count('id', filter=~Q(status__in=terminal_review_statuses)),
            merged=Count('id', filter=Q(status=CodeReviewStatus.MERGED)),
        ):
            review_counts[row['task__workspace_id']] = row['pending'] or 0
            total_all_reviews_count += row['total'] or 0
            merged_reviews_count += row['merged'] or 0
    review_merge_pct = int(round((merged_reviews_count / total_all_reviews_count) * 100)) if total_all_reviews_count > 0 else 0

    storage_bytes_map = get_workspaces_storage_bytes_map(ws_ids)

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
        open_bugs_qs.select_related('workspace', 'assignee', 'assignee__profile', 'reporter', 'reporter__profile')
        .annotate(s_rank=bug_sev_order)
        .order_by('s_rank', '-created_at')[:8]
    ) if ws_ids else []

    recent_reviews = list(
        pending_reviews_qs.select_related('task', 'task__workspace', 'requester', 'requester__profile', 'reviewer', 'reviewer__profile')
        .order_by('-created_at')[:8]
    ) if ws_ids else []

    hub_meetings_qs = get_meethub_meetings_base_queryset(workspace_ids=ws_ids) if ws_ids else Meeting.objects.none()

    recent_activities = _build_unified_activity_feed(
        ws_ids,
        meetings_qs=hub_meetings_qs,
        limit=8,
    ) if ws_ids else []

    if ws_ids:
        meeting_agg = hub_meetings_qs.aggregate(
            total_active=Count('id', filter=Q(status__in=[MeetingStatus.SCHEDULED, MeetingStatus.LIVE])),
            today_cnt=Count(
                'id',
                filter=(Q(status=MeetingStatus.LIVE) | Q(scheduled_start__date=today)) & ~Q(status=MeetingStatus.CANCELLED),
            ),
        )
        total_meetings = meeting_agg['total_active'] or 0
        meetings_today_count = meeting_agg['today_cnt'] or 0
    else:
        total_meetings = 0
        meetings_today_count = 0

    todays_meetings_qs = hub_meetings_qs.filter(
        Q(status=MeetingStatus.LIVE) | Q(scheduled_start__date=today)
    ).exclude(status=MeetingStatus.CANCELLED) if ws_ids else Meeting.objects.none()
    todays_meetings = list(
        todays_meetings_qs.select_related('workspace', 'host', 'host__profile')
        .order_by('-status', 'scheduled_start')[:5]
    ) if ws_ids else []

    next_meeting = hub_meetings_qs.filter(
        scheduled_start__gte=now_dt
    ).exclude(
        status__in=[MeetingStatus.CANCELLED, MeetingStatus.ENDED]
    ).select_related('workspace').order_by('scheduled_start').first() if ws_ids else None

    from core.cache_utils import attach_users_availability
    master_users = [request.user]
    for b in triage_bugs:
        master_users.extend([b.assignee, b.reporter])
    for r in recent_reviews:
        master_users.extend([r.requester, r.reviewer])
    for m in todays_meetings:
        master_users.append(m.host)
    for act in recent_activities:
        master_users.append(act.get('actor'))
    attach_users_availability(master_users)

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
        'total_all_bugs_count': total_all_bugs_count,
        'resolved_bugs_count': resolved_bugs_count,
        'bug_resolution_pct': bug_resolution_pct,
        'total_reviews': total_reviews,
        'total_all_reviews_count': total_all_reviews_count,
        'merged_reviews_count': merged_reviews_count,
        'review_merge_pct': review_merge_pct,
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
    Displays real sprint status, task/bug/review metrics, full active member roster,
    verified deliverable throughput, and honest unavailable/empty states.
    """
    import datetime
    workspace = request.workspace
    membership = request.membership

    from django.db.models import Case, When, Value, IntegerField, Count, Q
    from django.urls import reverse
    from django.utils import timezone
    from tasks.models import Task, TaskStatus, TaskPriority, Sprint, SprintStatus, TaskActivity, CodeReviewRequest, CodeReviewStatus
    from bugs.models import Bug, BugActivity, BugStatus
    from chat.models import Channel, Message as ChatMessage
    from meetings.models import MeetingStatus
    from meetings.services import get_meethub_meetings_base_queryset
    from calendars.models import EventStatus
    from files.models import FileActivity
    from files.services import get_workspace_storage_metrics

    today = timezone.localdate()
    now_dt = timezone.now()

    # 1. Complete Active Member Roster (Single SQL Query + O(N) In-Memory Hierarchy Cache)
    roster_role_order = Case(
        When(role=WorkspaceRole.ADMIN, then=Value(1)),
        When(role=WorkspaceRole.MANAGER, then=Value(2)),
        When(role=WorkspaceRole.CONTRIBUTOR, then=Value(3)),
        default=Value(4),
        output_field=IntegerField()
    )
    members = list(
        WorkspaceMembership.objects.filter(
            workspace=workspace,
            status=MembershipStatus.ACTIVE
        ).select_related(
            'workspace', 'user', 'user__profile', 'reporting_to', 'reporting_to__user'
        ).annotate(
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
        ).order_by(roster_role_order, 'user__full_name', 'user__email')
    )
    _attach_member_hierarchy_cache(workspace, members)

    total_members_count = len(members)
    admins_count = sum(1 for m in members if m.role == WorkspaceRole.ADMIN)
    managers_count = sum(1 for m in members if m.role == WorkspaceRole.MANAGER)
    contributors_count = sum(1 for m in members if m.role == WorkspaceRole.CONTRIBUTOR)
    seats_percentage = (
        min(100, int(round((total_members_count / workspace.max_seats) * 100)))
        if workspace.max_seats and workspace.max_seats > 0 else 0
    )

    # 2. Tasks & Priority Stream (Single Aggregate + Top-6 Active Priority Slice)
    task_agg = workspace.tasks.aggregate(
        total=Count('id'),
        active=Count('id', filter=~Q(status=TaskStatus.DONE)),
        completed=Count('id', filter=Q(status=TaskStatus.DONE)),
    )
    total_tasks_count = task_agg['total'] or 0
    active_tasks_count = task_agg['active'] or 0
    completed_tasks_count = task_agg['completed'] or 0

    task_priority_order = Case(
        When(priority=TaskPriority.URGENT, then=Value(1)),
        When(priority=TaskPriority.HIGH, then=Value(2)),
        When(priority=TaskPriority.MEDIUM, then=Value(3)),
        When(priority=TaskPriority.LOW, then=Value(4)),
        default=Value(5),
        output_field=IntegerField()
    )
    priority_tasks = list(
        workspace.tasks.exclude(status=TaskStatus.DONE)
        .select_related('assignee', 'assignee__profile', 'reporter', 'reporter__profile')
        .annotate(p_rank=task_priority_order)
        .order_by('p_rank', '-created_at')[:6]
    )

    # 3. Bugs & Triage Stream (Single Aggregate + Top-6 Severity Slice)
    open_bug_statuses = ['OPEN', 'IN_PROGRESS', 'TRIAGED']
    resolved_bug_statuses = [BugStatus.RESOLVED, BugStatus.CLOSED]
    bug_agg = workspace.bugs.aggregate(
        total=Count('id'),
        open_cnt=Count('id', filter=Q(status__in=open_bug_statuses)),
        resolved_cnt=Count('id', filter=Q(status__in=resolved_bug_statuses)),
        high_sev_open=Count('id', filter=Q(status__in=open_bug_statuses, severity__in=['SEV1', 'SEV2'])),
    )
    total_bugs_count = bug_agg['total'] or 0
    open_bugs_count = bug_agg['open_cnt'] or 0
    resolved_bugs_count = bug_agg['resolved_cnt'] or 0
    high_severity_bugs_count = bug_agg['high_sev_open'] or 0
    bug_resolution_pct = int(round((resolved_bugs_count / total_bugs_count) * 100)) if total_bugs_count > 0 else 0

    bug_sev_order = Case(
        When(severity='SEV1', then=Value(1)),
        When(severity='SEV2', then=Value(2)),
        When(severity='SEV3', then=Value(3)),
        When(severity='SEV4', then=Value(4)),
        default=Value(5),
        output_field=IntegerField()
    )
    triage_bugs = list(
        workspace.bugs.filter(status__in=open_bug_statuses)
        .select_related('assignee', 'assignee__profile', 'reporter', 'reporter__profile')
        .annotate(s_rank=bug_sev_order)
        .order_by('s_rank', '-created_at')[:6]
    )

    # 3.5 Code Reviews (Aligned with CodeReviewRequest.is_open — Single Aggregate + Pending Tab Slice)
    terminal_review_statuses = [CodeReviewStatus.MERGED, CodeReviewStatus.CLOSED, CodeReviewStatus.REJECTED]
    reviews_base_qs = CodeReviewRequest.objects.filter(task__workspace=workspace)
    review_agg = reviews_base_qs.aggregate(
        total=Count('id'),
        pending=Count('id', filter=~Q(status__in=terminal_review_statuses)),
        merged=Count('id', filter=Q(status=CodeReviewStatus.MERGED)),
        approved_open=Count('id', filter=Q(status=CodeReviewStatus.APPROVED)),
    )
    total_reviews_count = review_agg['total'] or 0
    pending_reviews_count = review_agg['pending'] or 0
    merged_reviews_count = review_agg['merged'] or 0
    approved_reviews_count = review_agg['approved_open'] or 0
    review_merge_pct = int(round((merged_reviews_count / total_reviews_count) * 100)) if total_reviews_count > 0 else 0

    pending_reviews = list(
        reviews_base_qs.exclude(status__in=terminal_review_statuses)
        .select_related('task', 'requester', 'requester__profile', 'reviewer', 'reviewer__profile')
        .order_by('-created_at')[:6]
    )

    total_active_work_items = active_tasks_count + open_bugs_count + pending_reviews_count
    tasks_ratio_pct = int((active_tasks_count / total_active_work_items) * 100) if total_active_work_items > 0 else 0
    bugs_ratio_pct = int((open_bugs_count / total_active_work_items) * 100) if total_active_work_items > 0 else 0
    reviews_ratio_pct = max(0, 100 - tasks_ratio_pct - bugs_ratio_pct) if total_active_work_items > 0 else 0

    # Work Stream Ratios & Donut Dash Telemetry (r=42, circumference=263.9)
    donut_circumference = 263.9
    donut_tasks_dash = round((tasks_ratio_pct / 100.0) * donut_circumference, 1) if tasks_ratio_pct > 0 else 0.0
    donut_bugs_dash = round((bugs_ratio_pct / 100.0) * donut_circumference, 1) if bugs_ratio_pct > 0 else 0.0
    donut_reviews_dash = round((reviews_ratio_pct / 100.0) * donut_circumference, 1) if reviews_ratio_pct > 0 else 0.0
    donut_bugs_offset = -donut_tasks_dash
    donut_reviews_offset = -(donut_tasks_dash + donut_bugs_dash)

    # 3.6 Weekly Throughput & Complete Per-Member Breakdown Telemetry (No Fixed Seat Cap)
    throughput_weeks, throughput_total_output = _build_weekly_throughput(
        [workspace.id],
        [80, 225, 370, 515, 660, 805, 950],
        include_member_items=True
    )
    contributor_stats = _build_contributor_breakdown(
        [workspace.id],
        limit=None,
        prefetched_members=members
    )
    contributor_svg_width = max(1030, 150 + (len(contributor_stats) * 64))

    # 3.7 Active Sprint & Verified Burndown Telemetry (Zero Synthetic Midpoints or Fake Scope)
    active_sprint = Sprint.objects.filter(workspace=workspace, status=SprintStatus.ACTIVE).first()
    sprint_breakdown = None
    sprint_progress_pct = 0
    sprint_open_count = 0
    total_sprint_scope = 0
    done_count = 0
    remaining_count = 0
    burndown_mode = 'no_sprint'
    burndown_points = []
    burndown_path_d = ''
    burndown_area_d = ''
    burndown_ticks = []
    burndown_target_point = None
    y_today = 150.0
    x_today = 65
    sprint_velocity_label = 'Unavailable'
    sprint_pace_label = 'No Active Sprint'
    sprint_pace_tone = 'slate'

    if active_sprint:
        sprint_tasks = list(
            Task.objects.filter(sprint_ref=active_sprint).only('id', 'status', 'created_at')
        )
        total_sprint_scope = len(sprint_tasks)
        todo_cnt = sum(1 for t in sprint_tasks if t.status == TaskStatus.TODO)
        in_prog_cnt = sum(1 for t in sprint_tasks if t.status == TaskStatus.IN_PROGRESS)
        cr_cnt = sum(1 for t in sprint_tasks if t.status == TaskStatus.CODE_REVIEW)
        test_cnt = sum(1 for t in sprint_tasks if t.status == TaskStatus.TESTING)
        done_count = sum(1 for t in sprint_tasks if t.status == TaskStatus.DONE)
        remaining_count = max(0, total_sprint_scope - done_count)
        sprint_open_count = remaining_count
        sprint_progress_pct = int(round((done_count / total_sprint_scope) * 100)) if total_sprint_scope > 0 else 0

        sprint_breakdown = {
            'todo': todo_cnt,
            'in_progress': in_prog_cnt,
            'code_review': cr_cnt,
            'testing': test_cnt,
            'done': done_count,
            'open': sprint_open_count,
            'total': total_sprint_scope,
        }

        sprint_start = active_sprint.start_date or timezone.localtime(active_sprint.created_at).date()
        sprint_end = active_sprint.end_date
        elapsed_days = max(1, (max(today, sprint_start) - sprint_start).days + 1)
        velocity_val = round(done_count / elapsed_days, 2)
        sprint_velocity_label = f"{velocity_val} items/day"

        if total_sprint_scope == 0:
            burndown_mode = 'empty_sprint'
            sprint_pace_label = 'No Sprint Scope'
            sprint_pace_tone = 'slate'
        else:
            if done_count == total_sprint_scope:
                sprint_pace_label = 'Sprint Scope Completed'
                sprint_pace_tone = 'emerald'
            elif sprint_end:
                if today > sprint_end:
                    sprint_pace_label = 'Past Target Close Date'
                    sprint_pace_tone = 'rose'
                else:
                    span_days = max(1, (sprint_end - sprint_start).days)
                    elapsed_ratio = max(0.0, min(1.0, (today - sprint_start).days / float(span_days)))
                    done_ratio = done_count / float(total_sprint_scope)
                    if done_ratio + 0.10 >= elapsed_ratio:
                        sprint_pace_label = 'On Target Pace'
                        sprint_pace_tone = 'emerald'
                    else:
                        sprint_pace_label = 'Behind Target Pace'
                        sprint_pace_tone = 'amber'
            else:
                sprint_pace_label = 'No Target End Date'
                sprint_pace_tone = 'slate'

            done_sprint_ids = [t.id for t in sprint_tasks if t.status == TaskStatus.DONE]
            verified_done_ts = _resolve_task_completion_timestamps(done_sprint_ids)
            verified_done_dates = {
                tid: timezone.localtime(ts).date()
                for tid, ts in verified_done_ts.items()
            }

            if len(verified_done_dates) < len(done_sprint_ids):
                # Do not fabricate historical completion dates for unlogged DONE tasks
                burndown_mode = 'snapshot_only'
            else:
                burndown_mode = 'verified_curve'
                chart_start = sprint_start
                if verified_done_dates:
                    chart_start = min(chart_start, min(verified_done_dates.values()))
                effective_today = max(chart_start, today)
                horizon_end = max(effective_today, sprint_end) if sprint_end else effective_today
                total_horizon_days = (horizon_end - chart_start).days

                def val_to_y(v):
                    pct = max(0.0, min(1.0, float(v) / float(total_sprint_scope)))
                    return round(150.0 - (pct * 125.0), 1)

                def date_to_x(d):
                    if total_horizon_days <= 0:
                        return 65
                    ratio = max(0.0, min(1.0, (d - chart_start).days / float(total_horizon_days)))
                    return int(round(65 + (ratio * 640.0)))

                elapsed_span = (effective_today - chart_start).days
                if elapsed_span == 0:
                    checkpoint_dates = [chart_start]
                elif elapsed_span <= 4:
                    checkpoint_dates = [
                        chart_start + datetime.timedelta(days=offset)
                        for offset in range(elapsed_span + 1)
                    ]
                else:
                    num_Intervals = 4
                    checkpoint_dates = []
                    for step_idx in range(num_Intervals + 1):
                        d_cand = chart_start + datetime.timedelta(
                            days=int(round((elapsed_span * step_idx) / float(num_Intervals)))
                        )
                        if not checkpoint_dates or d_cand > checkpoint_dates[-1]:
                            checkpoint_dates.append(d_cand)
                    if checkpoint_dates[-1] != effective_today:
                        checkpoint_dates[-1] = effective_today

                for idx, cp_date in enumerate(checkpoint_dates):
                    burned_by_cp = sum(1 for dt in verified_done_dates.values() if dt <= cp_date)
                    rem_by_cp = max(0, total_sprint_scope - burned_by_cp)
                    pt_x = 65 if (len(checkpoint_dates) == 1 and not (sprint_end and sprint_end > effective_today)) else date_to_x(cp_date)
                    if len(checkpoint_dates) == 1 and not (sprint_end and sprint_end > effective_today):
                        pt_x = 385
                    pt_y = val_to_y(rem_by_cp)
                    is_today_cp = (cp_date == today)
                    short_lbl = 'Today' if is_today_cp and idx > 0 else cp_date.strftime('%b %d')
                    full_lbl = f"Today ({cp_date.strftime('%b %d')})" if is_today_cp else cp_date.strftime('%b %d, %Y')
                    burndown_points.append({
                        'date': full_lbl,
                        'short_date': short_lbl,
                        'x': pt_x,
                        'y': pt_y,
                        'actual': rem_by_cp,
                        'burned': burned_by_cp,
                        'is_target': False,
                        'status': f"{rem_by_cp} remaining · {burned_by_cp} done",
                    })

                x_today = burndown_points[-1]['x']
                y_today = burndown_points[-1]['y']

                if len(burndown_points) >= 2:
                    segments = [f"M {burndown_points[0]['x']} {burndown_points[0]['y']}"]
                    for pt in burndown_points[1:]:
                        segments.append(f"L {pt['x']} {pt['y']}")
                    burndown_path_d = ' '.join(segments)
                    burndown_area_d = (
                        f"{burndown_path_d} "
                        f"L {burndown_points[-1]['x']} 150 "
                        f"L {burndown_points[0]['x']} 150 Z"
                    )

                if sprint_end and sprint_end > effective_today:
                    burndown_target_point = {
                        'date': f"Target Close ({sprint_end.strftime('%b %d, %Y')})",
                        'short_date': f"Target ({sprint_end.strftime('%b %d')})",
                        'x': 705,
                        'y': 150.0,
                        'actual': 0,
                        'burned': total_sprint_scope,
                        'is_target': True,
                        'status': 'Target Horizon (0 remaining)',
                    }

                tick_values = sorted(
                    {
                        total_sprint_scope,
                        int(round(total_sprint_scope * 0.75)),
                        int(round(total_sprint_scope * 0.5)),
                        int(round(total_sprint_scope * 0.25)),
                        0,
                    },
                    reverse=True
                )
                burndown_ticks = [
                    {
                        'val': tv,
                        'y': val_to_y(tv),
                        'label': f"{tv} items" if tv == total_sprint_scope else str(tv),
                    }
                    for tv in tick_values
                ]

    # 4. Meetings & Today's Schedule (strictly Scheduled & Instant Meet Hub conferences)
    ws_hub_meetings = get_meethub_meetings_base_queryset(workspace=workspace)
    ws_meeting_agg = ws_hub_meetings.aggregate(
        today_cnt=Count('id', filter=Q(scheduled_start__date=today) & ~Q(status=MeetingStatus.CANCELLED)),
        upcoming_cnt=Count('id', filter=Q(status__in=[MeetingStatus.SCHEDULED, MeetingStatus.LIVE])),
    )
    meetings_today_count = ws_meeting_agg['today_cnt'] or 0
    upcoming_meetings_count = ws_meeting_agg['upcoming_cnt'] or 0

    next_meeting = ws_hub_meetings.filter(
        scheduled_start__gte=now_dt
    ).exclude(status__in=[MeetingStatus.CANCELLED, MeetingStatus.ENDED]).order_by('scheduled_start').first()

    # 5. Upcoming Deadlines & Calendar Events
    upcoming_events = list(
        workspace.calendar_events.filter(
            start_at__gte=now_dt
        ).exclude(status=EventStatus.CANCELLED).order_by('start_at')[:5]
    )

    # 6. Authorized Workspace Chat Channel Activity (Zero DM / Private Message Exposure)
    is_ws_privileged = (
        request.user.is_superuser
        or getattr(request.user, 'is_admin_role', False)
        or membership.is_admin
        or membership.is_manager
    )
    accessible_channels_qs = Channel.objects.filter(workspace=workspace)
    if not is_ws_privileged:
        accessible_channels_qs = accessible_channels_qs.filter(
            Q(is_private=False) | Q(memberships__user=request.user)
        ).distinct()
    accessible_channels_count = accessible_channels_qs.count()
    recent_channel_messages = list(
        ChatMessage.objects.filter(
            workspace=workspace,
            channel__in=accessible_channels_qs,
            conversation__isnull=True,
            is_deleted=False,
        ).select_related('channel', 'sender', 'sender__profile')
        .prefetch_related('attachments')
        .order_by('-created_at')[:4]
    )
    channel_member_lookup = {}
    for m in members:
        u = m.user
        display_name = (u.full_name or u.get_full_name() or '').strip()
        if not display_name:
            continue
        channel_member_lookup[f"id:{u.id}"] = display_name
        if getattr(u, 'contributor_id', ''):
            channel_member_lookup[f"cid:{u.contributor_id.upper()}"] = display_name
        if u.email:
            channel_member_lookup[f"email:{u.email.strip().lower()}"] = display_name

    # 7. Unified Authorized Multi-Module Team Activity Stream (Ordered by Timestamp)
    recent_workspace_activities = _build_unified_activity_feed(
        [workspace.id],
        meetings_qs=ws_hub_meetings,
        limit=8,
    )

    # Batch-resolve all User presence statuses (1 Redis MGET + <=2 SQL queries total, zero hover-card N+1s)
    from core.cache_utils import attach_users_availability
    dashboard_users = [request.user] + [m.user for m in members]
    for t in priority_tasks:
        dashboard_users.extend([t.assignee, t.reporter])
    for b in triage_bugs:
        dashboard_users.extend([b.assignee, b.reporter])
    for r in pending_reviews:
        dashboard_users.extend([r.requester, r.reviewer])
    for msg in recent_channel_messages:
        dashboard_users.append(msg.sender)
    for act in recent_workspace_activities:
        dashboard_users.append(act.get('actor'))
    attach_users_availability(dashboard_users)

    # 8. Client-Side Work-Stream Filter Metadata (for Priority / Status / Member Row Filtering)
    work_filter_meta = {
        'tasks': [
            {
                'priority': (t.priority or 'medium').lower(),
                'status': t.status,
                'assignee_id': str(t.assignee_id) if t.assignee_id else 'unassigned',
            }
            for t in priority_tasks
        ],
        'bugs': [
            {
                'priority': 'urgent' if b.priority == 'CRITICAL' else (b.priority or 'medium').lower(),
                'status': b.status,
                'assignee_id': str(b.assignee_id) if b.assignee_id else 'unassigned',
            }
            for b in triage_bugs
        ],
        'reviews': [
            {
                'priority': (r.priority or 'medium').lower(),
                'status': r.status,
                'reviewer_id': str(r.reviewer_id) if r.reviewer_id else 'unassigned',
                'requester_id': str(r.requester_id) if r.requester_id else 'unassigned',
            }
            for r in pending_reviews
        ],
    }

    # 9. Storage & Workspace Metadata (display-cached & reused cleanly by workspace_context)
    ws_storage = get_workspace_storage_metrics(
        workspace,
        user=None,
        use_cache=True,
        include_shared_count=False,
    )
    metrics_map = getattr(request, '_workspace_storage_metrics', None)
    if metrics_map is None:
        metrics_map = {}
        request._workspace_storage_metrics = metrics_map
    metrics_map[workspace.id] = ws_storage
    total_files_count = ws_storage['total_files']
    storage_used_display = ws_storage['formatted_used']
    storage_percent = int(round(ws_storage['percentage']))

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
        'seats_percentage': seats_percentage,
        'total_tasks_count': total_tasks_count,
        'active_tasks_count': active_tasks_count,
        'completed_tasks_count': completed_tasks_count,
        'priority_tasks': priority_tasks,
        'total_bugs_count': total_bugs_count,
        'open_bugs_count': open_bugs_count,
        'resolved_bugs_count': resolved_bugs_count,
        'high_severity_bugs_count': high_severity_bugs_count,
        'bug_resolution_pct': bug_resolution_pct,
        'triage_bugs': triage_bugs,
        'total_reviews_count': total_reviews_count,
        'pending_reviews_count': pending_reviews_count,
        'merged_reviews_count': merged_reviews_count,
        'approved_reviews_count': approved_reviews_count,
        'review_merge_pct': review_merge_pct,
        'pending_reviews': pending_reviews,
        'recent_reviews': pending_reviews,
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
        'throughput_total_output': throughput_total_output,
        'contributor_stats': contributor_stats,
        'contributor_svg_width': contributor_svg_width,
        'meetings_today_count': meetings_today_count,
        'upcoming_meetings_count': upcoming_meetings_count,
        'next_meeting': next_meeting,
        'upcoming_events': upcoming_events,
        'active_sprint': active_sprint,
        'sprint_breakdown': sprint_breakdown,
        'sprint_progress_pct': sprint_progress_pct,
        'sprint_open_count': sprint_open_count,
        'sprint_velocity_label': sprint_velocity_label,
        'sprint_pace_label': sprint_pace_label,
        'sprint_pace_tone': sprint_pace_tone,
        'accessible_channels_count': accessible_channels_count,
        'recent_channel_messages': recent_channel_messages,
        'channel_member_lookup': channel_member_lookup,
        'recent_workspace_activities': recent_workspace_activities,
        'work_filter_meta': work_filter_meta,
        'storage_used_display': storage_used_display,
        'storage_percent': storage_percent,
        'total_files_count': total_files_count,
        'burndown_mode': burndown_mode,
        'burndown_points': burndown_points,
        'burndown_target_point': burndown_target_point,
        'burndown_path_d': burndown_path_d,
        'burndown_area_d': burndown_area_d,
        'burndown_ticks': burndown_ticks,
        'burndown_total_scope': total_sprint_scope,
        'burndown_remaining': remaining_count,
        'burndown_done': done_count,
        'burndown_today_x': x_today,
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

    members = list(
        WorkspaceMembership.objects.filter(
            workspace=workspace,
            status=MembershipStatus.ACTIVE
        ).select_related(
            'workspace', 'user', 'user__profile', 'reporting_to', 'reporting_to__user', 'reporting_to__user__profile'
        ).order_by('-role', 'joined_at')
    )
    _attach_member_hierarchy_cache(workspace, members)

    # Build hierarchy tree for visual organization chart using precomputed O(N) cache
    children_map = {str(m.id): [] for m in members}
    root_members = []
    member_dict = {str(m.id): m for m in members}

    for m in members:
        mgr = m._effective_reporting_to_cache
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
        invitations = list(
            WorkspaceInvitation.objects.filter(
                workspace=workspace,
                status=InvitationStatus.PENDING,
                expires_at__gt=timezone.now()
            ).select_related('invited_by', 'invited_by__profile')
        )
        access_requests = list(
            WorkspaceAccessRequest.objects.filter(
                workspace=workspace,
                status=AccessRequestStatus.PENDING
            ).select_related('user', 'user__profile')
        )

    # Batch-resolve presence statuses across members, inviters, and requesters (prevents hover-card N+1)
    from core.cache_utils import attach_users_availability
    team_users = [request.user] + [m.user for m in members]
    team_users.extend(inv.invited_by for inv in invitations if inv.invited_by_id)
    team_users.extend(ar.user for ar in access_requests if ar.user_id)
    attach_users_availability(team_users)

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

    can_assign_admin = (
        membership.is_admin or
        request.user.is_superuser or
        getattr(request.user, 'is_admin_role', False)
    )
    can_add = can_assign_admin or membership.is_manager
    if not can_add:
        raise PermissionDenied("Only Workspace Admins and Managers can add members.")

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

    if role == WorkspaceRole.ADMIN and not can_assign_admin:
        raise PermissionDenied("Workspace Managers cannot assign the Admin role.")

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

    from django.core.exceptions import ValidationError
    from .models import activate_workspace_membership
    try:
        _, _, already_active = activate_workspace_membership(
            workspace=workspace,
            user=target_user,
            role=role,
            update_existing_role=True,
        )
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages) if hasattr(exc, 'messages') else str(exc))
        return redirect('workspaces:team', slug=slug)

    if already_active:
        messages.warning(
            request,
            f"User '{target_user.full_name or target_user.email}' is already an active member of {workspace.name}."
        )
        return redirect('workspaces:team', slug=slug)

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
    Remove a member from the workspace atomically while preserving historical contributions
    (tasks, bugs, comments, files, time entries, messages).
    Guarded against removing the sole active administrator.
    """
    workspace = request.workspace

    if request.method == 'POST':
        from django.db import transaction
        from .models import TemporaryAccessGrant
        from admin_panel.services import AuditLogService
        from core.cache_utils import get_client_ip

        with transaction.atomic():
            Workspace.objects.select_for_update().get(pk=workspace.pk)
            member = get_object_or_404(WorkspaceMembership.objects.select_related('user'), id=member_id, workspace=workspace)

            if member.is_admin and member.status == MembershipStatus.ACTIVE:
                admin_count = WorkspaceMembership.objects.filter(
                    workspace=workspace,
                    role=WorkspaceRole.ADMIN,
                    status=MembershipStatus.ACTIVE
                ).count()
                if admin_count <= 1:
                    messages.error(request, "Cannot remove the only active administrator of this workspace.")
                    return redirect('workspaces:team', slug=slug)

            target_user = member.user
            member_name = target_user.full_name or target_user.email
            member_role = member.role
            TemporaryAccessGrant.objects.filter(
                workspace=workspace,
                user=target_user,
                is_revoked=False,
            ).update(is_revoked=True)
            member.delete()

            AuditLogService.log(
                action='WORKSPACE_MEMBERSHIP_REVOKED',
                actor=request.user,
                target_type='User',
                target_id=str(target_user.id),
                target_repr=f"{member_name} ({target_user.email})",
                workspace=workspace,
                ip_address=get_client_ip(request),
                metadata={
                    'workspace_slug': workspace.slug,
                    'previous_role': member_role,
                    'historical_contributions_preserved': True,
                }
            )
        messages.success(
            request,
            f"Removed {member_name} from the workspace. Historical tasks, bugs, files, and discussions remain preserved."
        )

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

        # 3. Validation: Validate choices & external evidence URL
        if action not in AccessRequestAction.values:
            action = AccessRequestAction.TASK_CREATE
        if urgency not in AccessRequestUrgency.values:
            urgency = AccessRequestUrgency.NORMAL
        if requested_duration not in AccessDurationChoice.values:
            requested_duration = AccessDurationChoice.ONE_HOUR

        if evidence_url:
            from core.utils import validate_external_url
            is_valid_url, cleaned_evidence_url, url_err = validate_external_url(
                evidence_url, allowed_schemes=('http', 'https')
            )
            if not is_valid_url:
                err_msg = url_err or "Evidence URL must use a valid http:// or https:// web address."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': err_msg}, status=400)
                messages.error(request, err_msg)
                return safe_redirect(request, request.META.get('HTTP_REFERER'), fallback='workspaces:dashboard')
            evidence_url = cleaned_evidence_url

        # The requested target is an exact permission scope, not display text.
        # Reject overlong identifiers instead of silently collapsing distinct targets.
        target_max_length = GlobalAccessRequest._meta.get_field('target_resource_id').max_length
        if len(target_resource_id) > target_max_length:
            err_msg = f"Target resource identifier exceeds {target_max_length} characters."
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': err_msg}, status=400)
            messages.error(request, err_msg)
            return safe_redirect(request, request.META.get('HTTP_REFERER'), fallback='workspaces:dashboard')

        # 4. Validate optional evidence before accepting a request; do not upload
        # until the duplicate/rate checks have passed under the requester lock.
        from files.services import (
            PrivateStorageUploadError,
            cleanup_orphaned_access_request_evidence,
            store_access_request_evidence,
            validate_access_request_evidence,
        )
        uploaded_file = request.FILES.get('evidence_file')
        if uploaded_file is not None:
            is_valid_ev, _ev_ext, _ev_mime, ev_err = validate_access_request_evidence(uploaded_file)
            if not is_valid_ev:
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': ev_err}, status=400)
                messages.error(request, ev_err)
                return safe_redirect(request, request.META.get('HTTP_REFERER'), fallback='workspaces:dashboard')

        # 5. Concurrency-safe duplicate pending check + per-user rate limits + persistence
        from datetime import timedelta
        from django.core.exceptions import ValidationError as DjangoValidationError
        from django.db import connection, transaction
        now_ts = timezone.now()
        per_hour_limit = max(1, int(getattr(settings, 'ACCESS_REQUEST_RATE_LIMIT_PER_HOUR', 5)))
        per_day_limit = max(1, int(getattr(settings, 'ACCESS_REQUEST_RATE_LIMIT_PER_DAY', 10)))
        upload_state = {'object_path': '', 'cleanup_reason': 'Orphaned access-request evidence cleanup after DB failure'}

        def _check_and_create_request():
            with transaction.atomic():
                if connection.vendor == 'postgresql':
                    with connection.cursor() as cur:
                        cur.execute(
                            'SELECT pg_advisory_xact_lock(hashtext(%s))',
                            [f'access_request:{request.user.id}'],
                        )
                dup_exists = GlobalAccessRequest.objects.filter(
                    user=request.user,
                    workspace=workspace,
                    action=action,
                    target_resource_id=target_resource_id,
                    status=AccessRequestStatus.PENDING,
                ).exists()
                if dup_exists:
                    return None, 'duplicate', "You already have a pending access request for this action and scope. Please wait for administrator review."

                hour_count = GlobalAccessRequest.objects.filter(
                    user=request.user,
                    created_at__gte=now_ts - timedelta(hours=1),
                ).count()
                if hour_count >= per_hour_limit:
                    return None, 'rate_limited', f"Rate limit reached ({per_hour_limit} access requests per hour). Please wait before submitting another request."

                day_count = GlobalAccessRequest.objects.filter(
                    user=request.user,
                    created_at__gte=now_ts - timedelta(days=1),
                ).count()
                if day_count >= per_day_limit:
                    return None, 'rate_limited', f"Daily limit reached ({per_day_limit} access requests per 24 hours). Please try again tomorrow."

                evidence_file_ref = ''
                if uploaded_file is not None:
                    try:
                        evidence_file_ref, uploaded_obj_path = store_access_request_evidence(uploaded_file, request.user.id)
                        upload_state['object_path'] = uploaded_obj_path
                    except DjangoValidationError:
                        return None, 'invalid_evidence', "Uploaded evidence file failed security validation. Allowed formats: PNG, JPG, WEBP, GIF (max 5 MB)."
                    except PrivateStorageUploadError as exc:
                        if getattr(exc, 'ambiguous', False) and getattr(exc, 'storage_path', ''):
                            upload_state['object_path'] = exc.storage_path
                            upload_state['cleanup_reason'] = 'Ambiguous evidence upload failure — verifying cleanup'
                        return None, 'storage_unavailable', "Evidence storage is temporarily unavailable. Your access request was not submitted."

                req_obj = GlobalAccessRequest.objects.create(
                    user=request.user,
                    workspace=workspace,
                    action=action,
                    target_resource_id=target_resource_id,
                    reason=reason,
                    goal_description=goal_description,
                    urgency=urgency,
                    evidence_url=evidence_url[:1024],
                    evidence_file=evidence_file_ref[:1024],
                    requested_duration=requested_duration,
                    status=AccessRequestStatus.PENDING,
                )
                return req_obj, 'ok', ''

        try:
            if connection.vendor == 'postgresql':
                access_req, req_state, req_err = _check_and_create_request()
            else:
                with _ACCESS_REQUEST_LOCK:
                    access_req, req_state, req_err = _check_and_create_request()
        except Exception:
            if upload_state['object_path']:
                cleanup_orphaned_access_request_evidence(
                    upload_state['object_path'],
                    workspace=workspace,
                    reason=upload_state['cleanup_reason'],
                )
            raise

        if req_state != 'ok':
            if req_state == 'storage_unavailable' and upload_state['object_path']:
                cleanup_orphaned_access_request_evidence(
                    upload_state['object_path'],
                    workspace=workspace,
                    reason=upload_state['cleanup_reason'],
                )
            if req_state == 'duplicate':
                http_status = 409
            elif req_state == 'rate_limited':
                http_status = 429
            elif req_state == 'invalid_evidence':
                http_status = 400
            else:
                http_status = 503
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': req_err}, status=http_status)
            if req_state == 'duplicate':
                messages.warning(request, req_err)
            else:
                messages.error(request, req_err)
            return safe_redirect(request, request.META.get('HTTP_REFERER'), fallback='workspaces:dashboard')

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

            # Actionable approver alerts target only active Platform Admins / superusers
            # matching `@platform_admin_required` on `admin_panel:workspace_requests`.
            admin_users = list(
                User.objects.filter(
                    Q(role=UserRole.ADMIN) | Q(is_superuser=True),
                    is_active=True,
                ).exclude(id=request.user.id).distinct()
            )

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
        except Exception as exc:
            logger.warning("Failed creating access-request in-app notifications (%s)", type(exc).__name__)
            admin_users = list(
                User.objects.filter(
                    Q(role=UserRole.ADMIN) | Q(is_superuser=True),
                    is_active=True,
                ).exclude(id=request.user.id).distinct()
            )

        # 7b. Centralized Email Acknowledgement & Approver Review Alerts (after commit)
        from django.db import transaction
        approver_ids = [u.id for u in admin_users]
        def _send_access_req_emails(req=access_req, ids=approver_ids):
            try:
                from notifications.email_service import notify_access_request_submitted
                fresh_approvers = list(
                    User.objects.filter(
                        Q(role=UserRole.ADMIN) | Q(is_superuser=True),
                        id__in=ids,
                        is_active=True,
                    ).distinct()
                )
                notify_access_request_submitted(req, fresh_approvers)
            except Exception as exc:
                logger.warning("Failed sending access-request emails (%s)", type(exc).__name__)
        transaction.on_commit(_send_access_req_emails)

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


def access_request_evidence_view(request, request_id):
    """
    Authorized retrieval endpoint for access-request evidence attachments (H4).
    - Requires authentication (401 JSON for AJAX, login redirect for browsers).
    - Strictly permits only active Platform Admins (or superusers) and the requester.
      Workspace-only admins and unrelated users receive HTTP 403.
    - Private-bucket objects return short-lived signed URLs (60s TTL).
    - Legacy local evidence files are streamed safely as attachments with nosniff
      instead of redirecting to the blocked /media/evidence/ route.
    """
    from django.http import HttpResponse, HttpResponseRedirect
    from admin_panel.permissions import is_platform_admin
    from files.services import (
        LEGACY_EVIDENCE_SAFE_MIMES,
        SupabaseStorageService,
        parse_access_request_evidence_ref,
        sanitize_filename,
    )

    accept = request.headers.get('accept', '')
    is_ajax = (
        request.headers.get('x-requested-with') == 'XMLHttpRequest'
        or ('application/json' in accept and 'text/html' not in accept)
    )

    if not request.user.is_authenticated:
        if is_ajax:
            return JsonResponse({'status': 'error', 'message': 'Authentication required.'}, status=401)
        return redirect_to_login_with_next(request)

    access_req = get_object_or_404(
        GlobalAccessRequest.objects.select_related('user', 'workspace'),
        id=request_id,
    )

    is_authorized = (
        access_req.user_id == request.user.id
        or is_platform_admin(request.user)
    )
    if not is_authorized:
        msg = "You do not have permission to view this access request evidence."
        if is_ajax:
            return JsonResponse({'status': 'error', 'message': msg}, status=403)
        raise PermissionDenied(msg)

    kind, object_path = parse_access_request_evidence_ref(access_req.evidence_file)
    if kind == 'invalid':
        msg = "Evidence file not found."
        if is_ajax:
            return JsonResponse({'status': 'error', 'message': msg}, status=404)
        return HttpResponse(msg, status=404, content_type='text/plain')

    safe_download_name = sanitize_filename(os.path.basename(object_path))

    if kind == 'private':
        ttl = 60
        signed_url = SupabaseStorageService.create_signed_url(
            object_path,
            expires_in=ttl,
            bucket=SupabaseStorageService.get_private_bucket(),
            download_name=safe_download_name,
        )
        if not signed_url:
            msg = "Evidence storage is temporarily unavailable. Please try again later."
            if is_ajax:
                resp = JsonResponse({'status': 'error', 'message': msg}, status=503)
            else:
                resp = HttpResponse(msg, status=503, content_type='text/plain')
            resp['Cache-Control'] = 'no-store, private'
            return resp

        if is_ajax:
            resp = JsonResponse({'status': 'ok', 'url': signed_url, 'expires_in': ttl})
        else:
            resp = HttpResponseRedirect(signed_url)
        resp['Cache-Control'] = 'no-store, private'
        resp['X-Content-Type-Options'] = 'nosniff'
        return resp

    # Legacy compatibility: read strictly from local default_storage and always force download
    try:
        if not default_storage.exists(object_path):
            msg = "Legacy evidence file is not available."
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': msg}, status=404)
            return HttpResponse(msg, status=404, content_type='text/plain')
        with default_storage.open(object_path, 'rb') as fh:
            payload = fh.read()
    except Exception:
        msg = "Unable to retrieve legacy evidence file."
        if is_ajax:
            return JsonResponse({'status': 'error', 'message': msg}, status=503)
        return HttpResponse(msg, status=503, content_type='text/plain')

    ext = os.path.splitext(safe_download_name)[1].lstrip('.').lower()
    mime_type = LEGACY_EVIDENCE_SAFE_MIMES.get(ext, 'application/octet-stream')
    resp = HttpResponse(payload, content_type=mime_type)
    resp['Content-Disposition'] = f'attachment; filename="{safe_download_name}"'
    resp['X-Content-Type-Options'] = 'nosniff'
    resp['Cache-Control'] = 'no-store, private'
    return resp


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
            if parsed.scheme in ('http', 'https') and is_domain_match(parsed.hostname, ('github.com',)):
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

