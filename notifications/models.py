import uuid
from django.db import models
from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class NotificationCategory(models.TextChoices):
    TASK = 'TASK', _('Task')
    BUG = 'BUG', _('Bug')
    MENTION = 'MENTION', _('Mention')
    MEETING = 'MEETING', _('Meeting')
    FILE = 'FILE', _('File')
    WORKSPACE = 'WORKSPACE', _('Workspace')
    SYSTEM = 'SYSTEM', _('System')


class NotificationType(models.TextChoices):
    TASK_ASSIGNED = 'TASK_ASSIGNED', _('Task Assigned')
    TASK_STATUS_CHANGED = 'TASK_STATUS_CHANGED', _('Task Status Changed')
    TASK_DUE_SOON = 'TASK_DUE_SOON', _('Task Due Soon')
    BUG_REPORTED = 'BUG_REPORTED', _('Bug Reported')
    BUG_ASSIGNED = 'BUG_ASSIGNED', _('Bug Assigned')
    BUG_STATUS_CHANGED = 'BUG_STATUS_CHANGED', _('Bug Status Changed')
    CHAT_MENTION = 'CHAT_MENTION', _('Chat Mention')
    CHAT_DM = 'CHAT_DM', _('Direct Message')
    MEETING_INVITE = 'MEETING_INVITE', _('Meeting Invite')
    MEET_RESTRICTED = 'MEET_RESTRICTED', _('Meet Access Restricted')
    MEET_RESTORED = 'MEET_RESTORED', _('Meet Access Restored')
    MEET_APPEAL_DECISION = 'MEET_APPEAL_DECISION', _('Meet Appeal Decision')
    MEET_MAU_THRESHOLD = 'MEET_MAU_THRESHOLD', _('Meet MAU Threshold Alert')
    FILE_SHARED = 'FILE_SHARED', _('File Shared')
    ROLE_UPDATED = 'ROLE_UPDATED', _('Role Updated')
    GENERAL = 'GENERAL', _('General')


class EmailEventType(models.TextChoices):
    PASSWORD_RESET = 'PASSWORD_RESET', _('Password Reset')
    EMAIL_VERIFICATION = 'EMAIL_VERIFICATION', _('Email Verification')
    ACCOUNT_APPROVED = 'ACCOUNT_APPROVED', _('Account Approved')
    ACCOUNT_STATUS = 'ACCOUNT_STATUS', _('Account Status')
    TASK_ASSIGNED = 'TASK_ASSIGNED', _('Task Assigned')
    TASK_STATUS_CHANGED = 'TASK_STATUS_CHANGED', _('Task Status Changed')
    BUG_ASSIGNED = 'BUG_ASSIGNED', _('Bug Assigned')
    BUG_STATUS_CHANGED = 'BUG_STATUS_CHANGED', _('Bug Status Changed')
    MEETING_SCHEDULED = 'MEETING_SCHEDULED', _('Meeting Scheduled')
    MEETING_UPDATED = 'MEETING_UPDATED', _('Meeting Updated')
    MEETING_CANCELLED = 'MEETING_CANCELLED', _('Meeting Cancelled')
    MEET_RESTRICTED = 'MEET_RESTRICTED', _('Meet Access Restricted')
    MEET_RESTORED = 'MEET_RESTORED', _('Meet Access Restored')
    MEET_APPEAL_DECISION = 'MEET_APPEAL_DECISION', _('Meet Appeal Decision')
    MEET_MAU_THRESHOLD = 'MEET_MAU_THRESHOLD', _('Meet MAU Threshold Alert')
    WORKSPACE_INVITE = 'WORKSPACE_INVITE', _('Workspace Invite')
    ACCESS_REQUEST_APPROVED = 'ACCESS_REQUEST_APPROVED', _('Access Request Approved')
    ACCESS_REQUEST_REJECTED = 'ACCESS_REQUEST_REJECTED', _('Access Request Rejected')
    MENTION = 'MENTION', _('Mention')
    SUPPORT_CONFIRMATION = 'SUPPORT_CONFIRMATION', _('Support Request Confirmation')
    SUPPORT_ADMIN_ALERT = 'SUPPORT_ADMIN_ALERT', _('New Support Request Admin Alert')
    SUPPORT_STATUS_UPDATE = 'SUPPORT_STATUS_UPDATE', _('Support Status Update')
    SUPPORT_ADMIN_RESPONSE = 'SUPPORT_ADMIN_RESPONSE', _('Support Administrator Response')
    SUPPORT_RESOLVED = 'SUPPORT_RESOLVED', _('Support Request Resolved')
    GENERAL = 'GENERAL', _('General')


