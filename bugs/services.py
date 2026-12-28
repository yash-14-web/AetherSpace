import secrets
from django.db import transaction
from .models import Bug, BugActivity, BugStatus


def generate_unique_bug_code():
    """
    Generate a collision-safe 6-digit numeric bug identifier with 'B-' prefix,
    e.g. 'B-882316'.
    Uses cryptographic randomness and loops with existence checks to guarantee uniqueness.
    """
    max_attempts = 100
    for _ in range(max_attempts):
        # 6-digit number between 100000 and 999999
        code_number = secrets.randbelow(900000) + 100000
        candidate_code = f"B-{code_number}"
        if not Bug.objects.filter(bug_code=candidate_code).exists():
            return candidate_code

    raise RuntimeError("Failed to generate a unique bug identifier after maximum retries.")


def _format_bug_hours(val):
    if val is None:
        return "Unestimated"
    num = float(val)
    if num == 0:
        return "0h"
    if num.is_integer():
        return f"{int(num)}h"
    return f"{num:g}h"


@transaction.atomic
def create_bug(
    workspace,
    reporter,
    title,
    description="",
    steps_to_reproduce="",
    expected_result="",
    actual_result="",
    status=BugStatus.OPEN,
    priority="MEDIUM",
    severity="SEV3",
    environment="STAGING",
    module=None,
    linked_task=None,
    browser_device="",
    sprint="",
    assignee=None,
    due_date=None,
    estimated_hours=None,
    labels="",
):
    """
    Create a new Bug with an automatically assigned collision-safe B-###### code
    and write the initial CREATED audit activity log.
    """
    bug_code = generate_unique_bug_code()

    bug = Bug.objects.create(
        bug_code=bug_code,
        workspace=workspace,
        reporter=reporter,
        title=title,
        description=description,
        steps_to_reproduce=steps_to_reproduce,
        expected_result=expected_result,
        actual_result=actual_result,
        status=status,
        priority=priority,
        severity=severity,
        environment=environment,
        module=module,
        linked_task=linked_task,
        browser_device=browser_device,
        sprint=sprint,
        assignee=assignee,
        due_date=due_date,
        estimated_hours=estimated_hours,
        labels=labels,
    )

    # Initial activity log
    BugActivity.objects.create(
        bug=bug,
        actor=reporter,
        action=BugActivity.Action.CREATED,
        new_value=bug_code,
        message=f"Raised bug {bug_code} with status '{bug.get_status_display()}' and priority '{bug.get_priority_display()}'.",
    )

    if linked_task:
        try:
            from tasks.services import attach_bug_to_task
            attach_bug_to_task(task=linked_task, bug=bug, actor=reporter)
        except Exception:
            BugActivity.objects.create(
                bug=bug,
                actor=reporter,
                action=BugActivity.Action.UPDATED,
                new_value=linked_task.task_code,
                message=f"Linked bug to task #{linked_task.task_code} ({linked_task.title}).",
            )

    if assignee:
        assignee_name = assignee.full_name or assignee.email
        BugActivity.objects.create(
            bug=bug,
            actor=reporter,
            action=BugActivity.Action.ASSIGNED,
            new_value=str(assignee.id),
            message=f"Assigned bug to {assignee_name}.",
        )
        # Notify assignee (only if still authorized in workspace)
        from workspaces.permissions import has_active_workspace_access
        if has_active_workspace_access(assignee, workspace):
            try:
                from notifications.services import create_notification
                from notifications.models import NotificationCategory, NotificationType
                create_notification(
                    recipient=assignee,
                    category=NotificationCategory.BUG,
                    notification_type=NotificationType.BUG_ASSIGNED,
                    title=f"Bug {bug.bug_code} Assigned",
                    body=f"You were assigned to bug '{bug.title}' by {reporter.full_name or reporter.email}",
                    workspace=workspace,
                    actor=reporter,
                    action_url=bug.get_absolute_url()
                )
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning(f"Failed to create bug assigned notification: {e}")

            # Email assignee
            try:
                from notifications.email_service import send_bug_assigned_email
                if not reporter or assignee.id != reporter.id:
                    send_bug_assigned_email(bug=bug, assignee=assignee, actor=reporter)
            except Exception:
                pass

    return bug


