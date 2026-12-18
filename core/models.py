from django.db import models
from django.conf import settings


class ModuleStatus(models.Model):
    """
    Global Admin-controlled operational status and maintenance flag for AetherSpace features.
    Provides server-side enforcement and user-facing status banners across the platform.
    """

    MODULE_CHOICES = [
        ('meetings', 'Meet Hub'),
        ('chat', 'Team Chat'),
        ('calendars', 'Calendar & Agenda'),
        ('files', 'Files & Storage'),
        ('tasks', 'Tasks & Kanban'),
        ('bugs', 'Bug Tracker'),
        ('notifications', 'Notifications'),
        ('timetracking', 'Time Tracking'),
    ]

    STATUS_AVAILABLE = 'AVAILABLE'
    STATUS_MAINTENANCE = 'MAINTENANCE'
    STATUS_COMING_SOON = 'COMING_SOON'

    STATUS_CHOICES = [
        (STATUS_AVAILABLE, 'Available'),
        (STATUS_MAINTENANCE, 'Under Maintenance'),
        (STATUS_COMING_SOON, 'Coming Soon'),
    ]

    DEFAULT_MESSAGES = {
        'AVAILABLE': 'Module is fully operational.',
        'MAINTENANCE': 'Meet Hub is temporarily unavailable while we complete improvements.',
        'COMING_SOON': 'This feature is currently under active development and will be available soon.',
    }

    module_key = models.CharField(
        max_length=50,
        unique=True,
        choices=MODULE_CHOICES,
        help_text="Unique programmatic identifier for the module."
    )
    name = models.CharField(
        max_length=100,
        help_text="Human-readable module name."
    )
    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default=STATUS_AVAILABLE,
        db_index=True,
        help_text="Current operational availability."
    )
    public_message = models.CharField(
        max_length=255,
        blank=True,
        default='',
        help_text="Public status message displayed to all users."
    )
    maintenance_explanation = models.TextField(
        blank=True,
        default='',
        help_text="Optional technical or operational explanation for administrators."
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='updated_module_statuses',
        help_text="Administrator who last updated this module status."
    )
    updated_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Module Status"
        verbose_name_plural = "Module Statuses"
        ordering = ['name']

    def __str__(self):
        return f"{self.name} ({self.get_status_display()})"

    @property
    def is_available(self):
        return self.status == self.STATUS_AVAILABLE

    @property
    def is_under_maintenance(self):
        return self.status == self.STATUS_MAINTENANCE

    @property
    def is_coming_soon(self):
        return self.status == self.STATUS_COMING_SOON

    @property
    def effective_message(self):
        if self.public_message and self.public_message.strip():
            return self.public_message.strip()
        default_msg = self.DEFAULT_MESSAGES.get(
            self.status,
            f"{self.name} is temporarily unavailable while we complete improvements."
        )
        if self.status == self.STATUS_MAINTENANCE:
            return f"{self.name} is temporarily unavailable while we complete improvements."
        return default_msg

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self.invalidate_cache()

    def delete(self, *args, **kwargs):
        super().delete(*args, **kwargs)
        self.invalidate_cache()

    @classmethod
    def invalidate_cache(cls):
        try:
            from django.core.cache import caches
            caches['local'].delete('aetherspace:module_statuses:v1')
        except Exception:
            pass

    @classmethod
    def get_status_obj(cls, module_key):
        """
        Retrieve authoritative module status record from the database so maintenance
        enforcement never relies on stale process-local cache values.
        """
        try:
            return cls.objects.filter(module_key=module_key).first()
        except Exception:
            return None

    @classmethod
    def is_module_available(cls, module_key):
        """Quick boolean check if a module is currently operational."""
        obj = cls.get_status_obj(module_key)
        if obj is None:
            return True
        return obj.is_available

    @classmethod
    def get_all_statuses(cls, request=None, use_cache=False):
        """
        Return a dictionary of {module_key: ModuleStatus} for middleware, views, and templates.
        Reuses request._module_statuses within the same HTTP request for zero staleness.
        Non-enforcement display callers may explicitly pass use_cache=True (used for
        unauthenticated public pages only) to reuse a short-lived process-local summary.
        """
        if request is not None:
            cached_req = getattr(request, '_module_statuses', None)
            if cached_req is not None:
                return cached_req

        import sys
        use_local_cache = use_cache and ('test' not in sys.argv)
        if use_local_cache:
            try:
                from django.core.cache import caches
                cached_map = caches['local'].get('aetherspace:module_statuses:v1')
                if cached_map is not None:
                    if request is not None:
                        request._module_statuses = cached_map
                    return cached_map
            except Exception:
                pass

        result = {}
        for key, name in cls.MODULE_CHOICES:
            result[key] = cls(
                module_key=key,
                name=name,
                status=cls.STATUS_AVAILABLE,
                public_message=cls.DEFAULT_MESSAGES['AVAILABLE']
            )

        try:
            for obj in cls.objects.all():
                result[obj.module_key] = obj
            if use_local_cache:
                try:
                    from django.core.cache import caches
                    caches['local'].set('aetherspace:module_statuses:v1', result, timeout=30)
                except Exception:
                    pass
        except Exception:
            pass

        if request is not None:
            request._module_statuses = result
        return result


