import logging
import secrets
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from .models import Task, TaskActivity, TaskComment, TaskStatus, TaskPriority, CodeReviewRequest, CodeReviewStatus

logger = logging.getLogger(__name__)


def generate_unique_task_code() -> str:
    """
    Generate a unique 6-digit numeric task code (e.g. '619347').
    Uses secrets.randbelow for cryptographic randomness and validates uniqueness
    against existing database records with a retry loop.
    """
    max_attempts = 20
    for _ in range(max_attempts):
        # Generate number between 100000 and 999999 inclusive
        candidate = str(secrets.randbelow(900000) + 100000)
        if not Task.objects.filter(task_code=candidate).exists():
            return candidate

    # Fallback in theoretical saturation: sequential probe with existence check
    last_task = Task.objects.order_by('-created_at').first()
    if last_task and last_task.task_code.isdigit():
        base = int(last_task.task_code)
        for offset in range(1, 100):
            candidate = str(((base - 100000 + offset) % 900000) + 100000)
            if not Task.objects.filter(task_code=candidate).exists():
                return candidate
    raise RuntimeError("Failed to generate unique 6-digit task code.")


@transaction.atomic
def create_task(workspace, reporter, title, description='', status=TaskStatus.TODO,
                priority=TaskPriority.MEDIUM, assignee=None, due_date=None,
                estimated_hours=None, sprint='Sprint 01', tags='', sprint_ref=None) -> Task:
    """
    Creates a new task in the given workspace, assigning a collision-free 6-digit ID,
    enforcing active workspace membership for assignees, and recording an initial TaskActivity log.
    """
    from django.core.exceptions import ValidationError
    from workspaces.models import WorkspaceMembership, MembershipStatus

    if assignee is not None:
        is_member = WorkspaceMembership.objects.filter(
            workspace=workspace,
            user=assignee,
            status=MembershipStatus.ACTIVE,
        ).exists()
        if not is_member:
            raise ValidationError("Assignee must be an active member of this workspace.")

    if sprint_ref and sprint_ref.workspace_id != workspace.id:
        raise ValidationError("Selected sprint does not belong to this workspace.")

    if sprint_ref:
        sprint = sprint_ref.name
    elif not sprint:
        sprint = 'Backlog'

    task = None
    for attempt in range(5):
        task_code = generate_unique_task_code()
        try:
            with transaction.atomic():
                task = Task.objects.create(
                    task_code=task_code,
                    workspace=workspace,
                    reporter=reporter,
                    title=title.strip(),
                    description=description.strip() if description else '',
                    status=status,
                    priority=priority,
                    assignee=assignee,
                    due_date=due_date,
                    estimated_hours=estimated_hours,
                    sprint=sprint,
                    sprint_ref=sprint_ref,
                    tags=tags or ''
                )
            break
        except IntegrityError as exc:
            if 'task_code' in str(exc).lower() and attempt < 4:
                continue
            raise

    # Log task creation activity
    TaskActivity.objects.create(
        task=task,
        actor=reporter,
        action=TaskActivity.Action.CREATED,
        new_value=task.title,
        message=f"Created task #{task.task_code} in '{workspace.name}'"
    )

    # Generate initial structured system comment in COMMENTS
    TaskComment.objects.create(
        task=task,
        author=reporter,
        comment_type=TaskComment.CommentType.SYSTEM,
        system_event_type=TaskComment.SystemEventType.TASK_CREATED,
        content=f"Task #{task.task_code} created by {reporter.full_name or reporter.username if reporter else 'System'} in '{workspace.name}'",
        metadata={
            'task_code': task.task_code,
            'display_code': task.display_code,
            'title': task.title,
            'priority': task.get_priority_display(),
            'priority_display': task.get_priority_display(),
            'status': task.get_status_display(),
            'status_display': task.get_status_display(),
            'requester': (reporter.full_name or reporter.email) if reporter else 'Unknown',
            'assignee': (assignee.full_name or assignee.email) if assignee else 'Unassigned',
            'sprint': task.sprint_display if hasattr(task, 'sprint_display') else (task.sprint or 'Backlog'),
            'description': task.description or '',
            'due_date': str(due_date) if due_date else None,
        }
    )

    if assignee:
        assignee_name = assignee.full_name or assignee.email
        TaskActivity.objects.create(
            task=task,
            actor=reporter,
            action=TaskActivity.Action.ASSIGNED,
            new_value=assignee_name,
            message=f"Assigned task to {assignee_name}"
        )
        # Notify assignee (only if still authorized in workspace)
        from workspaces.permissions import has_active_workspace_access
        if has_active_workspace_access(assignee, workspace):
            try:
                from notifications.services import create_notification
                from notifications.models import NotificationCategory, NotificationType
                create_notification(
                    recipient=assignee,
                    category=NotificationCategory.TASK,
                    notification_type=NotificationType.TASK_ASSIGNED,
                    title=f"Task #{task.task_code} Assigned",
                    body=f"You were assigned to '{task.title}' by {reporter.full_name or reporter.email}",
                    workspace=workspace,
                    actor=reporter,
                    action_url=task.get_absolute_url()
                )
            except Exception:
                pass

            # Email assignee
            try:
                from notifications.email_service import send_task_assigned_email
                if not reporter or assignee.id != reporter.id:
                    send_task_assigned_email(task=task, assignee=assignee, actor=reporter)
            except Exception:
                pass

    return task