@transaction.atomic
def update_bug(bug, actor, **kwargs):
    """
    Update bug attributes and record granular BugActivity records for auditability.
    """
    changes = []

    # Check title change
    if 'title' in kwargs and kwargs['title'] and kwargs['title'] != bug.title:
        old_title = bug.title
        bug.title = kwargs['title']
        changes.append({
            'action': BugActivity.Action.UPDATED,
            'old': old_title,
            'new': bug.title,
            'msg': f"Changed title from '{old_title}' to '{bug.title}'."
        })

    # Check status change
    if 'status' in kwargs and kwargs['status'] and kwargs['status'] != bug.status:
        old_status = bug.get_status_display()
        bug.status = kwargs['status']
        new_status = bug.get_status_display()
        changes.append({
            'action': BugActivity.Action.STATUS_CHANGED,
            'old': old_status,
            'new': new_status,
            'msg': f"Status updated from '{old_status}' to '{new_status}'."
        })
        # Notify reporter if someone else updated status
        try:
            from notifications.services import create_notification
            from notifications.models import NotificationCategory, NotificationType
            if bug.reporter and actor and bug.reporter.id != actor.id:
                create_notification(
                    recipient=bug.reporter,
                    category=NotificationCategory.BUG,
                    notification_type=NotificationType.BUG_STATUS_CHANGED,
                    title=f"Bug {bug.bug_code} Status: {new_status}",
                    body=f"Bug '{bug.title}' was updated to {new_status} by {actor.full_name or actor.email}",
                    workspace=bug.workspace,
                    actor=actor,
                    action_url=bug.get_absolute_url()
                )
        except Exception:
            pass

    # Check priority change
    if 'priority' in kwargs and kwargs['priority'] and kwargs['priority'] != bug.priority:
        old_priority = bug.get_priority_display()
        bug.priority = kwargs['priority']
        new_priority = bug.get_priority_display()
        changes.append({
            'action': BugActivity.Action.PRIORITY_CHANGED,
            'old': old_priority,
            'new': new_priority,
            'msg': f"Priority updated from '{old_priority}' to '{new_priority}'."
        })

    # Check severity change
    if 'severity' in kwargs and kwargs['severity'] and kwargs['severity'] != bug.severity:
        old_severity = bug.get_severity_display()
        bug.severity = kwargs['severity']
        new_severity = bug.get_severity_display()
        changes.append({
            'action': BugActivity.Action.SEVERITY_CHANGED,
            'old': old_severity,
            'new': new_severity,
            'msg': f"Severity updated from '{old_severity}' to '{new_severity}'."
        })

    # Check assignee change
    if 'assignee' in kwargs and kwargs['assignee'] != bug.assignee:
        old_assignee = bug.assignee.full_name if bug.assignee else "Unassigned"
        new_assignee = kwargs['assignee'].full_name if kwargs['assignee'] else "Unassigned"
        bug.assignee = kwargs['assignee']
        changes.append({
            'action': BugActivity.Action.ASSIGNED,
            'old': old_assignee,
            'new': new_assignee,
            'msg': f"Reassigned bug from {old_assignee} to {new_assignee}."
        })
        # Notify new assignee (only if still authorized in workspace)
        from workspaces.permissions import has_active_workspace_access
        if bug.assignee and actor and bug.assignee.id != actor.id and has_active_workspace_access(bug.assignee, bug.workspace):
            try:
                from notifications.services import create_notification
                from notifications.models import NotificationCategory, NotificationType
                create_notification(
                    recipient=bug.assignee,
                    category=NotificationCategory.BUG,
                    notification_type=NotificationType.BUG_ASSIGNED,
                    title=f"Bug {bug.bug_code} Assigned",
                    body=f"You were assigned to bug '{bug.title}' by {actor.full_name or actor.email}",
                    workspace=bug.workspace,
                    actor=actor,
                    action_url=bug.get_absolute_url()
                )
            except Exception:
                pass

            # Email new assignee
            try:
                from notifications.email_service import send_bug_assigned_email
                send_bug_assigned_email(bug=bug, assignee=bug.assignee, actor=actor)
            except Exception:
                pass

    # Check reporter change
    if 'reporter' in kwargs and kwargs['reporter'] and kwargs['reporter'] != bug.reporter:
        old_reporter = bug.reporter.full_name or bug.reporter.email if bug.reporter else "None"
        new_reporter = kwargs['reporter'].full_name or kwargs['reporter'].email if kwargs['reporter'] else "None"
        bug.reporter = kwargs['reporter']
        changes.append({
            'action': BugActivity.Action.UPDATED,
            'old': old_reporter,
            'new': new_reporter,
            'msg': f"Changed reporter from {old_reporter} to {new_reporter}."
        })

    # Check module change
    if 'module' in kwargs and kwargs['module'] != bug.module:
        old_mod = bug.module.name if bug.module else "None"
        new_mod = kwargs['module'].name if kwargs['module'] else "None"
        bug.module = kwargs['module']
        changes.append({
            'action': BugActivity.Action.UPDATED,
            'old': old_mod,
            'new': new_mod,
            'msg': f"Changed module from '{old_mod}' to '{new_mod}'."
        })

    # Check linked_task change
    if 'linked_task' in kwargs and kwargs['linked_task'] != bug.linked_task:
        old_task_obj = bug.linked_task
        new_task_obj = kwargs['linked_task']
        old_task = f"#{bug.linked_task.task_code}" if bug.linked_task else "None"
        new_task = f"#{kwargs['linked_task'].task_code}" if kwargs['linked_task'] else "None"
        
        try:
            from tasks.services import attach_bug_to_task, detach_bug_from_task
            if old_task_obj:
                detach_bug_from_task(task=old_task_obj, bug=bug, actor=actor)
            if new_task_obj:
                attach_bug_to_task(task=new_task_obj, bug=bug, actor=actor)
        except Exception:
            bug.linked_task = kwargs['linked_task']
            changes.append({
                'action': BugActivity.Action.UPDATED,
                'old': old_task,
                'new': new_task,
                'msg': f"Changed linked task from {old_task} to {new_task}."
            })

    # Check estimated_hours change
    if 'estimated_hours' in kwargs:
        new_est = kwargs['estimated_hours']
        if new_est != bug.estimated_hours:
            old_disp = _format_bug_hours(bug.estimated_hours)
            new_disp = _format_bug_hours(new_est)
            bug.estimated_hours = new_est
            changes.append({
                'action': BugActivity.Action.UPDATED,
                'old': old_disp,
                'new': new_disp,
                'msg': f"Estimated effort updated from '{old_disp}' to '{new_disp}'."
            })

    # Update other scalar fields
    for field in [
        'title', 'description', 'steps_to_reproduce', 'expected_result',
        'actual_result', 'environment', 'browser_device', 'sprint',
        'due_date', 'estimated_hours', 'labels'
    ]:
        if field in kwargs:
            setattr(bug, field, kwargs[field])

    bug.save()

    for change in changes:
        BugActivity.objects.create(
            bug=bug,
            actor=actor,
            action=change['action'],
            old_value=change['old'],
            new_value=change['new'],
            message=change['msg']
        )

    if not changes:
        BugActivity.objects.create(
            bug=bug,
            actor=actor,
            action=BugActivity.Action.UPDATED,
            message="Updated bug details and technical notes."
        )

    return bug


