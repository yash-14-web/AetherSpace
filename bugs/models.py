from decimal import Decimal
import uuid
import secrets
from django.db import models
from django.conf import settings
from django.urls import reverse
from django.utils.translation import gettext_lazy as _


class BugStatus(models.TextChoices):
    OPEN = 'OPEN', _('Open')
    IN_PROGRESS = 'IN_PROGRESS', _('In Progress')
    RESOLVED = 'RESOLVED', _('Resolved')
    CLOSED = 'CLOSED', _('Closed')


class BugPriority(models.TextChoices):
    LOW = 'LOW', _('Low')
    MEDIUM = 'MEDIUM', _('Medium')
    HIGH = 'HIGH', _('High')
    CRITICAL = 'CRITICAL', _('Critical')


class BugSeverity(models.TextChoices):
    SEV1 = 'SEV1', _('Sev 1 - Critical / Blocker')
    SEV2 = 'SEV2', _('Sev 2 - Major')
    SEV3 = 'SEV3', _('Sev 3 - Moderate')
    SEV4 = 'SEV4', _('Sev 4 - Minor')


class BugEnvironment(models.TextChoices):
    PRODUCTION = 'PRODUCTION', _('Production')
    STAGING = 'STAGING', _('Staging')
    DEVELOPMENT = 'DEVELOPMENT', _('Development')
    QA = 'QA', _('QA / Testing')



class Bug(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bug_code = models.CharField(
        max_length=12,
        unique=True,
        db_index=True,
        help_text=_("Human-facing 6-digit bug identifier with prefix, e.g. B-882316")
    )
    workspace = models.ForeignKey(
        'workspaces.Workspace',
        on_delete=models.CASCADE,
        related_name='bugs'
    )
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True, default='')
    steps_to_reproduce = models.TextField(
        blank=True,
        default='',
        help_text=_("Numbered steps to reproduce the issue")
    )
    expected_result = models.TextField(blank=True, default='')
    actual_result = models.TextField(blank=True, default='')
    status = models.CharField(
        max_length=20,
        choices=BugStatus.choices,
        default=BugStatus.OPEN,
        db_index=True
    )
    priority = models.CharField(
        max_length=20,
        choices=BugPriority.choices,
        default=BugPriority.MEDIUM,
        db_index=True
    )
    severity = models.CharField(
        max_length=20,
        choices=BugSeverity.choices,
        default=BugSeverity.SEV3,
        db_index=True
    )
    environment = models.CharField(
        max_length=20,
        choices=BugEnvironment.choices,
        default=BugEnvironment.STAGING
    )
    module = models.ForeignKey(
        'workspaces.WorkspaceModule',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='bugs'
    )
    linked_task = models.ForeignKey(
        'tasks.Task',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='bugs',
        help_text=_("Optional task or user story this defect originated from or blocks.")
    )
    browser_device = models.CharField(
        max_length=255,
        blank=True,
        default='',
        help_text=_("e.g. Chrome 124 / Windows 11")
    )
    sprint = models.CharField(max_length=50, blank=True, default='Sprint 01')
    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='reported_bugs'
    )
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_bugs'
    )
    due_date = models.DateField(null=True, blank=True)
    estimated_hours = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text=_("Optional estimated effort in hours (0.25h increments, max 999.99).")
    )
    labels = models.CharField(
        max_length=255,
        blank=True,
        default='',
        help_text=_("Comma-separated labels, e.g. login, server-error")
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['workspace', 'status']),
            models.Index(fields=['workspace', 'priority']),
            models.Index(fields=['workspace', 'severity']),
            models.Index(fields=['assignee', 'status']),
            models.Index(fields=['workspace', 'created_at']),
            models.Index(fields=['bug_code']),
            models.Index(fields=['workspace', 'module'], name='bugs_bug_workspa_mod_idx'),
            models.Index(fields=['linked_task']),
        ]

    def clean(self):
        super().clean()
        from django.core.exceptions import ValidationError
        if self.module_id and self.workspace_id:
            # Enforce that module belongs to the same workspace as the bug
            if self.module.workspace_id != self.workspace_id:
                raise ValidationError({'module': _("Selected module does not belong to this workspace.")})

        if self.linked_task_id and self.workspace_id:
            # Enforce that linked task belongs to the same workspace as the bug
            if self.linked_task.workspace_id != self.workspace_id:
                raise ValidationError({'linked_task': _("Selected task does not belong to this workspace.")})

        if self.estimated_hours is not None:
            if self.estimated_hours < Decimal('0'):
                raise ValidationError({'estimated_hours': _("Estimated hours cannot be negative.")})
            if self.estimated_hours > Decimal('999.99'):
                raise ValidationError({'estimated_hours': _("Estimated hours cannot exceed 999.99.")})

    def __str__(self):
        return f"{self.bug_code} {self.title}"

    def get_absolute_url(self):
        return reverse('bugs:bug_detail', kwargs={'slug': self.workspace.slug, 'bug_code': self.bug_code})

    @property
    def is_overdue(self):
        if self.due_date and self.status not in (BugStatus.RESOLVED, BugStatus.CLOSED):
            from django.utils import timezone
            return self.due_date < timezone.now().date()
        return False

    @property
    def label_list(self):
        if not self.labels:
            return []
        return [lbl.strip() for lbl in self.labels.split(',') if lbl.strip()]

    @property
    def total_logged_seconds(self):
        """Return total actual seconds logged against this defect via TimeEntry [Bug: B-######] tags."""
        from django.db.models import Sum
        from timetracking.models import TimeEntry
        if not self.workspace_id or not self.bug_code:
            return 0
        val = TimeEntry.objects.filter(
            workspace_id=self.workspace_id,
            description__icontains=f"[Bug: {self.bug_code}]",
        ).aggregate(total=Sum('duration_seconds'))['total']
        return int(val or 0)


