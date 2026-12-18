import secrets
import uuid
from django.contrib.auth.models import AbstractUser, BaseUserManager
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _

MAX_USERNAME_LENGTH = 150


class UserRole(models.TextChoices):
    ADMIN = 'ADMIN', _('Admin')
    MANAGER = 'MANAGER', _('Manager')
    CONTRIBUTOR = 'CONTRIBUTOR', _('Contributor')


class ApprovalStatus(models.TextChoices):
    PENDING = 'PENDING', _('Pending')
    APPROVED = 'APPROVED', _('Approved')
    REJECTED = 'REJECTED', _('Rejected')
    SUSPENDED = 'SUSPENDED', _('Suspended')


def generate_unique_contributor_id():
    """
    Generate a collision-safe Contributor ID formatted as #####C (e.g. 26457C).
    Always 5 numeric digits followed by 'C'.
    """
    for _ in range(100):
        number = secrets.randbelow(90000) + 10000
        cid = f"{number}C"
        if not User.objects.filter(contributor_id=cid).exists():
            return cid
    raise RuntimeError("Failed to generate unique Contributor ID after 100 attempts.")


class UserManager(BaseUserManager):
    """Custom user manager where email is the unique identifier for auth."""

    def create_user(self, email, password=None, **extra_fields):
        if not email:
            raise ValueError(_('The Email must be set'))
        from django.db import IntegrityError, transaction
        email = self.normalize_email(email)
        extra_fields.setdefault('username', email)
        extra_fields.setdefault('role', UserRole.CONTRIBUTOR)
        extra_fields.setdefault('approval_status', ApprovalStatus.PENDING)
        explicit_cid = bool(extra_fields.get('contributor_id'))

        for attempt in range(5):
            if not explicit_cid:
                extra_fields['contributor_id'] = generate_unique_contributor_id()
            user = self.model(email=email, **extra_fields)
            if password:
                user.set_password(password)
            else:
                user.set_unusable_password()
            try:
                with transaction.atomic():
                    user.save(using=self._db)
                return user
            except IntegrityError as exc:
                if not explicit_cid and 'contributor_id' in str(exc).lower() and attempt < 4:
                    continue
                raise

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('is_active', True)
        extra_fields.setdefault('is_verified', True)
        extra_fields.setdefault('role', UserRole.ADMIN)
        extra_fields.setdefault('approval_status', ApprovalStatus.APPROVED)
        if 'contributor_id' not in extra_fields or not extra_fields['contributor_id']:
            extra_fields['contributor_id'] = generate_unique_contributor_id()

        if extra_fields.get('is_staff') is not True:
            raise ValueError(_('Superuser must have is_staff=True.'))
        if extra_fields.get('is_superuser') is not True:
            raise ValueError(_('Superuser must have is_superuser=True.'))

        return self.create_user(email, password, **extra_fields)


