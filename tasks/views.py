import logging
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.urls import reverse
from django.http import JsonResponse, HttpResponseBadRequest
from django.db import transaction
from django.db.models import Q, Count
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.utils import timezone

from django.core.exceptions import PermissionDenied, ValidationError

from workspaces.permissions import (
    workspace_member_required,
    can_user_perform_action,
    has_active_workspace_access,
)
from workspaces.models import Workspace, WorkspaceMembership, MembershipStatus, WorkspaceRole
from accounts.models import User
from .models import (
    Task, TaskActivity, TaskComment, TaskStatus, TaskPriority,
    Subtask, TaskAttachment, Sprint, SprintStatus,
    CodeReviewRequest, CodeReviewStatus
)
from .forms import TaskForm, TaskFilterForm, CodeReviewRequestForm, WorkspaceCodeReviewRequestForm, TaskCommentForm, SprintForm
from .services import (
    create_task, update_task, change_task_status,
    sync_subtasks, create_subtask, toggle_subtask, delete_subtask,
    create_code_review_request, update_code_review_status,
    submit_code_review_decision,
    attach_bug_to_task, detach_bug_from_task
)
from files.models import StoredFile
from files.services import (
    SupabaseStorageService, compute_sha256, detect_file_category, MAX_FILE_SIZE_BYTES
)

logger = logging.getLogger(__name__)

from bugs.models import Bug, BugActivity, BugStatus, BugPriority, BugSeverity

from .activity_categories import setup_activity_category_patch
setup_activity_category_patch()


@workspace_member_required
def task_list_view(request, slug):
    """
    Searchable, filterable, paginated task list for a workspace.
    Displays metric chips, search input, status/priority dropdowns, and responsive rows.
    """
    workspace = request.workspace
    membership = request.membership

    # Base queryset for this workspace (prefetch assignee/reporter profiles to prevent N+1s)
    tasks_qs = Task.objects.filter(workspace=workspace).select_related(
        'assignee', 'assignee__profile', 'reporter', 'reporter__profile', 'sprint_ref'
    )

    # Metrics summary for filter chips (Single conditional aggregate query)
    status_agg = tasks_qs.aggregate(
        total=Count('id'),
        todo=Count('id', filter=Q(status=TaskStatus.TODO)),
        in_progress=Count('id', filter=Q(status=TaskStatus.IN_PROGRESS)),
        code_review=Count('id', filter=Q(status=TaskStatus.CODE_REVIEW)),
        testing=Count('id', filter=Q(status=TaskStatus.TESTING)),
        done=Count('id', filter=Q(status=TaskStatus.DONE)),
    )
    status_counts = {
        'total': status_agg['total'] or 0,
        'todo': status_agg['todo'] or 0,
        'in_progress': status_agg['in_progress'] or 0,
        'code_review': status_agg['code_review'] or 0,
        'testing': status_agg['testing'] or 0,
        'done': status_agg['done'] or 0,
    }

    # Sprints belonging to this workspace
    workspace_sprints = Sprint.objects.filter(workspace=workspace).order_by('-created_at')

    # Process filters
    filter_form = TaskFilterForm(request.GET)
    q = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()
    priority_filter = request.GET.get('priority', '').strip()
    assignee_filter = request.GET.get('assignee', '').strip()
    sprint_filter = request.GET.get('sprint', '').strip()

    if q:
        # Search task_code (allowing query with or without leading '#'), title, and description
        clean_code_q = q.lstrip('#')
        tasks_qs = tasks_qs.filter(
            Q(task_code__icontains=clean_code_q) |
            Q(title__icontains=q) |
            Q(description__icontains=q)
        )

    if status_filter and status_filter in dict(TaskStatus.choices):
        tasks_qs = tasks_qs.filter(status=status_filter)

    if priority_filter and priority_filter in dict(TaskPriority.choices):
        tasks_qs = tasks_qs.filter(priority=priority_filter)

    if assignee_filter:
        if assignee_filter == 'me':
            tasks_qs = tasks_qs.filter(assignee=request.user)
        elif assignee_filter == 'unassigned':
            tasks_qs = tasks_qs.filter(assignee__isnull=True)
        else:
            tasks_qs = tasks_qs.filter(assignee_id=assignee_filter)

    created_by_filter = request.GET.get('created_by', '').strip()
    if created_by_filter == 'me':
        tasks_qs = tasks_qs.filter(reporter=request.user)

    if sprint_filter:
        if sprint_filter.lower() == 'backlog':
            workspace_sprint_names = list(workspace_sprints.values_list('name', flat=True))
            tasks_qs = tasks_qs.filter(
                Q(sprint_ref__isnull=True, sprint__iexact='backlog') |
                Q(sprint_ref__isnull=True, sprint='') |
                (Q(sprint_ref__isnull=True) & ~Q(sprint__in=workspace_sprint_names))
            )
        else:
            selected_sprint = None
            try:
                selected_sprint = workspace_sprints.filter(id=sprint_filter).first()
            except (ValueError, TypeError, Exception):
                pass

            if not selected_sprint:
                selected_sprint = workspace_sprints.filter(name__iexact=sprint_filter).first()

            if selected_sprint:
                tasks_qs = tasks_qs.filter(
                    Q(sprint_ref=selected_sprint) |
                    (Q(sprint_ref__isnull=True) & Q(sprint__iexact=selected_sprint.name))
                )
            else:
                # Scoped isolation: submitted sprint is invalid or from another workspace
                tasks_qs = tasks_qs.none()

    # Pagination: 12 tasks per page
    paginator = Paginator(tasks_qs, 12)
    page_number = request.GET.get('page', 1)
    try:
        tasks_page = paginator.page(page_number)
    except PageNotAnInteger:
        tasks_page = paginator.page(1)
    except EmptyPage:
        tasks_page = paginator.page(paginator.num_pages)

    # Workspace team members for assignee filter
    active_members = list(
        WorkspaceMembership.objects.filter(
            workspace=workspace,
            status=MembershipStatus.ACTIVE
        ).select_related('user', 'user__profile')
    )

    # Batch-resolve rendered task & header user availability (1 Redis MGET + <=2 SQL queries)
    from core.cache_utils import attach_users_availability
    page_users = [request.user] + [m.user for m in active_members]
    for t in tasks_page:
        page_users.extend([t.assignee, t.reporter])
    attach_users_availability(page_users)

    context = {
        'workspace': workspace,
        'membership': membership,
        'tasks': tasks_page,
        'status_counts': status_counts,
        'sprints': workspace_sprints,
        'filter_form': filter_form,
        'current_q': q,
        'current_status': status_filter,
        'current_priority': priority_filter,
        'current_assignee': assignee_filter,
        'current_created_by': created_by_filter,
        'current_sprint': sprint_filter,
        'active_members': active_members,
        'TaskStatus': TaskStatus,
        'TaskPriority': TaskPriority,
        'can_create_task': can_user_perform_action(request.user, workspace, 'task.create'),
    }
    return render(request, 'tasks/task_list.html', context)


@workspace_member_required
def task_board_view(request, slug):
    """
    Kanban Board view grouping tasks into 6 stages:
    Backlog -> To Do -> In Progress -> Code Review -> Testing -> Done.
    """
    workspace = request.workspace
    membership = request.membership

    tasks_qs = Task.objects.filter(workspace=workspace).select_related(
        'assignee', 'assignee__profile', 'reporter', 'reporter__profile', 'sprint_ref'
    ).annotate(
        board_subtask_count=Count('subtasks', distinct=True),
        board_completed_subtask_count=Count('subtasks', filter=Q(subtasks__is_completed=True), distinct=True),
    )

    # Optional quick search/assignee filter on Kanban board
    q = request.GET.get('q', '').strip()
    if q:
        clean_code_q = q.lstrip('#')
        tasks_qs = tasks_qs.filter(
            Q(task_code__icontains=clean_code_q) |
            Q(title__icontains=q)
        )

    assignee_filter = request.GET.get('assignee', '').strip()
    if assignee_filter == 'me':
        tasks_qs = tasks_qs.filter(assignee=request.user)
    elif assignee_filter and assignee_filter != 'all':
        tasks_qs = tasks_qs.filter(assignee_id=assignee_filter)

    priority_filter = request.GET.get('priority', '').strip()
    if priority_filter:
        tasks_qs = tasks_qs.filter(priority=priority_filter)

    sprint_filter = request.GET.get('sprint', '').strip()
    if sprint_filter:
        if sprint_filter.lower() == 'backlog':
            tasks_qs = tasks_qs.filter(
                Q(sprint_ref__isnull=True, sprint__iexact='backlog') |
                Q(sprint_ref__isnull=True, sprint='') |
                Q(sprint_ref__isnull=True, sprint__isnull=True)
            )
        else:
            tasks_qs = tasks_qs.filter(
                Q(sprint_ref__id=sprint_filter) |
                Q(sprint__iexact=sprint_filter)
            )

    all_tasks = list(tasks_qs)

    # 1. Backlog: Tasks that are in backlog (sprint_display == 'Backlog') and status == TODO
    backlog_tasks = [t for t in all_tasks if t.sprint_display == 'Backlog' and t.status == TaskStatus.TODO]

    # 2. To Do: Tasks assigned to a sprint with status == TODO
    todo_tasks = [t for t in all_tasks if t.status == TaskStatus.TODO and t.sprint_display != 'Backlog']

    # 3. In Progress
    in_progress_tasks = [t for t in all_tasks if t.status == TaskStatus.IN_PROGRESS]

    # 4. Code Review
    code_review_tasks = [t for t in all_tasks if t.status == TaskStatus.CODE_REVIEW]

    # 5. Testing
    testing_tasks = [t for t in all_tasks if t.status == TaskStatus.TESTING]

    # 6. Done
    done_tasks = [t for t in all_tasks if t.status == TaskStatus.DONE]

    columns = [
        {
            'status': 'BACKLOG',
            'title': 'Backlog',
            'color': 'slate',
            'accent_bg': 'bg-slate-500',
            'tasks': backlog_tasks
        },
        {
            'status': TaskStatus.TODO,
            'title': 'To Do',
            'color': 'blue',
            'accent_bg': 'bg-blue-500',
            'tasks': todo_tasks
        },
        {
            'status': TaskStatus.IN_PROGRESS,
            'title': 'In Progress',
            'color': 'sky',
            'accent_bg': 'bg-sky-500',
            'tasks': in_progress_tasks
        },
        {
            'status': TaskStatus.CODE_REVIEW,
            'title': 'Code Review',
            'color': 'purple',
            'accent_bg': 'bg-purple-500',
            'tasks': code_review_tasks
        },
        {
            'status': TaskStatus.TESTING,
            'title': 'Testing',
            'color': 'amber',
            'accent_bg': 'bg-amber-500',
            'tasks': testing_tasks
        },
        {
            'status': TaskStatus.DONE,
            'title': 'Done',
            'color': 'emerald',
            'accent_bg': 'bg-emerald-500',
            'tasks': done_tasks
        },
    ]

    active_members = list(
        WorkspaceMembership.objects.filter(
            workspace=workspace,
            status=MembershipStatus.ACTIVE
        ).select_related('user', 'user__profile')
    )

    from core.cache_utils import attach_users_availability
    board_users = [request.user] + [m.user for m in active_members]
    for t in all_tasks:
        board_users.extend([t.assignee, t.reporter])
    attach_users_availability(board_users)

    workspace_sprints = Sprint.objects.filter(workspace=workspace).order_by('-created_at')

    context = {
        'workspace': workspace,
        'membership': membership,
        'columns': columns,
        'total_tasks': len(all_tasks),
        'active_members': active_members,
        'sprints': workspace_sprints,
        'current_q': q,
        'current_assignee': assignee_filter,
        'current_priority': priority_filter,
        'current_sprint': sprint_filter,
        'TaskStatus': TaskStatus,
        'TaskPriority': TaskPriority,
        'can_create_task': can_user_perform_action(request.user, workspace, 'task.create'),
    }
    return render(request, 'tasks/kanban_board.html', context)


@workspace_member_required
def task_create_view(request, slug):
    """
    Form view for creating a new task within the workspace.
    Generates a safe 6-digit numeric task code and logs activity.
    """
    workspace = request.workspace
    membership = request.membership

    if not can_user_perform_action(request.user, workspace, 'task.create'):
        raise PermissionDenied(
            f"You do not have permission to create tasks in '{workspace.name}'. "
            "Only Managers and Administrators can create tasks. You may request temporary access."
        )

    assignee_user = None
    if request.method == 'POST':
        form = TaskForm(request.POST, workspace=workspace)
        assignee_id = request.POST.get('assignee')
        if assignee_id:
            assignee_user = User.objects.filter(id=assignee_id).first()
        if form.is_valid():
            sprint_ref = form.cleaned_data.get('sprint_ref')
            sprint_name = form.cleaned_data.get('sprint') or (sprint_ref.name if sprint_ref else 'Backlog')
            task = create_task(
                workspace=workspace,
                reporter=request.user,
                title=form.cleaned_data['title'],
                description=form.cleaned_data.get('description', ''),
                status=form.cleaned_data.get('status', TaskStatus.TODO),
                priority=form.cleaned_data.get('priority', TaskPriority.MEDIUM),
                assignee=form.cleaned_data.get('assignee'),
                due_date=form.cleaned_data.get('due_date'),
                estimated_hours=form.cleaned_data.get('estimated_hours'),
                sprint=sprint_name,
                sprint_ref=sprint_ref,
                tags=form.cleaned_data.get('tags', '')
            )
            # Sync subtasks if submitted
            raw_subtasks = request.POST.get('subtasks_json', '').strip()
            if raw_subtasks:
                try:
                    import json
                    subtasks_data = json.loads(raw_subtasks)
                    if isinstance(subtasks_data, list):
                        sync_subtasks(task, subtasks_data, actor=request.user)
                except (ValueError, TypeError):
                    pass

            messages.success(request, f"Task #{task.task_code} was successfully created.")
            return redirect('tasks:task_detail', slug=workspace.slug, task_code=task.task_code)
        else:
            messages.error(request, "Failed to create task. Please correct the validation errors below.")
            existing_subtasks_json = request.POST.get('subtasks_json', '[]') or '[]'
    else:
        initial_status = request.GET.get('status', TaskStatus.TODO)
        if initial_status not in dict(TaskStatus.choices):
            initial_status = TaskStatus.TODO
        form = TaskForm(workspace=workspace, initial={'status': initial_status})
        existing_subtasks_json = '[]'

    context = {
        'workspace': workspace,
        'membership': membership,
        'task': None,
        'form': form,
        'is_create': True,
        'existing_subtasks_json': existing_subtasks_json,
        'assignee_user': assignee_user,
    }
    return render(request, 'tasks/task_form.html', context)