class BugActivity(models.Model):
    class Action(models.TextChoices):
        CREATED = 'CREATED', _('Created')
        STATUS_CHANGED = 'STATUS_CHANGED', _('Status Changed')
        ASSIGNED = 'ASSIGNED', _('Assigned')
        PRIORITY_CHANGED = 'PRIORITY_CHANGED', _('Priority Changed')
        SEVERITY_CHANGED = 'SEVERITY_CHANGED', _('Severity Changed')
        COMMENTED = 'COMMENTED', _('Commented')
        ATTACHMENT_ADDED = 'ATTACHMENT_ADDED', _('Attachment Added')
        UPDATED = 'UPDATED', _('Updated')

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bug = models.ForeignKey(
        Bug,
        on_delete=models.CASCADE,
        related_name='activities'
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='bug_activities'
    )
    action = models.CharField(
        max_length=50,
        choices=Action.choices,
        default=Action.UPDATED
    )
    old_value = models.CharField(max_length=255, blank=True, default='')
    new_value = models.CharField(max_length=255, blank=True, default='')
    message = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name_plural = "Bug activities"

    def __str__(self):
        actor_name = self.actor.full_name if self.actor else "System"
        return f"{actor_name} {self.get_action_display()} on {self.bug.bug_code}"

    @property
    def is_comment_edit(self):
        msg = self.message or ''
        return self.action == self.Action.UPDATED and ('Edited comment' in msg or 'comment:' in msg.lower())

    @property
    def comment_snippet_markdown(self):
        """
        Extracts the edited comment snippet and cleans up enclosing quotes.
        Truncates if exceeding 100 characters with '...'.
        """
        import re
        msg = self.message or ''
        m = re.search(r'Edited comment:\s*"(.*?)"', msg, re.DOTALL)
        if m:
            text = m.group(1).strip()
        else:
            m2 = re.search(r'Edited comment:\s*(.*)', msg, re.DOTALL)
            if m2:
                text = m2.group(1).strip().strip('"\'')
            else:
                text = msg
        if len(text) > 100:
            text = text[:100].rstrip() + '...'
        return text

    @property
    def event_category(self):
        msg = (self.message or '').lower()
        if self.action == self.Action.STATUS_CHANGED or 'status' in msg or 'changed status' in msg:
            return 'status'
        if self.action == self.Action.ASSIGNED or 'assigned' in msg:
            return 'assignment'
        if self.action == self.Action.COMMENTED or 'comment' in msg or 'replied' in msg:
            return 'comment'
        if self.action == self.Action.ATTACHMENT_ADDED or 'attachment' in msg or 'attached file' in msg or 'attached link' in msg or 'document link' in msg:
            return 'attachment'
        if self.action in (self.Action.PRIORITY_CHANGED, self.Action.SEVERITY_CHANGED) or 'priority' in msg or 'severity' in msg:
            return 'priority_severity'
        return 'update'

    @property
    def icon_type(self):
        cat = self.event_category
        if cat == 'status':
            return 'status'
        if cat == 'assignment':
            return 'assignment'
        if cat == 'comment':
            return 'comment'
        if cat == 'attachment':
            return 'attachment'
        if cat == 'priority_severity':
            return 'severity'
        if self.action == self.Action.CREATED or 'raised bug' in (self.message or '').lower():
            return 'bug'
        return 'update'

    @property
    def clean_message(self):
        import re
        msg = (self.message or '').strip()
        msg = re.sub(r'^[🐛🔵\?\s]+', '', msg).strip()
        return msg

    @property
    def event_headline(self):
        import re
        msg = self.clean_message
        if 'Added a comment' in msg:
            return 'Added a comment'
        if 'Edited comment' in msg:
            return 'Edited comment'
        if 'Replied to' in msg:
            if ':' in msg:
                return msg.split(':', 1)[0].strip()
            return 'Replied'
        if 'Attached file' in msg:
            return 'Attached file'
        if 'Attached link' in msg or 'Attached document link' in msg or 'Attached URL' in msg:
            return 'Attached document link'
        if 'Removed attachment' in msg:
            return 'Removed attachment'
        if 'Status updated' in msg or 'Changed status' in msg:
            return 'Changed status'
        if 'Priority updated' in msg or 'Changed priority' in msg:
            return 'Changed priority'
        if 'Severity updated' in msg or 'Changed severity' in msg:
            return 'Changed severity'
        if 'Assigned bug' in msg or 'Assigned defect' in msg or 'Assigned to' in msg:
            return 'Assigned defect'
        if 'Raised bug' in msg or 'Created bug' in msg or 'Created defect' in msg:
            return 'Raised defect'
        if 'Linked bug to task' in msg:
            return 'Linked defect to task'
        if self.action == self.Action.CREATED:
            return 'Raised defect'
        if self.action == self.Action.STATUS_CHANGED:
            return 'Changed status'
        if self.action == self.Action.ASSIGNED:
            return 'Assigned defect'
        if self.action == self.Action.PRIORITY_CHANGED:
            return 'Changed priority'
        if self.action == self.Action.SEVERITY_CHANGED:
            return 'Changed severity'
        if self.action == self.Action.ATTACHMENT_ADDED:
            return 'Added attachment'
        return msg.split(':')[0] if ':' in msg else msg

    @property
    def event_snippet(self):
        import re
        msg = self.clean_message
        if 'Added a comment:' in msg:
            return msg.split('Added a comment:', 1)[1].strip()
        if 'Edited comment:' in msg:
            return self.comment_snippet_markdown
        if 'Replied to' in msg and ':' in msg:
            return msg.split(':', 1)[1].strip()
        if 'Attached file' in msg:
            return msg.split('Attached file', 1)[1].strip(" :\"'")
        if 'Attached link' in msg:
            return msg.split('Attached link', 1)[1].strip(" :\"'")
        if 'Attached document link' in msg or 'Attached URL' in msg:
            return msg.replace('Attached document link', '').replace('Attached URL', '').strip(" :\"'")
        if 'Removed attachment' in msg:
            return msg.split('Removed attachment', 1)[1].strip(" :\"'")
        if 'from' in msg and 'to' in msg:
            m = re.search(r"from '(.*?)' to '(.*?)'", msg)
            if m:
                return f"{m.group(1)} → {m.group(2)}"
            m2 = re.search(r"from (.*?) to (.*)", msg)
            if m2:
                return f"{m2.group(1).strip()} → {m2.group(2).strip()}"
        if self.old_value and self.new_value:
            return f"{self.old_value} → {self.new_value}"
        if self.new_value:
            return self.new_value
        if 'Assigned bug to' in msg:
            return msg.replace('Assigned bug to', '').strip(' .')
        if 'Assigned defect to' in msg:
            return msg.replace('Assigned defect to', '').strip(' .')
        if 'Linked bug to task' in msg:
            m = re.search(r'#(?:TASK-)?(\d+)', msg)
            if m:
                return f"#{m.group(1)}"
            return msg.replace('Linked bug to task', '').strip(' .')
        if 'Raised bug' in msg:
            return self.bug.bug_code
        return ""


class BugComment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bug = models.ForeignKey(
        Bug,
        on_delete=models.CASCADE,
        related_name='comments'
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='bug_comments'
    )
    content = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        author_name = self.author.full_name if self.author else "Anonymous"
        return f"Comment by {author_name} on {self.bug.bug_code}"


class BugAttachment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bug = models.ForeignKey(
        Bug,
        on_delete=models.CASCADE,
        related_name='attachments'
    )
    file = models.ForeignKey(
        'files.StoredFile',
        on_delete=models.CASCADE,
        related_name='bug_attachments'
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Attachment {self.file.name} on {self.bug.bug_code}"