@transaction.atomic
def update_task(task: Task, actor, **kwargs) -> Task:
    """
    Updates task fields and creates granular TaskActivity records for each changed field.
    Supported fields: title, description, status, priority, assignee, due_date, estimated_hours, sprint, tags.
    """
    # Fetch current database record to accurately detect changes even if task was mutated in-memory
    db_task = Task.objects.select_related('assignee').get(pk=task.pk) if task.pk else None
    updated_fields = []
    
    # Check status change
    if 'status' in kwargs:
        target_status = kwargs['status']
        current_status = db_task.status if db_task else task.status
        if target_status != current_status:
            old_status = db_task.get_status_display() if db_task else task.get_status_display()
            task.status = target_status
            new_status = task.get_status_display()
            TaskActivity.objects.create(
                task=task,
                actor=actor,
                action=TaskActivity.Action.STATUS_CHANGED,
                old_value=old_status,
                new_value=new_status,
                message=f"Changed status from '{old_status}' to '{new_status}'"
            )
            # Create system comment for status change
            actor_name = (actor.full_name or actor.username or actor.email) if actor else "System"
            TaskComment.objects.create(
                task=task,
                author=actor,
                comment_type=TaskComment.CommentType.SYSTEM,
                system_event_type=getattr(TaskComment.SystemEventType, 'TASK_STATUS_CHANGED', 'TASK_STATUS_CHANGED'),
                content=f"{actor_name} changed the task status from {old_status} to {new_status}.",
                metadata={
                    'task_code': task.task_code,
                    'title': task.title,
                    'old_status': old_status,
                    'new_status': new_status,
                    'actor': actor_name,
                    'changed_by': actor_name,
                    'actor_id': str(actor.id) if actor else None,
                }
            )
            # Notify reporter of status update
            try:
                from notifications.services import create_notification
                from notifications.models import NotificationCategory, NotificationType
                if task.reporter and actor and task.reporter.id != actor.id:
                    create_notification(
                        recipient=task.reporter,
                        category=NotificationCategory.TASK,
                        notification_type=NotificationType.TASK_STATUS_CHANGED,
                        title=f"Task #{task.task_code} Status: {new_status}",
                        body=f"Task '{task.title}' was moved to {new_status} by {actor.full_name or actor.email}",
                        workspace=task.workspace,
                        actor=actor,
                        action_url=task.get_absolute_url()
                    )
            except Exception:
                pass
        else:
            task.status = target_status
        updated_fields.append('status')

    # Check priority change
    if 'priority' in kwargs:
        target_pri = kwargs['priority']
        current_pri = db_task.priority if db_task else task.priority
        if target_pri != current_pri:
            old_pri = db_task.get_priority_display() if db_task else task.get_priority_display()
            task.priority = target_pri
            new_pri = task.get_priority_display()
            TaskActivity.objects.create(
                task=task,
                actor=actor,
                action=TaskActivity.Action.PRIORITY_CHANGED,
                old_value=old_pri,
                new_value=new_pri,
                message=f"Changed priority from '{old_pri}' to '{new_pri}'"
            )
        else:
            task.priority = target_pri
        updated_fields.append('priority')

    # Check assignee change
    if 'assignee' in kwargs:
        target_assignee = kwargs['assignee']
        current_assignee = db_task.assignee if db_task else task.assignee
        if target_assignee != current_assignee:
            old_assignee_name = (current_assignee.full_name or current_assignee.email) if current_assignee else "Unassigned"
            task.assignee = target_assignee
            new_assignee_name = (target_assignee.full_name or target_assignee.email) if target_assignee else "Unassigned"
            TaskActivity.objects.create(
                task=task,
                actor=actor,
                action=TaskActivity.Action.ASSIGNED,
                old_value=old_assignee_name,
                new_value=new_assignee_name,
                message=f"Reassigned from {old_assignee_name} to {new_assignee_name}"
            )
            # Create concise system comment on reassignment (no full description dump)
            sprint_name = task.sprint_display if hasattr(task, 'sprint_display') else (task.sprint or 'Backlog')
            TaskComment.objects.create(
                task=task,
                author=actor,
                comment_type=TaskComment.CommentType.SYSTEM,
                system_event_type=getattr(TaskComment.SystemEventType, 'TASK_ASSIGNED', 'TASK_ASSIGNED'),
                content=f"T-{task.task_code} — {task.title} was assigned to {new_assignee_name}.",
                metadata={
                    'task_code': task.task_code,
                    'display_code': task.display_code,
                    'title': task.title,
                    'previous_assignee': old_assignee_name,
                    'assignee': new_assignee_name,
                    'assignee_name': new_assignee_name,
                    'assignee_id': target_assignee.id if target_assignee else None,
                    'sprint': sprint_name,
                    'status': task.get_status_display(),
                    'priority': task.get_priority_display(),
                    'actor': actor.full_name or actor.email if actor else 'System',
                }
            )
            # Notify new assignee (only if still authorized in workspace)
            from workspaces.permissions import has_active_workspace_access
            if task.assignee and actor and task.assignee.id != actor.id and has_active_workspace_access(task.assignee, task.workspace):
                try:
                    from notifications.services import create_notification
                    from notifications.models import NotificationCategory, NotificationType
                    create_notification(
                        recipient=task.assignee,
                        category=NotificationCategory.TASK,
                        notification_type=NotificationType.TASK_ASSIGNED,
                        title=f"Task #{task.task_code} Assigned",
                        body=f"You were assigned to '{task.title}' by {actor.full_name or actor.email}",
                        workspace=task.workspace,
                        actor=actor,
                        action_url=task.get_absolute_url()
                    )
                except Exception:
                    pass

                # Email new assignee
                try:
                    from notifications.email_service import send_task_assigned_email
                    send_task_assigned_email(task=task, assignee=task.assignee, actor=actor)
                except Exception:
                    pass
        else:
            task.assignee = target_assignee
        updated_fields.append('assignee')

    # Check due date change
    if 'due_date' in kwargs:
        target_due = kwargs['due_date']
        current_due = db_task.due_date if db_task else task.due_date
        if target_due != current_due:
            old_due_str = str(current_due) if current_due else "None"
            task.due_date = target_due
            new_due_str = str(task.due_date) if task.due_date else "None"
            TaskActivity.objects.create(
                task=task,
                actor=actor,
                action=TaskActivity.Action.UPDATED,
                old_value=old_due_str,
                new_value=new_due_str,
                message=f"Updated due date to {new_due_str}"
            )
        else:
            task.due_date = target_due
        updated_fields.append('due_date')

    # Check sprint change
    if 'sprint_ref' in kwargs or 'sprint' in kwargs:
        target_sprint_ref = kwargs.get('sprint_ref')
        target_sprint_name = kwargs.get('sprint')
        if target_sprint_ref:
            target_sprint_name = target_sprint_ref.name
        elif target_sprint_name is None and target_sprint_ref is None:
            target_sprint_name = 'Backlog'

        current_sprint_ref = db_task.sprint_ref if db_task else task.sprint_ref
        current_sprint_name = db_task.sprint if db_task else task.sprint

        if target_sprint_ref != current_sprint_ref or target_sprint_name != current_sprint_name:
            old_display = current_sprint_ref.name if current_sprint_ref else (current_sprint_name or "Backlog")
            new_display = target_sprint_ref.name if target_sprint_ref else (target_sprint_name or "Backlog")
            task.sprint_ref = target_sprint_ref
            task.sprint = new_display
            TaskActivity.objects.create(
                task=task,
                actor=actor,
                action=TaskActivity.Action.UPDATED,
                old_value=old_display,
                new_value=new_display,
                message=f"Moved task to sprint '{new_display}'"
            )
            updated_fields.extend(['sprint_ref', 'sprint'])
        else:
            task.sprint_ref = target_sprint_ref
            task.sprint = target_sprint_name or task.sprint
            updated_fields.extend(['sprint_ref', 'sprint'])

    # Check title change
    if 'title' in kwargs:
        target_title = (kwargs['title'] or '').strip()
        current_title = (db_task.title if db_task else task.title) or ''
        if target_title != current_title:
            task.title = target_title
            if actor:
                TaskActivity.objects.create(
                    task=task,
                    actor=actor,
                    action=TaskActivity.Action.UPDATED,
                    old_value=current_title[:255],
                    new_value=target_title[:255],
                    message=f"Updated task title to '{target_title[:100]}'"
                )
        else:
            task.title = target_title
        updated_fields.append('title')

    # Check description change
    if 'description' in kwargs:
        target_desc = (kwargs['description'] or '').strip()
        current_desc = ((db_task.description or '').strip() if db_task else (task.description or '').strip())
        if target_desc != current_desc:
            task.description = target_desc
            old_snippet = (current_desc[:100] + '...') if len(current_desc) > 100 else (current_desc or 'Empty')
            new_snippet = (target_desc[:100] + '...') if len(target_desc) > 100 else (target_desc or 'Empty')
            if actor:
                TaskActivity.objects.create(
                    task=task,
                    actor=actor,
                    action=TaskActivity.Action.UPDATED,
                    old_value=old_snippet[:255],
                    new_value=new_snippet[:255],
                    message="Updated task description"
                )
        else:
            task.description = target_desc
        updated_fields.append('description')

    # Check estimated hours change
    if 'estimated_hours' in kwargs:
        target_hours = kwargs['estimated_hours']
        current_hours = db_task.estimated_hours if db_task else task.estimated_hours
        target_val = float(target_hours) if target_hours is not None else None
        current_val = float(current_hours) if current_hours is not None else None
        if target_val != current_val:
            task.estimated_hours = target_hours
            old_hours_str = f"{current_hours}h" if current_hours is not None else "None"
            new_hours_str = f"{target_hours}h" if target_hours is not None else "None"
            if actor:
                TaskActivity.objects.create(
                    task=task,
                    actor=actor,
                    action=TaskActivity.Action.UPDATED,
                    old_value=old_hours_str,
                    new_value=new_hours_str,
                    message=f"Updated estimated hours from {old_hours_str} to {new_hours_str}"
                )
        else:
            task.estimated_hours = target_hours
        updated_fields.append('estimated_hours')

    # Check tags change
    if 'tags' in kwargs:
        target_tags = (kwargs['tags'] or '').strip()
        current_tags = ((db_task.tags or '').strip() if db_task else (task.tags or '').strip())
        if target_tags != current_tags:
            task.tags = target_tags
            old_tags_str = current_tags or "None"
            new_tags_str = target_tags or "None"
            if actor:
                TaskActivity.objects.create(
                    task=task,
                    actor=actor,
                    action=TaskActivity.Action.UPDATED,
                    old_value=old_tags_str[:255],
                    new_value=new_tags_str[:255],
                    message=f"Updated tags to '{new_tags_str[:100]}'"
                )
        else:
            task.tags = target_tags
        updated_fields.append('tags')

    if updated_fields:
        updated_fields.append('updated_at')
        task.save(update_fields=list(set(updated_fields)))

    return task