@workspace_member_required
def task_detail_view(request, slug, task_code, extra_context=None):
    """
    Detailed task view featuring metadata sidebar, description, status dropdown,
    subtasks list, and chronological TaskActivity audit timeline.
    """
    workspace = request.workspace
    membership = request.membership

    # Clean leading '#' if provided
    clean_code = task_code.lstrip('#')
    task = get_object_or_404(
        Task.objects.select_related('workspace', 'assignee', 'reporter').prefetch_related(
            'subtasks',
            'attachments__file',
            'attachments__file__uploaded_by'
        ),
        workspace=workspace,
        task_code=clean_code
    )

    activities = list(task.activities.select_related('actor').order_by('-created_at'))
    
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

    # Pre-calculate date groupings and time display for chronological activity stream
    import datetime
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
        'subtask': sum(1 for a in activities if a.event_category == 'subtask'),
        'comment': sum(1 for a in activities if a.event_category == 'comment'),
        'attachment': sum(1 for a in activities if a.event_category == 'attachment'),
        'bug': sum(1 for a in activities if a.event_category == 'bug'),
        'review': sum(1 for a in activities if a.event_category == 'review'),
        'sprint': sum(1 for a in activities if a.event_category == 'sprint'),
        'update': sum(1 for a in activities if a.event_category == 'update'),
    }
    activity_hidden_count = max(0, len(activities) - 8)
    
    # Comments & threaded discussions
    all_comments = list(task.comments.select_related('author', 'code_review', 'bug').order_by('created_at'))
    
    # Pre-fetch membership map for comment authors so people_hover_card gets complete role info
    comment_author_ids = {c.author_id for c in all_comments if c.author_id}
    if comment_author_ids:
        comment_memberships = {
            m.user_id: m for m in WorkspaceMembership.objects.filter(
                workspace=workspace,
                user_id__in=comment_author_ids
            ).select_related('user')
        }
        for c in all_comments:
            if c.author_id and c.author_id in comment_memberships:
                c.author_member = comment_memberships[c.author_id]
                c.author_role = c.author_member.functional_role or c.author_member.get_role_display()
            else:
                c.author_member = None
                c.author_role = "Member"
    else:
        for c in all_comments:
            c.author_member = None
            c.author_role = "Member"

    # Pre-calculate reaction state and display helpers for current user on all comments
    current_user_id_str = str(request.user.id)
    sprint_display_fallback = getattr(task, 'sprint_display', 'Sprint 1')
    for c in all_comments:
        c.has_user_reacted = current_user_id_str in c.reactions_dict.get('thumbs_up', [])
        c.event_sprint = (c.metadata.get('sprint') if isinstance(c.metadata, dict) else None) or sprint_display_fallback
        c.is_deleted = bool(c.metadata.get('is_deleted', False)) if isinstance(c.metadata, dict) else False


    # Group into root comments and threaded replies (zero-migration)
    comments_by_id = {str(c.id): c for c in all_comments}
    for c in all_comments:
        c.replies_list = []

    root_comments = []
    for c in all_comments:
        if c.parent_id and str(c.parent_id) in comments_by_id:
            parent = comments_by_id[str(c.parent_id)]
            parent.replies_list.append(c)
        else:
            root_comments.append(c)

    comments_total_count = len(all_comments)
    comments_system_count = sum(1 for c in all_comments if c.is_system)
    comments_user_count = sum(1 for c in all_comments if not c.is_system)

    # Group system events: keep the 2 most recent visible, older ones behind expand/collapse
    root_system_events = [c for c in root_comments if c.is_system]
    recent_system_ids = {c.id for c in root_system_events[-2:]}
    for c in root_comments:
        if c.is_system:
            c.is_older_system = (c.id not in recent_system_ids)
        else:
            c.is_older_system = False
    older_system_events_count = max(0, len(root_system_events) - 2)

    # Active workspace members for @mention dropdown helper
    active_workspace_members = list(
        WorkspaceMembership.objects.filter(
            workspace=workspace,
            status=MembershipStatus.ACTIVE
        ).select_related('user').order_by('user__first_name', 'user__last_name')
    )

    comments = all_comments
    related_bugs = task.bugs.select_related('assignee', 'module').order_by('-created_at')
    subtasks = task.subtasks.all()
    attachments = task.attachments.select_related('file', 'file__uploaded_by').all()
    
    # Pre-fetch membership map for attachment uploaders so people_hover_card gets complete role info instantly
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

    code_reviews = task.code_reviews.select_related('requester', 'reviewer').annotate(
        comment_count=Count('comments')
    ).order_by('-updated_at')

    # Pre-fetch membership map for requesters and reviewers
    cr_user_ids = set()
    for cr in code_reviews:
        if cr.requester_id:
            cr_user_ids.add(cr.requester_id)
        if cr.reviewer_id:
            cr_user_ids.add(cr.reviewer_id)

    if cr_user_ids:
        cr_memberships = {
            m.user_id: m for m in WorkspaceMembership.objects.filter(
                workspace=workspace,
                user_id__in=cr_user_ids
            ).select_related('user')
        }
        for cr in code_reviews:
            cr.requester_member = cr_memberships.get(cr.requester_id)
            cr.requester_role = cr.requester_member.functional_role or cr.requester_member.get_role_display() if cr.requester_member else "Member"
            cr.reviewer_member = cr_memberships.get(cr.reviewer_id)
            cr.reviewer_role = cr.reviewer_member.functional_role or cr.reviewer_member.get_role_display() if cr.reviewer_member else "Reviewer"
    else:
        for cr in code_reviews:
            cr.requester_member = None
            cr.requester_role = "Member"
            cr.reviewer_member = None
            cr.reviewer_role = "Reviewer"

    cr_total_count = len(code_reviews)
    cr_pending_count = sum(1 for cr in code_reviews if cr.status in [CodeReviewStatus.REQUESTED, CodeReviewStatus.IN_REVIEW])
    cr_approved_count = sum(1 for cr in code_reviews if cr.status in [CodeReviewStatus.APPROVED, CodeReviewStatus.MERGED])
    cr_changes_requested_count = sum(1 for cr in code_reviews if cr.status == CodeReviewStatus.CHANGES_REQUESTED)

    code_review_form = CodeReviewRequestForm(task=task, requester=request.user, workspace=workspace)
    comment_form = TaskCommentForm(task=task)

    from bugs.models import Bug
    available_bugs = Bug.objects.filter(workspace=workspace).exclude(linked_task=task).order_by('-created_at')

    # Time Tracking & Timer State
    from timetracking.models import TimeEntry, TimerStatus
    is_privileged = (
        membership.is_admin or
        membership.is_manager or
        request.user.is_superuser or
        getattr(request.user, 'is_admin_role', False)
    )
    can_track_time = is_privileged or (task.assignee_id == request.user.id)

    active_timer = TimeEntry.objects.filter(
        workspace=workspace,
        user=request.user,
        status__in=[TimerStatus.RUNNING, TimerStatus.PAUSED]
    ).first()
    if not active_timer:
        active_timer = TimeEntry.objects.filter(
            workspace=workspace,
            user=request.user,
            is_running=True
        ).first()

    is_current_task_timer = bool(active_timer and active_timer.task_id == task.id)
    if is_current_task_timer:
        timer_status_str = 'paused' if active_timer.status == TimerStatus.PAUSED else 'running'
        timer_elapsed_seconds = active_timer.current_duration_seconds
    else:
        timer_status_str = 'idle'
        timer_elapsed_seconds = 0

    estimated_hours = float(task.estimated_hours) if task.estimated_hours else 0.0
    logged_seconds = task.total_logged_seconds
    logged_hours = round(logged_seconds / 3600.0, 1)

    if estimated_hours > 0:
        remaining_hours = max(0.0, round(estimated_hours - (logged_seconds / 3600.0), 1))
        time_progress_pct = min(100, int(round(((logged_seconds / 3600.0) / estimated_hours) * 100)))
    else:
        remaining_hours = 0.0
        time_progress_pct = 100 if logged_seconds > 0 else 0

    def _fmt_hours(val):
        if val == 0:
            return "0h"
        if val.is_integer():
            return f"{int(val)}h"
        return f"{val:.1f}h"

    other_active_timer_label = None
    if active_timer and not is_current_task_timer:
        other_active_timer_label = f"#{active_timer.task.task_code}" if active_timer.task else "General Workspace Activity"

    time_stats = {
        'can_track': can_track_time,
        'is_current_timer': is_current_task_timer,
        'other_active_timer_label': other_active_timer_label,
        'timer_status': timer_status_str,
        'elapsed_seconds': timer_elapsed_seconds,
        'estimated_hours': estimated_hours,
        'logged_hours': logged_hours,
        'remaining_hours': remaining_hours,
        'estimated_display': _fmt_hours(estimated_hours) if estimated_hours > 0 else "—",
        'logged_display': _fmt_hours(logged_hours),
        'remaining_display': _fmt_hours(remaining_hours) if estimated_hours > 0 else "—",
        'progress_pct': time_progress_pct,
    }

    # Due date days remaining calculation
    days_remaining_text = None
    days_remaining_color = "text-slate-400 dark:text-zinc-500"
    if task.due_date and task.status != TaskStatus.DONE:
        today = timezone.now().date()
        diff = (task.due_date - today).days
        if diff > 0:
            days_remaining_text = f"({diff} day{'s' if diff != 1 else ''} left)"
            days_remaining_color = "text-rose-500 dark:text-rose-400 font-semibold" if diff <= 3 else "text-emerald-600 dark:text-emerald-400"
        elif diff == 0:
            days_remaining_text = "(Due today)"
            days_remaining_color = "text-rose-600 dark:text-rose-400 font-bold"
        else:
            days_remaining_text = f"({abs(diff)} day{'s' if abs(diff) != 1 else ''} overdue)"
            days_remaining_color = "text-rose-600 dark:text-rose-400 font-bold"

    # Assignee role lookup
    assignee_role = "Member"
    assignee_mem = None
    if task.assignee:
        assignee_mem = WorkspaceMembership.objects.filter(
            workspace=workspace,
            user=task.assignee
        ).first()
        if assignee_mem:
            assignee_role = assignee_mem.functional_role or assignee_mem.get_role_display()

    # Reporter role lookup
    reporter_role = "Member"
    reporter_mem = None
    if task.reporter:
        reporter_mem = WorkspaceMembership.objects.filter(
            workspace=workspace,
            user=task.reporter
        ).first()
        if reporter_mem:
            reporter_role = reporter_mem.functional_role or reporter_mem.get_role_display()

    # Prev and Next task navigation
    prev_task = Task.objects.filter(workspace=workspace, created_at__lt=task.created_at).order_by('-created_at').first()
    next_task = Task.objects.filter(workspace=workspace, created_at__gt=task.created_at).order_by('created_at').first()

    # Derived type / primary tag
    task_tags = [t.strip() for t in task.tags.split(',') if t.strip()] if task.tags else []
    primary_type = task_tags[0] if task_tags else "Development"

    context = {
        'workspace': workspace,
        'membership': membership,
        'task': task,
        'task_summary': task.get_summary_data(),
        'subtasks': subtasks,
        'attachments': attachments,
        'activities': activities,
        'activity_counts': activity_counts,
        'activity_hidden_count': activity_hidden_count,
        'comments': comments,
        'root_comments': root_comments,
        'comments_total_count': comments_total_count,
        'comments_system_count': comments_system_count,
        'comments_user_count': comments_user_count,
        'older_system_events_count': older_system_events_count,
        'active_workspace_members': active_workspace_members,
        'comment_form': comment_form,
        'related_bugs': related_bugs,
        'available_bugs': available_bugs,
        'code_reviews': code_reviews,
        'code_review_form': code_review_form,
        'CodeReviewStatus': CodeReviewStatus,
        'TaskStatus': TaskStatus,
        'TaskPriority': TaskPriority,
        'initial_tab': request.GET.get('tab', 'overview'),
        'time_stats': time_stats,
        'days_remaining_text': days_remaining_text,
        'days_remaining_color': days_remaining_color,
        'assignee_role': assignee_role,
        'assignee_member': assignee_mem,
        'reporter_role': reporter_role,
        'reporter_member': reporter_mem,
        'prev_task': prev_task,
        'next_task': next_task,
        'primary_type': primary_type,
        'task_tags': task_tags,
        'cr_total_count': cr_total_count,
        'cr_pending_count': cr_pending_count,
        'cr_approved_count': cr_approved_count,
        'cr_changes_requested_count': cr_changes_requested_count,
    }
    if extra_context:
        context.update(extra_context)
    return render(request, 'tasks/task_detail.html', context)


@workspace_member_required
def task_edit_view(request, slug, task_code):
    """
    Edit task view: modifies attributes, records granular activity logs,
    and synchronizes subtasks.
    Enforces atomic transaction and verifies actual database persistence before reporting success.
    """
    workspace = request.workspace
    membership = request.membership

    clean_code = task_code.lstrip('#')
    task = get_object_or_404(
        Task.objects.select_related('workspace', 'assignee', 'reporter').prefetch_related('subtasks'),
        workspace=workspace,
        task_code=clean_code
    )

    assignee_user = task.assignee
    existing_subtasks_json = '[]'
    if request.method == 'POST':
        form = TaskForm(request.POST, instance=task, workspace=workspace)
        assignee_id = request.POST.get('assignee')
        if assignee_id:
            assignee_user = User.objects.filter(id=assignee_id).first()
        if not form.is_valid():
            messages.error(request, "Failed to update task. Please correct the validation errors below.")
            existing_subtasks_json = request.POST.get('subtasks_json', '[]') or '[]'
        else:
            try:
                from django.db import transaction
                with transaction.atomic():
                    can_allocate_sprint = can_user_perform_action(
                        request.user, workspace, 'sprint.manage', membership=membership
                    )
                    if can_allocate_sprint:
                        sprint_ref = form.cleaned_data.get('sprint_ref')
                        sprint_name = form.cleaned_data.get('sprint') or (sprint_ref.name if sprint_ref else 'Backlog')
                    else:
                        sprint_ref = task.sprint_ref
                        sprint_name = task.sprint
                    updated_task = update_task(
                        task=task,
                        actor=request.user,
                        title=form.cleaned_data['title'],
                        description=form.cleaned_data.get('description', ''),
                        status=form.cleaned_data.get('status'),
                        priority=form.cleaned_data.get('priority'),
                        assignee=form.cleaned_data.get('assignee'),
                        due_date=form.cleaned_data.get('due_date'),
                        estimated_hours=form.cleaned_data.get('estimated_hours'),
                        sprint=sprint_name,
                        sprint_ref=sprint_ref,
                        tags=form.cleaned_data.get('tags', '')
                    )
                    # Sync subtasks if submitted
                    raw_subtasks = request.POST.get('subtasks_json', '').strip()
                    if raw_subtasks is not None and raw_subtasks != '':
                        try:
                            import json
                            subtasks_data = json.loads(raw_subtasks)
                            if isinstance(subtasks_data, list):
                                sync_subtasks(task, subtasks_data, actor=request.user)
                        except (ValueError, TypeError):
                            pass

                    # Refresh from database to verify persistence
                    updated_task.refresh_from_db()

                    # Persistence verification checks
                    if updated_task.title != form.cleaned_data['title']:
                        raise ValueError("Persistence verification failed for title.")
                    if (updated_task.description or '') != (form.cleaned_data.get('description') or ''):
                        raise ValueError("Persistence verification failed for description.")
                    if updated_task.status != form.cleaned_data.get('status'):
                        raise ValueError("Persistence verification failed for status.")
                    if updated_task.priority != form.cleaned_data.get('priority'):
                        raise ValueError("Persistence verification failed for priority.")
                    if updated_task.assignee != form.cleaned_data.get('assignee'):
                        raise ValueError("Persistence verification failed for assignee.")
                    if updated_task.due_date != form.cleaned_data.get('due_date'):
                        raise ValueError("Persistence verification failed for due date.")
                    if updated_task.sprint_ref != sprint_ref:
                        raise ValueError("Persistence verification failed for sprint.")

                messages.success(request, f"Task #{updated_task.task_code} was successfully updated.")
                return redirect('tasks:task_detail', slug=workspace.slug, task_code=updated_task.task_code)
            except Exception as e:
                logger.exception("Failed to update task %s: %s", getattr(task, 'id', None), e)
                messages.error(request, "Failed to update task. An unexpected error occurred.")
                existing_subtasks_json = request.POST.get('subtasks_json', '[]') or '[]'
    else:
        form = TaskForm(instance=task, workspace=workspace)
        import json
        existing_subtasks = [
            {'id': str(st.id), 'title': st.title, 'is_completed': st.is_completed, 'order': st.order}
            for st in task.subtasks.all()
        ]
        existing_subtasks_json = json.dumps(existing_subtasks)

    context = {
        'workspace': workspace,
        'membership': membership,
        'task': task,
        'form': form,
        'is_create': False,
        'existing_subtasks_json': existing_subtasks_json,
        'assignee_user': assignee_user,
    }
    return render(request, 'tasks/task_form.html', context)


@workspace_member_required
def code_review_create_view(request, slug, task_code):
    """
    Creates a new CodeReviewRequest linked to a Task.
    Populates Task ID/Title, verifies workspace ownership and membership,
    validates GitHub PR URL, and generates a TaskActivity record.
    Preserves entered values and displays field errors on failure.
    """
    workspace = request.workspace
    membership = request.membership

    clean_code = task_code.lstrip('#')
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)

    if request.method == 'POST':
        form = CodeReviewRequestForm(
            request.POST,
            task=task,
            requester=request.user,
            workspace=workspace
        )
        if form.is_valid():
            try:
                cr = create_code_review_request(
                    task=task,
                    requester=request.user,
                    title=form.cleaned_data['title'],
                    github_pr_url=form.cleaned_data['github_pr_url'],
                    description=form.cleaned_data.get('description', ''),
                    reviewer=form.cleaned_data.get('reviewer')
                )
                messages.success(request, f"Code Review Request {cr.review_code} was successfully created.")
                return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': workspace.slug, 'task_code': task.task_code})}?tab=code_reviews")
            except Exception as e:
                logger.exception("Failed to create code review for task %s: %s", getattr(task, 'id', None), e)
                messages.error(request, "Failed to create code review. An unexpected error occurred.")
        else:
            first_err = next(iter(form.errors.values()))[0] if form.errors else "Please check form fields."
            messages.error(request, f"Failed to create code review: {first_err}")
            
            reviewer_user = None
            if form.data.get('reviewer'):
                reviewer_user = User.objects.filter(id=form.data.get('reviewer')).first()
            return task_detail_view(
                request,
                slug=workspace.slug,
                task_code=task.task_code,
                extra_context={
                    'code_review_form': form,
                    'cr_reviewer_user': reviewer_user,
                    'show_cr_modal_initial': True,
                }
            )

    return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': workspace.slug, 'task_code': task.task_code})}?tab=code_reviews")


@workspace_member_required
def code_review_status_update_view(request, slug, review_id):
    """
    Updates status for a CodeReviewRequest with server-side RBAC validation.
    """
    workspace = request.workspace
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    cr = get_object_or_404(
        CodeReviewRequest.objects.select_related('task', 'task__workspace', 'task__assignee'),
        id=review_id,
        task__workspace=workspace
    )

    new_status = request.POST.get('status', '').strip()
    try:
        update_code_review_status(code_review=cr, actor=request.user, new_status=new_status)
        messages.success(request, f"Code Review {cr.review_code} status updated to {cr.get_status_display()}.")
    except PermissionDenied as e:
        return HttpResponseForbidden(str(e))
    except ValidationError as e:
        messages.error(request, e.message if hasattr(e, 'message') else str(e))
    except Exception as e:
        logger.exception("Cannot update code review status for %s: %s", review_id, e)
        messages.error(request, "Cannot update code review status. An unexpected error occurred.")

    return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': workspace.slug, 'task_code': cr.task.task_code})}?tab=code_reviews")