@transaction.atomic
def change_bug_status(bug, new_status, actor):
    """
    Transition a bug's workflow status.
    """
    if bug.status == new_status:
        return bug

    old_display = bug.get_status_display()
    bug.status = new_status
    bug.save(update_fields=['status', 'updated_at'])
    new_display = bug.get_status_display()

    BugActivity.objects.create(
        bug=bug,
        actor=actor,
        action=BugActivity.Action.STATUS_CHANGED,
        old_value=old_display,
        new_value=new_display,
        message=f"Status updated from '{old_display}' to '{new_display}'."
    )
    return bug


@transaction.atomic
def attach_file_to_bug(bug, actor, file_obj):
    """
    Attach an uploaded file to a defect with 10MB limits, dangerous extension checks,
    and workspace storage quota enforcement.
    """
    if not file_obj:
        raise ValueError("Please select a file to upload.")

    max_attachment_bytes = 10 * 1024 * 1024
    if file_obj.size > max_attachment_bytes:
        raise ValueError("File size exceeds limit (10MB).")

    import os
    ext = os.path.splitext(file_obj.name)[1].lstrip('.').lower()
    from files.services import DANGEROUS_EXTENSIONS
    if ext in DANGEROUS_EXTENSIONS:
        raise ValueError(f"Files with extension '.{ext}' are not permitted.")

    from django.core.exceptions import ValidationError
    from files.services import store_private_workspace_file
    from .models import BugAttachment

    try:
        stored_file = store_private_workspace_file(
            workspace=bug.workspace,
            uploaded_by=actor,
            file_obj=file_obj,
            description=f"Attached to defect {bug.bug_code}",
        )
    except ValidationError as exc:
        raise ValueError("; ".join(exc.messages) if hasattr(exc, 'messages') else str(exc))

    attachment = BugAttachment.objects.create(bug=bug, file=stored_file)

    BugActivity.objects.create(
        bug=bug,
        actor=actor,
        action=BugActivity.Action.ATTACHMENT_ADDED,
        message=f"Attached file '{stored_file.original_name}' ({stored_file.formatted_size})"
    )
    return attachment


@transaction.atomic
def attach_url_to_bug(bug, actor, url, name=None):
    """
    Attach an external URL link (Figma, GitHub, Loom, Drive, etc.) to a defect.
    """
    if not url or not str(url).strip():
        raise ValueError("URL cannot be empty.")

    url = str(url).strip()
    from files.services import detect_external_provider
    from files.models import StoredFile, FileCategory, FileVersion
    from .models import BugAttachment

    provider = detect_external_provider(url)
    display_name = (name or '').strip() or f"{provider} Resource"

    stored_file = StoredFile.objects.create(
        workspace=bug.workspace,
        uploaded_by=actor,
        name=display_name,
        original_name=display_name,
        external_url=url,
        is_external_link=True,
        mime_type='text/uri-list',
        category=FileCategory.URL_LINK,
        size_bytes=0,
        description=f"Attached URL to defect {bug.bug_code}"
    )

    FileVersion.objects.create(
        file=stored_file,
        version_number=1,
        external_url=url,
        size_bytes=0,
        uploaded_by=actor,
        note='Initial link added'
    )

    attachment = BugAttachment.objects.create(bug=bug, file=stored_file)

    BugActivity.objects.create(
        bug=bug,
        actor=actor,
        action=BugActivity.Action.ATTACHMENT_ADDED,
        message=f"Attached link '{display_name}' ({url})"
    )
    return attachment