def change_task_status(task: Task, actor, new_status: str) -> Task:
    """Helper specifically for quick Kanban moves."""
    if new_status not in dict(TaskStatus.choices):
        raise ValueError(f"Invalid status '{new_status}'")
    return update_task(task, actor, status=new_status)


@transaction.atomic
def sync_subtasks(task: Task, subtasks_data: list, actor=None) -> list:
    """
    Synchronize subtasks for a task from an ordered list of dicts:
    [{ 'id': '...', 'title': '...', 'is_completed': False }, ...]
    Creates new subtasks, updates existing ones, and removes unreferenced ones.
    Audits creations, title edits, status changes, and deletions in TaskActivity when actor is provided.
    """
    from .models import Subtask
    existing_subtasks = {str(st.id): st for st in task.subtasks.all()}
    kept_ids = set()
    result = []

    for index, item in enumerate(subtasks_data):
        title = item.get('title', '').strip()
        if not title:
            continue

        raw_id = str(item.get('id', '')).strip()
        is_completed = bool(item.get('is_completed', False))

        if raw_id in existing_subtasks:
            # Update existing
            st = existing_subtasks[raw_id]
            old_title = st.title
            old_completed = st.is_completed

            st.title = title
            st.is_completed = is_completed
            st.order = index
            st.save(update_fields=['title', 'is_completed', 'order', 'updated_at'])
            kept_ids.add(raw_id)
            result.append(st)

            if actor:
                if title != old_title:
                    TaskActivity.objects.create(
                        task=task,
                        actor=actor,
                        action=TaskActivity.Action.UPDATED,
                        old_value=old_title,
                        new_value=title,
                        message=f"Updated subtask: '{title}'"
                    )
                if is_completed != old_completed:
                    status_text = "completed" if is_completed else "reopened"
                    TaskActivity.objects.create(
                        task=task,
                        actor=actor,
                        action=TaskActivity.Action.UPDATED,
                        old_value=str(old_completed),
                        new_value=str(is_completed),
                        message=f"Marked subtask '{title}' as {status_text}."
                    )
        else:
            # Create new
            st = Subtask.objects.create(
                task=task,
                title=title,
                is_completed=is_completed,
                order=index
            )
            kept_ids.add(str(st.id))
            result.append(st)

            if actor:
                TaskActivity.objects.create(
                    task=task,
                    actor=actor,
                    action=TaskActivity.Action.UPDATED,
                    old_value="",
                    new_value=title,
                    message=f"Added subtask: '{title}'"
                )

    # Delete removed subtasks
    to_delete = [st for st_id, st in existing_subtasks.items() if st_id not in kept_ids]
    if to_delete:
        Subtask.objects.filter(id__in=[st.id for st in to_delete]).delete()
        if actor:
            for deleted_st in to_delete:
                TaskActivity.objects.create(
                    task=task,
                    actor=actor,
                    action=TaskActivity.Action.UPDATED,
                    old_value=deleted_st.title,
                    new_value="",
                    message=f"Deleted subtask: '{deleted_st.title}'"
                )

    return result