@workspace_member_required
def code_review_list_view(request, slug):
    """
    Searchable, filterable, paginated Code Reviews list for a workspace.
    Displays summary KPI cards, search input, multi-filter controls, and responsive rows.
    """
    workspace = request.workspace
    user = request.user

    # Base queryset strictly scoped to this workspace
    base_qs = CodeReviewRequest.objects.filter(
        task__workspace=workspace
    ).select_related(
        'task', 'task__workspace', 'requester', 'reviewer'
    ).order_by('-created_at')

    # Calculate real authorized workspace-level summary metrics
    total_reviews = base_qs.count()
    assigned_to_me_count = base_qs.filter(reviewer=user).count()
    requested_by_me_count = base_qs.filter(requester=user).count()
    pending_count = base_qs.filter(status=CodeReviewStatus.REQUESTED).count()
    in_review_count = base_qs.filter(status=CodeReviewStatus.IN_REVIEW).count()
    changes_requested_count = base_qs.filter(status=CodeReviewStatus.CHANGES_REQUESTED).count()
    approved_count = base_qs.filter(status=CodeReviewStatus.APPROVED).count()
    rejected_count = base_qs.filter(status=CodeReviewStatus.REJECTED).count()
    completed_count = base_qs.filter(
        status__in=[CodeReviewStatus.APPROVED, CodeReviewStatus.REJECTED, CodeReviewStatus.CLOSED, CodeReviewStatus.MERGED]
    ).count()

    # Filtering logic
    filtered_qs = base_qs
    active_nav_filter = request.GET.get('filter', '').strip()

    if active_nav_filter == 'assigned_to_me':
        filtered_qs = filtered_qs.filter(reviewer=user)
        # Dedicated sub-metrics for "Assigned to Me" view (as shown in Mockup Panel 2)
        panel_counts = {
            'assigned_to_me': assigned_to_me_count,
            'pending': base_qs.filter(reviewer=user, status=CodeReviewStatus.REQUESTED).count(),
            'in_review': base_qs.filter(reviewer=user, status=CodeReviewStatus.IN_REVIEW).count(),
            'changes_requested': base_qs.filter(reviewer=user, status=CodeReviewStatus.CHANGES_REQUESTED).count(),
            'completed': base_qs.filter(
                reviewer=user,
                status__in=[CodeReviewStatus.APPROVED, CodeReviewStatus.REJECTED, CodeReviewStatus.CLOSED, CodeReviewStatus.MERGED]
            ).count(),
        }
    elif active_nav_filter == 'requested_by_me':
        filtered_qs = filtered_qs.filter(requester=user)
        panel_counts = None
    elif active_nav_filter == 'pending':
        filtered_qs = filtered_qs.filter(status=CodeReviewStatus.REQUESTED)
        panel_counts = None
    elif active_nav_filter == 'in_review':
        filtered_qs = filtered_qs.filter(status=CodeReviewStatus.IN_REVIEW)
        panel_counts = None
    elif active_nav_filter == 'changes_requested':
        filtered_qs = filtered_qs.filter(status=CodeReviewStatus.CHANGES_REQUESTED)
        panel_counts = None
    elif active_nav_filter == 'approved':
        filtered_qs = filtered_qs.filter(status=CodeReviewStatus.APPROVED)
        panel_counts = None
    elif active_nav_filter == 'completed':
        filtered_qs = filtered_qs.filter(
            status__in=[CodeReviewStatus.APPROVED, CodeReviewStatus.REJECTED, CodeReviewStatus.CLOSED, CodeReviewStatus.MERGED]
        )
        panel_counts = None
    else:
        panel_counts = None

    # Search filter (title, review code, linked task code, linked task title)
    search_query = request.GET.get('q', '').strip()
    if search_query:
        filtered_qs = filtered_qs.filter(
            Q(title__icontains=search_query) |
            Q(review_code__icontains=search_query) |
            Q(task__task_code__icontains=search_query) |
            Q(task__title__icontains=search_query)
        )

    # Status filter
    status_filter = request.GET.get('status', '').strip()
    if status_filter:
        if status_filter.upper() == 'PENDING':
            status_filter = CodeReviewStatus.REQUESTED
        filtered_qs = filtered_qs.filter(status=status_filter)

    # Priority filter (from linked task)
    priority_filter = request.GET.get('priority', '').strip()
    if priority_filter:
        filtered_qs = filtered_qs.filter(task__priority=priority_filter)

    # Reviewer filter
    reviewer_filter = request.GET.get('reviewer', '').strip()
    if reviewer_filter:
        filtered_qs = filtered_qs.filter(reviewer_id=reviewer_filter)

    # Requester filter
    requester_filter = request.GET.get('requester', '').strip()
    if requester_filter:
        filtered_qs = filtered_qs.filter(requester_id=requester_filter)

    # Due date filter
    due_date_filter = request.GET.get('due_date', '').strip()
    if due_date_filter:
        try:
            filtered_qs = filtered_qs.filter(task__due_date=due_date_filter)
        except Exception:
            pass

    # Pagination
    per_page = request.GET.get('per_page', '10')
    try:
        per_page = int(per_page)
        if per_page not in [10, 25, 50]:
            per_page = 10
    except (ValueError, TypeError):
        per_page = 10

    paginator = Paginator(filtered_qs, per_page)
    page_number = request.GET.get('page', 1)
    try:
        page_obj = paginator.get_page(page_number)
    except (EmptyPage, PageNotAnInteger):
        page_obj = paginator.get_page(1)

    # Pre-fetch memberships for reviewers and requesters to power people_hover_card without N+1 queries
    user_ids = set()
    for cr in page_obj.object_list:
        if cr.reviewer_id:
            user_ids.add(cr.reviewer_id)
        if cr.requester_id:
            user_ids.add(cr.requester_id)

    memberships_map = {}
    if user_ids:
        memberships = WorkspaceMembership.objects.filter(
            workspace=workspace,
            user_id__in=user_ids
        ).select_related('user')
        memberships_map = {m.user_id: m for m in memberships}

    for cr in page_obj.object_list:
        cr.reviewer_member = memberships_map.get(cr.reviewer_id)
        cr.reviewer_role = (
            cr.reviewer_member.functional_role
            if cr.reviewer_member and cr.reviewer_member.functional_role
            else (cr.reviewer_member.get_role_display() if cr.reviewer_member else '')
        )
        cr.requester_member = memberships_map.get(cr.requester_id)
        cr.requester_role = (
            cr.requester_member.functional_role
            if cr.requester_member and cr.requester_member.functional_role
            else (cr.requester_member.get_role_display() if cr.requester_member else '')
        )

    # Members for filter dropdowns (strictly workspace-scoped)
    workspace_members = WorkspaceMembership.objects.filter(
        workspace=workspace,
        status=MembershipStatus.ACTIVE
    ).select_related('user').order_by('user__full_name', 'user__email')

    # Workspace-level request form for the modal on the list page
    request_form = WorkspaceCodeReviewRequestForm(workspace=workspace, requester=user)
    eligible_tasks = Task.objects.filter(workspace=workspace).select_related('assignee').order_by('-created_at')[:100]

    context = {
        'workspace': workspace,
        'current_workspace': workspace,
        'page_obj': page_obj,
        'reviews': page_obj.object_list,
        'active_filter': active_nav_filter,
        'search_query': search_query,
        'status_filter': status_filter,
        'priority_filter': priority_filter,
        'reviewer_filter': reviewer_filter,
        'requester_filter': requester_filter,
        'due_date_filter': due_date_filter,
        'per_page': per_page,
        # Summary KPI cards
        'total_reviews': total_reviews,
        'assigned_to_me_count': assigned_to_me_count,
        'requested_by_me_count': requested_by_me_count,
        'pending_count': pending_count,
        'in_review_count': in_review_count,
        'changes_requested_count': changes_requested_count,
        'approved_count': approved_count,
        'rejected_count': rejected_count,
        'completed_count': completed_count,
        'panel_counts': panel_counts,
        # Dropdown options
        'workspace_members': workspace_members,
        'eligible_tasks': eligible_tasks,
        'status_choices': CodeReviewStatus.choices,
        'priority_choices': TaskPriority.choices,
        'request_form': request_form,
    }
    return render(request, 'tasks/code_review_list.html', context)


@workspace_member_required
def code_review_request_workspace_view(request, slug):
    """
    Workspace-level Code Review Request View.
    Allows requester to select an eligible task from the workspace and one eligible reviewer.
    Supports GET (standalone form page) and POST (form submission).
    """
    workspace = request.workspace
    user = request.user

    tasks_qs = Task.objects.filter(workspace=workspace).select_related('assignee').order_by('-created_at')

    # Preselected task from GET query ?task=...
    preselected_task = None
    preselected_task_code = request.GET.get('task')
    if preselected_task_code:
        clean_code = preselected_task_code.lstrip('#')
        preselected_task = tasks_qs.filter(task_code=clean_code).first()
    if not preselected_task:
        preselected_task = tasks_qs.first()

    reviewer_user = None

    if request.method == 'POST':
        form = WorkspaceCodeReviewRequestForm(
            request.POST,
            workspace=workspace,
            requester=user
        )
        if form.is_valid():
            try:
                task = form.cleaned_data['task']
                reviewer = form.cleaned_data.get('reviewer')
                cr = create_code_review_request(
                    task=task,
                    requester=user,
                    title=form.cleaned_data['title'],
                    github_pr_url=form.cleaned_data.get('github_pr_url', ''),
                    description=form.cleaned_data.get('description', ''),
                    reviewer=reviewer
                )
                messages.success(request, f"Code Review Request {cr.review_code} created successfully.")
                return redirect('tasks:code_review_list', slug=workspace.slug)
            except Exception as e:
                logger.exception("Failed to create code review request at workspace level: %s", e)
                messages.error(request, f"Failed to create code review request: {e}")
        else:
            first_err = next(iter(form.errors.values()))[0] if form.errors else "Please check form fields."
            messages.error(request, f"Failed to create code review request: {first_err}")
            if form.data.get('reviewer'):
                reviewer_user = User.objects.filter(id=form.data.get('reviewer')).first()
            if form.data.get('task'):
                preselected_task = tasks_qs.filter(id=form.data.get('task')).first() or preselected_task
    else:
        form = WorkspaceCodeReviewRequestForm(workspace=workspace, requester=user)

    context = {
        'workspace': workspace,
        'current_workspace': workspace,
        'form': form,
        'tasks': tasks_qs[:100],
        'preselected_task': preselected_task,
        'reviewer_user': reviewer_user,
    }
    return render(request, 'tasks/code_review_request_form.html', context)


@workspace_member_required
def code_review_detail_view(request, slug, review_code):
    """
    Dedicated Code Review Detail view with 3 tabs:
    1. Overview (title, description, linked task, status, priority, due date, requester, reviewer, checklist)
    2. Comments & Decision (discussion stream + review decision panel UI)
    3. Activity & History (chronological timeline of events, assignments, status transitions)
    """
    workspace = request.workspace
    user = request.user

    cr = get_object_or_404(
        CodeReviewRequest.objects.select_related(
            'task', 'task__workspace', 'task__assignee', 'requester', 'reviewer'
        ).prefetch_related('task__subtasks'),
        review_code=review_code,
        task__workspace=workspace
    )

    # Permissions
    is_assigned_reviewer = (user == cr.reviewer)
    can_manage_review = (
        user == cr.requester or
        request.membership.role in [WorkspaceRole.ADMIN, WorkspaceRole.MANAGER]
    )
    can_start_review = (
        (is_assigned_reviewer or can_manage_review) and
        cr.status in [CodeReviewStatus.REQUESTED, CodeReviewStatus.CHANGES_REQUESTED]
    )
    can_submit_decision = (
        (is_assigned_reviewer or request.membership.role in [WorkspaceRole.ADMIN, WorkspaceRole.MANAGER]) and
        cr.status in [CodeReviewStatus.REQUESTED, CodeReviewStatus.IN_REVIEW, CodeReviewStatus.CHANGES_REQUESTED]
    )

    # Handle Edit Review POST submission
    if request.method == 'POST' and request.POST.get('action') == 'edit_review':
        if not can_manage_review:
            messages.error(request, "You do not have permission to edit this code review.")
            return redirect('tasks:code_review_detail', slug=workspace.slug, review_code=cr.review_code)

        new_title = request.POST.get('title', '').strip()
        new_pr_url = request.POST.get('github_pr_url', '').strip()
        new_description = request.POST.get('description', '').strip()
        reviewer_id = request.POST.get('reviewer', '').strip()

        if new_title:
            cr.title = new_title
        cr.description = new_description
        if new_pr_url:
            cr.github_pr_url = new_pr_url

        if reviewer_id:
            try:
                new_rev = User.objects.get(id=reviewer_id)
                if WorkspaceMembership.objects.filter(workspace=workspace, user=new_rev, status=MembershipStatus.ACTIVE).exists():
                    cr.reviewer = new_rev
            except Exception:
                pass
        elif 'reviewer' in request.POST:
            cr.reviewer = None

        cr.save(update_fields=['title', 'description', 'github_pr_url', 'reviewer', 'updated_at'])
        messages.success(request, "Code review updated successfully.")
        return redirect('tasks:code_review_detail', slug=workspace.slug, review_code=cr.review_code)

    # Active Tab (default to 'overview')
    active_tab = request.GET.get('tab', 'overview')
    if active_tab not in ['overview', 'comments', 'history']:
        active_tab = 'overview'

    # Discussion comments for Tab 2 & Activity for Tab 3
    all_comments = list(
        TaskComment.objects.filter(code_review=cr)
        .select_related('author')
        .order_by('created_at')
    )

    # Pre-fetch membership map for comment authors
    comment_author_ids = {c.author_id for c in all_comments if c.author_id}
    if comment_author_ids:
        comment_memberships = {
            m.user_id: m for m in WorkspaceMembership.objects.filter(
                workspace=workspace,
                user_id__in=comment_author_ids,
                status=MembershipStatus.ACTIVE
            ).select_related('user')
        }
    else:
        comment_memberships = {}

    current_user_id_str = str(user.id)
    for c in all_comments:
        c.author_member = comment_memberships.get(c.author_id)
        if c.author_member:
            c.author_role = c.author_member.functional_role or c.author_member.get_role_display()
            if c.author_member.role == WorkspaceRole.ADMIN:
                c.author_role_badge = "bg-purple-500/10 text-purple-600 dark:text-purple-400 border border-purple-500/20"
            elif c.author_member.role == WorkspaceRole.MANAGER:
                c.author_role_badge = "bg-amber-500/10 text-amber-600 dark:text-amber-400 border border-amber-500/20"
            else:
                c.author_role_badge = "bg-blue-500/10 text-blue-600 dark:text-blue-400 border border-blue-500/20"
        else:
            c.author_role = "Admin" if c.author and c.author.is_staff else "Contributor"
            c.author_role_badge = "bg-slate-500/10 text-slate-600 dark:text-zinc-400 border border-slate-500/20"

        c.has_user_reacted = current_user_id_str in c.reactions_dict.get('thumbs_up', [])
        c.is_deleted = bool(c.metadata.get('is_deleted', False)) if isinstance(c.metadata, dict) else False

    # Group into root comments and threaded replies (zero-migration)
    comments_by_id = {str(c.id): c for c in all_comments}
    for c in all_comments:
        c.replies_list = []

    root_comments = []
    for c in all_comments:
        if c.parent_id and str(c.parent_id) in comments_by_id:
            parent = comments_by_id[str(c.parent_id)]
            parent.replies_list.append(c)
        else:
            root_comments.append(c)

    # Separate counts
    root_user_comments = [c for c in root_comments if not c.is_system and not c.is_decision_record]
    root_decisions = [c for c in root_comments if c.is_decision_record]
    root_system_events = [c for c in root_comments if c.is_system]
    comments_count = len(root_comments)

    # All timeline events for Tab 3 (system events + review creation + comments)
    system_events = [c for c in all_comments if c.is_system]

    # Build chronological timeline matching Task Activity conventions
    timeline_events = []
    
    # 1. Review creation
    timeline_events.append({
        'id': f"cr-created-{cr.id}",
        'event_category': 'request',
        'icon_type': 'review',
        'title': 'Code Review Requested',
        'actor': cr.requester,
        'created_at': cr.created_at,
        'timestamp': cr.created_at,
        'event_headline': 'created this code review request',
        'event_snippet': f"Created review request #{cr.review_code} for linked task #{cr.task.task_code}.",
        'details': f"Created review request #{cr.review_code} for linked task #{cr.task.task_code}.",
        'clean_message': f"created review request #{cr.review_code} for linked task #{cr.task.task_code} {cr.requester.full_name or cr.requester.username}",
        'badge_class': 'bg-blue-50 dark:bg-blue-950/60 text-blue-700 dark:text-blue-300 border-blue-200 dark:border-blue-800',
        'verified_gates': [],
        'rationale': '',
        'decision_type': '',
    })

    # 2. System events & discussion comments from TaskComment
    for c in all_comments:
        author = c.author or cr.requester
        if c.is_decision_record:
            decision_type = c.decision_type or 'APPROVED'
            rationale = c.decision_rationale
            verified_gates = c.verified_quality_gates
            decision_display = c.metadata.get('decision_display', decision_type.replace('_', ' ').title()) if isinstance(c.metadata, dict) else decision_type.replace('_', ' ').title()
            headline = f"recorded review decision: {decision_display}"
            timeline_events.append({
                'id': f"comment-{c.id}",
                'event_category': 'decision',
                'icon_type': 'decision',
                'title': 'Review Decision',
                'actor': author,
                'created_at': c.created_at,
                'timestamp': c.created_at,
                'event_headline': headline,
                'event_snippet': rationale,
                'details': rationale,
                'clean_message': f"{headline} {rationale} {' '.join(verified_gates)} {author.full_name or author.username}",
                'badge_class': 'bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border-emerald-200 dark:border-emerald-800',
                'verified_gates': verified_gates,
                'rationale': rationale,
                'decision_type': decision_type,
            })
        elif c.is_system:
            content = c.content or ''
            meta = c.metadata or {}
            
            if 'status' in content.lower() or meta.get('old_status'):
                old_st = meta.get('old_status', '')
                new_st = meta.get('new_status', '')
                snippet = f"{old_st} → {new_st}" if (old_st and new_st) else content
                headline = "changed review status"
                cat = 'status'
                icon = 'status'
            elif 'reviewer' in content.lower() or meta.get('reviewer'):
                headline = "assigned reviewer"
                snippet = content
                cat = 'status'
                icon = 'assignment'
            elif 'merged' in content.lower() or meta.get('event') == 'merged':
                headline = "marked code review as Merged"
                snippet = content
                cat = 'status'
                icon = 'status'
            elif 'closed' in content.lower() or meta.get('event') == 'closed':
                headline = "closed code review"
                snippet = content
                cat = 'status'
                icon = 'status'
            elif 'reopened' in content.lower() or meta.get('event') == 'reopened':
                headline = "reopened code review"
                snippet = content
                cat = 'status'
                icon = 'status'
            elif 'requested for pr' in content.lower():
                headline = "requested code review for PR"
                snippet = content
                cat = 'request'
                icon = 'review'
            else:
                headline = c.get_system_event_type_display() if hasattr(c, 'get_system_event_type_display') else "system event logged"
                snippet = content
                cat = 'status'
                icon = 'status'

            timeline_events.append({
                'id': f"comment-{c.id}",
                'event_category': cat,
                'icon_type': icon,
                'title': c.get_system_event_type_display() if hasattr(c, 'get_system_event_type_display') else 'Status Update',
                'actor': author,
                'created_at': c.created_at,
                'timestamp': c.created_at,
                'event_headline': headline,
                'event_snippet': snippet,
                'details': snippet,
                'clean_message': f"{headline} {snippet} {author.full_name or author.username}",
                'badge_class': 'bg-purple-50 dark:bg-purple-950/60 text-purple-700 dark:text-purple-300 border-purple-200 dark:border-purple-800',
                'verified_gates': [],
                'rationale': '',
                'decision_type': '',
            })
        else:
            headline = "replied to discussion" if c.parent_id else "added a feedback comment"
            snippet = c.content[:140] + ('...' if len(c.content) > 140 else '')
            timeline_events.append({
                'id': f"comment-{c.id}",
                'event_category': 'comment',
                'icon_type': 'comment',
                'title': 'Comment Posted',
                'actor': author,
                'created_at': c.created_at,
                'timestamp': c.created_at,
                'event_headline': headline,
                'event_snippet': snippet,
                'details': snippet,
                'clean_message': f"{headline} {c.content} {author.full_name or author.username}",
                'badge_class': 'bg-slate-100 dark:bg-zinc-800 text-slate-700 dark:text-zinc-300 border-slate-200 dark:border-zinc-700',
                'verified_gates': [],
                'rationale': '',
                'decision_type': '',
            })

    # Sort timeline newest first
    timeline_events.sort(key=lambda x: x['created_at'], reverse=True)

    # Date headers and time display calculation (exactly matching task_detail_view)
    import datetime
    now_local = timezone.localtime(timezone.now())
    today_date = now_local.date()
    yesterday_date = today_date - datetime.timedelta(days=1)

    prev_date_label = None
    for a in timeline_events:
        local_dt = timezone.localtime(a['created_at'])
        act_date = local_dt.date()
        if act_date == today_date:
            date_label = "Today"
        elif act_date == yesterday_date:
            date_label = "Yesterday"
        else:
            date_label = local_dt.strftime("%b %d, %Y")

        a['date_group_label'] = date_label
        a['show_date_header'] = (date_label != prev_date_label)
        prev_date_label = date_label
        a['time_display'] = local_dt.strftime("%I:%M %p")

    activity_counts = {
        'all': len(timeline_events),
        'decision': sum(1 for e in timeline_events if e['event_category'] == 'decision'),
        'status': sum(1 for e in timeline_events if e['event_category'] == 'status'),
        'comment': sum(1 for e in timeline_events if e['event_category'] == 'comment'),
        'request': sum(1 for e in timeline_events if e['event_category'] == 'request'),
    }

    # Subtasks / Acceptance checklist from linked task
    task_subtasks = list(cr.task.subtasks.all())
    quality_gates = [
        {
            'title': "Architectural & Modular Standards",
            'description': "Code conforms to modular Django apps, separation of concerns, and server-side RBAC.",
        },
        {
            'title': "Design & Theme Specifications",
            'description': "UI matches Obsidian Dark & Clean Slate Light tokens without cramped card-in-card enclosures.",
        },
        {
            'title': "Validation & Error Handling",
            'description': "Server-side and client-side form validation enforced with CSRF tokens and error presentations.",
        },
        {
            'title': "Security & Sanitization",
            'description': "Outputs escaped, bleach rich-text sanitation in effect, and external URLs validated against safe schemes.",
        },
        {
            'title': "Automated Test Coverage",
            'description': "Automated tests pass without regressions and cover modified workflows.",
        },
    ]

    workspace_members = WorkspaceMembership.objects.filter(
        workspace=workspace,
        status=MembershipStatus.ACTIVE
    ).select_related('user').order_by('user__full_name', 'user__email')

    # Serialized active members for @mention autocomplete
    import json
    members_data = []
    for m in workspace_members:
        u = m.user
        avatar_val = getattr(u, 'avatar', '') or ''
        if isinstance(avatar_val, str) and avatar_val:
            if avatar_val.startswith('preset:'):
                avatar_url = ''
            elif avatar_val.startswith('http') or avatar_val.startswith('/'):
                avatar_url = avatar_val
            else:
                avatar_url = f"/media/{avatar_val}"
        elif hasattr(avatar_val, 'url'):
            try:
                avatar_url = avatar_val.url
            except Exception:
                avatar_url = ''
        else:
            avatar_url = ''

        members_data.append({
            'id': str(u.id),
            'name': u.full_name or u.email,
            'handle': f"@{u.username or u.email.split('@')[0]}",
            'contributor_id': getattr(u, 'contributor_id', '') or str(u.id)[:6].upper(),
            'email': u.email,
            'role': m.get_role_display(),
            'avatar': avatar_url,
            'role_badge': 'bg-purple-500/10 text-purple-600' if m.role == WorkspaceRole.ADMIN else ('bg-amber-500/10 text-amber-600' if m.role == WorkspaceRole.MANAGER else 'bg-blue-500/10 text-blue-600')
        })
    workspace_members_json = json.dumps(members_data)

    can_manage_lifecycle = (
        user == cr.requester or
        is_assigned_reviewer or
        request.membership.role in [WorkspaceRole.ADMIN, WorkspaceRole.MANAGER]
    )

    context = {
        'workspace': workspace,
        'current_workspace': workspace,
        'cr': cr,
        'active_tab': active_tab,
        'root_comments': root_comments,
        'all_comments': all_comments,
        'comments_count': comments_count,
        'user_comments_count': len(root_user_comments),
        'decisions_count': len(root_decisions),
        'system_events_count': len(root_system_events),
        'timeline_events': timeline_events,
        'history_count': len(timeline_events),
        'activity_counts': activity_counts,
        'task_subtasks': task_subtasks,
        'standard_checklist': [g['title'] for g in quality_gates],
        'quality_gates': quality_gates,
        'workspace_members': workspace_members,
        'workspace_members_json': workspace_members_json,
        'is_assigned_reviewer': is_assigned_reviewer,
        'can_manage_review': can_manage_review,
        'can_start_review': can_start_review,
        'can_submit_decision': can_submit_decision,
        'can_manage_lifecycle': can_manage_lifecycle,
    }
    return render(request, 'tasks/code_review_detail.html', context)