import uuid
import secrets
from django.utils.translation import gettext_lazy as _


class SupportCategory(models.TextChoices):
    PLATFORM_ISSUE = 'PLATFORM_ISSUE', _('Platform Issue')
    ACCOUNT_LOGIN = 'ACCOUNT_LOGIN', _('Account & Login Assistance')
    WORKSPACE_ACCESS = 'WORKSPACE_ACCESS', _('Workspace & Access Assistance')
    FEATURE_REQUEST = 'FEATURE_REQUEST', _('Feature Request')
    SECURITY_PRIVACY = 'SECURITY_PRIVACY', _('Security & Privacy Concern')
    GENERAL_FEEDBACK = 'GENERAL_FEEDBACK', _('General Feedback')


class SupportStatus(models.TextChoices):
    OPEN = 'OPEN', _('Open')
    IN_PROGRESS = 'IN_PROGRESS', _('In Progress')
    RESOLVED = 'RESOLVED', _('Resolved')
    CLOSED = 'CLOSED', _('Closed')


class SupportPriority(models.TextChoices):
    LOW = 'LOW', _('Low')
    MEDIUM = 'MEDIUM', _('Medium')
    HIGH = 'HIGH', _('High')
    CRITICAL = 'CRITICAL', _('Critical')


def generate_unique_support_code():
    """
    Generate a collision-safe human-readable support ticket ID (SUP-0001).
    Checks existing database rows and falls back to random 4-digit candidates if needed.
    Ticket codes are identifiers only and never act as authorization credentials.
    """
    existing_codes = SupportRequest.objects.filter(
        ticket_code__startswith='SUP-'
    ).values_list('ticket_code', flat=True)

    max_num = 0
    for code in existing_codes:
        suffix = code.replace('SUP-', '', 1)
        if suffix.isdigit():
            val = int(suffix)
            if val > max_num:
                max_num = val

    candidate_num = max_num + 1
    for offset in range(50):
        candidate = f"SUP-{candidate_num + offset:04d}"
        if not SupportRequest.objects.filter(ticket_code=candidate).exists():
            return candidate

    for _ in range(100):
        rand_num = secrets.randbelow(90000) + 10000
        candidate = f"SUP-{rand_num}"
        if not SupportRequest.objects.filter(ticket_code=candidate).exists():
            return candidate

    return f"SUP-{uuid.uuid4().hex[:6].upper()}"


class SupportRequest(models.Model):
    """
    Platform-level support request submitted via /contact/.
    Supports both unauthenticated guests and authenticated contributors.
    Strictly distinct from workspace-level bug tracking (B-######).
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ticket_code = models.CharField(max_length=16, unique=True, db_index=True, blank=True)
    requester = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='support_requests',
    )
    workspace = models.ForeignKey(
        'workspaces.Workspace',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='support_requests',
        help_text=_("Optional project workspace this request belongs to. Routes alerts only to that workspace's admins."),
    )
    full_name = models.CharField(max_length=150)
    email = models.EmailField(db_index=True)
    contributor_id = models.CharField(max_length=12, blank=True, default='')
    category = models.CharField(
        max_length=32,
        choices=SupportCategory.choices,
        default=SupportCategory.PLATFORM_ISSUE,
        db_index=True,
    )
    status = models.CharField(
        max_length=20,
        choices=SupportStatus.choices,
        default=SupportStatus.OPEN,
        db_index=True,
    )
    priority = models.CharField(
        max_length=20,
        choices=SupportPriority.choices,
        default=SupportPriority.MEDIUM,
        db_index=True,
        help_text=_("Assigned internally by Platform Administrators."),
    )
    subject = models.CharField(max_length=200)
    description = models.TextField()
    resolution_summary = models.TextField(blank=True, default='')
    github_issue_url = models.URLField(max_length=500, blank=True, default='')
    submitted_ip = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['requester', '-created_at']),
            models.Index(fields=['workspace', '-created_at']),
            models.Index(fields=['status', 'priority', '-created_at']),
            models.Index(fields=['category', 'status']),
            models.Index(fields=['email', '-created_at']),
        ]

    def __str__(self):
        return f"{self.ticket_code} — {self.subject}"


class SupportResponse(models.Model):
    """
    Requester-visible public Administrator response on a SupportRequest.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    support_request = models.ForeignKey(
        SupportRequest,
        on_delete=models.CASCADE,
        related_name='responses',
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='support_responses',
    )
    author_label = models.CharField(max_length=120, default='AetherSpace Administration')
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"Response on {self.support_request.ticket_code} at {self.created_at}"


class SupportInternalNote(models.Model):
    """
    Strictly internal Administrator triage note.
    Never exposed to requesters or included in requester emails.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    support_request = models.ForeignKey(
        SupportRequest,
        on_delete=models.CASCADE,
        related_name='internal_notes',
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='support_internal_notes',
    )
    note = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Internal note on {self.support_request.ticket_code}"


class SupportActivity(models.Model):
    """
    Basic administrative and lifecycle activity history for a SupportRequest.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    support_request = models.ForeignKey(
        SupportRequest,
        on_delete=models.CASCADE,
        related_name='activities',
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='support_activities',
    )
    action = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"[{self.support_request.ticket_code}] {self.action}"