class User(AbstractUser):
    """
    Authoritative Custom User Model for AetherSpace.
    Uses UUID primary key, Contributor ID (#####C) as the primary login identifier,
    and maintains strict separation between System Role and Account Approval Status.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(_('email address'), unique=True)
    full_name = models.CharField(max_length=255, blank=True)
    contributor_id = models.CharField(
        max_length=10,
        unique=True,
        db_index=True,
        blank=True,
        help_text="Unique 5-digit numeric identifier with C suffix (e.g. 26457C)"
    )
    avatar = models.CharField(max_length=1024, blank=True, help_text="Supabase storage path or URL")
    role = models.CharField(
        max_length=20,
        choices=UserRole.choices,
        default=UserRole.CONTRIBUTOR,
        help_text="System/Platform role"
    )
    approval_status = models.CharField(
        max_length=20,
        choices=ApprovalStatus.choices,
        default=ApprovalStatus.PENDING,
        db_index=True,
        help_text="Account approval state: Pending, Approved, Rejected, Suspended"
    )
    approved_by = models.ForeignKey(
        'self',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='approved_users'
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    is_verified = models.BooleanField(
        default=False,
        help_text="Designates whether this user has verified their email address."
    )
    can_access_internal_docs = models.BooleanField(
        default=False,
        db_index=True,
        help_text="Grants access to private Internal Engineering Docs (/internal-docs/)."
    )
    timezone = models.CharField(max_length=50, default='UTC')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['username']

    objects = UserManager()

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['email']),
            models.Index(fields=['role']),
            models.Index(fields=['approval_status']),
        ]

    @property
    def is_approved(self):
        return self.approval_status == ApprovalStatus.APPROVED or self.is_superuser

    @property
    def is_pending_approval(self):
        return self.approval_status == ApprovalStatus.PENDING and not self.is_superuser

    @property
    def is_admin_role(self):
        return self.role == UserRole.ADMIN or self.is_superuser

    @property
    def is_manager_role(self):
        return self.role == UserRole.MANAGER

    @property
    def is_contributor_role(self):
        return self.role == UserRole.CONTRIBUTOR

    @property
    def has_internal_docs_access(self):
        return bool(self.is_admin_role or self.can_access_internal_docs)

    @property
    def availability_status(self):
        if hasattr(self, '_availability_status_cache'):
            return self._availability_status_cache

        from core.cache_utils import safe_cache_get
        last_seen = safe_cache_get(f'user_last_seen_{self.id}')
        if not last_seen:
            self._availability_status_cache = 'offline'
            return 'offline'

        try:
            profile = getattr(self, 'profile', None)
            if profile:
                status = _resolve_profile_availability(profile, user_id=self.id, assume_online=True)
                self._availability_status_cache = status
                return status
        except Exception:
            pass
        if is_user_in_active_meeting(self.id):
            self._availability_status_cache = 'in_meeting'
            return 'in_meeting'
        self._availability_status_cache = 'available'
        return 'available'

    @property
    def status_message(self):
        if hasattr(self, '_status_message_cache'):
            return self._status_message_cache
        try:
            profile = getattr(self, 'profile', None)
            if profile:
                msg = profile.status_message
                self._status_message_cache = msg
                return msg
        except Exception:
            pass
        return ''

    def get_full_name(self):
        """Authoritative full name display for AetherSpace identity system."""
        if self.full_name and self.full_name.strip():
            return self.full_name.strip()
        name_parts = f"{self.first_name} {self.last_name}".strip()
        if name_parts:
            return name_parts
        return self.username or self.email

    def get_short_name(self):
        """Authoritative short name display."""
        if self.full_name and self.full_name.strip():
            return self.full_name.strip().split()[0]
        if self.first_name and self.first_name.strip():
            return self.first_name.strip()
        return self.username or self.email

    @property
    def display_name(self):
        return self.get_full_name()

    def __str__(self):
        cid_str = f" [{self.contributor_id}]" if self.contributor_id else ""
        return f"{self.full_name or self.email}{cid_str}"

    def clean(self):
        super().clean()
        effective_username = (self.username or self.email or '').strip()
        if len(effective_username) > MAX_USERNAME_LENGTH:
            raise ValidationError({
                'email': _(f"Email/username must be {MAX_USERNAME_LENGTH} characters or fewer.")
            })

    def save(self, *args, **kwargs):
        if not self.username:
            self.username = self.email
        if self.username and len(self.username) > MAX_USERNAME_LENGTH:
            raise ValidationError(
                _(f"Username must be {MAX_USERNAME_LENGTH} characters or fewer.")
            )

        # Revoke elevated Django staff/superuser privileges consistently upon role demotion
        if not self._state.adding and self.pk and self.role != UserRole.ADMIN:
            previous_role = User.objects.filter(pk=self.pk).values_list('role', flat=True).first()
            if previous_role == UserRole.ADMIN and (self.is_staff or self.is_superuser):
                self.is_staff = False
                self.is_superuser = False
                update_fields = kwargs.get('update_fields')
                if update_fields is not None:
                    fields_list = list(update_fields)
                    for flag_field in ('is_staff', 'is_superuser'):
                        if flag_field not in fields_list:
                            fields_list.append(flag_field)
                    kwargs['update_fields'] = fields_list

        if not self.contributor_id:
            self.contributor_id = generate_unique_contributor_id()
        if self.is_superuser and self.approval_status == ApprovalStatus.PENDING:
            self.approval_status = ApprovalStatus.APPROVED
        super().save(*args, **kwargs)


class UserProfile(models.Model):
    """Extended user profile containing personal metadata and preferences."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    bio = models.TextField(blank=True)
    phone = models.CharField(max_length=32, blank=True)
    headline = models.CharField(max_length=255, blank=True)
    banner = models.CharField(max_length=1024, blank=True, default='', help_text="Supabase storage path, image URL, or gradient preset")
    preferences = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def skills(self):
        """Return list of skill strings stored in profile preferences."""
        if not self.preferences or not isinstance(self.preferences, dict):
            return []
        skills_data = self.preferences.get('skills', [])
        if isinstance(skills_data, list):
            return [str(s).strip() for s in skills_data if str(s).strip()]
        return []

    def set_skills(self, skills_list):
        """Clean and persist list of unique skills in profile preferences."""
        if not isinstance(self.preferences, dict):
            self.preferences = {}
        cleaned = []
        seen = set()
        for s in skills_list:
            item = str(s).strip()
            if item and item.lower() not in seen:
                seen.add(item.lower())
                cleaned.append(item[:50])
        self.preferences['skills'] = cleaned

    @property
    def availability_status(self):
        return _resolve_profile_availability(self, user_id=self.user_id, assume_online=False)

    @property
    def status_message(self):
        pref = self.preferences or {}
        expires = pref.get('status_expires_at')
        if expires:
            try:
                from django.utils.dateparse import parse_datetime
                from django.utils import timezone
                exp_dt = parse_datetime(expires)
                if exp_dt and timezone.now() > exp_dt:
                    return ''
            except Exception:
                pass
        return pref.get('status_message', '')

    def __str__(self):
        return f"Profile of {self.user.email}"