@transaction.atomic
def create_subtask(task: Task, title: str, is_completed: bool = False, actor=None):
    """
    Create a single subtask on a task and optionally log TaskActivity.
    """
    from .models import Subtask
    title = title.strip()
    if not title:
        raise ValueError("Subtask title cannot be blank.")

    next_order = task.subtasks.count()
    subtask = Subtask.objects.create(
        task=task,
        title=title,
        is_completed=is_completed,
        order=next_order
    )

    if actor:
        TaskActivity.objects.create(
            task=task,
            actor=actor,
            action=TaskActivity.Action.UPDATED,
            new_value=title,
            message=f"Added subtask: '{title}'"
        )

    return subtask


@transaction.atomic
def toggle_subtask(task: Task, subtask_id, actor=None):
    """
    Toggle subtask completion status.
    """
    from .models import Subtask
    subtask = task.subtasks.get(id=subtask_id)
    subtask.is_completed = not subtask.is_completed
    subtask.save(update_fields=['is_completed', 'updated_at'])

    if actor:
        status_text = "completed" if subtask.is_completed else "reopened"
        TaskActivity.objects.create(
            task=task,
            actor=actor,
            action=TaskActivity.Action.UPDATED,
            new_value=str(subtask.is_completed),
            message=f"Marked subtask '{subtask.title}' as {status_text}."
        )

    return subtask


@transaction.atomic
def delete_subtask(task: Task, subtask_id, actor=None):
    """
    Delete a subtask from a task.
    """
    from .models import Subtask
    subtask = task.subtasks.get(id=subtask_id)
    title = subtask.title
    subtask.delete()

    if actor:
        TaskActivity.objects.create(
            task=task,
            actor=actor,
            action=TaskActivity.Action.UPDATED,
            new_value="",
            message=f"Deleted subtask: '{title}'"
        )
    return True