class Notification(models.Model):
    """
    Workspace-scoped and user-centric notification record.
    Supports task alerts, bug triage, chat mentions, meeting invitations, and file shares.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey(
        'workspaces.Workspace',
        on_delete=models.CASCADE,
        related_name='notifications',
        null=True,
        blank=True,
        help_text=_("Workspace context where the event occurred, if applicable.")
    )
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='notifications',
        help_text=_("The user who receives this notification.")
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sent_notifications',
        help_text=_("The user who triggered the notification, if applicable.")
    )
    category = models.CharField(
        max_length=20,
        choices=NotificationCategory.choices,
        default=NotificationCategory.SYSTEM,
        db_index=True
    )
    notification_type = models.CharField(
        max_length=50,
        choices=NotificationType.choices,
        default=NotificationType.GENERAL,
        db_index=True
    )
    title = models.CharField(max_length=255)
    body = models.TextField(blank=True, default='')
    action_url = models.CharField(
        max_length=500,
        blank=True,
        default='',
        help_text=_("Internal URL to navigate to when the notification is clicked.")
    )
    is_read = models.BooleanField(default=False, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['recipient', 'is_read', '-created_at']),
            models.Index(fields=['workspace', 'recipient', 'category']),
            models.Index(fields=['recipient', 'category', 'is_read']),
        ]

    def __str__(self):
        return f"[{self.category}] {self.title} -> {self.recipient.email}"

    def mark_as_read(self):
        """Mark notification as read with timestamp."""
        if not self.is_read:
            self.is_read = True
            self.read_at = timezone.now()
            self.save(update_fields=['is_read', 'read_at'])

    def mark_as_unread(self):
        """Toggle notification back to unread."""
        if self.is_read:
            self.is_read = False
            self.read_at = None
            self.save(update_fields=['is_read', 'read_at'])

    @property
    def category_color_classes(self):
        """Return theme-consistent Tailwind styling for category badge."""
        mapping = {
            NotificationCategory.TASK: {
                'bg': 'bg-blue-50 dark:bg-blue-950/50',
                'text': 'text-blue-600 dark:text-blue-400',
                'border': 'border-blue-200/60 dark:border-blue-900/40',
                'icon_bg': 'bg-blue-500',
            },
            NotificationCategory.BUG: {
                'bg': 'bg-rose-50 dark:bg-rose-950/50',
                'text': 'text-rose-600 dark:text-rose-400',
                'border': 'border-rose-200/60 dark:border-rose-900/40',
                'icon_bg': 'bg-rose-500',
            },
            NotificationCategory.MENTION: {
                'bg': 'bg-purple-50 dark:bg-purple-950/50',
                'text': 'text-purple-600 dark:text-purple-400',
                'border': 'border-purple-200/60 dark:border-purple-900/40',
                'icon_bg': 'bg-purple-500',
            },
            NotificationCategory.MEETING: {
                'bg': 'bg-indigo-50 dark:bg-indigo-950/50',
                'text': 'text-indigo-600 dark:text-indigo-400',
                'border': 'border-indigo-200/60 dark:border-indigo-900/40',
                'icon_bg': 'bg-indigo-500',
            },
            NotificationCategory.FILE: {
                'bg': 'bg-cyan-50 dark:bg-cyan-950/50',
                'text': 'text-cyan-600 dark:text-cyan-400',
                'border': 'border-cyan-200/60 dark:border-cyan-900/40',
                'icon_bg': 'bg-cyan-500',
            },
            NotificationCategory.WORKSPACE: {
                'bg': 'bg-emerald-50 dark:bg-emerald-950/50',
                'text': 'text-emerald-600 dark:text-emerald-400',
                'border': 'border-emerald-200/60 dark:border-emerald-900/40',
                'icon_bg': 'bg-emerald-500',
            },
            NotificationCategory.SYSTEM: {
                'bg': 'bg-slate-100 dark:bg-zinc-800',
                'text': 'text-slate-600 dark:text-zinc-300',
                'border': 'border-slate-200 dark:border-zinc-700',
                'icon_bg': 'bg-slate-500',
            },
        }
        return mapping.get(self.category, mapping[NotificationCategory.SYSTEM])


class EmailDeliveryStatus(models.TextChoices):
    SENT = 'SENT', _('Sent')
    FAILED = 'FAILED', _('Failed')
    SUPPRESSED = 'SUPPRESSED', _('Suppressed (Preferences or Duplicate)')


class EmailDeliveryLog(models.Model):
    """
    Audit log of dispatched notification emails.
    Records delivery outcome, timestamps, and troubleshooting data without storing sensitive secrets.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient_email = models.EmailField(db_index=True)
    event_type = models.CharField(max_length=50, db_index=True)
    subject = models.CharField(max_length=255)
    idempotency_key = models.CharField(
        max_length=128,
        blank=True,
        default='',
        db_default='',
        db_index=True,
        help_text=_("SHA-256 event or digest batch identifier for durable crash-recovery deduplication.")
    )
    status = models.CharField(
        max_length=20,
        choices=EmailDeliveryStatus.choices,
        default=EmailDeliveryStatus.SENT,
        db_index=True
    )
    error_message = models.TextField(blank=True, default='')
    sent_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-sent_at']
        indexes = [
            models.Index(fields=['recipient_email', 'event_type', '-sent_at']),
        ]

    def __str__(self):
        return f"[{self.status}] {self.event_type} to {self.recipient_email} at {self.sent_at}"