def _resolve_profile_availability(profile, user_id=None, assume_online=False, active_meeting=None):
    """
    Resolve effective availability status without redundant Redis GETs or per-user SQL queries
    when batched presence values are provided.
    """
    pref = (profile.preferences or {}) if profile else {}
    pref_status = pref.get('status', 'available')
    if pref_status == 'offline':
        return 'offline'

    uid = user_id or getattr(profile, 'user_id', None)
    if not assume_online:
        from core.cache_utils import safe_cache_get
        if not safe_cache_get(f'user_last_seen_{uid}'):
            return 'offline'

    if active_meeting is None:
        in_meeting = is_user_in_active_meeting(uid)
    else:
        in_meeting = bool(active_meeting)
    if in_meeting:
        return 'in_meeting'

    expires = pref.get('status_expires_at')
    if expires:
        try:
            from django.utils.dateparse import parse_datetime
            from django.utils import timezone
            exp_dt = parse_datetime(expires)
            if exp_dt and timezone.now() > exp_dt:
                return 'available'
        except Exception:
            pass
    return pref_status


def get_active_meeting_user_ids(user_ids):
    """
    Batched version of is_user_in_active_meeting() returning the set of user IDs
    currently in an active Meet Hub room or accepted/connected CallSession using
    at most 2 SQL queries total.
    """
    uid_list = [uid for uid in set(user_ids or []) if uid]
    if not uid_list:
        return set()

    from datetime import timedelta
    from django.db.models import Q
    from django.utils import timezone

    try:
        from meetings.models import MeetingParticipant, MeetingStatus, CallSession, CallStatus
        now = timezone.now()
        stale_cutoff = now - timedelta(seconds=210)
        fresh_cutoff = now - timedelta(seconds=150)

        active_ids = set(
            MeetingParticipant.objects.filter(
                user_id__in=uid_list,
                left_at__isnull=True,
                meeting__status=MeetingStatus.LIVE,
            ).filter(
                Q(meeting__updated_at__gte=stale_cutoff) | Q(joined_at__gte=fresh_cutoff)
            ).values_list('user_id', flat=True)
        )

        call_rows = CallSession.objects.filter(
            Q(caller_id__in=uid_list) | Q(recipient_id__in=uid_list),
            status__in=[CallStatus.ACCEPTED, CallStatus.CONNECTED],
            meeting__status=MeetingStatus.LIVE,
        ).filter(
            Q(meeting__updated_at__gte=stale_cutoff) | Q(created_at__gte=fresh_cutoff)
        ).values_list('caller_id', 'recipient_id')

        uid_set = set(uid_list)
        for caller_id, recipient_id in call_rows:
            if caller_id in uid_set:
                active_ids.add(caller_id)
            if recipient_id in uid_set:
                active_ids.add(recipient_id)

        return active_ids
    except Exception:
        return set()


def is_user_in_active_meeting(user_id):
    """
    Derive whether a user is currently participating in a live Meet Hub room
    or connected/accepted Chat audio/video call without mutating manual preferences.
    Excludes stale/abandoned rooms (>210s without heartbeat) and scheduled-only events.
    """
    if not user_id:
        return False
    from datetime import timedelta
    from django.db.models import Q
    from django.utils import timezone

    try:
        from meetings.models import MeetingParticipant, MeetingStatus, CallSession, CallStatus
        now = timezone.now()
        stale_cutoff = now - timedelta(seconds=210)
        fresh_cutoff = now - timedelta(seconds=150)

        if MeetingParticipant.objects.filter(
            user_id=user_id,
            left_at__isnull=True,
            meeting__status=MeetingStatus.LIVE,
        ).filter(
            Q(meeting__updated_at__gte=stale_cutoff) | Q(joined_at__gte=fresh_cutoff)
        ).exists():
            return True

        return CallSession.objects.filter(
            Q(caller_id=user_id) | Q(recipient_id=user_id),
            status__in=[CallStatus.ACCEPTED, CallStatus.CONNECTED],
            meeting__status=MeetingStatus.LIVE,
        ).filter(
            Q(meeting__updated_at__gte=stale_cutoff) | Q(created_at__gte=fresh_cutoff)
        ).exists()
    except Exception:
        return False