def generate_unique_code_review_code() -> str:
    """
    Generate unique code review reference, e.g. 'CR-619347'.
    Uses secrets.randbelow for cryptographic randomness with retry uniqueness validation.
    """
    max_attempts = 20
    for _ in range(max_attempts):
        candidate = f"CR-{secrets.randbelow(900000) + 100000}"
        if not CodeReviewRequest.objects.filter(review_code=candidate).exists():
            return candidate

    last_cr = CodeReviewRequest.objects.order_by('-created_at').first()
    if last_cr and last_cr.review_code.startswith("CR-") and last_cr.review_code[3:].isdigit():
        num = (int(last_cr.review_code[3:]) + 1) % 900000 + 100000
        return f"CR-{num}"
    return f"CR-{secrets.randbelow(900000) + 100000}"


@transaction.atomic
def create_code_review_request(task: Task, requester, title: str, github_pr_url: str = '',
                               description: str = '', reviewer=None, status=CodeReviewStatus.REQUESTED) -> CodeReviewRequest:
    """
    Creates a new CodeReviewRequest linked to a Task, logs a real TaskActivity entry,
    and automatically posts a structured system comment in Task Comments.
    Validates requester membership, reviewer membership (if provided), PR URL (if provided), and duplicate active requests.
    """
    import re
    from django.core.exceptions import PermissionDenied, ValidationError
    from workspaces.models import WorkspaceMembership, MembershipStatus

    # Server-side validation: requester must be active member of task workspace
    if not WorkspaceMembership.objects.filter(
        workspace=task.workspace,
        user=requester,
        status=MembershipStatus.ACTIVE
    ).exists():
        raise PermissionDenied("Requester is not an active member of this workspace.")

    # Server-side validation: reviewer must be active member of task workspace if provided
    if reviewer:
        if not WorkspaceMembership.objects.filter(
            workspace=task.workspace,
            user=reviewer,
            status=MembershipStatus.ACTIVE
        ).exists():
            raise PermissionDenied("Selected reviewer is not an active member of this workspace.")

    clean_url = (github_pr_url or '').strip()
    # Validate PR URL format only if provided
    if clean_url:
        pr_pattern = re.compile(r'^https?://(www\.)?github\.com/[\w.-]+/[\w.-]+/pull/\d+/?$')
        if not pr_pattern.match(clean_url):
            raise ValidationError("Invalid GitHub Pull Request URL.")

        # Check duplicate active review request on the same task for the same PR URL
        existing = CodeReviewRequest.objects.filter(
            task=task,
            github_pr_url=clean_url
        ).exclude(status__in=[CodeReviewStatus.CLOSED, CodeReviewStatus.MERGED, CodeReviewStatus.REJECTED])
        if existing.exists():
            raise ValidationError("An active code review request for this pull request already exists on this task.")

    review_code = generate_unique_code_review_code()
    cr = CodeReviewRequest.objects.create(
        review_code=review_code,
        task=task,
        requester=requester,
        reviewer=reviewer,
        title=title.strip(),
        description=description.strip() if description else '',
        github_pr_url=clean_url,
        status=status
    )

    # 1. Structured System Comment in COMMENTS
    pr_suffix = f" for PR: {clean_url}" if clean_url else ""
    TaskComment.objects.create(
        task=task,
        author=requester,
        comment_type=TaskComment.CommentType.SYSTEM,
        system_event_type=TaskComment.SystemEventType.CODE_REVIEW_REQUESTED,
        code_review=cr,
        content=f"Code Review {review_code} requested{pr_suffix}",
        metadata={
            'review_code': review_code,
            'title': cr.title,
            'task_code': task.task_code,
            'task_title': task.title,
            'requester': requester.full_name or requester.email,
            'reviewer': (reviewer.full_name or reviewer.email) if reviewer else 'Unassigned',
            'status': cr.get_status_display(),
            'github_pr_url': clean_url,
        }
    )

    # 2. Activity Log
    reviewer_text = f" with reviewer {reviewer.full_name or reviewer.email}" if reviewer else ""
    TaskActivity.objects.create(
        task=task,
        actor=requester,
        action=TaskActivity.Action.UPDATED,
        new_value=review_code,
        message=f"Created Code Review Request {review_code}{reviewer_text}{pr_suffix}"
    )

    # 3. Optional Code Review Request Email (routed via centralized digest policy after commit)
    if reviewer and reviewer != requester:
        review_detail_url = reverse('tasks:code_review_detail', kwargs={
            'slug': task.workspace.slug,
            'review_code': review_code,
        })
        def _send_cr_req(rev=reviewer, req_u=requester, r_code=review_code, r_title=cr.title, ws=task.workspace, r_id=cr.id, url=review_detail_url):
            try:
                from workspaces.permissions import has_active_workspace_access
                if not has_active_workspace_access(rev, ws):
                    return
                from notifications.email_service import send_code_review_email
                send_code_review_email(
                    rev, req_u, r_code, r_title, url,
                    workspace=ws, target_id=str(r_id),
                    event_id=f"cr_req:{r_id}:{rev.id}", is_decision=False,
                )
            except Exception as exc:
                logger.warning("Failed sending code review request email (%s)", type(exc).__name__)
        transaction.on_commit(_send_cr_req)

    return cr