@workspace_member_required
def code_review_comment_add_view(request, slug, review_code):
    """
    Submits a discussion comment or threaded reply on a dedicated Code Review.
    Supports parent_id in metadata, mentions extraction, and notifications.
    """
    workspace = request.workspace
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    cr = get_object_or_404(
        CodeReviewRequest.objects.select_related('task', 'task__workspace', 'requester', 'reviewer'),
        review_code=review_code,
        task__workspace=workspace
    )

    content = request.POST.get('content', '').strip()
    parent_id = request.POST.get('parent_id', '').strip()

    if not content:
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
            return JsonResponse({'status': 'error', 'message': 'Comment content cannot be empty.'}, status=400)
        messages.error(request, "Comment cannot be empty.")
        return redirect(f"{reverse('tasks:code_review_detail', kwargs={'slug': workspace.slug, 'review_code': cr.review_code})}?tab=comments")

    parent_comment = None
    comment_metadata = {}

    if parent_id:
        try:
            parent_comment = TaskComment.objects.filter(id=parent_id, code_review=cr).first()
            if parent_comment and not parent_comment.is_system:
                comment_metadata['parent_id'] = str(parent_comment.id)
            else:
                if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
                    return JsonResponse({'status': 'error', 'message': 'Parent comment not found or ineligible for reply.'}, status=400)
                messages.error(request, "Parent comment not found or ineligible for reply.")
                return redirect(f"{reverse('tasks:code_review_detail', kwargs={'slug': workspace.slug, 'review_code': cr.review_code})}?tab=comments")
        except Exception:
            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
                return JsonResponse({'status': 'error', 'message': 'Invalid parent comment identifier.'}, status=400)
            messages.error(request, "Invalid parent comment identifier.")
            return redirect(f"{reverse('tasks:code_review_detail', kwargs={'slug': workspace.slug, 'review_code': cr.review_code})}?tab=comments")

    with transaction.atomic():
        comment = TaskComment.objects.create(
            task=cr.task,
            author=request.user,
            comment_type=TaskComment.CommentType.USER,
            code_review=cr,
            content=content,
            metadata=comment_metadata
        )
        snippet = content[:60] + ('...' if len(content) > 60 else '')
        if parent_comment:
            parent_author = parent_comment.author.full_name if parent_comment.author else "team member"
            activity_msg = f'Replied to {parent_author} on code review {cr.review_code}: "{snippet}"'
        else:
            activity_msg = f'Added feedback on code review {cr.review_code}: "{snippet}"'

        TaskActivity.objects.create(
            task=cr.task,
            actor=request.user,
            action=TaskActivity.Action.COMMENTED,
            message=activity_msg
        )

    # Scans for mentions and dispatches notifications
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

    active_members_by_cid = {u.contributor_id: u for u in active_members if getattr(u, 'contributor_id', None)}
    mentioned_users = set()

    for cid in extract_mention_cids(content):
        if cid in active_members_by_cid:
            mentioned_users.add(active_members_by_cid[cid])

    for u in active_members:
        if u.full_name and f"@{u.full_name}" in content:
            mentioned_users.add(u)
        elif u.username and f"@{u.username}" in content:
            mentioned_users.add(u)
        elif getattr(u, 'contributor_id', None) and f"@{u.contributor_id}" in content:
            mentioned_users.add(u)

    actor_name = request.user.full_name or request.user.email
    review_url = f"/tasks/w/{workspace.slug}/reviews/{cr.review_code}/?tab=comments"

    for u in mentioned_users:
        try:
            create_notification(
                recipient=u,
                category=NotificationCategory.TASK,
                notification_type=NotificationType.TASK_ASSIGNED,
                title=f"{actor_name} mentioned you in Code Review {cr.review_code}",
                body=f"{actor_name} mentioned you on '{cr.title}': '{snippet}'",
                workspace=workspace,
                actor=request.user,
                action_url=review_url
            )
        except Exception as notif_err:
            logger.warning("Failed to create mention notification on review %s: %s", cr.review_code, notif_err)

        try:
            send_mention_email(
                user=u,
                actor=request.user,
                context_type="Code Review",
                context_title=f"{cr.review_code} - {cr.title}",
                snippet=snippet,
                action_url=review_url,
                workspace=workspace,
                target_type='code_review',
                target_id=str(cr.id),
                event_id=f"cr_comment_mention:{comment.id}:{u.id}",
            )
        except Exception as email_err:
            logger.warning("Failed to send mention email on review %s: %s", cr.review_code, email_err)

    if (
        parent_comment
        and parent_comment.author
        and parent_comment.author != request.user
        and parent_comment.author not in mentioned_users
        and has_active_workspace_access(parent_comment.author, workspace)
    ):
        try:
            create_notification(
                recipient=parent_comment.author,
                category=NotificationCategory.TASK,
                notification_type=NotificationType.TASK_ASSIGNED,
                title=f"{actor_name} replied to your comment on Code Review {cr.review_code}",
                body=f"{actor_name} replied: '{snippet}'",
                workspace=workspace,
                actor=request.user,
                action_url=review_url
            )
        except Exception as reply_err:
            logger.warning("Failed to create reply notification on review %s: %s", cr.review_code, reply_err)

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
        return JsonResponse({
            'status': 'success',
            'comment_id': str(comment.id),
            'is_reply': comment.is_reply,
            'parent_id': comment.parent_id
        })

    messages.success(request, "Reply posted." if parent_comment else "Comment posted successfully.")
    return redirect(f"{reverse('tasks:code_review_detail', kwargs={'slug': workspace.slug, 'review_code': cr.review_code})}?tab=comments")


@workspace_member_required
def code_review_comment_edit_view(request, slug, review_code, comment_id):
    """
    Edits a discussion comment on a code review.
    Authorized for the comment author or workspace Admin/Manager.
    """
    workspace = request.workspace
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    cr = get_object_or_404(CodeReviewRequest, review_code=review_code, task__workspace=workspace)
    comment = get_object_or_404(TaskComment, id=comment_id, code_review=cr)

    if comment.is_system:
        raise PermissionDenied("System audit records cannot be edited.")

    is_author = (request.user == comment.author)
    is_admin_or_manager = request.membership.role in [WorkspaceRole.ADMIN, WorkspaceRole.MANAGER]
    if not (is_author or is_admin_or_manager):
        raise PermissionDenied("You do not have permission to edit this comment.")

    new_content = request.POST.get('content', '').strip()
    if not new_content:
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({'status': 'error', 'message': 'Content cannot be empty.'}, status=400)
        messages.error(request, "Comment content cannot be empty.")
        return redirect(f"{reverse('tasks:code_review_detail', kwargs={'slug': workspace.slug, 'review_code': cr.review_code})}?tab=comments")

    if not isinstance(comment.metadata, dict):
        comment.metadata = {}

    comment.content = new_content
    comment.metadata['is_edited'] = True
    comment.metadata['edited_at'] = timezone.now().isoformat()
    comment.metadata['edited_by'] = str(request.user.id)
    comment.save(update_fields=['content', 'metadata', 'updated_at'])

    TaskActivity.objects.create(
        task=cr.task,
        actor=request.user,
        action=TaskActivity.Action.COMMENTED,
        message=f'Edited a comment on code review {cr.review_code}'
    )

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'status': 'success', 'content': new_content})

    messages.success(request, "Comment updated successfully.")
    return redirect(f"{reverse('tasks:code_review_detail', kwargs={'slug': workspace.slug, 'review_code': cr.review_code})}?tab=comments")


@workspace_member_required
def code_review_comment_delete_view(request, slug, review_code, comment_id):
    """
    Deletes a discussion comment on a code review.
    If comment has replies, soft-tombstones it. If leaf comment, permanently removes it.
    Authorized for the comment author or workspace Admin/Manager.
    """
    workspace = request.workspace
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    cr = get_object_or_404(CodeReviewRequest, review_code=review_code, task__workspace=workspace)
    comment = get_object_or_404(TaskComment, id=comment_id, code_review=cr)

    if comment.is_system:
        raise PermissionDenied("System audit records cannot be deleted.")

    is_author = (request.user == comment.author)
    is_admin_or_manager = request.membership.role in [WorkspaceRole.ADMIN, WorkspaceRole.MANAGER]
    if not (is_author or is_admin_or_manager):
        raise PermissionDenied("You do not have permission to delete this comment.")

    # Check for threaded replies
    has_replies = False
    sibling_comments = TaskComment.objects.filter(code_review=cr).exclude(id=comment.id)
    for sc in sibling_comments:
        if isinstance(sc.metadata, dict) and sc.metadata.get('parent_id') == str(comment.id):
            has_replies = True
            break

    if has_replies:
        if not isinstance(comment.metadata, dict):
            comment.metadata = {}
        comment.metadata['is_deleted'] = True
        comment.metadata['deleted_at'] = timezone.now().isoformat()
        comment.content = "_This comment was deleted._"
        comment.save(update_fields=['content', 'metadata', 'updated_at'])
    else:
        comment.delete()

    TaskActivity.objects.create(
        task=cr.task,
        actor=request.user,
        action=TaskActivity.Action.COMMENTED,
        message=f'Deleted a comment on code review {cr.review_code}'
    )

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return JsonResponse({'status': 'success'})

    messages.success(request, "Comment deleted.")
    return redirect(f"{reverse('tasks:code_review_detail', kwargs={'slug': workspace.slug, 'review_code': cr.review_code})}?tab=comments")


@workspace_member_required
def code_review_comment_react_view(request, slug, review_code, comment_id):
    """
    Toggles reaction (thumbs_up) on a code review comment.
    """
    workspace = request.workspace
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    cr = get_object_or_404(CodeReviewRequest, review_code=review_code, task__workspace=workspace)
    comment = get_object_or_404(TaskComment, id=comment_id, code_review=cr)

    if not isinstance(comment.metadata, dict):
        comment.metadata = {}

    reactions = comment.metadata.setdefault('reactions', {})
    thumbs_up = reactions.setdefault('thumbs_up', [])
    user_id_str = str(request.user.id)

    if user_id_str in thumbs_up:
        thumbs_up.remove(user_id_str)
        reacted = False
    else:
        thumbs_up.append(user_id_str)
        reacted = True

    comment.save(update_fields=['metadata', 'updated_at'])
    return JsonResponse({'status': 'ok', 'reacted': reacted, 'count': len(thumbs_up)})


@workspace_member_required
def code_review_lifecycle_view(request, slug, review_code):
    """
    Handles independent Code Review Lifecycle state transitions:
    - mark_merged: transitions review to MERGED when PR is merged.
    - close_review: closes review without merge.
    - reopen_review: reopens a closed/merged review back to IN_REVIEW.
    """
    workspace = request.workspace
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    cr = get_object_or_404(
        CodeReviewRequest.objects.select_related('task', 'task__workspace', 'requester', 'reviewer'),
        review_code=review_code,
        task__workspace=workspace
    )

    action = request.POST.get('action', '').strip()
    is_requester = (request.user == cr.requester)
    is_reviewer = (request.user == cr.reviewer)
    is_admin_or_manager = request.membership.role in [WorkspaceRole.ADMIN, WorkspaceRole.MANAGER]

    actor_name = request.user.full_name or request.user.email

    if action == 'mark_merged':
        if not (is_requester or is_admin_or_manager or is_reviewer):
            raise PermissionDenied("You do not have permission to mark this review as merged.")

        if cr.status == CodeReviewStatus.MERGED:
            messages.info(request, f"Review {cr.review_code} is already marked as Merged.")
            return redirect(f"{reverse('tasks:code_review_detail', kwargs={'slug': workspace.slug, 'review_code': cr.review_code})}?tab=comments")

        old_status_display = cr.get_status_display()
        cr.status = CodeReviewStatus.MERGED
        cr.save(update_fields=['status', 'updated_at'])

        # System comment on review timeline
        TaskComment.objects.create(
            task=cr.task,
            author=request.user,
            comment_type=TaskComment.CommentType.SYSTEM,
            system_event_type=TaskComment.SystemEventType.CODE_REVIEW_STATUS_CHANGED,
            code_review=cr,
            content=f"Code review {cr.review_code} marked as Merged into main by {actor_name}.",
            metadata={
                'event': 'merged',
                'old_status': old_status_display,
                'new_status': 'Merged',
                'actor': actor_name,
            }
        )

        # Task activity
        TaskActivity.objects.create(
            task=cr.task,
            actor=request.user,
            action=TaskActivity.Action.STATUS_CHANGED,
            old_value=old_status_display,
            new_value='Merged',
            message=f"Code review {cr.review_code} marked as Merged into main by {actor_name}."
        )

        messages.success(request, f"Code review {cr.review_code} has been marked as Merged.")

    elif action == 'close_review':
        if not (is_requester or is_admin_or_manager or is_reviewer):
            raise PermissionDenied("You do not have permission to close this review.")

        old_status_display = cr.get_status_display()
        cr.status = CodeReviewStatus.CLOSED
        cr.save(update_fields=['status', 'updated_at'])

        TaskComment.objects.create(
            task=cr.task,
            author=request.user,
            comment_type=TaskComment.CommentType.SYSTEM,
            system_event_type=TaskComment.SystemEventType.CODE_REVIEW_STATUS_CHANGED,
            code_review=cr,
            content=f"Code review {cr.review_code} closed without merge by {actor_name}.",
            metadata={
                'event': 'closed',
                'old_status': old_status_display,
                'new_status': 'Closed',
                'actor': actor_name,
            }
        )

        TaskActivity.objects.create(
            task=cr.task,
            actor=request.user,
            action=TaskActivity.Action.STATUS_CHANGED,
            old_value=old_status_display,
            new_value='Closed',
            message=f"Code review {cr.review_code} closed by {actor_name}."
        )

        messages.info(request, f"Code review {cr.review_code} has been closed.")

    elif action == 'reopen_review':
        if not (is_requester or is_admin_or_manager or is_reviewer):
            raise PermissionDenied("You do not have permission to reopen this review.")

        old_status_display = cr.get_status_display()
        cr.status = CodeReviewStatus.IN_REVIEW
        cr.save(update_fields=['status', 'updated_at'])

        TaskComment.objects.create(
            task=cr.task,
            author=request.user,
            comment_type=TaskComment.CommentType.SYSTEM,
            system_event_type=TaskComment.SystemEventType.CODE_REVIEW_STATUS_CHANGED,
            code_review=cr,
            content=f"Code review {cr.review_code} reopened as In Review by {actor_name}.",
            metadata={
                'event': 'reopened',
                'old_status': old_status_display,
                'new_status': 'In Review',
                'actor': actor_name,
            }
        )

        TaskActivity.objects.create(
            task=cr.task,
            actor=request.user,
            action=TaskActivity.Action.STATUS_CHANGED,
            old_value=old_status_display,
            new_value='In Review',
            message=f"Code review {cr.review_code} reopened as In Review by {actor_name}."
        )

        messages.success(request, f"Code review {cr.review_code} reopened as In Review.")

    else:
        messages.error(request, f"Unrecognized lifecycle action: '{action}'")

    return redirect(f"{reverse('tasks:code_review_detail', kwargs={'slug': workspace.slug, 'review_code': cr.review_code})}?tab=comments")