class EmailDigestStatus(models.TextChoices):
    PENDING = 'PENDING', _('Pending')
    PROCESSING = 'PROCESSING', _('Processing')
    SENT = 'SENT', _('Sent (SMTP Accepted)')
    SKIPPED = 'SKIPPED', _('Skipped')
    FAILED = 'FAILED', _('Failed')


class EmailDigestCategory(models.TextChoices):
    MENTION = 'MENTION', _('Mention')
    TASK = 'TASK', _('Task')
    BUG = 'BUG', _('Bug')
    COMMENT = 'COMMENT', _('Comment')
    CODE_REVIEW = 'CODE_REVIEW', _('Code Review')
    WORKSPACE = 'WORKSPACE', _('Workspace')


class EmailDigestItem(models.Model):
    """
    Durable PostgreSQL queue for consolidated optional email digest notifications (MAIL-DIG-02).
    Never stores credentials, raw verification tokens, or full private DM message bodies.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='email_digest_items',
    )
    workspace = models.ForeignKey(
        'workspaces.Workspace',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='email_digest_items',
    )
    event_type = models.CharField(max_length=50, db_index=True)
    category = models.CharField(
        max_length=20,
        choices=EmailDigestCategory.choices,
        default=EmailDigestCategory.TASK,
        db_index=True,
    )
    title = models.CharField(max_length=255)
    snippet = models.TextField(blank=True, default='')
    action_url = models.CharField(max_length=500, blank=True, default='')
    target_type = models.CharField(max_length=40, blank=True, default='')
    target_id = models.CharField(max_length=64, blank=True, default='')
    dedup_key = models.CharField(max_length=128)
    status = models.CharField(
        max_length=16,
        choices=EmailDigestStatus.choices,
        default=EmailDigestStatus.PENDING,
        db_index=True,
    )
    batch_id = models.UUIDField(null=True, blank=True, db_index=True)
    scheduled_for = models.DateTimeField(db_index=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['scheduled_for', 'created_at']
        indexes = [
            models.Index(fields=['status', 'scheduled_for', 'recipient'], name='notif_dig_due_idx'),
            models.Index(fields=['recipient', 'status', 'created_at'], name='notif_dig_rec_idx'),
            models.Index(fields=['status', 'claimed_at'], name='notif_dig_claim_idx'),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['recipient', 'dedup_key'],
                condition=models.Q(status__in=['PENDING', 'PROCESSING']),
                name='uniq_pending_digest_item',
            ),
            models.CheckConstraint(
                condition=models.Q(attempts__lte=10),
                name='chk_digest_attempts_cap',
            ),
        ]

    def __str__(self):
        return f"[{self.status}] {self.category}:{self.title[:40]} -> {self.recipient_id}"


class EmailDigestRun(models.Model):
    """
    Lightweight execution ledger for scheduled and manual email digest runs (MAIL-DIG-05).
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    started_at = models.DateTimeField(default=timezone.now, db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    mode = models.CharField(max_length=20, default='scheduled')
    recipients_processed = models.PositiveIntegerField(default=0)
    digests_sent = models.PositiveIntegerField(default=0)
    items_sent = models.PositiveIntegerField(default=0)
    items_skipped = models.PositiveIntegerField(default=0)
    items_failed = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=16, default='RUNNING')
    error_summary = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        ordering = ['-started_at']
        indexes = [
            models.Index(fields=['-started_at', 'status'], name='notif_digrun_idx'),
        ]

    def __str__(self):
        return f"DigestRun [{self.status}] {self.mode} @ {self.started_at:%Y-%m-%d %H:%M}"