@transaction.atomic
def update_code_review_status(code_review: CodeReviewRequest, actor, new_status: str) -> CodeReviewRequest:
    """
    Updates the status of a CodeReviewRequest with server-side permission enforcement,
    creates a structured system comment in Task Comments, and records an activity log on the connected task.
    """
    from django.core.exceptions import PermissionDenied, ValidationError
    from workspaces.models import WorkspaceMembership, MembershipStatus, WorkspaceRole

    if new_status not in dict(CodeReviewStatus.choices):
        raise ValidationError(f"Invalid code review status '{new_status}'.")

    # Lock review row to serialize concurrent status updates
    code_review = CodeReviewRequest.objects.select_for_update().get(pk=code_review.pk)
    task = Task.objects.select_related('workspace').get(pk=code_review.task_id)
    code_review.task = task

    # Permission check: Actor must be active workspace member
    membership = WorkspaceMembership.objects.filter(
        workspace=task.workspace,
        user=actor,
        status=MembershipStatus.ACTIVE
    ).first()

    if not membership:
        raise PermissionDenied("Actor is not an active member of this workspace.")

    # Block requester and task assignee from self-approving/deciding regardless of Admin/Manager role
    is_self_author = (
        actor.id == code_review.requester_id
        or (task.assignee_id and actor.id == task.assignee_id)
    )
    decision_statuses = {
        CodeReviewStatus.APPROVED,
        CodeReviewStatus.CHANGES_REQUESTED,
        CodeReviewStatus.REJECTED,
    }
    if new_status in decision_statuses and is_self_author:
        raise PermissionDenied("You cannot approve or submit a review decision on your own task or code review request.")

    # Admins, managers, or assigned reviewer can transition review statuses
    is_privileged = (membership.role in [WorkspaceRole.ADMIN, WorkspaceRole.MANAGER])
    is_assigned_reviewer = (code_review.reviewer_id and actor.id == code_review.reviewer_id)

    if new_status in decision_statuses:
        if not (is_privileged or is_assigned_reviewer):
            raise PermissionDenied("Only an assigned reviewer or non-author Admin/Manager can approve or reject a code review.")
    elif not (is_privileged or is_assigned_reviewer or is_self_author):
        raise PermissionDenied("You do not have permission to modify this code review status.")

    old_status_display = code_review.get_status_display()
    code_review.status = new_status
    code_review.save(update_fields=['status', 'updated_at'])
    new_status_display = code_review.get_status_display()

    # Transition linked Task -> TESTING on APPROVED only when the transition is valid
    if new_status == CodeReviewStatus.APPROVED and task.status in (
        TaskStatus.TODO,
        TaskStatus.IN_PROGRESS,
        TaskStatus.CODE_REVIEW,
    ):
        prev_task_status_display = task.get_status_display()
        task.status = TaskStatus.TESTING
        task.save(update_fields=['status', 'updated_at'])
        TaskActivity.objects.create(
            task=task,
            actor=actor,
            action=TaskActivity.Action.STATUS_CHANGED,
            old_value=prev_task_status_display,
            new_value=task.get_status_display(),
            message=f"Task automatically moved to Testing after Code Review {code_review.review_code} was approved.",
        )

    # 1. Structured System Comment in COMMENTS
    TaskComment.objects.create(
        task=code_review.task,
        author=actor,
        comment_type=TaskComment.CommentType.SYSTEM,
        system_event_type=TaskComment.SystemEventType.CODE_REVIEW_STATUS_CHANGED,
        code_review=code_review,
        content=f"Code Review {code_review.review_code} status updated: {old_status_display} → {new_status_display}",
        metadata={
            'review_code': code_review.review_code,
            'old_status': old_status_display,
            'new_status': new_status_display,
            'actor': actor.full_name or actor.email if actor else 'System',
            'changed_by': actor.full_name or actor.email if actor else 'System',
        }
    )

    # 2. Activity Log
    TaskActivity.objects.create(
        task=code_review.task,
        actor=actor,
        action=TaskActivity.Action.STATUS_CHANGED,
        old_value=old_status_display,
        new_value=new_status_display,
        message=f"🔵 Code Review {code_review.review_code} status changed: {old_status_display} → {new_status_display} by {actor.full_name or actor.email if actor else 'System'}"
    )

    return code_review