@workspace_member_required
def code_review_start_view(request, slug, review_code):
    """
    Transitions a code review from REQUESTED (Pending) or CHANGES_REQUESTED to IN_REVIEW.
    Authorized for the assigned reviewer or workspace admin/manager.
    """
    workspace = request.workspace
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    cr = get_object_or_404(
        CodeReviewRequest.objects.select_related('task', 'task__workspace', 'reviewer', 'requester'),
        review_code=review_code,
        task__workspace=workspace
    )

    is_reviewer = (request.user == cr.reviewer)
    is_manager = request.membership.role in [WorkspaceRole.ADMIN, WorkspaceRole.MANAGER]
    if not (is_reviewer or is_manager or request.user == cr.requester):
        raise PermissionDenied("You do not have permission to start this review.")

    if cr.status in [CodeReviewStatus.REQUESTED, CodeReviewStatus.CHANGES_REQUESTED]:
        try:
            update_code_review_status(cr, actor=request.user, new_status=CodeReviewStatus.IN_REVIEW)
            messages.success(request, f"Review {cr.review_code} is now In Review.")
        except Exception as e:
            logger.exception("Failed to start review %s: %s", cr.review_code, e)
            messages.error(request, f"Failed to start review: {e}")
    else:
        messages.info(request, f"Review is already {cr.get_status_display()}.")

    return redirect('tasks:code_review_detail', slug=workspace.slug, review_code=cr.review_code)


@workspace_member_required
def code_review_decision_view(request, slug, review_code):
    """
    Submits an authoritative review decision (Approved, Changes Requested, Rejected)
    for a CodeReviewRequest within the active workspace.
    """
    workspace = request.workspace
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    cr = get_object_or_404(
        CodeReviewRequest.objects.select_related('task', 'task__workspace', 'reviewer', 'requester'),
        review_code=review_code,
        task__workspace=workspace
    )

    decision = request.POST.get('decision', '').strip()
    message = request.POST.get('message', '').strip()
    verified_gates_raw = request.POST.get('verified_gates', '')
    verified_gates = []
    if verified_gates_raw:
        import json
        try:
            parsed = json.loads(verified_gates_raw)
            if isinstance(parsed, list):
                verified_gates = [str(g).strip() for g in parsed if str(g).strip()]
        except Exception:
            pass

    try:
        updated_cr = submit_code_review_decision(
            code_review_id=cr.id,
            actor=request.user,
            decision=decision,
            message=message,
            verified_gates=verified_gates
        )
        messages.success(request, f"Review decision '{updated_cr.get_status_display()}' recorded successfully.")
    except (ValidationError, PermissionDenied) as e:
        messages.error(request, str(e.message if hasattr(e, 'message') else e))
    except Exception as e:
        logger.exception("Failed to submit review decision: %s", e)
        messages.error(request, f"Failed to submit review decision: {e}")

    return redirect(f"{reverse('tasks:code_review_detail', kwargs={'slug': workspace.slug, 'review_code': cr.review_code})}?tab=comments")


@workspace_member_required
def markdown_preview_view(request, slug):
    """
    Renders preview of markdown text with bleach sanitization and table support.
    """
    import json
    from core.templatetags.rich_text import render_rich_text
    if request.method == 'POST':
        content = ''
        if request.content_type == 'application/json':
            try:
                body = json.loads(request.body.decode('utf-8'))
                content = body.get('content', '')
            except Exception:
                content = ''
        else:
            content = request.POST.get('content', '')

        html = render_rich_text(content)
        return JsonResponse({'status': 'ok', 'html': str(html)})
    return HttpResponseBadRequest("POST required")


@workspace_member_required
def task_status_update_view(request, slug, task_code):
    """
    Rapid status transition endpoint used by Kanban cards and detail header.
    Expects POST request with 'status'.
    """
    if request.method != 'POST':
        return HttpResponseBadRequest("Method not allowed. POST required.")

    workspace = request.workspace
    clean_code = task_code.lstrip('#')
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)

    is_ajax = (
        request.headers.get('x-requested-with') == 'XMLHttpRequest' or
        request.content_type == 'application/json' or
        request.GET.get('format') == 'json'
    )

    from core.utils import safe_redirect
    fallback_url = reverse('tasks:task_detail', kwargs={'slug': workspace.slug, 'task_code': task.task_code})

    new_status = request.POST.get('status', '').strip()
    if new_status == 'BACKLOG':
        if not can_user_perform_action(request.user, workspace, 'sprint.manage', membership=request.membership):
            denial_msg = 'Permission denied. Only workspace Admins and Managers can move tasks to Backlog.'
            if is_ajax:
                return JsonResponse({'success': False, 'message': denial_msg}, status=403)
            raise PermissionDenied(denial_msg)
        try:
            old_sprint_display = task.sprint_display
            old_status = task.status
            old_status_display = task.get_status_display()
            is_already_backlog = (old_sprint_display == 'Backlog' and task.status == TaskStatus.TODO)

            if not is_already_backlog:
                from django.db import transaction
                with transaction.atomic():
                    task.sprint_ref = None
                    task.sprint = 'Backlog'
                    task.status = TaskStatus.TODO
                    task.save(update_fields=['sprint_ref', 'sprint', 'status', 'updated_at'])

                    actor_name = (request.user.full_name or request.user.username or request.user.email) if request.user else "System"

                    # 1. Auditable Activity Record
                    TaskActivity.objects.create(
                        task=task,
                        actor=request.user,
                        action=TaskActivity.Action.STATUS_CHANGED,
                        old_value=old_sprint_display if old_sprint_display != 'Backlog' else old_status_display,
                        new_value='Backlog',
                        message="Moved task to Backlog."
                    )

                    # 2. System-generated Comment in Comments tab
                    TaskComment.objects.create(
                        task=task,
                        author=request.user,
                        comment_type=TaskComment.CommentType.SYSTEM,
                        system_event_type=getattr(TaskComment.SystemEventType, 'TASK_STATUS_CHANGED', 'TASK_STATUS_CHANGED'),
                        content=f"{actor_name} moved the task to Backlog.",
                        metadata={
                            'task_code': task.task_code,
                            'title': task.title,
                            'old_status': old_status_display,
                            'new_status': 'Backlog',
                            'old_sprint': old_sprint_display,
                            'new_sprint': 'Backlog',
                            'actor': actor_name,
                            'changed_by': actor_name,
                            'actor_id': str(request.user.id) if request.user else None,
                        }
                    )

                    # Notify reporter of status update
                    try:
                        from notifications.services import create_notification
                        from notifications.models import NotificationCategory, NotificationType
                        if task.reporter and request.user and task.reporter.id != request.user.id:
                            create_notification(
                                recipient=task.reporter,
                                category=NotificationCategory.TASK,
                                notification_type=NotificationType.TASK_STATUS_CHANGED,
                                title=f"Task #{task.task_code} Status: Backlog",
                                body=f"Task '{task.title}' was moved to Backlog by {actor_name}",
                                workspace=task.workspace,
                                actor=request.user,
                                action_url=task.get_absolute_url()
                            )
                    except Exception:
                        pass

            messages.success(request, f"Task #{task.task_code} moved to Backlog.")
            if is_ajax:
                return JsonResponse({
                    'success': True,
                    'task_code': task.task_code,
                    'new_status': 'BACKLOG',
                    'new_status_display': 'Backlog'
                })
            return safe_redirect(request, request.POST.get('next'), fallback=fallback_url)
        except Exception as e:
            logger.exception("Error moving task %s to backlog: %s", task_code, e)
            if is_ajax:
                return JsonResponse({'success': False, 'message': 'Failed to move task to backlog.'}, status=500)
            messages.error(request, "Failed to move task to backlog.")
            return safe_redirect(request, request.POST.get('next'), fallback=fallback_url)
    elif new_status not in dict(TaskStatus.choices):
        if is_ajax:
            return JsonResponse({'success': False, 'message': 'Invalid task status.'}, status=400)
        return HttpResponseBadRequest("Invalid task status.")

    if new_status == TaskStatus.TODO and task.sprint_display == 'Backlog':
        if not can_user_perform_action(request.user, workspace, 'sprint.manage', membership=request.membership):
            denial_msg = 'Permission denied. Only workspace Admins and Managers can promote Backlog tasks into a sprint.'
            if is_ajax:
                return JsonResponse({'success': False, 'message': denial_msg}, status=403)
            raise PermissionDenied(denial_msg)
        active_sprint = Sprint.objects.filter(workspace=workspace, status=SprintStatus.ACTIVE).first()
        if active_sprint:
            task.sprint_ref = active_sprint
            task.sprint = active_sprint.name
        else:
            planned_sprint = Sprint.objects.filter(workspace=workspace, status=SprintStatus.PLANNING).first()
            if planned_sprint:
                task.sprint_ref = planned_sprint
                task.sprint = planned_sprint.name
            else:
                task.sprint = 'Sprint 01'
        task.save(update_fields=['sprint_ref', 'sprint', 'updated_at'])
        if task.status != TaskStatus.TODO:
            change_task_status(task, request.user, TaskStatus.TODO)
        else:
            actor_name = (request.user.full_name or request.user.username or request.user.email) if request.user else "System"
            from django.db import transaction
            with transaction.atomic():
                TaskActivity.objects.create(
                    task=task,
                    actor=request.user,
                    action=TaskActivity.Action.STATUS_CHANGED,
                    old_value='Backlog',
                    new_value=TaskStatus.TODO,
                    message=f"Moved task to To Do ({task.sprint_display})."
                )
                TaskComment.objects.create(
                    task=task,
                    author=request.user,
                    comment_type=TaskComment.CommentType.SYSTEM,
                    system_event_type=getattr(TaskComment.SystemEventType, 'TASK_STATUS_CHANGED', 'TASK_STATUS_CHANGED'),
                    content=f"{actor_name} changed the task status from Backlog to To Do.",
                    metadata={
                        'task_code': task.task_code,
                        'title': task.title,
                        'old_status': 'Backlog',
                        'new_status': 'To Do',
                        'actor': actor_name,
                        'changed_by': actor_name,
                        'actor_id': str(request.user.id) if request.user else None,
                    }
                )
        messages.success(request, f"Task #{task.task_code} moved to To Do.")
        if is_ajax:
            return JsonResponse({
                'success': True,
                'task_code': task.task_code,
                'new_status': TaskStatus.TODO,
                'new_status_display': 'To Do'
            })
        return safe_redirect(request, request.POST.get('next'), fallback=fallback_url)

    if new_status != task.status:
        try:
            change_task_status(task, request.user, new_status)
            messages.success(request, f"Task #{task.task_code} status updated to {task.get_status_display()}.")
        except (ValidationError, ValueError) as e:
            # Expected client/validation error
            user_msg = "Invalid task status."
            if isinstance(e, ValidationError):
                if hasattr(e, 'message') and e.message:
                    user_msg = str(e.message)
                elif hasattr(e, 'messages') and e.messages:
                    user_msg = str(e.messages[0])
                elif hasattr(e, 'message_dict') and e.message_dict:
                    first_val = next(iter(e.message_dict.values()))
                    user_msg = str(first_val[0] if isinstance(first_val, list) and first_val else first_val)
            elif isinstance(e, ValueError):
                user_msg = str(e) if "Invalid status" in str(e) else "Invalid task status."

            logger.warning("Validation error updating status for task %s to %s: %s", task_code, new_status, e)
            if is_ajax:
                return JsonResponse({'success': False, 'message': user_msg}, status=400)
            messages.error(request, user_msg)
            return HttpResponseBadRequest(user_msg)
        except Exception as e:
            # Unexpected server error: log details server-side only and return generic message
            logger.exception("Unexpected error updating status for task %s: %s", task_code, e)
            if is_ajax:
                return JsonResponse(
                    {'success': False, 'message': 'An unexpected error occurred while updating task status.'},
                    status=500
                )
            messages.error(request, "An unexpected error occurred while updating task status.")
            return safe_redirect(request, request.POST.get('next'), fallback=fallback_url)

    # If explicit AJAX or JSON requested, return JSON
    if is_ajax:
        return JsonResponse({
            'success': True,
            'task_code': task.task_code,
            'new_status': task.status,
            'new_status_display': task.get_status_display()
        })

    return safe_redirect(request, request.POST.get('next'), fallback=fallback_url)


@workspace_member_required
def task_activity_view(request, slug, task_code):
    """
    Dedicated chronological text-based task history view.
    Follows blueprint rule: 'Chronological text-based task history. Rule: Do not introduce radar/graph charts.'
    """
    workspace = request.workspace
    membership = request.membership

    clean_code = task_code.lstrip('#')
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)
    activities = task.activities.select_related('actor').order_by('-created_at')

    context = {
        'workspace': workspace,
        'membership': membership,
        'task': task,
        'activities': activities,
    }
    return render(request, 'tasks/task_activity.html', context)


@login_required
def my_tasks_view(request):
    """
    Cross-workspace personal task view:
    Shows all active tasks assigned to the current user across authorized workspaces.
    """
    # Fetch user's active workspaces
    active_memberships = WorkspaceMembership.objects.filter(
        user=request.user,
        status=MembershipStatus.ACTIVE,
        workspace__status='ACTIVE'
    ).select_related('workspace')

    workspace_ids = [m.workspace_id for m in active_memberships]

    tasks_qs = Task.objects.filter(
        workspace_id__in=workspace_ids,
        assignee=request.user
    ).select_related('workspace')

    q = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()
    priority_filter = request.GET.get('priority', '').strip()
    workspace_filter = request.GET.get('workspace', '').strip()

    if q:
        clean_code_q = q.lstrip('#')
        tasks_qs = tasks_qs.filter(
            Q(task_code__icontains=clean_code_q) |
            Q(title__icontains=q) |
            Q(description__icontains=q)
        )

    if status_filter and status_filter in dict(TaskStatus.choices):
        tasks_qs = tasks_qs.filter(status=status_filter)
    if priority_filter and priority_filter in dict(TaskPriority.choices):
        tasks_qs = tasks_qs.filter(priority=priority_filter)
    if workspace_filter:
        tasks_qs = tasks_qs.filter(workspace__slug=workspace_filter)

    # Counts
    all_my_tasks = Task.objects.filter(workspace_id__in=workspace_ids, assignee=request.user)
    counts = {
        'total': all_my_tasks.count(),
        'todo': all_my_tasks.filter(status=TaskStatus.TODO).count(),
        'in_progress': all_my_tasks.filter(status=TaskStatus.IN_PROGRESS).count(),
        'review': all_my_tasks.filter(status=TaskStatus.CODE_REVIEW).count(),
        'testing': all_my_tasks.filter(status=TaskStatus.TESTING).count(),
        'done': all_my_tasks.filter(status=TaskStatus.DONE).count(),
    }

    paginator = Paginator(tasks_qs, 15)
    page_number = request.GET.get('page', 1)
    try:
        tasks_page = paginator.page(page_number)
    except (PageNotAnInteger, EmptyPage):
        tasks_page = paginator.page(1)

    context = {
        'tasks': tasks_page,
        'counts': counts,
        'active_memberships': active_memberships,
        'current_q': q,
        'current_status': status_filter,
        'current_priority': priority_filter,
        'current_workspace': workspace_filter,
        'TaskStatus': TaskStatus,
        'TaskPriority': TaskPriority,
    }
    return render(request, 'tasks/my_tasks.html', context)


@login_required
def tasks_redirect_router(request):
    """
    Global /tasks/ entrypoint router:
    If user belongs to workspaces, direct them to their primary workspace's task list,
    otherwise to /tasks/my/.
    """
    first_membership = WorkspaceMembership.objects.filter(
        user=request.user,
        status=MembershipStatus.ACTIVE,
        workspace__status='ACTIVE'
    ).select_related('workspace').first()

    if first_membership:
        return redirect('tasks:task_list', slug=first_membership.workspace.slug)
    return redirect('tasks:my_tasks')


@workspace_member_required
def task_delete_view(request, slug, task_code):
    """
    Delete task endpoint: restricted strictly to Manager and Admin roles.
    Raises PermissionDenied (403) for Contributors.
    """
    workspace = request.workspace
    membership = request.membership

    # Strict server-side RBAC: only Admin and Manager can delete
    if not membership.can_manage_content:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Only workspace Managers and Administrators can delete tasks.")

    clean_code = task_code.lstrip('#').replace('T-', '').replace('t-', '')
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)

    if request.method == 'POST':
        task_title = task.title
        code = task.task_code
        task.delete()
        messages.success(request, f"Task T-{code} '{task_title}' was permanently deleted.")
        return redirect('tasks:task_list', slug=workspace.slug)

    context = {
        'workspace': workspace,
        'membership': membership,
        'task': task,
    }
    return render(request, 'tasks/task_confirm_delete.html', context)