@transaction.atomic
def submit_code_review_decision(code_review_id, actor, decision: str, message: str, verified_gates: list = None) -> CodeReviewRequest:
    """
    Submits an authoritative review decision (Approved, Changes Requested, or Rejected)
    for a CodeReviewRequest within an isolated database transaction with row locking.

    Requirements:
    1. Validates decision is one of APPROVED, CHANGES_REQUESTED, REJECTED.
    2. Validates non-empty, meaningful decision message (>= 3 chars).
    3. Validates status transitions: can only decide on active reviewable states (REQUESTED, IN_REVIEW, or CHANGES_REQUESTED).
       Terminal states (APPROVED, REJECTED, MERGED, CLOSED) cannot be decided upon.
       Duplicate decision (same status) is rejected.
    4. RBAC: Only assigned reviewer or workspace Admin/Manager can submit a decision.
    5. Persists decision, updates CodeReviewRequest.
    6. Creates structured audit TaskComment on the review's history timeline.
    7. Creates user discussion TaskComment on the review's discussion feed.
    8. Creates TaskActivity on the linked task with review code, status, reviewer, message, and review URL.
    9. Dispatches in-app notification to the review requester (preventing self-notifications).
    """
    from django.core.exceptions import ValidationError, PermissionDenied
    from django.urls import reverse
    from workspaces.models import WorkspaceMembership, WorkspaceRole, MembershipStatus
    from notifications.services import create_notification
    from notifications.models import NotificationCategory, NotificationType

    # 1. Allowed decisions
    valid_decisions = [
        CodeReviewStatus.APPROVED,
        CodeReviewStatus.CHANGES_REQUESTED,
        CodeReviewStatus.REJECTED
    ]
    if decision not in valid_decisions:
        raise ValidationError(f"Invalid decision '{decision}'. Must be Approved, Changes Requested, or Rejected.")

    # 2. Validate message
    clean_message = (message or '').strip()
    if len(clean_message) < 5:
        raise ValidationError("A meaningful decision message is required (minimum 5 characters).")

    # 3. Lock row to prevent race conditions or concurrent duplicate decisions
    try:
        code_review = CodeReviewRequest.objects.select_for_update().get(pk=code_review_id)
    except CodeReviewRequest.DoesNotExist:
        raise ValidationError("Code review request does not exist.")

    # Load related task, workspace, and relationships separately after acquiring
    # the review-row lock, without extending the FOR UPDATE locking query across nullable joins.
    task = Task.objects.select_related('workspace').get(id=code_review.task_id)
    code_review.task = task
    workspace = task.workspace

    # 4. RBAC check: Assigned reviewer or workspace Admin/Manager, never requester/assignee self-approval
    if actor.id == code_review.requester_id or (task.assignee_id and actor.id == task.assignee_id):
        raise PermissionDenied("Requesters and task assignees cannot approve or decide their own code review.")

    is_assigned_reviewer = (code_review.reviewer_id and actor.id == code_review.reviewer_id)
    is_admin_or_manager = WorkspaceMembership.objects.filter(
        workspace=workspace,
        user=actor,
        role__in=[WorkspaceRole.ADMIN, WorkspaceRole.MANAGER],
        status=MembershipStatus.ACTIVE
    ).exists()

    if not (is_assigned_reviewer or is_admin_or_manager):
        raise PermissionDenied("Only the assigned reviewer or a workspace Admin/Manager can submit a review decision.")

    # 5. Validate status transition
    if code_review.status == decision:
        raise ValidationError(f"Review is already {code_review.get_status_display()}.")

    terminal_statuses = [
        CodeReviewStatus.APPROVED,
        CodeReviewStatus.REJECTED,
        CodeReviewStatus.MERGED,
        CodeReviewStatus.CLOSED
    ]
    if code_review.status in terminal_statuses:
        raise ValidationError(
            f"Cannot submit decision on a review that is already {code_review.get_status_display()}."
        )

    old_status_display = code_review.get_status_display()
    code_review.status = decision
    code_review.save(update_fields=['status', 'updated_at'])
    decision_display = code_review.get_status_display()

    if decision == CodeReviewStatus.APPROVED and task.status in (
        TaskStatus.TODO,
        TaskStatus.IN_PROGRESS,
        TaskStatus.CODE_REVIEW,
    ):
        prev_task_status_display = task.get_status_display()
        task.status = TaskStatus.TESTING
        task.save(update_fields=['status', 'updated_at'])
        TaskActivity.objects.create(
            task=task,
            actor=actor,
            action=TaskActivity.Action.STATUS_CHANGED,
            old_value=prev_task_status_display,
            new_value=task.get_status_display(),
            message=f"Task automatically moved to Testing after Code Review {code_review.review_code} was approved.",
        )

    reviewer_name = actor.full_name or actor.email

    review_url = reverse('tasks:code_review_detail', kwargs={
        'slug': workspace.slug,
        'review_code': code_review.review_code
    })

    # Clean verified gates
    clean_gates = [str(g).strip() for g in (verified_gates or []) if str(g).strip()]

    # 6. System audit event for the review's Activity & History timeline (Tab 3)
    decision_event = TaskComment.objects.create(
        task=code_review.task,
        author=actor,
        comment_type=TaskComment.CommentType.SYSTEM,
        system_event_type=TaskComment.SystemEventType.CODE_REVIEW_STATUS_CHANGED,
        code_review=code_review,
        content=f"Review decision submitted: {decision_display}\n\n{clean_message}",
        metadata={
            'review_code': code_review.review_code,
            'decision': decision,
            'decision_display': decision_display,
            'reviewer_name': reviewer_name,
            'reviewer_id': str(actor.id),
            'message': clean_message,
            'old_status': old_status_display,
            'new_status': decision_display,
            'verified_gates': clean_gates,
        }
    )

    # 7. Discussion comment for the review's Comments & Decision stream (Tab 2)
    discussion_content = f"**Review Decision: {decision_display}**\n\n{clean_message}"
    if clean_gates:
        gates_md = "\n\n**Quality Gates Verified:**\n" + "\n".join([f"- ✔️ {g}" for g in clean_gates])
        discussion_content += gates_md

    TaskComment.objects.create(
        task=code_review.task,
        author=actor,
        comment_type=TaskComment.CommentType.USER,
        code_review=code_review,
        content=discussion_content,
        metadata={
            'is_decision': True,
            'decision': decision,
            'decision_display': decision_display,
            'reviewer_name': reviewer_name,
            'rationale': clean_message,
            'verified_gates': clean_gates,
        }
    )

    # 8. Linked Task Activity Feed entry (TaskActivity)
    TaskActivity.objects.create(
        task=code_review.task,
        actor=actor,
        action=TaskActivity.Action.STATUS_CHANGED,
        old_value=old_status_display,
        new_value=decision_display,
        message=(
            f"Code review {code_review.review_code} decided as '{decision_display}' by {reviewer_name}. "
            f"Message: {clean_message} "
            f"(Review: {review_url})"
        )
    )

    # 9. In-App Notification & Email to Requester (suppressing self-notification and unauthorized recipients)
    from workspaces.permissions import has_active_workspace_access
    if code_review.requester and code_review.requester_id != actor.id and has_active_workspace_access(code_review.requester, workspace):
        try:
            create_notification(
                recipient=code_review.requester,
                category=NotificationCategory.TASK,
                notification_type=NotificationType.TASK_STATUS_CHANGED,
                title=f"Code Review {decision_display}: {code_review.review_code}",
                body=f"{reviewer_name} marked '{code_review.title}' as {decision_display}: {clean_message}",
                workspace=workspace,
                actor=actor,
                action_url=review_url
            )
        except Exception as e:
            logger.error(f"Failed to create notification for code review decision: {e}")

        def _send_cr_dec(req_u=code_review.requester, act=actor, r_code=code_review.review_code, r_title=code_review.title, ws=workspace, r_id=code_review.id, dec_evt_id=decision_event.id, dec_disp=decision_display, url=review_url, summary_msg=clean_message):
            try:
                from workspaces.permissions import has_active_workspace_access as _has_access
                if not _has_access(req_u, ws):
                    return
                from notifications.email_service import send_code_review_email
                send_code_review_email(
                    req_u, act, r_code, r_title, url,
                    workspace=ws, target_id=str(r_id),
                    event_id=f"cr_dec:{r_id}:{dec_evt_id}",
                    is_decision=True, summary=f"{dec_disp}: {summary_msg[:200]}",
                )
            except Exception as exc:
                logger.warning("Failed sending code review decision email (%s)", type(exc).__name__)
        transaction.on_commit(_send_cr_dec)

    return code_review


@transaction.atomic
def attach_bug_to_task(task: Task, bug, actor) -> TaskComment:
    """
    Attaches a Bug to a Task.
    Updates the Bug record, generates a real system-generated TaskComment,
    and records an event in TaskActivity as well as BugActivity.
    """
    from django.core.exceptions import PermissionDenied, ValidationError
    from bugs.models import BugActivity

    if task.workspace_id != bug.workspace_id:
        raise ValidationError("Bug does not belong to the same workspace as this task.")

    bug.linked_task = task
    bug.save(update_fields=['linked_task', 'updated_at'])

    actor_name = actor.full_name or actor.email if actor else 'System'

    # 1. System-generated COMMENT
    comment = TaskComment.objects.create(
        task=task,
        author=actor,
        comment_type=TaskComment.CommentType.SYSTEM,
        system_event_type=TaskComment.SystemEventType.BUG_ATTACHED,
        bug=bug,
        content=f"Bug {bug.bug_code} has been attached to this task.",
        metadata={
            'bug_code': bug.bug_code,
            'title': bug.title,
            'priority': bug.get_priority_display(),
            'severity': bug.get_severity_display(),
            'status': bug.get_status_display(),
            'assignee': (bug.assignee.full_name or bug.assignee.email) if bug.assignee else 'Unassigned',
            'actor': actor_name,
        }
    )

    # 2. Task ACTIVITY
    TaskActivity.objects.create(
        task=task,
        actor=actor,
        action=TaskActivity.Action.BUG_LINKED,
        new_value=bug.bug_code,
        message=f"🐛 {bug.bug_code} attached to task by {actor_name}"
    )

    # 3. Bug ACTIVITY
    BugActivity.objects.create(
        bug=bug,
        actor=actor,
        action=BugActivity.Action.UPDATED,
        new_value=task.task_code,
        message=f"Linked bug to task #{task.task_code} ({task.title}) by {actor_name}"
    )

    return comment


@transaction.atomic
def detach_bug_from_task(task: Task, bug, actor) -> TaskComment:
    """
    Detaches a Bug from a Task.
    Updates the Bug record, generates a real system-generated TaskComment,
    and records an event in TaskActivity as well as BugActivity.
    """
    from bugs.models import BugActivity

    bug.linked_task = None
    bug.save(update_fields=['linked_task', 'updated_at'])

    actor_name = actor.full_name or actor.email if actor else 'System'

    # 1. System-generated COMMENT
    comment = TaskComment.objects.create(
        task=task,
        author=actor,
        comment_type=TaskComment.CommentType.SYSTEM,
        system_event_type=TaskComment.SystemEventType.BUG_DETACHED,
        bug=bug,
        content=f"Bug {bug.bug_code} has been detached from this task by {actor_name}.",
        metadata={
            'bug_code': bug.bug_code,
            'title': bug.title,
            'actor': actor_name,
        }
    )

    # 2. Task ACTIVITY
    TaskActivity.objects.create(
        task=task,
        actor=actor,
        action=TaskActivity.Action.BUG_UNLINKED,
        new_value=bug.bug_code,
        message=f"🐛 {bug.bug_code} detached from task by {actor_name}"
    )

    # 3. Bug ACTIVITY
    BugActivity.objects.create(
        bug=bug,
        actor=actor,
        action=BugActivity.Action.UPDATED,
        new_value="None",
        message=f"Unlinked bug from task #{task.task_code} by {actor_name}"
    )

    return comment