@workspace_member_required
def task_comment_add_view(request, slug, task_code):
    """
    Post a new user comment, threaded reply, or reviewer feedback on a task.
    Supports parent_id in metadata (zero-migration threaded discussion).
    Saves comment, creates a TaskActivity entry, notifies mentioned users/parents,
    and returns JSON (if AJAX) or redirects back to Comments tab.
    """
    if request.method != 'POST':
        return redirect('tasks:task_detail', slug=slug, task_code=task_code)

    workspace = request.workspace
    clean_code = task_code.lstrip('#').replace('T-', '').replace('t-', '')
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)

    content = request.POST.get('content', '').strip()
    code_review_id = request.POST.get('code_review') or request.POST.get('code_review_id')
    parent_id = request.POST.get('parent_id', '').strip()
    
    code_review = None
    if code_review_id:
        code_review = CodeReviewRequest.objects.filter(id=code_review_id, task=task).first()

    parent_comment = None
    comment_metadata = {}

    # Strict zero-migration parent validation:
    # Must exist, must belong to the exact same task and workspace, cannot be a system comment
    if parent_id:
        try:
            parent_comment = TaskComment.objects.filter(id=parent_id, task=task, task__workspace=workspace).first()
            is_parent_deleted = bool(parent_comment.metadata.get('is_deleted', False)) if parent_comment and isinstance(parent_comment.metadata, dict) else False
            if parent_comment and not parent_comment.is_system and not is_parent_deleted:
                comment_metadata['parent_id'] = str(parent_comment.id)
            else:
                if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
                    return JsonResponse({'status': 'error', 'message': 'Parent comment not found or ineligible for reply.'}, status=400)
                messages.error(request, "Parent comment not found or ineligible for reply.")
                return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=comments")
        except Exception:
            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
                return JsonResponse({'status': 'error', 'message': 'Invalid parent comment identifier.'}, status=400)
            messages.error(request, "Invalid parent comment identifier.")
            return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=comments")

    if content:
        with transaction.atomic():
            comment = TaskComment.objects.create(
                task=task,
                author=request.user,
                comment_type=TaskComment.CommentType.USER,
                code_review=code_review,
                content=content,
                metadata=comment_metadata
            )
            snippet = content[:60] + ('...' if len(content) > 60 else '')
            if parent_comment:
                parent_author = parent_comment.author.full_name if parent_comment.author else "team member"
                activity_msg = f'Replied to {parent_author}: "{snippet}"'
            elif code_review:
                activity_msg = f'Added reviewer feedback on {code_review.review_code}: "{snippet}"'
            else:
                activity_msg = f'Added a comment: "{snippet}"'

            TaskActivity.objects.create(
                task=task,
                actor=request.user,
                action=TaskActivity.Action.COMMENTED,
                message=activity_msg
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

        actor_name = request.user.full_name or request.user.email
        if mentioned_users:
            for u in mentioned_users:
                try:
                    create_notification(
                        recipient=u,
                        category=NotificationCategory.TASK,
                        notification_type=NotificationType.TASK_ASSIGNED,
                        title=f"{actor_name} mentioned you in Task #{task.task_code}",
                        body=f"{actor_name} mentioned you in a comment on '{task.title}'",
                        workspace=workspace,
                        actor=request.user,
                        action_url=f"/tasks/w/{workspace.slug}/{task.task_code}/?tab=comments"
                    )
                except Exception as notif_err:
                    logger.warning("Failed to create mention notification for user %s on task %s: %s", getattr(u, 'id', None), task.task_code, notif_err)

                try:
                    send_mention_email(
                        user=u,
                        actor=request.user,
                        context_type="Task",
                        context_title=f"#{task.task_code} - {task.title}",
                        snippet=snippet,
                        action_url=f"/tasks/w/{workspace.slug}/{task.task_code}/?tab=comments",
                        workspace=workspace,
                        target_type='task',
                        target_id=str(task.id),
                        event_id=f"task_comment_mention:{comment.id}:{u.id}",
                    )
                except Exception as email_err:
                    logger.warning("Failed to send mention email for user %s on task %s: %s", getattr(u, 'id', None), task.task_code, email_err)

        # Notify parent comment author if not mentioned already, not the actor, and still authorized in workspace
        if (
            parent_comment
            and parent_comment.author
            and parent_comment.author != request.user
            and parent_comment.author not in mentioned_users
            and has_active_workspace_access(parent_comment.author, workspace)
        ):
            try:
                create_notification(
                    recipient=parent_comment.author,
                    category=NotificationCategory.TASK,
                    notification_type=NotificationType.TASK_ASSIGNED,
                    title=f"{actor_name} replied to your comment on Task #{task.task_code}",
                    body=f"{actor_name} replied: '{snippet}'",
                    workspace=workspace,
                    actor=request.user,
                    action_url=f"/tasks/w/{workspace.slug}/{task.task_code}/?tab=comments"
                )
            except Exception as reply_notif_err:
                logger.warning("Failed to create reply notification for parent author %s on task %s: %s", getattr(parent_comment.author, 'id', None), task.task_code, reply_notif_err)
            try:
                from notifications.email_service import send_comment_email
                send_comment_email(
                    user=parent_comment.author,
                    actor=request.user,
                    context_title=f"Task #{task.task_code} - {task.title}",
                    snippet=snippet,
                    action_url=f"/tasks/w/{workspace.slug}/{task.task_code}/?tab=comments",
                    workspace=workspace,
                    target_type='task',
                    target_id=str(task.id),
                    event_id=f"task_comment_reply:{comment.id}:{parent_comment.author.id}",
                    is_reply=True,
                )
            except Exception as reply_email_err:
                logger.warning("Failed to send reply email for parent author %s on task %s: %s", getattr(parent_comment.author, 'id', None), task.task_code, reply_email_err)

        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
            return JsonResponse({
                'status': 'success',
                'comment_id': str(comment.id),
                'is_reply': comment.is_reply,
                'parent_id': comment.parent_id
            })

        messages.success(request, "Reply posted." if parent_comment else "Comment posted successfully.")
    else:
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
            return JsonResponse({'status': 'error', 'message': 'Comment content cannot be empty.'}, status=400)
        messages.error(request, "Comment content cannot be empty.")

    return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=comments")


@workspace_member_required
def task_comment_edit_view(request, slug, task_code, comment_id):
    """
    Edit a normal user comment.
    System-generated comments cannot be edited by normal users.
    Only the comment author or workspace Admin/Manager can edit.
    Records edit history in comment.metadata['edit_history'] and logs TaskActivity.
    """
    workspace = request.workspace
    membership = request.membership

    clean_code = task_code.lstrip('#').replace('T-', '').replace('t-', '')
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)
    comment = get_object_or_404(TaskComment, id=comment_id, task=task)

    if comment.is_system:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("System-generated comments cannot be edited.")

    if bool(comment.metadata.get('is_deleted', False)) if isinstance(comment.metadata, dict) else False:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Deleted comments cannot be edited.")

    if request.user != comment.author and not membership.can_manage_content:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You do not have permission to edit this comment.")

    if request.method == 'POST':
        content = request.POST.get('content', '').strip()
        if not content:
            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
                return JsonResponse({'status': 'error', 'message': 'Comment content cannot be empty.'}, status=400)
            messages.error(request, "Comment content cannot be empty.")
        elif content == comment.content:
            # Unchanged content: skip activity logging and redundant update
            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
                return JsonResponse({'status': 'success', 'content': comment.content})
            messages.info(request, "No changes were made to the comment.")
        else:
            old_content = comment.content
            old_snippet = (old_content[:60] + '...') if len(old_content) > 60 else old_content
            new_snippet = (content[:60] + '...') if len(content) > 60 else content

            with transaction.atomic():
                comment.content = content
                meta = dict(comment.metadata or {})
                meta['is_edited'] = True

                # Record versioned edit history in metadata
                edit_history = list(meta.get('edit_history', []))
                edit_history.append({
                    'previous_content': old_content,
                    'edited_at': timezone.now().isoformat(),
                    'edited_by': str(request.user.id),
                    'editor_name': request.user.full_name or request.user.username,
                })
                meta['edit_history'] = edit_history
                comment.metadata = meta
                comment.save(update_fields=['content', 'metadata', 'updated_at'])

                author_name = comment.author.full_name or comment.author.username if comment.author else "team member"
                if request.user == comment.author:
                    activity_msg = f'Edited comment: "{new_snippet}"'
                else:
                    activity_msg = f'Edited {author_name}\'s comment: "{new_snippet}"'

                TaskActivity.objects.create(
                    task=task,
                    actor=request.user,
                    action=TaskActivity.Action.COMMENTED,
                    old_value=old_snippet,
                    new_value=new_snippet,
                    message=activity_msg
                )

            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
                return JsonResponse({'status': 'success', 'content': comment.content})
            messages.success(request, "Comment updated successfully.")

    return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=comments")


@workspace_member_required
def task_comment_delete_view(request, slug, task_code, comment_id):
    """
    Delete a comment with thread integrity protection:
    If comment has replies, soft-tombstone it so replies remain in place.
    If comment has no replies, hard-delete it.
    In both cases, record a TaskActivity audit log.
    System comments cannot be deleted.
    """
    workspace = request.workspace
    membership = request.membership

    clean_code = task_code.lstrip('#').replace('T-', '').replace('t-', '')
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)
    comment = get_object_or_404(TaskComment, id=comment_id, task=task)

    if comment.is_system:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("System-generated comments cannot be deleted.")

    if bool(comment.metadata.get('is_deleted', False)) if isinstance(comment.metadata, dict) else False:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Comment is already deleted.")

    if request.user != comment.author and not membership.can_manage_content:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You do not have permission to delete this comment.")

    if request.method == 'POST':
        author_name = comment.author.full_name or comment.author.username if comment.author else "team member"
        snippet = (comment.content[:60] + '...') if len(comment.content) > 60 else comment.content

        # Check if any replies point to this comment
        comment_id_str = str(comment.id)
        has_replies = any(
            isinstance(c.metadata, dict) and c.metadata.get('parent_id') == comment_id_str
            for c in task.comments.all()
        )

        with transaction.atomic():
            if has_replies:
                # Soft-tombstone to preserve thread hierarchy
                meta = dict(comment.metadata or {})
                meta['is_deleted'] = True
                meta['deleted_at'] = timezone.now().isoformat()
                meta['deleted_by'] = str(request.user.id)
                meta['deleted_by_name'] = request.user.full_name or request.user.username
                comment.metadata = meta
                comment.content = "[This comment has been deleted]"
                comment.save(update_fields=['content', 'metadata', 'updated_at'])
            else:
                # Leaf comment with no replies: safe to hard-delete
                comment.delete()

            # Record auditable deletion activity
            if request.user == comment.author:
                activity_msg = f'Deleted comment: "{snippet}"'
            else:
                activity_msg = f'Deleted {author_name}\'s comment: "{snippet}"'

            TaskActivity.objects.create(
                task=task,
                actor=request.user,
                action=TaskActivity.Action.COMMENTED,
                old_value=author_name,
                new_value="[Deleted]",
                message=activity_msg
            )

        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
            return JsonResponse({'status': 'success', 'message': 'Comment removed.', 'is_tombstoned': has_replies})
        messages.success(request, "Comment removed.")

    return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=comments")


@workspace_member_required
def task_comment_react_view(request, slug, task_code, comment_id):
    """
    Toggle thumbs_up reaction on a user comment via comment.metadata['reactions'].
    Zero-migration approach storing list of user IDs in metadata['reactions']['thumbs_up'].
    """
    if request.method != 'POST':
        return redirect('tasks:task_detail', slug=slug, task_code=task_code)

    workspace = request.workspace
    clean_code = task_code.lstrip('#').replace('T-', '').replace('t-', '')
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)
    comment = get_object_or_404(TaskComment, id=comment_id, task=task)

    if comment.is_system:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("System-generated events cannot be reacted to.")

    if bool(comment.metadata.get('is_deleted', False)) if isinstance(comment.metadata, dict) else False:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("Deleted comments cannot be reacted to.")

    reaction_type = request.POST.get('reaction', 'thumbs_up')
    meta = dict(comment.metadata or {})
    reactions = dict(meta.get('reactions', {}))
    user_list = list(reactions.get(reaction_type, []))

    user_id_str = str(request.user.id)
    if user_id_str in user_list:
        user_list.remove(user_id_str)
        has_reacted = False
    else:
        user_list.append(user_id_str)
        has_reacted = True

    reactions[reaction_type] = user_list
    meta['reactions'] = reactions
    comment.metadata = meta
    comment.save(update_fields=['metadata'])

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
        return JsonResponse({
            'status': 'success',
            'reaction': reaction_type,
            'count': len(user_list),
            'has_reacted': has_reacted
        })

    return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=comments")


@workspace_member_required
def task_bug_attach_view(request, slug, task_code):
    """
    Attaches an existing workspace bug to this task.
    Enforces atomic transaction and updates Comments + Activity.
    """
    workspace = request.workspace
    clean_code = task_code.lstrip('#').replace('T-', '').replace('t-', '')
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)

    if request.method == 'POST':
        bug_id = request.POST.get('bug_id')
        bug_code = request.POST.get('bug_code')
        from bugs.models import Bug
        bug = None
        if bug_id:
            bug = Bug.objects.filter(workspace=workspace, id=bug_id).first()
        elif bug_code:
            code_str = bug_code.strip()
            if ' — ' in code_str:
                code_str = code_str.split(' — ')[0].strip()
            elif ' - ' in code_str:
                code_str = code_str.split(' - ')[0].strip()

            normalized_code = code_str.upper()
            if not normalized_code.startswith('B-') and normalized_code.isdigit():
                normalized_code = f"B-{normalized_code}"

            from django.db.models import Q
            bug = Bug.objects.filter(
                workspace=workspace
            ).filter(
                Q(bug_code__iexact=code_str) | 
                Q(bug_code__iexact=normalized_code)
            ).first()

        if not bug:
            messages.error(request, "Bug not found or does not belong to this workspace.")
        elif bug.linked_task_id == task.id:
            messages.info(request, f"Bug {bug.bug_code} is already linked to this task.")
        else:
            try:
                attach_bug_to_task(task=task, bug=bug, actor=request.user)
                messages.success(request, f"Bug {bug.bug_code} successfully attached to task #{task.task_code}.")
            except Exception as e:
                logger.exception("Failed to attach bug to task %s: %s", getattr(task, 'id', None), e)
                messages.error(request, "Failed to attach bug. An unexpected error occurred.")

    return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=defects")


@workspace_member_required
def task_bug_detach_view(request, slug, task_code, bug_code=None, bug_id=None):
    """
    Detaches a bug from this task.
    Updates Comments + Activity.
    """
    workspace = request.workspace
    clean_code = task_code.lstrip('#').replace('T-', '').replace('t-', '')
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)

    if request.method == 'POST':
        import uuid
        from bugs.models import Bug
        identifier = bug_code or bug_id
        try:
            val_uuid = uuid.UUID(str(identifier))
            bug = get_object_or_404(Bug, workspace=workspace, id=val_uuid, linked_task=task)
        except (ValueError, AttributeError):
            bug = get_object_or_404(Bug, workspace=workspace, bug_code=identifier, linked_task=task)

        try:
            detach_bug_from_task(task=task, bug=bug, actor=request.user)
            messages.success(request, f"Bug {bug.bug_code} detached from task #{task.task_code}.")
        except Exception as e:
            logger.exception("Failed to detach bug from task %s: %s", getattr(task, 'id', None), e)
            messages.error(request, "Failed to detach bug. An unexpected error occurred.")

    return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=defects")


@workspace_member_required
def subtask_create_view(request, slug, task_code):
    """
    Create a new subtask under the given task.
    Supports both JSON/AJAX and traditional POST.
    """
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    workspace = request.workspace
    clean_code = task_code.lstrip('#').replace('T-', '').replace('t-', '')
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)

    title = ''
    if request.content_type == 'application/json':
        try:
            import json
            data = json.loads(request.body)
            title = data.get('title', '').strip()
        except (ValueError, TypeError):
            title = ''
    else:
        title = request.POST.get('title', '').strip()

    if not title:
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.content_type == 'application/json':
            return JsonResponse({'success': False, 'error': 'Title is required'}, status=400)
        messages.error(request, "Subtask title cannot be empty.")
        return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=subtasks")

    st = create_subtask(task=task, title=title, actor=request.user)

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.content_type == 'application/json':
        return JsonResponse({
            'success': True,
            'subtask': {
                'id': str(st.id),
                'title': st.title,
                'is_completed': st.is_completed,
                'order': st.order,
            },
            'total_count': task.subtask_count,
            'completed_count': task.completed_subtask_count,
            'progress_percentage': task.subtask_progress_percentage,
        })

    messages.success(request, f"Added subtask '{st.title}'.")
    return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=subtasks")


@workspace_member_required
def subtask_toggle_view(request, slug, task_code, subtask_id):
    """
    Toggle completion status of a subtask.
    Returns updated progress metrics for real-time UI updates.
    """
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    workspace = request.workspace
    clean_code = task_code.lstrip('#').replace('T-', '').replace('t-', '')
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)
    st = get_object_or_404(Subtask, id=subtask_id, task=task)

    st = toggle_subtask(task=task, subtask_id=subtask_id, actor=request.user)

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.content_type == 'application/json' or request.GET.get('format') == 'json':
        return JsonResponse({
            'success': True,
            'subtask_id': str(st.id),
            'is_completed': st.is_completed,
            'total_count': task.subtask_count,
            'completed_count': task.completed_subtask_count,
            'progress_percentage': task.subtask_progress_percentage,
        })

    return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=subtasks")


@workspace_member_required
def subtask_delete_view(request, slug, task_code, subtask_id):
    """
    Delete a subtask.
    """
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    workspace = request.workspace
    clean_code = task_code.lstrip('#').replace('T-', '').replace('t-', '')
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)
    st = get_object_or_404(Subtask, id=subtask_id, task=task)

    delete_subtask(task=task, subtask_id=subtask_id, actor=request.user)

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.content_type == 'application/json' or request.GET.get('format') == 'json':
        return JsonResponse({
            'success': True,
            'subtask_id': str(subtask_id),
            'total_count': task.subtask_count,
            'completed_count': task.completed_subtask_count,
            'progress_percentage': task.subtask_progress_percentage,
        })

    messages.success(request, "Subtask deleted.")
    return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=subtasks")


@workspace_member_required
def subtask_update_view(request, slug, task_code, subtask_id):
    """
    Update a subtask's title.
    Supports both JSON/AJAX and traditional POST.
    """
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    workspace = request.workspace
    clean_code = task_code.lstrip('#').replace('T-', '').replace('t-', '')
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)
    st = get_object_or_404(Subtask, id=subtask_id, task=task)

    title = ''
    if request.content_type == 'application/json':
        try:
            import json
            data = json.loads(request.body)
            title = data.get('title', '').strip()
        except (ValueError, TypeError):
            title = ''
    else:
        title = request.POST.get('title', '').strip()

    if not title:
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.content_type == 'application/json':
            return JsonResponse({'success': False, 'error': 'Title is required'}, status=400)
        messages.error(request, "Subtask title cannot be empty.")
        return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=subtasks")

    old_title = st.title
    if title != old_title:
        st.title = title
        st.save(update_fields=['title', 'updated_at'])

        if request.user:
            TaskActivity.objects.create(
                task=task,
                actor=request.user,
                action=TaskActivity.Action.UPDATED,
                old_value=old_title,
                new_value=title,
                message=f"Updated subtask: '{title}'"
            )

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.content_type == 'application/json':
        return JsonResponse({
            'success': True,
            'subtask': {
                'id': str(st.id),
                'title': st.title,
                'is_completed': st.is_completed,
                'order': st.order,
            },
            'total_count': task.subtask_count,
            'completed_count': task.completed_subtask_count,
            'progress_percentage': task.subtask_progress_percentage,
        })

    messages.success(request, f"Updated subtask '{st.title}'.")
    return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=subtasks")


@workspace_member_required
def task_attachment_upload_view(request, slug, task_code):
    """
    Handle task file attachments.
    Uploads to Supabase Storage (with local fallback), persists metadata in StoredFile & TaskAttachment,
    and logs activity.
    """
    workspace = request.workspace
    clean_code = task_code.lstrip('#').replace('T-', '').replace('t-', '')
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)

    attachment_type = request.POST.get('attachment_type', 'file')
    external_url = request.POST.get('external_url', '').strip()

    # Handle external document links (Google Docs, Figma, Notion, Sheets, etc.)
    if external_url or attachment_type == 'link':
        from core.utils import validate_external_url
        from files.models import FileCategory
        from files.services import detect_external_provider

        is_valid, clean_url, error_msg = validate_external_url(external_url)
        if not is_valid:
            messages.error(request, error_msg or "Invalid document URL provided.")
            return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=attachments")

        link_name = request.POST.get('name', '').strip()
        if not link_name:
            provider = detect_external_provider(clean_url)
            link_name = f"{provider} Document"

        try:
            stored_file = StoredFile.objects.create(
                workspace=workspace,
                uploaded_by=request.user,
                name=link_name,
                original_name=link_name,
                external_url=clean_url,
                is_external_link=True,
                mime_type='text/uri-list',
                category=FileCategory.URL_LINK,
                size_bytes=0,
                description=f"Attached document link to task #{task.task_code}"
            )
            TaskAttachment.objects.create(task=task, file=stored_file)
            TaskActivity.objects.create(
                task=task,
                actor=request.user,
                action=TaskActivity.Action.UPDATED,
                message=f"Attached document link '{link_name}'"
            )
            messages.success(request, f"Document link '{link_name}' attached successfully.")
        except Exception as e:
            logger.exception("Failed to attach document link to task %s: %s", getattr(task, 'id', None), e)
            messages.error(request, "Failed to attach document link. An unexpected error occurred.")

        return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=attachments")

    file_obj = request.FILES.get('file')
    if not file_obj:
        messages.error(request, "Please select a file to upload or enter a document URL.")
        return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=attachments")

    if file_obj.size > MAX_FILE_SIZE_BYTES:
        messages.error(request, f"File size exceeds limit ({MAX_FILE_SIZE_BYTES // (1024 * 1024)}MB).")
        return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=attachments")

    try:
        from django.db import transaction
        from django.core.exceptions import ValidationError
        from files.services import store_private_workspace_file

        with transaction.atomic():
            stored_file = store_private_workspace_file(
                workspace=workspace,
                uploaded_by=request.user,
                file_obj=file_obj,
                description=f"Attached to task #{task.task_code}",
            )
            TaskAttachment.objects.create(task=task, file=stored_file)
            TaskActivity.objects.create(
                task=task,
                actor=request.user,
                action=TaskActivity.Action.UPDATED,
                message=f"Attached file '{stored_file.original_name}' ({stored_file.formatted_size})"
            )

        messages.success(request, f"File '{stored_file.original_name}' uploaded successfully.")
    except ValidationError as e:
        messages.error(request, "; ".join(e.messages) if hasattr(e, 'messages') else str(e))
    except Exception as e:
        logger.exception("File upload failed for task %s: %s", getattr(task, 'id', None), e)
        messages.error(request, "File upload failed. An unexpected error occurred.")

    return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=attachments")


@workspace_member_required
def task_attachment_delete_view(request, slug, task_code, attachment_id):
    """
    Remove an attachment from a task.
    """
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    workspace = request.workspace
    membership = request.membership
    clean_code = task_code.lstrip('#').replace('T-', '').replace('t-', '')
    task = get_object_or_404(Task, workspace=workspace, task_code=clean_code)
    attachment = get_object_or_404(TaskAttachment, id=attachment_id, task=task)

    can_delete = (request.user == attachment.file.uploaded_by) or membership.can_manage_content
    if not can_delete:
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You do not have permission to delete this attachment.")

    from django.db import transaction
    from files.services import cleanup_unreferenced_attachment_file

    stored_file = attachment.file
    file_name = stored_file.name
    with transaction.atomic():
        attachment.delete()
        cleanup_unreferenced_attachment_file(stored_file)

        TaskActivity.objects.create(
            task=task,
            actor=request.user,
            action=TaskActivity.Action.UPDATED,
            message=f"Removed attachment '{file_name}'"
        )

    messages.success(request, f"Attachment '{file_name}' removed.")
    return redirect(f"{reverse('tasks:task_detail', kwargs={'slug': slug, 'task_code': task.task_code})}?tab=attachments")


@workspace_member_required
def sprint_planning_view(request, slug):
    """
    Agile Sprint Planning Command Center.
    Visualizes the Split View (Product Backlog on Left, Selected Sprint on Right).
    Implements Option A truthful effort metrics and Option B bug backlog integration.
    """
    import json
    from bugs.models import Bug, BugStatus, BugPriority

    workspace = request.workspace
    membership = request.membership

    can_manage_sprint = (
        membership.is_admin or
        membership.is_manager or
        request.user.is_superuser or
        getattr(request.user, 'is_admin_role', False)
    )

    # Auto-seed initial Sprint 1 if workspace has zero sprints
    if not Sprint.objects.filter(workspace=workspace).exists():
        now = timezone.now().date()
        Sprint.objects.create(
            workspace=workspace,
            name="Sprint 1",
            goal=f"Initial milestone sprint for {workspace.name} deliverables.",
            status=SprintStatus.ACTIVE,
            start_date=now,
            end_date=now + timezone.timedelta(days=14),
            created_by=request.user
        )

    all_sprints = Sprint.objects.filter(workspace=workspace).order_by('-created_at')

    # Active Sprint
    active_sprint = all_sprints.filter(
        status=SprintStatus.ACTIVE
    ).prefetch_related('tasks__assignee').first()

    # Planned Sprints
    planned_sprints = all_sprints.filter(
        status=SprintStatus.PLANNING
    ).prefetch_related('tasks__assignee').order_by('created_at')

    # Completed Sprints
    completed_sprints = all_sprints.filter(
        status=SprintStatus.COMPLETED
    ).order_by('-updated_at')[:5]

    # Cancelled Sprints
    cancelled_sprints = all_sprints.filter(
        status=SprintStatus.CANCELLED
    ).order_by('-updated_at')[:5]

    # Selected Sprint Resolution (via ?sprint=<uuid> or defaulting to active -> first planned -> first available)
    selected_sprint_id = request.GET.get('sprint', '').strip()
    selected_sprint = None
    if selected_sprint_id:
        selected_sprint = all_sprints.filter(id=selected_sprint_id).prefetch_related('tasks__assignee').first()
    if not selected_sprint:
        selected_sprint = active_sprint or planned_sprints.first() or all_sprints.first()

    # Filters
    q = request.GET.get('q', '').strip()
    assignee_filter = request.GET.get('assignee', '').strip()
    priority_filter = request.GET.get('priority', '').strip()
    type_filter = request.GET.get('type', 'all').strip().lower()

    # 1. Backlog Tasks: tasks without an active or planned sprint
    # Or tasks explicitly marked with sprint='Backlog'
    # Rule: strictly exclude DONE tasks
    backlog_tasks_qs = Task.objects.filter(
        workspace=workspace
    ).exclude(
        sprint_ref__status__in=[SprintStatus.ACTIVE, SprintStatus.PLANNING]
    ).exclude(
        status=TaskStatus.DONE
    ).select_related('assignee')

    if q:
        clean_task_code = q.lstrip('#').replace('T-', '').replace('t-', '').replace('TASK-', '').replace('task-', '').strip()
        backlog_tasks_qs = backlog_tasks_qs.filter(
            Q(task_code__icontains=clean_task_code) |
            Q(task_code__icontains=q.lstrip('#').strip()) |
            Q(title__icontains=q) |
            Q(description__icontains=q)
        )

    if assignee_filter:
        if assignee_filter == 'me':
            backlog_tasks_qs = backlog_tasks_qs.filter(assignee=request.user)
        elif assignee_filter == 'unassigned':
            backlog_tasks_qs = backlog_tasks_qs.filter(assignee__isnull=True)
        else:
            backlog_tasks_qs = backlog_tasks_qs.filter(assignee_id=assignee_filter)

    if priority_filter and priority_filter in dict(TaskPriority.choices):
        backlog_tasks_qs = backlog_tasks_qs.filter(priority=priority_filter)

    # 2. Backlog Bugs: Approved Option B
    # Eligible if sprint == 'Backlog', blank, or null. Never infer backlog from 'Sprint 01'. Exclude CLOSED/RESOLVED.
    backlog_bugs_qs = Bug.objects.filter(
        workspace=workspace
    ).filter(
        Q(sprint__iexact='backlog') | Q(sprint='') | Q(sprint__isnull=True)
    ).exclude(
        status__in=[BugStatus.CLOSED, BugStatus.RESOLVED]
    ).select_related('assignee')

    if q:
        clean_bug_code = q.lstrip('#').replace('B-', '').replace('b-', '').replace('BUG-', '').replace('bug-', '').strip()
        backlog_bugs_qs = backlog_bugs_qs.filter(
            Q(bug_code__icontains=clean_bug_code) |
            Q(bug_code__icontains=q.lstrip('#').strip()) |
            Q(title__icontains=q) |
            Q(description__icontains=q)
        )

    if assignee_filter:
        if assignee_filter == 'me':
            backlog_bugs_qs = backlog_bugs_qs.filter(assignee=request.user)
        elif assignee_filter == 'unassigned':
            backlog_bugs_qs = backlog_bugs_qs.filter(assignee__isnull=True)
        else:
            backlog_bugs_qs = backlog_bugs_qs.filter(assignee_id=assignee_filter)

    if priority_filter and priority_filter in dict(BugPriority.choices):
        backlog_bugs_qs = backlog_bugs_qs.filter(priority=priority_filter)

    backlog_tasks = list(backlog_tasks_qs.order_by('-priority', 'created_at'))
    backlog_bugs = list(backlog_bugs_qs.order_by('-priority', 'created_at'))

    # 3. Selected Sprint Committed Items
    sprint_tasks = []
    sprint_bugs = []
    if selected_sprint:
        sprint_tasks = list(
            Task.objects.filter(workspace=workspace, sprint_ref=selected_sprint)
            .select_related('assignee')
            .order_by('status', '-priority', 'created_at')
        )
        sprint_bugs = list(
            Bug.objects.filter(workspace=workspace, sprint=selected_sprint.name)
            .select_related('assignee')
            .order_by('status', '-priority', 'created_at')
        )

    # 4. Combined Task + Bug Effort & Capacity Summaries
    from decimal import Decimal

    committed_task_hours = sum((t.estimated_hours for t in sprint_tasks if t.estimated_hours is not None), Decimal('0'))
    committed_bug_hours = sum((b.estimated_hours for b in sprint_bugs if b.estimated_hours is not None), Decimal('0'))
    committed_hours = committed_task_hours + committed_bug_hours

    completed_task_hours = sum(
        (t.estimated_hours for t in sprint_tasks if t.status == TaskStatus.DONE and t.estimated_hours is not None),
        Decimal('0'),
    )
    completed_bug_hours = sum(
        (
            b.estimated_hours
            for b in sprint_bugs
            if b.status in (BugStatus.RESOLVED, BugStatus.CLOSED) and b.estimated_hours is not None
        ),
        Decimal('0'),
    )
    completed_hours = completed_task_hours + completed_bug_hours
    remaining_hours = max(Decimal('0'), committed_hours - completed_hours)

    unestimated_task_count = sum(1 for t in sprint_tasks if t.estimated_hours is None)
    unestimated_bug_count = sum(1 for b in sprint_bugs if b.estimated_hours is None)
    unestimated_items_count = unestimated_task_count + unestimated_bug_count

    completed_task_count = sum(1 for t in sprint_tasks if t.status == TaskStatus.DONE)
    completed_bug_count = sum(1 for b in sprint_bugs if b.status in (BugStatus.RESOLVED, BugStatus.CLOSED))
    completed_items_count = completed_task_count + completed_bug_count

    total_task_count = len(sprint_tasks)
    total_bug_count = len(sprint_bugs)
    total_sprint_items = total_task_count + total_bug_count
    remaining_items_count = max(0, total_sprint_items - completed_items_count)

    backlog_task_hours = sum((t.estimated_hours for t in backlog_tasks if t.estimated_hours is not None), Decimal('0'))
    backlog_bug_hours = sum((b.estimated_hours for b in backlog_bugs if b.estimated_hours is not None), Decimal('0'))
    backlog_estimated_hours = backlog_task_hours + backlog_bug_hours
    backlog_unestimated_count = (
        sum(1 for t in backlog_tasks if t.estimated_hours is None)
        + sum(1 for b in backlog_bugs if b.estimated_hours is None)
    )

    def get_user_initials(user):
        if not user:
            return ""
        if user.full_name and user.full_name.strip():
            parts = user.full_name.strip().split()
            if len(parts) >= 2:
                return (parts[0][0] + parts[1][0]).upper()
            return parts[0][:2].upper()
        if user.first_name and user.last_name:
            return (user.first_name[0] + user.last_name[0]).upper()
        if user.first_name:
            return user.first_name[:2].upper()
        if user.username and '@' not in user.username:
            return user.username[:2].upper()
        if user.email:
            return user.email.split('@')[0][:2].upper()
        return "U"

    # Attach initials to all tasks and bugs for reliable rendering without "??"
    for t in backlog_tasks:
        t.assignee_initials = get_user_initials(t.assignee) if t.assignee else ""
    for t in sprint_tasks:
        t.assignee_initials = get_user_initials(t.assignee) if t.assignee else ""
    for b in backlog_bugs:
        b.assignee_initials = get_user_initials(b.assignee) if b.assignee else ""
    for b in sprint_bugs:
        b.assignee_initials = get_user_initials(b.assignee) if b.assignee else ""

    # 5. Members and Profiles JSON for Non-Clipping People Hover Card
    active_members = list(
        WorkspaceMembership.objects.filter(
            workspace=workspace,
            status=MembershipStatus.ACTIVE
        ).select_related('user', 'user__profile')
    )

    members_profile_data = {}
    for m in active_members:
        u = m.user
        system_role = 'ADMIN' if m.is_admin else ('MANAGER' if m.is_manager else 'CONTRIBUTOR')
        tagging_role = m.role_tag or m.functional_role or ''
        designation = getattr(u, 'headline', '') or m.functional_role or ''
        availability_status = getattr(u, 'availability_status', 'available') or 'available'
        members_profile_data[str(u.id)] = {
            'id': str(u.id),
            'fullName': u.get_full_name() or u.email,
            'email': u.email,
            'initials': get_user_initials(u),
            'systemRole': system_role,
            'taggingRole': tagging_role,
            'designation': designation,
            'status': availability_status,
            'avatar': getattr(u, 'avatar', '') or '',
        }

    # Register any assignees on sprint/backlog items that might not be in active_members
    for item in (sprint_tasks + backlog_tasks + sprint_bugs + backlog_bugs):
        u = getattr(item, 'assignee', None)
        if u and str(u.id) not in members_profile_data:
            members_profile_data[str(u.id)] = {
                'id': str(u.id),
                'fullName': u.get_full_name() or u.email,
                'email': u.email,
                'initials': get_user_initials(u),
                'systemRole': getattr(u, 'role', 'CONTRIBUTOR'),
                'taggingRole': '',
                'designation': getattr(u, 'headline', '') or '',
                'status': getattr(u, 'availability_status', 'available') or 'available',
                'avatar': getattr(u, 'avatar', '') or '',
            }

    # Velocity count
    velocity_count = Task.objects.filter(
        workspace=workspace,
        sprint_ref__status=SprintStatus.COMPLETED,
        status=TaskStatus.DONE
    ).count()

    sprint_counts = {
        'planned': planned_sprints.count(),
        'active': 1 if active_sprint else 0,
        'completed': completed_sprints.count(),
        'cancelled': cancelled_sprints.count(),
        'total': all_sprints.count(),
    }

    sprint_form = SprintForm()

    context = {
        'title': f"Sprint Planning — {workspace.name} — AetherSpace",
        'workspace': workspace,
        'membership': membership,
        'can_manage_sprint': can_manage_sprint,
        'is_manager_or_admin': can_manage_sprint,
        'all_sprints': all_sprints,
        'available_sprints': all_sprints,
        'selected_sprint': selected_sprint,
        'active_sprint': active_sprint,
        'planned_sprints': planned_sprints,
        'completed_sprints': completed_sprints,
        'cancelled_sprints': cancelled_sprints,
        'sprint_counts': sprint_counts,
        # Split View Backlog Items
        'backlog_tasks': backlog_tasks,
        'backlog_bugs': backlog_bugs,
        'backlog_task_count': len(backlog_tasks),
        'backlog_bug_count': len(backlog_bugs),
        'backlog_count': len(backlog_tasks) + len(backlog_bugs),
        'backlog_estimated_hours': backlog_estimated_hours,
        'backlog_unestimated_count': backlog_unestimated_count,
        # Selected Sprint Items
        'sprint_tasks': sprint_tasks,
        'sprint_bugs': sprint_bugs,
        'sprint_task_count': total_task_count,
        'sprint_bug_count': total_bug_count,
        'sprint_items_count': total_sprint_items,
        # Combined Task + Bug Effort Summaries
        'committed_hours': committed_hours,
        'completed_hours': completed_hours,
        'remaining_hours': remaining_hours,
        'unestimated_task_count': unestimated_task_count,
        'unestimated_bug_count': unestimated_bug_count,
        'unestimated_items_count': unestimated_items_count,
        'completed_task_count': completed_task_count,
        'completed_bug_count': completed_bug_count,
        'completed_items_count': completed_items_count,
        'remaining_items_count': remaining_items_count,
        'total_task_count': total_task_count,
        # Members & People Card Profiles
        'active_members': active_members,
        'members': active_members,
        'members_profile_json': json.dumps(members_profile_data),
        # Forms & Filter State
        'sprint_form': sprint_form,
        'velocity_count': velocity_count,
        'q': q,
        'assignee_filter': assignee_filter,
        'priority_filter': priority_filter,
        'type_filter': type_filter,
        'priorities': TaskPriority.choices,
        'sprint_statuses': SprintStatus.choices,
        'can_create_task': can_user_perform_action(request.user, workspace, 'task.create'),
    }
    return render(request, 'tasks/sprint_planning.html', context)


@workspace_member_required
def sprint_create_view(request, slug):
    """
    Create a new Sprint in PLANNING status (or selected status).
    Enforces server-side Admin/Manager RBAC and returns to sensible planning state.
    """
    workspace = request.workspace
    membership = request.membership

    can_manage = (
        membership.is_admin or
        membership.is_manager or
        request.user.is_superuser or
        getattr(request.user, 'is_admin_role', False)
    )
    if not can_manage:
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.content_type == 'application/json':
            return JsonResponse({'status': 'error', 'message': 'Permission denied. Only Admins and Managers can create Sprints.'}, status=403)
        messages.error(request, "Permission denied. Only Admins and Managers can create Sprints.")
        return redirect('tasks:sprint_planning', slug=slug)

    if request.method == 'POST':
        form = SprintForm(request.POST)
        if form.is_valid():
            sprint = form.save(commit=False)
            sprint.workspace = workspace
            sprint.created_by = request.user
            if not sprint.status:
                sprint.status = SprintStatus.PLANNING

            # If created directly as ACTIVE, deactivate any existing active sprint
            if sprint.status == SprintStatus.ACTIVE:
                Sprint.objects.filter(workspace=workspace, status=SprintStatus.ACTIVE).update(status=SprintStatus.PLANNING)

            sprint.save()

            if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.content_type == 'application/json':
                return JsonResponse({
                    'status': 'success',
                    'message': f"Sprint '{sprint.name}' created ({sprint.get_status_display()}).",
                    'sprint': {
                        'id': str(sprint.id),
                        'name': sprint.name,
                        'goal': sprint.goal,
                        'status': sprint.status,
                        'start_date': sprint.start_date.isoformat() if sprint.start_date else '',
                        'end_date': sprint.end_date.isoformat() if sprint.end_date else '',
                    }
                })

            messages.success(request, f"Sprint '{sprint.name}' created ({sprint.get_status_display()}).")
            redirect_url = reverse('tasks:sprint_planning', kwargs={'slug': slug}) + f"?sprint={sprint.id}"
            return redirect(redirect_url)
        else:
            errors = []
            for field, err_list in form.errors.items():
                for err in err_list:
                    errors.append(f"{field.capitalize()}: {err}" if field != '__all__' else str(err))
            error_message = "; ".join(errors) if errors else "Invalid sprint data."

            if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.content_type == 'application/json':
                return JsonResponse({'status': 'error', 'message': error_message, 'errors': form.errors}, status=400)

            messages.error(request, f"Could not create sprint: {error_message}")

    return redirect('tasks:sprint_planning', slug=slug)


@workspace_member_required
def sprint_edit_view(request, slug, sprint_id):
    """
    Dedicated view for editing sprint details (name, goal, status, start_date, end_date)
    with server-side RBAC validation and state-transition side effects.
    """
    workspace = request.workspace
    membership = request.membership

    can_manage = (
        membership.is_admin or
        membership.is_manager or
        request.user.is_superuser or
        getattr(request.user, 'is_admin_role', False)
    )
    if not can_manage:
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.content_type == 'application/json':
            return JsonResponse({'status': 'error', 'message': 'Permission denied. Only workspace Admins and Managers can edit sprints.'}, status=403)
        messages.error(request, "Permission denied. Only workspace Admins and Managers can edit sprints.")
        return redirect('tasks:sprint_planning', slug=slug)

    sprint = get_object_or_404(Sprint, id=sprint_id, workspace=workspace)

    if request.method == 'POST':
        form = SprintForm(request.POST, instance=sprint)
        if form.is_valid():
            previous_status = sprint.status
            updated_sprint = form.save(commit=False)
            new_status = updated_sprint.status

            # Handle transition to ACTIVE
            if new_status == SprintStatus.ACTIVE and previous_status != SprintStatus.ACTIVE:
                Sprint.objects.filter(workspace=workspace, status=SprintStatus.ACTIVE).exclude(id=sprint.id).update(status=SprintStatus.PLANNING)
                if not updated_sprint.start_date:
                    updated_sprint.start_date = timezone.now().date()
                if not updated_sprint.end_date:
                    updated_sprint.end_date = updated_sprint.start_date + timezone.timedelta(days=14)

            # Handle transition to COMPLETED or CANCELLED: return incomplete tasks to Backlog
            elif new_status in (SprintStatus.COMPLETED, SprintStatus.CANCELLED) and previous_status not in (SprintStatus.COMPLETED, SprintStatus.CANCELLED):
                incomplete_tasks = sprint.tasks.exclude(status=TaskStatus.DONE)
                count = incomplete_tasks.count()
                if count > 0:
                    incomplete_tasks.update(sprint_ref=None, sprint='Backlog')
                    action_label = "completed" if new_status == SprintStatus.COMPLETED else "cancelled"
                    messages.info(request, f"Sprint '{updated_sprint.name}' {action_label}. {count} incomplete task(s) returned to Backlog.")

            updated_sprint.save()

            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse({
                    'status': 'success',
                    'message': f"Sprint '{updated_sprint.name}' updated successfully.",
                    'sprint': {
                        'id': str(updated_sprint.id),
                        'name': updated_sprint.name,
                        'goal': updated_sprint.goal,
                        'status': updated_sprint.status,
                        'start_date': updated_sprint.start_date.isoformat() if updated_sprint.start_date else '',
                        'end_date': updated_sprint.end_date.isoformat() if updated_sprint.end_date else '',
                    }
                })

            messages.success(request, f"Sprint '{updated_sprint.name}' updated successfully.")
            redirect_url = reverse('tasks:sprint_planning', kwargs={'slug': slug}) + f"?sprint={updated_sprint.id}"
            return redirect(redirect_url)
        else:
            errors = []
            for field, err_list in form.errors.items():
                for err in err_list:
                    errors.append(f"{field.capitalize()}: {err}" if field != '__all__' else str(err))
            error_message = "; ".join(errors) if errors else "Invalid sprint data."

            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                return JsonResponse({'status': 'error', 'message': error_message, 'errors': form.errors}, status=400)
            messages.error(request, f"Failed to update sprint: {error_message}")
            redirect_url = reverse('tasks:sprint_planning', kwargs={'slug': slug}) + f"?sprint={sprint.id}"
            return redirect(redirect_url)

    # GET request - return sprint details as JSON
    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.GET.get('format') == 'json':
        return JsonResponse({
            'status': 'success',
            'sprint': {
                'id': str(sprint.id),
                'name': sprint.name,
                'goal': sprint.goal,
                'status': sprint.status,
                'start_date': sprint.start_date.isoformat() if sprint.start_date else '',
                'end_date': sprint.end_date.isoformat() if sprint.end_date else '',
            }
        })

    return redirect('tasks:sprint_planning', slug=slug)


@workspace_member_required
def sprint_action_view(request, slug, sprint_id):
    """
    Start, Complete, Cancel, Edit, or Delete a Sprint.
    """
    workspace = request.workspace
    membership = request.membership

    can_manage = (
        membership.is_admin or
        membership.is_manager or
        request.user.is_superuser or
        getattr(request.user, 'is_admin_role', False)
    )
    if not can_manage:
        messages.error(request, "Permission denied.")
        return redirect('tasks:sprint_planning', slug=slug)

    sprint = get_object_or_404(Sprint, id=sprint_id, workspace=workspace)

    if request.method == 'POST':
        action = request.POST.get('action', '').strip()

        if action == 'start':
            # Demote any currently active sprint to planning
            Sprint.objects.filter(workspace=workspace, status=SprintStatus.ACTIVE).exclude(id=sprint.id).update(status=SprintStatus.PLANNING)
            sprint.status = SprintStatus.ACTIVE
            if not sprint.start_date:
                sprint.start_date = timezone.now().date()
            if not sprint.end_date:
                sprint.end_date = sprint.start_date + timezone.timedelta(days=14)
            sprint.save()
            messages.success(request, f"Sprint '{sprint.name}' is now Active!")

        elif action == 'complete':
            sprint.status = SprintStatus.COMPLETED
            sprint.save()

            # Move incomplete tasks and bugs to Backlog
            incomplete_tasks = sprint.tasks.exclude(status=TaskStatus.DONE)
            count = incomplete_tasks.count()
            if count > 0:
                incomplete_tasks.update(sprint_ref=None, sprint='Backlog')
            incomplete_bugs = Bug.objects.filter(workspace=workspace, sprint=sprint.name).exclude(status__in=[BugStatus.CLOSED, BugStatus.RESOLVED])
            if incomplete_bugs.exists():
                incomplete_bugs.update(sprint='Backlog')
            if count > 0:
                messages.info(request, f"Sprint '{sprint.name}' completed! {count} incomplete task(s) moved to Product Backlog.")
            else:
                messages.success(request, f"Sprint '{sprint.name}' completed with 100% completion rate! 🎉")

        elif action == 'cancel':
            sprint.status = SprintStatus.CANCELLED
            sprint.save()

            incomplete_tasks = sprint.tasks.exclude(status=TaskStatus.DONE)
            count = incomplete_tasks.count()
            if count > 0:
                incomplete_tasks.update(sprint_ref=None, sprint='Backlog')
            incomplete_bugs = Bug.objects.filter(workspace=workspace, sprint=sprint.name).exclude(status__in=[BugStatus.CLOSED, BugStatus.RESOLVED])
            if incomplete_bugs.exists():
                incomplete_bugs.update(sprint='Backlog')
            if count > 0:
                messages.info(request, f"Sprint '{sprint.name}' cancelled. {count} incomplete task(s) returned to Backlog.")
            else:
                messages.info(request, f"Sprint '{sprint.name}' cancelled.")

        elif action == 'edit':
            form = SprintForm(request.POST, instance=sprint)
            if form.is_valid():
                previous_status = sprint.status
                updated_sprint = form.save(commit=False)
                new_status = updated_sprint.status

                if new_status == SprintStatus.ACTIVE and previous_status != SprintStatus.ACTIVE:
                    Sprint.objects.filter(workspace=workspace, status=SprintStatus.ACTIVE).exclude(id=sprint.id).update(status=SprintStatus.PLANNING)
                elif new_status in (SprintStatus.COMPLETED, SprintStatus.CANCELLED) and previous_status not in (SprintStatus.COMPLETED, SprintStatus.CANCELLED):
                    incomplete_tasks = sprint.tasks.exclude(status=TaskStatus.DONE)
                    if incomplete_tasks.exists():
                        incomplete_tasks.update(sprint_ref=None, sprint='Backlog')
                    incomplete_bugs = Bug.objects.filter(workspace=workspace, sprint=sprint.name).exclude(status__in=[BugStatus.CLOSED, BugStatus.RESOLVED])
                    if incomplete_bugs.exists():
                        incomplete_bugs.update(sprint='Backlog')

                updated_sprint.save()
                messages.success(request, f"Sprint '{updated_sprint.name}' updated.")
            else:
                err_msg = "; ".join([f"{f}: {e[0]}" for f, e in form.errors.items()])
                messages.error(request, f"Failed to update sprint: {err_msg}")

        elif action == 'delete':
            # Move any tasks and bugs to Backlog before deleting
            sprint.tasks.update(sprint_ref=None, sprint='Backlog')
            Bug.objects.filter(workspace=workspace, sprint=sprint.name).update(sprint='Backlog')
            sprint_name = sprint.name
            sprint.delete()
            messages.success(request, f"Sprint '{sprint_name}' deleted. Associated tasks moved to Backlog.")
            return redirect('tasks:sprint_planning', slug=slug)

        redirect_url = reverse('tasks:sprint_planning', kwargs={'slug': slug}) + f"?sprint={sprint.id}"
        return redirect(redirect_url)

    return redirect('tasks:sprint_planning', slug=slug)


@workspace_member_required
def sprint_move_task_view(request, slug):
    """
    Move task(s) or bug(s) to a specific Sprint or to Product Backlog.
    Enforces server-side Admin/Manager authorization, workspace isolation,
    DONE task exclusion, and audit logging via TaskActivity/BugActivity.
    """
    from bugs.models import Bug, BugActivity

    workspace = request.workspace
    membership = request.membership

    # Enforce RBAC via centralized permission helper: Only Admins/Managers (or active sprint.manage grant) can allocate sprint work
    can_manage = can_user_perform_action(request.user, workspace, 'sprint.manage', membership=membership)
    if not can_manage:
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.POST.get('ajax') == '1':
            return JsonResponse({'status': 'error', 'message': 'Permission denied. Only workspace Admins and Managers can allocate sprint work.'}, status=403)
        raise PermissionDenied("Permission denied. Only workspace Admins and Managers can allocate sprint work.")

    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    target_sprint_id = request.POST.get('target_sprint_id', '').strip()
    is_backlog = (target_sprint_id.lower() == 'backlog' or not target_sprint_id)

    target_sprint = None
    if not is_backlog:
        target_sprint = get_object_or_404(Sprint, id=target_sprint_id, workspace=workspace)

    # Collect task and bug IDs (supports single or multi-select batch)
    task_ids = request.POST.getlist('task_ids[]') or request.POST.getlist('task_ids')
    single_task_id = request.POST.get('task_id', '').strip()
    if single_task_id and single_task_id not in task_ids:
        task_ids.append(single_task_id)

    bug_ids = request.POST.getlist('bug_ids[]') or request.POST.getlist('bug_ids')
    single_bug_id = request.POST.get('bug_id', '').strip()
    if single_bug_id and single_bug_id not in bug_ids:
        bug_ids.append(single_bug_id)

    # Support generic item_id + item_type
    item_id = request.POST.get('item_id', '').strip()
    item_type = request.POST.get('item_type', '').strip().lower()
    if item_id:
        if item_type == 'bug' and item_id not in bug_ids:
            bug_ids.append(item_id)
        elif item_type != 'bug' and item_id not in task_ids:
            task_ids.append(item_id)

    if not task_ids and not bug_ids:
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.POST.get('ajax') == '1':
            return JsonResponse({'status': 'error', 'message': 'No task or bug ID provided.'}, status=400)
        messages.error(request, "No items specified to move.")
        return redirect('tasks:sprint_planning', slug=slug)

    moved_tasks_count = 0
    moved_bugs_count = 0

    with transaction.atomic():
        # Process Tasks
        if task_ids:
            import uuid as uuid_mod
            uuid_task_ids = []
            code_task_ids = []
            for tid in task_ids:
                try:
                    uuid_mod.UUID(str(tid))
                    uuid_task_ids.append(tid)
                except (ValueError, AttributeError):
                    code_task_ids.append(str(tid).lstrip('#'))

            tasks = Task.objects.filter(
                Q(id__in=uuid_task_ids) | Q(task_code__in=code_task_ids),
                workspace=workspace
            )

            for task in tasks:
                # Rule: tasks with status=DONE cannot be returned to Product Backlog
                if is_backlog and task.status == TaskStatus.DONE:
                    continue

                current_sprint_name = task.sprint_ref.name if task.sprint_ref else (task.sprint or "Backlog")
                target_sprint_name = target_sprint.name if target_sprint else "Backlog"

                if is_backlog:
                    task.sprint_ref = None
                    task.sprint = 'Backlog'
                    task.save(update_fields=['sprint_ref', 'sprint', 'updated_at'])

                    TaskActivity.objects.create(
                        task=task,
                        actor=request.user,
                        action=TaskActivity.Action.UPDATED,
                        old_value=current_sprint_name,
                        new_value="Backlog",
                        message=f"Moved task from '{current_sprint_name}' to Product Backlog"
                    )
                    moved_tasks_count += 1
                else:
                    if task.sprint_ref != target_sprint or task.sprint != target_sprint.name:
                        task.sprint_ref = target_sprint
                        task.sprint = target_sprint.name
                        task.save(update_fields=['sprint_ref', 'sprint', 'updated_at'])
                        TaskActivity.objects.create(
                            task=task,
                            actor=request.user,
                            action=TaskActivity.Action.UPDATED,
                            old_value=current_sprint_name,
                            new_value=target_sprint.name,
                            message=f"Moved task to sprint '{target_sprint.name}'"
                        )
                        moved_tasks_count += 1

        # Process Bugs (Approved Option B convention)
        if bug_ids:
            import uuid as uuid_mod
            uuid_bug_ids = []
            code_bug_ids = []
            for bid in bug_ids:
                try:
                    uuid_mod.UUID(str(bid))
                    uuid_bug_ids.append(bid)
                except (ValueError, AttributeError):
                    code_bug_ids.append(str(bid).lstrip('#'))

            bugs = Bug.objects.filter(
                Q(id__in=uuid_bug_ids) | Q(bug_code__in=code_bug_ids),
                workspace=workspace
            )

            for bug in bugs:
                target_bug_sprint = "Backlog" if is_backlog else target_sprint.name
                old_val = bug.sprint or "Backlog"
                bug.sprint = target_bug_sprint
                if is_backlog and bug.status in [BugStatus.CLOSED, BugStatus.RESOLVED]:
                    bug.status = BugStatus.OPEN
                    bug.save(update_fields=['sprint', 'status'])
                else:
                    bug.save(update_fields=['sprint'])

                BugActivity.objects.create(
                    bug=bug,
                    actor=request.user,
                    action=BugActivity.Action.UPDATED,
                    old_value=old_val,
                    new_value=target_bug_sprint,
                    message=f"Moved bug to {'Product Backlog' if is_backlog else target_bug_sprint}"
                )
                moved_bugs_count += 1

    total_moved = moved_tasks_count + moved_bugs_count
    dest_name = "Product Backlog" if is_backlog else target_sprint.name
    msg = f"Successfully moved {total_moved} item(s) to {dest_name}."

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.POST.get('ajax') == '1':
        return JsonResponse({
            'status': 'ok',
            'message': msg,
            'moved_tasks': moved_tasks_count,
            'moved_bugs': moved_bugs_count,
            'target': dest_name
        })

    messages.success(request, msg)
    redirect_url = reverse('tasks:sprint_planning', kwargs={'slug': slug})
    if target_sprint:
        redirect_url += f"?sprint={target_sprint.id}"
    elif request.POST.get('current_sprint_id'):
        redirect_url += f"?sprint={request.POST.get('current_sprint_id')}"
    return redirect(redirect_url)


@workspace_member_required
def sprint_quick_create_task_view(request, slug):
    """
    Quickly create a task directly from the Sprint Planning interface.
    """
    workspace = request.workspace
    if not can_user_perform_action(request.user, workspace, 'task.create'):
        raise PermissionDenied(
            f"You do not have permission to create tasks in '{workspace.name}'. "
            "Only Managers and Administrators can create tasks. You may request temporary access."
        )
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    title = request.POST.get('title', '').strip()
    target_sprint_id = request.POST.get('sprint_id', '').strip() or request.POST.get('target_sprint_id', '').strip()
    priority = request.POST.get('priority', TaskPriority.MEDIUM)
    assignee_id = request.POST.get('assignee_id', '').strip()
    estimated_hours_raw = request.POST.get('estimated_hours', '').strip()

    if not title:
        messages.error(request, "Task title is required.")
        return redirect('tasks:sprint_planning', slug=slug)

    assignee = None
    if assignee_id:
        member = WorkspaceMembership.objects.select_related('user').filter(
            workspace=workspace,
            user_id=assignee_id,
            status=MembershipStatus.ACTIVE,
        ).first()
        if not member:
            messages.error(request, "Selected assignee must be an active member of this workspace.")
            return redirect('tasks:sprint_planning', slug=slug)
        assignee = member.user

    sprint_ref = None
    sprint_name = 'Backlog'
    if target_sprint_id and target_sprint_id != 'backlog':
        sprint_ref = Sprint.objects.filter(id=target_sprint_id, workspace=workspace).first()
        if sprint_ref:
            sprint_name = sprint_ref.name

    estimated_hours = None
    if estimated_hours_raw:
        try:
            estimated_hours = float(estimated_hours_raw)
        except ValueError:
            pass

    try:
        task = create_task(
            workspace=workspace,
            reporter=request.user,
            title=title,
            status=TaskStatus.TODO,
            priority=priority,
            assignee=assignee,
            sprint=sprint_name,
            sprint_ref=sprint_ref,
            estimated_hours=estimated_hours
        )
    except ValidationError as e:
        messages.error(request, e.message if hasattr(e, 'message') else str(e))
        return redirect('tasks:sprint_planning', slug=slug)

    messages.success(request, f"Created task #{task.task_code}: {task.title}")
    return redirect('tasks:sprint_planning', slug=slug)



