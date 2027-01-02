import json
import os
import base64
import logging
import secrets
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.http import JsonResponse, HttpResponse
from django.contrib import messages
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Q, Sum, Count
from django.views.decorators.http import require_POST
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.conf import settings
from core.utils import safe_redirect

logger = logging.getLogger(__name__)

from accounts.models import User, UserRole, ApprovalStatus
from workspaces.models import (
    Workspace, WorkspaceMembership, WorkspaceRole, WorkspaceStatus,
    WorkspaceInvitation, WorkspaceAccessRequest, MembershipStatus,
    InvitationStatus, AccessRequestStatus, GlobalAccessRequest,
    TemporaryAccessGrant, AccessRequestAction, AccessRequestUrgency,
    AccessDurationChoice
)
from tasks.models import Task, TaskStatus
from bugs.models import Bug, BugStatus, BugSeverity
from files.models import StoredFile

from django.db import transaction
from .models import AuditLog, AuditActionStatus, AdminAlert, AlertSeverity, AlertCategory
from .permissions import platform_admin_required, get_client_ip
from .services import AuditLogService, StorageSyncService, SystemHealthService, DataExportService
from .backup_service import WorkspaceBackupService, WorkspaceRestoreService
from .forms import (
    AdminUserRoleForm, AdminWorkspaceQuotaForm, AdminWorkspaceStatusForm,
    AdminRequestDecisionForm
)
from core.forms import AdminSupportUpdateForm
from core.models import (
    SupportActivity,
    SupportCategory,
    SupportInternalNote,
    SupportPriority,
    SupportRequest,
    SupportResponse,
    SupportStatus,
)
from core.support_service import apply_support_triage_update
from notifications.email_service import (
    send_support_admin_response_email,
    send_support_resolved_email,
    send_support_status_update_email,
)


def _sync_dynamic_alerts_if_stale(max_age_seconds=30):
    """Debounce automatic alert evaluation on GET views; POST sync_alerts runs unconditionally."""
    cache_key = 'admin_panel:alerts_last_synced'
    try:
        if cache.get(cache_key):
            return
    except Exception:
        pass
    SystemHealthService.sync_dynamic_alerts()
    try:
        cache.set(cache_key, 1, timeout=max_age_seconds)
    except Exception:
        pass


# -------------------------------------------------------------------------
# 1. Admin Dashboard / System Overview (Screens 04, 67)
# -------------------------------------------------------------------------

@platform_admin_required
def admin_dashboard(request):
    """Main administrative dashboard & system overview."""
    _sync_dynamic_alerts_if_stale()
    overview = SystemHealthService.get_system_overview()
    recent_audits = AuditLog.objects.select_related('actor', 'workspace').order_by('-created_at')[:8]
    active_alerts = AdminAlert.objects.filter(is_resolved=False).order_by('-created_at')[:5]
    storage_meta = {
        'total_files': overview.get('total_files', 0),
        'total_bytes': overview.get('total_storage_bytes', 0),
        'formatted_total_bytes': overview.get('formatted_storage', '0 B'),
    }

    context = {
        'active_section': 'dashboard',
        'overview': overview,
        'recent_audits': recent_audits,
        'active_alerts': active_alerts,
        'storage_meta': storage_meta,
        'page_title': 'Admin Dashboard',
    }
    return render(request, 'admin_panel/dashboard.html', context)


# -------------------------------------------------------------------------
# 2. User Management & User Details (Screens 59, 60)
# -------------------------------------------------------------------------

@platform_admin_required
def user_list(request):
    """View and search platform users with search-first selector and filter controls."""
    query = request.GET.get('q', '').strip()
    role_filter = request.GET.get('role', '').strip()
    status_filter = request.GET.get('status', '').strip()
    approval_filter = request.GET.get('approval', '').strip()

    users_qs = User.objects.annotate(
        workspaces_count=Count('workspace_memberships', filter=Q(workspace_memberships__status=MembershipStatus.ACTIVE))
    ).order_by('-created_at')

    if query:
        users_qs = users_qs.filter(
            Q(contributor_id__icontains=query) |
            Q(full_name__icontains=query) |
            Q(email__icontains=query) |
            Q(username__icontains=query)
        )
    if role_filter:
        users_qs = users_qs.filter(role=role_filter)
    if approval_filter:
        users_qs = users_qs.filter(approval_status=approval_filter)
    if status_filter == 'active':
        users_qs = users_qs.filter(is_active=True)
    elif status_filter == 'inactive':
        users_qs = users_qs.filter(is_active=False)

    paginator = Paginator(users_qs, 15)
    page_number = request.GET.get('page')
    users_page = paginator.get_page(page_number)

    context = {
        'active_section': 'users',
        'users_page': users_page,
        'query': query,
        'role_filter': role_filter,
        'status_filter': status_filter,
        'approval_filter': approval_filter,
        'total_count': paginator.count,
        'roles': UserRole.choices,
        'approval_statuses': ApprovalStatus.choices,
        'page_title': 'User Management',
    }
    return render(request, 'admin_panel/users/user_list.html', context)


@platform_admin_required
def user_details(request, user_id):
    """Detailed administrative user inspection and role/status controls."""
    target_user = get_object_or_404(User, id=user_id)
    all_memberships = list(
        WorkspaceMembership.objects.filter(
            user=target_user
        ).select_related('workspace', 'reporting_to', 'reporting_to__user').order_by('-joined_at')
    )
    active_memberships = [m for m in all_memberships if m.status == MembershipStatus.ACTIVE]
    inactive_memberships = [m for m in all_memberships if m.status != MembershipStatus.ACTIVE]

    assigned_tasks = Task.objects.filter(assignee=target_user).select_related('workspace').order_by('-updated_at')[:8]
    reported_bugs = Bug.objects.filter(reporter=target_user).select_related('workspace').order_by('-created_at')[:8]

    role_form = AdminUserRoleForm(user_instance=target_user)

    context = {
        'active_section': 'users',
        'target_user': target_user,
        'memberships': active_memberships,
        'inactive_memberships': inactive_memberships,
        'assigned_tasks': assigned_tasks,
        'reported_bugs': reported_bugs,
        'role_form': role_form,
        'page_title': f"User: {target_user.full_name or target_user.email}",
    }
    return render(request, 'admin_panel/users/user_detail.html', context)


@require_POST
@platform_admin_required
def toggle_user_status(request, user_id):
    """Activate or deactivate user account under row lock and sole-admin protection."""
    with transaction.atomic():
        target_user = get_object_or_404(User.objects.select_for_update(), id=user_id)
        if target_user == request.user:
            messages.error(request, "Security protection: You cannot deactivate your own account.")
            return redirect('admin_panel:user_details', user_id=user_id)

        if target_user.is_active and target_user.is_admin_role:
            other_admin_exists = User.objects.filter(
                Q(role=UserRole.ADMIN) | Q(is_superuser=True),
                is_active=True,
            ).exclude(id=target_user.id).exists()
            if not other_admin_exists:
                messages.error(request, "Security protection: Cannot deactivate the sole active Platform Administrator.")
                return redirect('admin_panel:user_details', user_id=user_id)

        target_user.is_active = not target_user.is_active
        target_user.save(update_fields=['is_active'])

        action = 'USER_ACTIVATED' if target_user.is_active else 'USER_DEACTIVATED'
        AuditLogService.log(
            action=action,
            actor=request.user,
            target_type='User',
            target_id=str(target_user.id),
            target_repr=target_user.email,
            ip_address=get_client_ip(request),
            metadata={'new_status': target_user.is_active}
        )

    status_str = "reactivated" if target_user.is_active else "deactivated"
    def _send_toggle_email(u=target_user, st=status_str, act=request.user):
        try:
            from notifications.email_service import send_account_status_email
            send_account_status_email(u, status_name=st, actor=act)
        except Exception as exc:
            logger.warning("Failed to send account status email for user %s: %s", u.id, type(exc).__name__)
    transaction.on_commit(_send_toggle_email)

    messages.success(request, f"User '{target_user.email}' has been {status_str}.")
    return redirect('admin_panel:user_details', user_id=user_id)


@require_POST
@platform_admin_required
def update_user_role(request, user_id):
    """Update user platform-wide role atomically under sole-admin protection."""
    with transaction.atomic():
        target_user = get_object_or_404(User.objects.select_for_update(), id=user_id)
        form = AdminUserRoleForm(request.POST, user_instance=target_user)
        if form.is_valid():
            old_role = target_user.role
            new_role = form.cleaned_data['role']
            target_user.role = new_role
            update_fields = ['role']
            # Consistently revoke staff/superuser privileges when a user holds a non-Admin role
            if new_role != UserRole.ADMIN and (target_user.is_staff or target_user.is_superuser):
                target_user.is_staff = False
                target_user.is_superuser = False
                update_fields.extend(['is_staff', 'is_superuser'])
            target_user.save(update_fields=update_fields)

            AuditLogService.log(
                action='USER_ROLE_CHANGED',
                actor=request.user,
                target_type='User',
                target_id=str(target_user.id),
                target_repr=target_user.email,
                ip_address=get_client_ip(request),
                metadata={'old_role': old_role, 'new_role': new_role}
            )
            messages.success(request, f"Role for '{target_user.email}' updated to {target_user.get_role_display()}.")
        else:
            for error in form.errors.values():
                messages.error(request, error)
    return redirect('admin_panel:user_details', user_id=user_id)


@require_POST
@platform_admin_required
def approve_user(request, user_id):
    """
    Approve a pending user registration atomically.
    Preserves existing approval history for already-approved accounts.
    """
    with transaction.atomic():
        target_user = get_object_or_404(User.objects.select_for_update(), id=user_id)
        if target_user == request.user:
            messages.error(request, "Security protection: You cannot approve your own account.")
            return redirect('admin_panel:user_details', user_id=user_id)

        if target_user.approval_status == ApprovalStatus.APPROVED:
            messages.warning(
                request,
                f"Account '{target_user.email}' is already approved; existing approval history preserved."
            )
            return redirect('admin_panel:user_details', user_id=user_id)

        target_user.approval_status = ApprovalStatus.APPROVED
        target_user.approved_by = request.user
        target_user.approved_at = timezone.now()
        target_user.is_active = True

        assigned_role = request.POST.get('role', '').strip()
        if assigned_role in dict(UserRole.choices):
            target_user.role = assigned_role

        if target_user.role != UserRole.ADMIN and (target_user.is_staff or target_user.is_superuser):
            target_user.is_staff = False
            target_user.is_superuser = False

        if 'can_access_internal_docs' in request.POST:
            grant_internal_docs = request.POST.get('can_access_internal_docs', '').lower() in ('on', 'true', '1')
            target_user.can_access_internal_docs = grant_internal_docs

        target_user.save()

        AuditLogService.log(
            action='USER_APPROVED',
            actor=request.user,
            target_type='User',
            target_id=str(target_user.id),
            target_repr=f"{target_user.contributor_id} ({target_user.email})",
            ip_address=get_client_ip(request),
            metadata={
                'contributor_id': target_user.contributor_id,
                'role': target_user.role,
                'can_access_internal_docs': target_user.can_access_internal_docs,
                'approved_at': target_user.approved_at.isoformat()
            }
        )

    try:
        from notifications.email_service import send_account_approved_email
        send_account_approved_email(target_user, approved_by=request.user)
    except Exception as exc:
        logger.warning("Failed to send account approval email for user %s: %s", target_user.id, type(exc).__name__)

    messages.success(
        request,
        f"User '{target_user.full_name or target_user.email}' (Contributor ID: {target_user.contributor_id}) has been approved as {target_user.get_role_display()}."
    )
    return redirect('admin_panel:user_details', user_id=user_id)


@require_POST
@platform_admin_required
def toggle_internal_docs_access(request, user_id):
    """Grant or revoke a user's access to standalone Internal Engineering Docs."""
    target_user = get_object_or_404(User, id=user_id)
    if target_user.is_admin_role:
        messages.info(request, "Platform Administrators automatically retain access to Internal Engineering Docs.")
        return redirect('admin_panel:user_details', user_id=user_id)

    target_user.can_access_internal_docs = not target_user.can_access_internal_docs
    target_user.save(update_fields=['can_access_internal_docs'])

    audit_action = 'INTERNAL_DOCS_ACCESS_GRANTED' if target_user.can_access_internal_docs else 'INTERNAL_DOCS_ACCESS_REVOKED'
    AuditLogService.log(
        action=audit_action,
        actor=request.user,
        target_type='User',
        target_id=str(target_user.id),
        target_repr=target_user.email,
        ip_address=get_client_ip(request),
        metadata={'can_access_internal_docs': target_user.can_access_internal_docs}
    )

    if target_user.can_access_internal_docs:
        from notifications.models import Notification, NotificationCategory, NotificationType
        Notification.objects.create(
            recipient=target_user,
            actor=request.user,
            category=NotificationCategory.SYSTEM,
            notification_type=NotificationType.GENERAL,
            title="Internal Engineering Docs Access Granted",
            body="An administrator enabled your access to Internal Engineering Docs (/internal-docs/).",
        )
        messages.success(request, f"Granted Internal Engineering Docs access to '{target_user.email}'.")
    else:
        messages.success(request, f"Revoked Internal Engineering Docs access for '{target_user.email}'.")

    return redirect('admin_panel:user_details', user_id=user_id)


@require_POST
@platform_admin_required
def reject_user(request, user_id):
    """
    Reject a pending user registration under self-lockout and approval-history protection.
    """
    with transaction.atomic():
        target_user = get_object_or_404(User.objects.select_for_update(), id=user_id)
        if target_user == request.user:
            messages.error(request, "Security protection: You cannot reject your own account.")
            return redirect('admin_panel:user_details', user_id=user_id)

        if target_user.approval_status == ApprovalStatus.APPROVED:
            messages.error(
                request,
                f"Account '{target_user.email}' is already approved. Use Deactivate Account instead of registration rejection."
            )
            return redirect('admin_panel:user_details', user_id=user_id)

        if target_user.is_active and target_user.is_admin_role:
            other_admin_exists = User.objects.filter(
                Q(role=UserRole.ADMIN) | Q(is_superuser=True),
                is_active=True,
            ).exclude(id=target_user.id).exists()
            if not other_admin_exists:
                messages.error(request, "Security protection: Cannot reject the sole active Platform Administrator.")
                return redirect('admin_panel:user_details', user_id=user_id)

        target_user.approval_status = ApprovalStatus.REJECTED
        target_user.is_active = False
        target_user.save(update_fields=['approval_status', 'is_active'])

        AuditLogService.log(
            action='USER_REJECTED',
            actor=request.user,
            target_type='User',
            target_id=str(target_user.id),
            target_repr=f"{target_user.contributor_id} ({target_user.email})",
            ip_address=get_client_ip(request),
            metadata={'contributor_id': target_user.contributor_id}
        )

    try:
        from notifications.email_service import send_account_status_email
        send_account_status_email(target_user, status_name='rejected', actor=request.user)
    except Exception as exc:
        logger.warning("Failed to send account rejection email for user %s: %s", target_user.id, type(exc).__name__)

    messages.warning(
        request,
        f"User '{target_user.full_name or target_user.email}' (Contributor ID: {target_user.contributor_id}) has been marked as REJECTED."
    )
    return redirect('admin_panel:user_details', user_id=user_id)


# -------------------------------------------------------------------------
# 3. Roles & Permissions (Screen 61)
# -------------------------------------------------------------------------

@platform_admin_required
def roles_permissions(request):
    """Display comprehensive system and workspace RBAC capability matrix (Platform vs Workspace roles)."""
    matrix = [
        {
            'module': 'Platform Administration & Governance',
            'desc': 'Access Admin Panel, quota governance (Platform Admin-only), Meet 31d restrictions, audit logs, and module status.',
            'admin': True,
            'manager': False,
            'contributor': False,
        },
        {
            'module': 'Workspace Creation & Owned Management',
            'desc': 'Create new workspaces (creator receives Workspace Admin role inside that workspace while retaining global role).',
            'admin': True,
            'manager': True,
            'contributor': False,
        },
        {
            'module': 'Platform Quota Overrides (Seats & Storage MB)',
            'desc': 'Modify workspace max_seats and storage_quota_mb limits (Platform Admin only; Workspace Admins view read-only quotas).',
            'admin': True,
            'manager': False,
            'contributor': False,
        },
        {
            'module': 'Workspace Team & Invitations',
            'desc': 'Workspace Admins invite/remove members, assign workspace roles, and manage reporting lines within their workspace.',
            'admin': True,
            'manager': False,
            'contributor': False,
        },
        {
            'module': 'Sprint, Content & Code Review Triage',
            'desc': 'Orchestrate sprints, review approvals (no self-approval), and triage defects as Workspace Admin or Workspace Manager.',
            'admin': True,
            'manager': True,
            'contributor': False,
        },
        {
            'module': 'Task Creation & Assignment',
            'desc': 'Create 6-digit numeric tasks (#619347), update status, and collaborate across assigned workspaces.',
            'admin': True,
            'manager': True,
            'contributor': True,
        },
        {
            'module': 'Bug Tracking & Evidence',
            'desc': 'Report bugs (B-882316), attach private evidence (up to 20 MB per file), and comment on defects.',
            'admin': True,
            'manager': True,
            'contributor': True,
        },
        {
            'module': 'Chat & Channels',
            'desc': 'Participate in authorized workspace channels, direct messaging, and private file sharing.',
            'admin': True,
            'manager': True,
            'contributor': True,
        },
        {
            'module': 'Meeting Rooms & Hub',
            'desc': 'Start instant audio/video rooms, schedule calendar meetings, and join calls (subject to Meet Governance).',
            'admin': True,
            'manager': True,
            'contributor': True,
        },
        {
            'module': 'File Storage & Management',
            'desc': 'Upload workspace files (20 MB per-file cap toward workspace-configured quota) and external cloud links.',
            'admin': True,
            'manager': True,
            'contributor': True,
        },
        {
            'module': 'Platform Audit Logs Inspection',
            'desc': 'Review platform-wide administrative history, failed actions, and security logs.',
            'admin': True,
            'manager': False,
            'contributor': False,
        },
    ]
    context = {
        'active_section': 'roles',
        'matrix': matrix,
        'page_title': 'Roles & Permissions Matrix',
    }
    return render(request, 'admin_panel/roles/roles_permissions.html', context)


# -------------------------------------------------------------------------
# 4. Invitations (Screen 62)
# -------------------------------------------------------------------------

@platform_admin_required
def invitations_list(request):
    """View and manage cross-workspace invitations."""
    status_filter = request.GET.get('status', 'PENDING')
    workspace_filter = request.GET.get('workspace', '').strip()

    invites_qs = WorkspaceInvitation.objects.select_related('workspace', 'invited_by').order_by('-created_at')

    if status_filter != 'ALL':
        invites_qs = invites_qs.filter(status=status_filter)
    if workspace_filter:
        invites_qs = invites_qs.filter(workspace__slug=workspace_filter)

    paginator = Paginator(invites_qs, 15)
    page_number = request.GET.get('page')
    invites_page = paginator.get_page(page_number)

    all_workspaces = Workspace.objects.all().order_by('name')

    context = {
        'active_section': 'invitations',
        'invites_page': invites_page,
        'status_filter': status_filter,
        'workspace_filter': workspace_filter,
        'all_workspaces': all_workspaces,
        'statuses': InvitationStatus.choices,
        'page_title': 'Workspace Invitations',
    }
    return render(request, 'admin_panel/invitations/invitations_list.html', context)


@require_POST
@platform_admin_required
def resend_invitation(request, invite_id):
    """Refresh token, re-issue expiration, and dispatch invitation email for PENDING or EXPIRED invitations."""
    with transaction.atomic():
        invite = get_object_or_404(
            WorkspaceInvitation.objects.select_for_update().select_related('workspace'),
            id=invite_id
        )
        if invite.status not in (InvitationStatus.PENDING, InvitationStatus.EXPIRED):
            messages.error(
                request,
                f"Cannot resend invitation for '{invite.email}' because its status is {invite.get_status_display()}."
            )
            return redirect('admin_panel:invitations_list')

        invite.token = secrets.token_urlsafe(32)
        invite.expires_at = timezone.now() + timezone.timedelta(days=7)
        invite.status = InvitationStatus.PENDING
        invite.save(update_fields=['token', 'expires_at', 'status'])

    invite_url = request.build_absolute_uri(
        reverse('workspaces:accept_invitation', kwargs={'token': invite.token})
    )
    email_sent = False
    try:
        from notifications.email_service import send_workspace_invitation_email
        email_sent = send_workspace_invitation_email(
            invitation=invite,
            recipient_email=invite.email,
            workspace=invite.workspace,
            invitation_url=invite_url,
            role_name=invite.get_role_display(),
            actor=request.user,
        )
    except Exception as e:
        logger.warning("Failed to resend invitation email to %s: %s", invite.email, e)

    AuditLogService.log(
        action='INVITATION_RESENT',
        actor=request.user,
        target_type='WorkspaceInvitation',
        target_id=str(invite.id),
        target_repr=invite.email,
        workspace=invite.workspace,
        ip_address=get_client_ip(request),
    )
    if email_sent:
        messages.success(request, f"Invitation for '{invite.email}' has been refreshed (valid 7 days) and resent via email.")
    else:
        messages.warning(
            request,
            f"Invitation for '{invite.email}' was refreshed for 7 days, though email delivery could not be confirmed."
        )
    return redirect('admin_panel:invitations_list')


@require_POST
@platform_admin_required
def revoke_invitation(request, invite_id):
    """Revoke a PENDING invitation."""
    with transaction.atomic():
        invite = get_object_or_404(WorkspaceInvitation.objects.select_for_update(), id=invite_id)
        if invite.status != InvitationStatus.PENDING:
            messages.error(
                request,
                f"Only pending invitations can be revoked (current status: {invite.get_status_display()})."
            )
            return redirect('admin_panel:invitations_list')

        invite.status = InvitationStatus.REVOKED
        invite.save(update_fields=['status'])

        AuditLogService.log(
            action='INVITATION_REVOKED',
            actor=request.user,
            target_type='WorkspaceInvitation',
            target_id=str(invite.id),
            target_repr=invite.email,
            workspace=invite.workspace,
            ip_address=get_client_ip(request),
        )
    messages.success(request, f"Invitation for '{invite.email}' has been revoked.")
    return redirect('admin_panel:invitations_list')


# -------------------------------------------------------------------------
# 5. Workspace Management (Screen 63)
# -------------------------------------------------------------------------

@platform_admin_required
def workspace_list(request):
    """Platform-wide workspace administration with quotas and status toggles."""
    query = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()

    workspaces_qs = Workspace.objects.annotate(
        active_members_count=Count('memberships', filter=Q(memberships__status=MembershipStatus.ACTIVE)),
        files_count=Count('files', filter=Q(files__is_trashed=False)),
    ).select_related('owner').order_by('-created_at')

    if query:
        workspaces_qs = workspaces_qs.filter(Q(name__icontains=query) | Q(slug__icontains=query))
    if status_filter:
        workspaces_qs = workspaces_qs.filter(status=status_filter)

    paginator = Paginator(workspaces_qs, 12)
    page_number = request.GET.get('page')
    workspaces_page = paginator.get_page(page_number)

    from files.services import get_workspaces_storage_bytes_map
    ws_ids = [ws.id for ws in workspaces_page.object_list]
    storage_bytes_map = get_workspaces_storage_bytes_map(ws_ids)
    for ws in workspaces_page.object_list:
        used_bytes = storage_bytes_map.get(ws.id, 0)
        quota_mb = ws.storage_quota_mb or 50
        quota_bytes = quota_mb * 1024 * 1024
        ws.storage_used_bytes = used_bytes
        ws.formatted_storage_used = StorageSyncService.format_bytes(used_bytes)
        ws.storage_pct = min(round((used_bytes / quota_bytes) * 100, 1), 100) if quota_bytes > 0 else 0

    context = {
        'active_section': 'workspaces',
        'workspaces_page': workspaces_page,
        'query': query,
        'status_filter': status_filter,
        'statuses': WorkspaceStatus.choices,
        'page_title': 'Workspace Administration',
    }
    return render(request, 'admin_panel/workspaces/workspace_list.html', context)


@platform_admin_required
def workspace_details(request, slug):
    """Detailed workspace inspection for platform administrators."""
    workspace = get_object_or_404(Workspace, slug=slug)
    members = workspace.memberships.select_related('user', 'reporting_to', 'reporting_to__user').order_by('-role')
    active_members_count = sum(1 for m in members if m.status == MembershipStatus.ACTIVE)
    seat_pct = min(round((active_members_count / workspace.max_seats) * 100), 100) if workspace.max_seats else 0
    quota_form = AdminWorkspaceQuotaForm(workspace=workspace)
    status_form = AdminWorkspaceStatusForm(workspace=workspace)

    from files.services import get_workspace_storage_metrics
    ws_storage = get_workspace_storage_metrics(workspace)
    storage_bytes = ws_storage['total_bytes']
    storage_pct = ws_storage['percentage']

    ws_audits = AuditLog.objects.filter(workspace=workspace).order_by('-created_at')[:8]

    context = {
        'active_section': 'workspaces',
        'workspace': workspace,
        'members': members,
        'active_members_count': active_members_count,
        'seat_pct': seat_pct,
        'quota_form': quota_form,
        'status_form': status_form,
        'storage_bytes': storage_bytes,
        'formatted_storage': StorageSyncService.format_bytes(storage_bytes),
        'storage_pct': min(storage_pct, 100),
        'ws_audits': ws_audits,
        'page_title': f"Workspace: {workspace.name}",
    }
    return render(request, 'admin_panel/workspaces/workspace_detail.html', context)


@require_POST
@platform_admin_required
def toggle_workspace_status(request, slug):
    """Suspend, activate, or archive workspace."""
    workspace = get_object_or_404(Workspace, slug=slug)
    form = AdminWorkspaceStatusForm(request.POST, workspace=workspace)
    if form.is_valid():
        old_status = workspace.status
        new_status = form.cleaned_data['status']
        workspace.status = new_status
        workspace.save(update_fields=['status'])

        AuditLogService.log(
            action='WORKSPACE_STATUS_CHANGED',
            actor=request.user,
            target_type='Workspace',
            target_id=str(workspace.id),
            target_repr=workspace.name,
            workspace=workspace,
            ip_address=get_client_ip(request),
            metadata={'old_status': old_status, 'new_status': new_status}
        )
        messages.success(request, f"Workspace '{workspace.name}' status changed to {workspace.get_status_display()}.")
    else:
        for err in form.errors.values():
            messages.error(request, err)
    return redirect('admin_panel:workspace_details', slug=slug)


@require_POST
@platform_admin_required
def update_workspace_quota(request, slug):
    """Update seats and storage quota for a workspace under workspace row lock."""
    from django.db import transaction
    from files.services import lock_workspace_for_quota

    workspace = get_object_or_404(Workspace, slug=slug)
    with transaction.atomic():
        workspace = lock_workspace_for_quota(workspace.id)
        form = AdminWorkspaceQuotaForm(request.POST, workspace=workspace)
        if form.is_valid():
            workspace.max_seats = form.cleaned_data['max_seats']
            workspace.storage_quota_mb = form.cleaned_data['storage_quota_mb']
            workspace.save(update_fields=['max_seats', 'storage_quota_mb'])

            AuditLogService.log(
                action='WORKSPACE_QUOTA_UPDATED',
                actor=request.user,
                target_type='Workspace',
                target_id=str(workspace.id),
                target_repr=workspace.name,
                workspace=workspace,
                ip_address=get_client_ip(request),
                metadata={'max_seats': workspace.max_seats, 'storage_quota_mb': workspace.storage_quota_mb}
            )
            messages.success(request, f"Quotas for '{workspace.name}' updated ({workspace.max_seats} seats, {workspace.storage_quota_mb} MB).")
        else:
            for err in form.errors.values():
                messages.error(request, err)
    return redirect('admin_panel:workspace_details', slug=slug)


# -------------------------------------------------------------------------
# 6. Admin Access Request Center (Screen 64)
# -------------------------------------------------------------------------

@platform_admin_required
def workspace_requests(request):
    """
    Admin Access Request Center.
    Review, filter, inspect, and decide all platform and workspace access requests
    (including GlobalAccessRequest and direct WorkspaceAccessRequest records).
    Supports tabs: Pending, Approved, Rejected, Expired, All.
    """
    from dataclasses import dataclass
    from core.utils import validate_external_url

    SystemHealthService.sync_dynamic_alerts()

    raw_status = request.GET.get('status') or request.GET.get('tab') or 'PENDING'
    status_filter = raw_status.strip().upper()
    workspace_filter = request.GET.get('workspace', '').strip()
    action_filter = request.GET.get('action', '').strip()
    urgency_filter = request.GET.get('urgency', '').strip()
    q = request.GET.get('q', '').strip()

    now = timezone.now()
    pending_cutoff = now - timezone.timedelta(days=7)

    # Lazily expire stale PENDING requests (>7 days) and APPROVED GlobalAccessRequests whose grants expired
    GlobalAccessRequest.objects.filter(
        status=AccessRequestStatus.PENDING,
        created_at__lte=pending_cutoff,
    ).update(status=AccessRequestStatus.EXPIRED)
    WorkspaceAccessRequest.objects.filter(
        status=AccessRequestStatus.PENDING,
        created_at__lte=pending_cutoff,
    ).update(status=AccessRequestStatus.EXPIRED)
    GlobalAccessRequest.objects.filter(
        status=AccessRequestStatus.APPROVED,
        grants__isnull=False,
    ).exclude(
        grants__is_revoked=False,
        grants__expires_at__gt=now,
    ).update(status=AccessRequestStatus.EXPIRED)

    global_qs = GlobalAccessRequest.objects.select_related(
        'workspace', 'user', 'reviewed_by'
    ).prefetch_related('grants').order_by('-created_at')
    ws_req_qs = WorkspaceAccessRequest.objects.select_related(
        'workspace', 'user', 'reviewed_by'
    ).order_by('-created_at')

    # Combined Tab counts
    count_pending = (
        GlobalAccessRequest.objects.filter(status=AccessRequestStatus.PENDING).count()
        + WorkspaceAccessRequest.objects.filter(status=AccessRequestStatus.PENDING).count()
    )
    count_approved = (
        GlobalAccessRequest.objects.filter(status=AccessRequestStatus.APPROVED).count()
        + WorkspaceAccessRequest.objects.filter(status=AccessRequestStatus.APPROVED).count()
    )
    count_rejected = (
        GlobalAccessRequest.objects.filter(status=AccessRequestStatus.REJECTED).count()
        + WorkspaceAccessRequest.objects.filter(status=AccessRequestStatus.REJECTED).count()
    )
    count_expired = (
        GlobalAccessRequest.objects.filter(status=AccessRequestStatus.EXPIRED).count()
        + WorkspaceAccessRequest.objects.filter(status=AccessRequestStatus.EXPIRED).count()
    )
    count_all = GlobalAccessRequest.objects.count() + WorkspaceAccessRequest.objects.count()

    if status_filter in ['PENDING', 'APPROVED', 'REJECTED', 'EXPIRED']:
        global_qs = global_qs.filter(status=status_filter)
        ws_req_qs = ws_req_qs.filter(status=status_filter)

    if workspace_filter:
        global_qs = global_qs.filter(Q(workspace__slug=workspace_filter) | Q(workspace__id__iexact=workspace_filter))
        ws_req_qs = ws_req_qs.filter(Q(workspace__slug=workspace_filter) | Q(workspace__id__iexact=workspace_filter))

    if action_filter:
        global_qs = global_qs.filter(action=action_filter)
        if action_filter != AccessRequestAction.WORKSPACE_ACCESS:
            ws_req_qs = ws_req_qs.none()

    if urgency_filter:
        global_qs = global_qs.filter(urgency=urgency_filter)
        if urgency_filter != AccessRequestUrgency.NORMAL:
            ws_req_qs = ws_req_qs.none()

    if q:
        global_qs = global_qs.filter(
            Q(user__email__icontains=q) |
            Q(user__full_name__icontains=q) |
            Q(user__contributor_id__icontains=q) |
            Q(reason__icontains=q) |
            Q(target_resource_id__icontains=q)
        )
        ws_req_qs = ws_req_qs.filter(
            Q(user__email__icontains=q) |
            Q(user__full_name__icontains=q) |
            Q(user__contributor_id__icontains=q) |
            Q(message__icontains=q)
        )

    @dataclass
    class _AccessRequestRow:
        id: object
        user: object
        workspace: object
        action: str
        action_display: str
        target_resource_id: str
        urgency: str
        urgency_display: str
        requested_duration: str
        duration_display: str
        reason: str
        goal_description: str
        evidence_url: str
        evidence_file: str
        status: str
        status_display: str
        created_at: object
        is_global: bool

        def get_action_display(self):
            return self.action_display

        def get_urgency_display(self):
            return self.urgency_display

        def get_requested_duration_display(self):
            return self.duration_display

        def get_status_display(self):
            return self.status_display

    combined_rows = []
    for req in global_qs:
        combined_rows.append(_AccessRequestRow(
            id=req.id,
            user=req.user,
            workspace=req.workspace,
            action=req.action,
            action_display=req.get_action_display(),
            target_resource_id=req.target_resource_id,
            urgency=req.urgency,
            urgency_display=req.get_urgency_display(),
            requested_duration=req.requested_duration,
            duration_display=req.get_requested_duration_display(),
            reason=req.reason,
            goal_description=req.goal_description,
            evidence_url=req.evidence_url,
            evidence_file=req.evidence_file,
            status=req.status,
            status_display=req.get_status_display(),
            created_at=req.created_at,
            is_global=True,
        ))
    for wreq in ws_req_qs:
        combined_rows.append(_AccessRequestRow(
            id=wreq.id,
            user=wreq.user,
            workspace=wreq.workspace,
            action=AccessRequestAction.WORKSPACE_ACCESS,
            action_display='Workspace Join Access',
            target_resource_id='',
            urgency=AccessRequestUrgency.NORMAL,
            urgency_display='Normal',
            requested_duration=AccessDurationChoice.ONE_HOUR,
            duration_display='Permanent Membership',
            reason=wreq.message or 'Direct workspace access request',
            goal_description='',
            evidence_url='',
            evidence_file='',
            status=wreq.status,
            status_display=wreq.get_status_display(),
            created_at=wreq.created_at,
            is_global=False,
        ))

    combined_rows.sort(key=lambda r: r.created_at, reverse=True)

    paginator = Paginator(combined_rows, 15)
    page_number = request.GET.get('page')
    requests_page = paginator.get_page(page_number)

    # Build strictly sanitized JSON payload keyed by request UUID (prevents stored XSS in HTML/JS handlers)
    requests_payload = {}
    for req in requests_page:
        raw_url = (req.evidence_url or '').strip()
        safe_url = ''
        unsafe_url_blocked = False
        if raw_url:
            is_valid_url, cleaned_url, _ = validate_external_url(raw_url, allowed_schemes=('http', 'https'))
            if is_valid_url:
                safe_url = cleaned_url
            else:
                unsafe_url_blocked = True

        evidence_kind = ''
        evidence_download_url = ''
        evidence_label = ''
        if req.is_global and req.evidence_file:
            from files.services import parse_access_request_evidence_ref
            parsed_kind, parsed_path = parse_access_request_evidence_ref(req.evidence_file)
            if parsed_kind in ('private', 'legacy'):
                evidence_kind = parsed_kind
                evidence_download_url = reverse('workspaces:access_request_evidence', args=[req.id])
                evidence_label = os.path.basename(parsed_path)

        requests_payload[str(req.id)] = {
            'id': str(req.id),
            'requester': req.user.email,
            'requester_name': req.user.full_name or req.user.email,
            'contributor_id': req.user.contributor_id or 'CONTRIB',
            'workspace': req.workspace.name if req.workspace else 'Global',
            'action': req.get_action_display(),
            'action_code': req.action,
            'target': req.target_resource_id or '—',
            'urgency': req.get_urgency_display(),
            'duration': req.get_requested_duration_display(),
            'duration_code': req.requested_duration,
            'reason': req.reason or '',
            'goal': req.goal_description or '',
            'evidence_url': safe_url,
            'evidence_url_blocked': unsafe_url_blocked,
            'evidence_file': bool(evidence_download_url),
            'evidence_download_url': evidence_download_url,
            'evidence_label': evidence_label,
            'evidence_is_legacy': evidence_kind == 'legacy',
            'created_at': req.created_at.strftime('%b %d, %Y %H:%M') if req.created_at else '',
            'is_workspace_join': (not req.is_global) or (req.action == AccessRequestAction.WORKSPACE_ACCESS),
        }

    all_workspaces = Workspace.objects.all().order_by('name')

    context = {
        'active_section': 'requests',
        'requests_page': requests_page,
        'requests_payload': requests_payload,
        'status_filter': status_filter,
        'workspace_filter': workspace_filter,
        'action_filter': action_filter,
        'urgency_filter': urgency_filter,
        'q': q,
        'count_pending': count_pending,
        'count_approved': count_approved,
        'count_rejected': count_rejected,
        'count_expired': count_expired,
        'count_all': count_all,
        'all_workspaces': all_workspaces,
        'actions': AccessRequestAction.choices,
        'urgencies': AccessRequestUrgency.choices,
        'durations': AccessDurationChoice.choices,
        'workspace_roles': WorkspaceRole.choices,
        'page_title': 'Admin Access Request Center',
    }
    return render(request, 'admin_panel/requests/workspace_requests.html', context)


@require_POST
@platform_admin_required
def decide_workspace_request(request, request_id):
    """
    Approve or reject an access request in the Admin Access Request Center.
    Atomic, replay-safe (PENDING only), prevents self-approval, and enforces seat limits.
    """
    from django.core.exceptions import ValidationError
    from workspaces.models import activate_workspace_membership

    decision = request.POST.get('decision', '').strip().upper()
    if decision not in ('APPROVE', 'REJECT'):
        messages.error(request, "Invalid decision action submitted.")
        return redirect('admin_panel:workspace_requests')

    admin_note = (
        request.POST.get('admin_note', '').strip()
        or request.POST.get('admin_notes', '').strip()
    )
    rejection_reason = request.POST.get('rejection_reason', '').strip()

    if decision == 'REJECT' and not rejection_reason:
        messages.error(request, "A rejection reason is strictly required to reject an access request.")
        return redirect('admin_panel:workspace_requests')

    now = timezone.now()
    grant = None
    is_global = True
    action_name = 'workspace.access'
    expires_at = now + timezone.timedelta(hours=1)

    with transaction.atomic():
        access_request = (
            GlobalAccessRequest.objects.select_for_update(of=('self',))
            .select_related('user', 'workspace')
            .filter(id=request_id)
            .first()
        )
        if not access_request:
            access_request = get_object_or_404(
                WorkspaceAccessRequest.objects.select_for_update(of=('self',)).select_related('user', 'workspace'),
                id=request_id
            )
            is_global = False

        # Security rule: Requester cannot approve or reject their own request
        if access_request.user == request.user:
            messages.error(request, "Security violation: You cannot approve or reject your own access request.")
            return redirect('admin_panel:workspace_requests')

        # Replay / race-condition guard: only PENDING requests may be decided
        if access_request.status != AccessRequestStatus.PENDING:
            messages.warning(
                request,
                f"This access request has already been processed ({access_request.get_status_display()})."
            )
            return redirect('admin_panel:workspace_requests')

        action_name = getattr(access_request, 'action', 'workspace.access')

        if decision == 'APPROVE':
            duration_choice = (
                request.POST.get('duration', '').strip()
                or request.POST.get('duration_choice', '').strip()
                or AccessDurationChoice.ONE_HOUR
            )
            custom_hours = request.POST.get('custom_hours', '').strip()

            if duration_choice == AccessDurationChoice.ONE_TIME:
                expires_at = now + timezone.timedelta(minutes=30)
            elif duration_choice == AccessDurationChoice.ONE_HOUR:
                expires_at = now + timezone.timedelta(hours=1)
            elif duration_choice == AccessDurationChoice.FOUR_HOURS:
                expires_at = now + timezone.timedelta(hours=4)
            elif duration_choice == AccessDurationChoice.TODAY:
                expires_at = (now + timezone.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            elif duration_choice == AccessDurationChoice.CUSTOM and custom_hours.isdigit():
                hours_int = int(custom_hours)
                if hours_int < 1 or hours_int > 720:
                    messages.error(request, "Custom duration must be between 1 and 720 hours.")
                    return redirect('admin_panel:workspace_requests')
                expires_at = now + timezone.timedelta(hours=hours_int)
            else:
                expires_at = now + timezone.timedelta(hours=1)

            try:
                if access_request.workspace and (not is_global or action_name == 'workspace.access'):
                    role = request.POST.get('role', WorkspaceRole.CONTRIBUTOR)
                    if role not in WorkspaceRole.values:
                        role = WorkspaceRole.CONTRIBUTOR
                    activate_workspace_membership(
                        workspace=access_request.workspace,
                        user=access_request.user,
                        role=role,
                        update_existing_role=False,
                    )

                access_request.status = AccessRequestStatus.APPROVED
                access_request.reviewed_by = request.user
                access_request.reviewed_at = now
                if hasattr(access_request, 'admin_note'):
                    access_request.admin_note = admin_note
                access_request.save()
            except ValidationError as exc:
                transaction.set_rollback(True)
                messages.error(request, "; ".join(exc.messages) if hasattr(exc, 'messages') else str(exc))
                return redirect('admin_panel:workspace_requests')

            if action_name == AccessRequestAction.DOCS_INTERNAL:
                if not access_request.user.can_access_internal_docs:
                    access_request.user.can_access_internal_docs = True
                    access_request.user.save(update_fields=['can_access_internal_docs'])

            if access_request.workspace and action_name != 'workspace.access':
                grant = TemporaryAccessGrant.objects.create(
                    user=access_request.user,
                    workspace=access_request.workspace,
                    action=action_name,
                    target_resource_id=getattr(access_request, 'target_resource_id', ''),
                    granted_by=request.user,
                    expires_at=expires_at,
                    reason=access_request.reason if hasattr(access_request, 'reason') else '',
                    access_request=access_request if is_global else None
                )

            AuditLogService.log(
                action='ACCESS_REQUEST_APPROVED',
                actor=request.user,
                target_type='GlobalAccessRequest' if is_global else 'WorkspaceAccessRequest',
                target_id=str(access_request.id),
                target_repr=f"{access_request.user.email} -> {action_name}",
                workspace=access_request.workspace,
                ip_address=get_client_ip(request),
                metadata={
                    'action': action_name,
                    'expires_at': expires_at.isoformat(),
                    'admin_note': admin_note,
                    'grant_id': str(grant.id) if grant else None
                }
            )

        else:
            access_request.status = AccessRequestStatus.REJECTED
            access_request.reviewed_by = request.user
            access_request.reviewed_at = now
            if hasattr(access_request, 'rejection_reason'):
                access_request.rejection_reason = rejection_reason
            access_request.save()

            AuditLogService.log(
                action='ACCESS_REQUEST_REJECTED',
                actor=request.user,
                target_type='GlobalAccessRequest' if is_global else 'WorkspaceAccessRequest',
                target_id=str(access_request.id),
                target_repr=f"{access_request.user.email} -> {action_name}",
                workspace=access_request.workspace,
                ip_address=get_client_ip(request),
                metadata={'rejection_reason': rejection_reason}
            )

    ws_name = access_request.workspace.name if access_request.workspace else "Global Platform"
    action_label = access_request.get_action_display() if hasattr(access_request, 'get_action_display') else action_name
    from notifications.models import Notification, NotificationCategory, NotificationType, EmailEventType

    if decision == 'APPROVE':
        if action_name == AccessRequestAction.DOCS_INTERNAL:
            notif_body = f"Your request for Internal Engineering Docs access was approved by {request.user.email}. You can now browse /internal-docs/."
            email_action_url = "/internal-docs/"
        elif action_name == 'workspace.access':
            notif_body = f"Your request to access workspace {ws_name} was approved by {request.user.email}."
            email_action_url = f"/workspaces/w/{access_request.workspace.slug}/" if access_request.workspace else "/workspaces/"
        else:
            notif_body = f"Your access request for '{action_label}' in {ws_name} was approved by {request.user.email}. Temporary grant active until {expires_at:%Y-%m-%d %H:%M} UTC."
            email_action_url = f"/workspaces/w/{access_request.workspace.slug}/" if access_request.workspace else "/workspaces/"

        Notification.objects.create(
            recipient=access_request.user,
            actor=request.user,
            workspace=access_request.workspace,
            category=NotificationCategory.SYSTEM,
            notification_type=NotificationType.GENERAL,
            title=f"Access Request Approved: {action_label}",
            body=notif_body,
        )

        scenario = 'temp_grant' if (access_request.workspace and action_name != 'workspace.access' and grant is not None) else 'approved'
        def _send_approved_email(req=access_request, scen=scenario, act=request.user, exp=expires_at):
            try:
                from notifications.email_service import send_access_request_email
                send_access_request_email(req, scen, recipient=req.user, actor=act, expires_at=exp)
            except Exception as exc:
                logger.warning("Failed sending access-request %s email (%s)", scen, type(exc).__name__)
        transaction.on_commit(_send_approved_email)

        messages.success(request, f"Access approved for {access_request.user.email} until {expires_at:%H:%M} UTC.")

    else:
        Notification.objects.create(
            recipient=access_request.user,
            actor=request.user,
            workspace=access_request.workspace,
            category=NotificationCategory.SYSTEM,
            notification_type=NotificationType.GENERAL,
            title=f"Access Request Rejected: {action_label}",
            body=f"Your request for '{action_label}' in {ws_name} was reviewed and rejected. Reason: {rejection_reason}",
        )

        def _send_rejected_email(req=access_request, act=request.user, pub_reason=rejection_reason):
            try:
                from notifications.email_service import send_access_request_email
                send_access_request_email(req, 'rejected', recipient=req.user, actor=act, reason=pub_reason)
            except Exception as exc:
                logger.warning("Failed sending access-request rejected email (%s)", type(exc).__name__)
        transaction.on_commit(_send_rejected_email)

        messages.info(request, f"Access request for {access_request.user.email} was rejected.")

    SystemHealthService.sync_dynamic_alerts()
    return redirect('admin_panel:workspace_requests')


# -------------------------------------------------------------------------
# 7. Member Management (Screen 65)
# -------------------------------------------------------------------------

@platform_admin_required
def member_management(request):
    """Cross-workspace member lookup and membership management."""
    workspace_slug = request.GET.get('workspace', '').strip()
    user_query = request.GET.get('q', '').strip()

    memberships_qs = WorkspaceMembership.objects.select_related(
        'workspace', 'user', 'reporting_to', 'reporting_to__user'
    ).order_by('-joined_at')

    if workspace_slug:
        memberships_qs = memberships_qs.filter(workspace__slug=workspace_slug)
    if user_query:
        memberships_qs = memberships_qs.filter(
            Q(user__full_name__icontains=user_query) |
            Q(user__email__icontains=user_query) |
            Q(functional_role__icontains=user_query) |
            Q(role_tag__icontains=user_query)
        )

    paginator = Paginator(memberships_qs, 15)
    page_number = request.GET.get('page')
    memberships_page = paginator.get_page(page_number)

    all_workspaces = Workspace.objects.all().order_by('name')

    context = {
        'active_section': 'members',
        'memberships_page': memberships_page,
        'workspace_slug': workspace_slug,
        'user_query': user_query,
        'all_workspaces': all_workspaces,
        'roles': WorkspaceRole.choices,
        'page_title': 'Cross-Workspace Member Management',
    }
    return render(request, 'admin_panel/members/member_management.html', context)


@require_POST
@platform_admin_required
def revoke_workspace_membership(request, membership_id):
    """
    Authorized Platform Admin workspace membership revocation while preserving historical
    contributions (tasks, bugs, comments, files, time entries, messages).
    Protects the sole active workspace administrator and revokes active temporary grants.
    """
    from files.services import lock_workspace_for_quota

    next_url = (request.POST.get('next') or '').strip()
    fallback_url = reverse('admin_panel:member_management')

    with transaction.atomic():
        membership = get_object_or_404(
            WorkspaceMembership.objects.select_related('workspace', 'user'),
            id=membership_id,
        )
        workspace = lock_workspace_for_quota(membership.workspace)
        membership = WorkspaceMembership.objects.select_for_update().select_related('user', 'workspace').get(id=membership_id)
        target_user = membership.user
        ws_fallback = reverse('admin_panel:workspace_details', kwargs={'slug': workspace.slug})

        if membership.role == WorkspaceRole.ADMIN and membership.status == MembershipStatus.ACTIVE:
            other_active_admin_exists = WorkspaceMembership.objects.filter(
                workspace=workspace,
                role=WorkspaceRole.ADMIN,
                status=MembershipStatus.ACTIVE,
            ).exclude(id=membership.id).exists()
            if not other_active_admin_exists:
                messages.error(
                    request,
                    f"Cannot revoke the sole active administrator ('{target_user.email}') from '{workspace.name}'."
                )
                return safe_redirect(request, next_url, fallback=ws_fallback)

        member_label = target_user.full_name or target_user.email
        prev_role = membership.role
        TemporaryAccessGrant.objects.filter(
            workspace=workspace,
            user=target_user,
            is_revoked=False,
        ).update(is_revoked=True)
        membership.delete()

        AuditLogService.log(
            action='WORKSPACE_MEMBERSHIP_REVOKED',
            actor=request.user,
            target_type='User',
            target_id=str(target_user.id),
            target_repr=f"{member_label} ({target_user.email})",
            workspace=workspace,
            ip_address=get_client_ip(request),
            metadata={
                'workspace_slug': workspace.slug,
                'previous_role': prev_role,
                'historical_contributions_preserved': True,
            },
        )

    messages.success(
        request,
        f"Revoked '{member_label}' membership from '{workspace.name}'. Historical tasks, bugs, files, and messages remain preserved."
    )
    return safe_redirect(request, next_url, fallback=fallback_url)


# -------------------------------------------------------------------------
# 8. Audit Logs (Screen 66)
# -------------------------------------------------------------------------

@platform_admin_required
def audit_logs(request):
    """Filterable, searchable, and paginated administrative audit logs."""
    action_filter = request.GET.get('action', '').strip()
    status_filter = request.GET.get('status', '').strip()
    workspace_slug = request.GET.get('workspace', '').strip()
    query = request.GET.get('q', '').strip()

    logs_qs = AuditLog.objects.select_related('actor', 'workspace').order_by('-created_at')

    if action_filter:
        logs_qs = logs_qs.filter(action=action_filter)
    if status_filter:
        logs_qs = logs_qs.filter(status=status_filter)
    if workspace_slug:
        logs_qs = logs_qs.filter(workspace__slug=workspace_slug)
    if query:
        logs_qs = logs_qs.filter(
            Q(actor_email__icontains=query) |
            Q(target_repr__icontains=query) |
            Q(action__icontains=query) |
            Q(ip_address__icontains=query)
        )

    paginator = Paginator(logs_qs, 20)
    page_number = request.GET.get('page')
    logs_page = paginator.get_page(page_number)

    distinct_actions = AuditLog.objects.values_list('action', flat=True).distinct()[:25]
    all_workspaces = Workspace.objects.all().order_by('name')
    audit_meta_payload = {
        str(log.id): json.dumps(log.metadata, indent=2, default=str)
        for log in logs_page
        if log.metadata
    }

    context = {
        'active_section': 'audit',
        'logs_page': logs_page,
        'audit_meta_payload': audit_meta_payload,
        'action_filter': action_filter,
        'status_filter': status_filter,
        'workspace_slug': workspace_slug,
        'query': query,
        'distinct_actions': distinct_actions,
        'all_workspaces': all_workspaces,
        'statuses': AuditActionStatus.choices,
        'page_title': 'Audit Logs',
    }
    return render(request, 'admin_panel/audit/audit_logs.html', context)


# -------------------------------------------------------------------------
# 9. System Overview (Screen 67)
# -------------------------------------------------------------------------

@platform_admin_required
def system_overview(request):
    """High-level platform health, infrastructure, and runtime status."""
    overview = SystemHealthService.get_system_overview()
    context = {
        'active_section': 'system',
        'overview': overview,
        'page_title': 'System Overview',
    }
    return render(request, 'admin_panel/system/system_overview.html', context)


# -------------------------------------------------------------------------
# 10. Integrations (Screen 68)
# -------------------------------------------------------------------------

@platform_admin_required
def integrations(request):
    """Status of external services with zero secret disclosure."""
    from notifications.brevo_client import get_brevo_monitoring_snapshot, parse_synced_timestamp
    from notifications.digest_service import get_email_admin_telemetry

    integrations_list = SystemHealthService.get_integrations_status()
    brevo = get_brevo_monitoring_snapshot()
    brevo['last_synced_dt'] = parse_synced_timestamp(brevo.get('last_synced_at'))

    context = {
        'active_section': 'integrations',
        'integrations': integrations_list,
        'email_telemetry': get_email_admin_telemetry(),
        'brevo': brevo,
        'email_digest_enabled': bool(getattr(settings, 'EMAIL_DIGEST_ENABLED', False)),
        'page_title': 'Platform Integrations',
    }
    return render(request, 'admin_panel/integrations/integrations.html', context)


@platform_admin_required
@require_POST
def refresh_brevo_stats(request):
    """CSRF-protected Platform Admin endpoint to refresh cached Brevo monitoring snapshot (60s cooldown)."""
    from notifications.brevo_client import get_brevo_monitoring_snapshot

    snap = get_brevo_monitoring_snapshot(force_refresh=True)
    if snap.get('from_cooldown'):
        messages.info(request, snap.get('notice', 'Refresh cooldown active (60 seconds).'))
    elif snap.get('status') in ('connected', 'partial'):
        messages.success(request, f"Brevo monitoring refreshed ({snap.get('status_label')}).")
    else:
        messages.warning(request, snap.get('notice', 'Brevo monitoring could not be refreshed.'))
    return redirect('admin_panel:integrations')


# -------------------------------------------------------------------------
# 11. Storage & Files — Real PostgreSQL & Supabase Sync (Screen 69)
# -------------------------------------------------------------------------

@platform_admin_required
def storage_files(request):
    """Accurate monitoring of PostgreSQL file metadata and Supabase Storage."""
    if request.GET.get('dismiss_audit') == '1':
        if 'last_storage_sync_audit' in request.session:
            del request.session['last_storage_sync_audit']
            request.session.modified = True
        return redirect('admin_panel:storage_files')

    metrics = StorageSyncService.get_storage_metrics()
    last_audit = request.session.get('last_storage_sync_audit')

    context = {
        'active_section': 'storage',
        'metrics': metrics,
        'last_audit': last_audit,
        'page_title': 'Storage & Files Administration',
    }
    return render(request, 'admin_panel/storage/storage_files.html', context)


@require_POST
@platform_admin_required
def storage_sync_audit(request):
    """Run diagnostics verifying database records against Supabase Storage objects."""
    audit_results = StorageSyncService.audit_storage_sync(limit=100)
    AuditLogService.log(
        action='STORAGE_SYNC_AUDIT_RUN',
        actor=request.user,
        target_type='Storage',
        ip_address=get_client_ip(request),
        metadata={'synced': audit_results['synced_count'], 'missing': audit_results['missing_count']}
    )

    # Persist audit results in session for persistent inline result panel
    request.session['last_storage_sync_audit'] = {
        'total_audited': audit_results['total_audited'],
        'stored_files_audited_count': audit_results.get('stored_files_audited_count', 0),
        'version_audited_count': audit_results.get('version_audited_count', 0),
        'chat_audited_count': audit_results.get('chat_audited_count', 0),
        'unresolved_outbox_count': audit_results.get('unresolved_outbox_count', 0),
        'unresolved_outbox_bytes': audit_results.get('unresolved_outbox_bytes', 0),
        'synced_count': audit_results['synced_count'],
        'missing_count': audit_results['missing_count'],
        'mismatched_count': 0,
        'sync_percent': audit_results['sync_percent'],
        'is_healthy': audit_results['is_healthy'],
        'checked_at': audit_results['checked_at'].strftime('%Y-%m-%d %H:%M:%S UTC') if hasattr(audit_results['checked_at'], 'strftime') else str(audit_results['checked_at']),
        'missing_files': audit_results.get('missing_files', [])[:10],
    }
    request.session.modified = True

    if audit_results['is_healthy']:
        messages.success(request, f"Storage Sync Healthy: All {audit_results['total_audited']} checked files match physical storage.")
    else:
        messages.warning(request, f"Storage Anomaly Detected: {audit_results['missing_count']} file(s) missing from storage object bucket.")
    return redirect('admin_panel:storage_files')


@require_POST
@platform_admin_required
def purge_file(request, file_id):
    """Atomically remove an orphaned or unwanted file from storage and database."""
    success, msg = StorageSyncService.purge_file(
        file_id=file_id,
        actor=request.user,
        ip_address=get_client_ip(request)
    )
    if success:
        messages.success(request, msg)
    else:
        messages.error(request, msg)
    return redirect('admin_panel:storage_files')


# -------------------------------------------------------------------------
# 12. Security (Screen 70)
# -------------------------------------------------------------------------

@platform_admin_required
def security_overview(request):
    """Platform security controls, session statistics, and environment posture."""
    security_info = {
        'secret_key_configured': bool(getattr(settings, 'SECRET_KEY', None)),
        'debug_mode': settings.DEBUG,
        'csrf_cookie_secure': getattr(settings, 'CSRF_COOKIE_SECURE', False),
        'csrf_cookie_httponly': getattr(settings, 'CSRF_COOKIE_HTTPONLY', False),
        'session_cookie_secure': getattr(settings, 'SESSION_COOKIE_SECURE', False),
        'session_cookie_httponly': getattr(settings, 'SESSION_COOKIE_HTTPONLY', True),
        'redis_cache_enabled': bool(getattr(settings, 'REDIS_CACHE_ENABLED', False) and getattr(settings, 'REDIS_URL', '')),
        'password_hasher': settings.PASSWORD_HASHERS[0].split('.')[-1] if hasattr(settings, 'PASSWORD_HASHERS') else 'PBKDF2PasswordHasher',
        'failed_logins_recorded': AuditLog.objects.filter(action='USER_LOGIN_FAILED').count(),
        'recent_security_events': AuditLog.objects.filter(
            action__in=['USER_LOGIN_FAILED', 'USER_ROLE_CHANGED', 'USER_DEACTIVATED', 'PERMISSION_DENIED']
        ).order_by('-created_at')[:8],
        'recent_login_users_24h': User.objects.filter(is_active=True, last_login__gte=timezone.now() - timezone.timedelta(days=1)).count(),
    }
    context = {
        'active_section': 'security',
        'security_info': security_info,
        'page_title': 'Security Controls',
    }
    return render(request, 'admin_panel/security/security.html', context)


# -------------------------------------------------------------------------
# 13. Backup & Restore (Screen 71)
# -------------------------------------------------------------------------

@platform_admin_required
def backup_restore(request):
    """Backup overview, Excel workspace export, restore preview/execution, and logs."""
    workspaces = Workspace.objects.all().order_by('name')
    recent_backup_audits = AuditLog.objects.filter(
        action__in=[
            'WORKSPACE_BACKUP_DOWNLOADED',
            'WORKSPACE_RESTORE_COMPLETED',
            'WORKSPACE_RESTORE_FAILED',
            'DATA_EXPORT_DOWNLOADED'
        ]
    ).order_by('-created_at')[:8]

    context = {
        'active_section': 'backup',
        'page_title': 'Backup & Restore',
        'workspaces': workspaces,
        'recent_backup_audits': recent_backup_audits,
    }
    return render(request, 'admin_panel/backup/backup_restore.html', context)


@require_POST
@platform_admin_required
def export_workspace_backup(request):
    """
    Generate and download authoritative .xlsx workspace backup.
    Strictly scoped to selected workspace. Preserves all IDs and relationships.
    Chat is strictly excluded. File binaries are metadata-only.
    """
    workspace_slug = request.POST.get('workspace_slug', '').strip()
    if not workspace_slug:
        messages.error(request, "Please select a valid workspace for backup.")
        return redirect('admin_panel:backup_restore')

    workspace = get_object_or_404(Workspace, slug=workspace_slug)

    excel_buffer, counts = WorkspaceBackupService.export_workspace_to_excel(
        workspace=workspace,
        actor=request.user
    )

    filename = f"AetherSpace_{workspace.slug}_backup_{timezone.now():%Y%m%d_%H%M%S}.xlsx"

    AuditLogService.log(
        action='WORKSPACE_BACKUP_DOWNLOADED',
        actor=request.user,
        target_type='Workspace',
        target_id=str(workspace.id),
        target_repr=f"{workspace.name} ({workspace.slug})",
        ip_address=get_client_ip(request),
        metadata={
            'format': 'xlsx',
            'schema_version': '1.0.0',
            'counts': counts,
            'total_records': sum(counts.values()),
        }
    )

    response = HttpResponse(
        excel_buffer.getvalue(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


MAX_BACKUP_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_BACKUP_INLINE_B64_BYTES = 1_500_000  # Avoid exceeding Django's 2.5 MB DATA_UPLOAD_MAX_MEMORY_SIZE on form POST


@require_POST
@platform_admin_required
def preview_backup_restore(request):
    """
    Parses and validates uploaded .xlsx backup without modifying database.
    Renders preview with sheet counts, conflicts, warnings, and confirm button.
    """
    backup_file = request.FILES.get('backup_file')
    if not backup_file:
        messages.error(request, "Please choose a valid .xlsx backup file to upload.")
        return redirect('admin_panel:backup_restore')

    if not backup_file.name.lower().endswith('.xlsx'):
        messages.error(request, "Invalid file format. Only authoritative .xlsx workbooks are supported.")
        return redirect('admin_panel:backup_restore')

    if backup_file.size > MAX_BACKUP_UPLOAD_BYTES:
        messages.error(request, "Backup workbook exceeds the 2 MB upload limit.")
        return redirect('admin_panel:backup_restore')

    file_bytes = backup_file.read()
    if len(file_bytes) > MAX_BACKUP_UPLOAD_BYTES:
        messages.error(request, "Backup workbook exceeds the 2 MB upload limit.")
        return redirect('admin_panel:backup_restore')

    preview = WorkspaceRestoreService.validate_and_preview_backup(
        file_content_bytes=file_bytes,
        actor=request.user
    )

    workspaces = Workspace.objects.all().order_by('name')
    payload_token = secrets.token_urlsafe(24)
    token_cached = False
    try:
        cache.set(f"admin_backup_preview:{request.user.id}:{payload_token}", file_bytes, timeout=900)
        token_cached = True
    except Exception:
        token_cached = False

    payload_b64 = base64.b64encode(file_bytes).decode('utf-8')
    include_inline_b64 = (not token_cached) or len(file_bytes) <= MAX_BACKUP_INLINE_B64_BYTES

    context = {
        'active_section': 'backup',
        'page_title': 'Backup Restore Preview',
        'preview': preview,
        'payload_token': payload_token if token_cached else '',
        'payload_b64': payload_b64,
        'include_inline_b64': include_inline_b64,
        'filename': backup_file.name,
        'workspaces': workspaces,
    }
    return render(request, 'admin_panel/backup/backup_restore.html', context)


@require_POST
@platform_admin_required
def confirm_backup_restore(request):
    """
    Executes transactional database restore after explicit admin confirmation.
    """
    from django.core.exceptions import RequestDataTooBig

    try:
        payload_token = request.POST.get('payload_token', '').strip()
        payload_b64 = request.POST.get('payload_b64', '').strip()
        target_workspace_slug = request.POST.get('target_workspace_slug', '').strip() or None
    except RequestDataTooBig:
        messages.error(request, "Backup payload exceeds the maximum permitted 2 MB workbook limit.")
        return redirect('admin_panel:backup_restore')

    file_bytes = None
    cache_key = None
    if payload_token:
        cache_key = f"admin_backup_preview:{request.user.id}:{payload_token}"
        try:
            file_bytes = cache.get(cache_key)
        except Exception:
            file_bytes = None

    if file_bytes is None:
        if not payload_b64:
            messages.error(request, "No pending backup payload found for restoration (preview session may have expired).")
            return redirect('admin_panel:backup_restore')
        if len(payload_b64) > (MAX_BACKUP_UPLOAD_BYTES * 4 // 3 + 64):
            messages.error(request, "Backup payload exceeds the maximum permitted 2 MB workbook limit.")
            return redirect('admin_panel:backup_restore')
        try:
            file_bytes = base64.b64decode(payload_b64, validate=True)
        except Exception as e:
            logger.exception("Corrupt backup payload data: %s", e)
            messages.error(request, "Corrupt backup payload data. Unable to decode backup file.")
            return redirect('admin_panel:backup_restore')

    if len(file_bytes) > MAX_BACKUP_UPLOAD_BYTES:
        messages.error(request, "Backup payload exceeds the maximum permitted 2 MB workbook limit.")
        return redirect('admin_panel:backup_restore')

    success, report = WorkspaceRestoreService.execute_transactional_restore(
        file_content_bytes=file_bytes,
        actor=request.user,
        target_workspace_slug=target_workspace_slug
    )
    if cache_key:
        try:
            cache.delete(cache_key)
        except Exception:
            pass

    if success:
        messages.success(
            request,
            f"Restore successfully completed! {report['records_restored']} records imported into workspace {report['destination_workspace']}."
        )
    else:
        messages.error(
            request,
            f"Restore failed and all operations were rolled back. Errors: {'; '.join(report['errors'])}"
        )

    context = {
        'active_section': 'backup',
        'page_title': 'Restore Report',
        'restore_report': report,
        'workspaces': Workspace.objects.all().order_by('name'),
    }
    return render(request, 'admin_panel/backup/backup_restore.html', context)


@require_POST
@platform_admin_required
def export_data(request):
    """Download JSON snapshot of application metadata."""
    json_data = DataExportService.generate_export_json()
    filename = f"aetherspace_backup_{timezone.now():%Y%m%d_%H%M%S}.json"

    AuditLogService.log(
        action='DATA_EXPORT_DOWNLOADED',
        actor=request.user,
        target_type='System',
        target_repr=filename,
        ip_address=get_client_ip(request)
    )
    response = HttpResponse(json_data, content_type='application/json')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


# -------------------------------------------------------------------------
# 14. Activity Monitor (Screen 72)
# -------------------------------------------------------------------------

@platform_admin_required
def activity_monitor(request):
    """Live chronological cross-platform activity stream."""
    activities = AuditLog.objects.select_related('actor', 'workspace').order_by('-created_at')
    paginator = Paginator(activities, 25)
    page_number = request.GET.get('page')
    activities_page = paginator.get_page(page_number)

    context = {
        'active_section': 'activity',
        'activities_page': activities_page,
        'page_title': 'System Activity Monitor',
    }
    return render(request, 'admin_panel/activity/activity_monitor.html', context)


# -------------------------------------------------------------------------
# 15. Performance (Screen 73)
# -------------------------------------------------------------------------

@platform_admin_required
def performance_overview(request):
    """Measured database and application performance indicators."""
    is_post = request.method == 'POST'
    db_latency, db_status = SystemHealthService.get_database_latency_ms()
    diagnostics = SystemHealthService.get_platform_health_diagnostics()

    if is_post:
        if db_latency is not None:
            AuditLogService.log(
                action='DATABASE_PING_REMEASURED',
                actor=request.user,
                target_type='Database',
                ip_address=get_client_ip(request),
                metadata={'latency_ms': db_latency, 'status': db_status}
            )
            messages.success(request, f"Ping successful: SELECT 1 roundtrip completed in {db_latency} ms.")
        else:
            AuditLogService.log(
                action='DATABASE_PING_FAILED',
                actor=request.user,
                target_type='Database',
                status=AuditActionStatus.FAILURE,
                ip_address=get_client_ip(request),
                metadata={'error': db_status}
            )
            messages.error(request, f"Ping failed: {db_status}")
        return redirect('admin_panel:performance_overview')

    context = {
        'active_section': 'performance',
        'db_latency': db_latency,
        'db_status': db_status,
        'diagnostics': diagnostics,
        'page_title': 'Performance & Platform Health',
    }
    return render(request, 'admin_panel/performance/performance.html', context)


# -------------------------------------------------------------------------
# 16. Alerts (Screen 74)
# -------------------------------------------------------------------------

@platform_admin_required
def alerts_list(request):
    """Actionable system health and resource alerts."""
    _sync_dynamic_alerts_if_stale()
    severity_filter = request.GET.get('severity', '').strip()
    status_filter = request.GET.get('status', 'active').strip().lower()

    alerts_qs = AdminAlert.objects.select_related('workspace', 'resolved_by').order_by('is_resolved', '-created_at')

    if status_filter == 'active':
        alerts_qs = alerts_qs.filter(is_resolved=False)
    elif status_filter == 'resolved':
        alerts_qs = alerts_qs.filter(is_resolved=True)

    if severity_filter:
        alerts_qs = alerts_qs.filter(severity=severity_filter)

    paginator = Paginator(alerts_qs, 15)
    page_number = request.GET.get('page')
    alerts_page = paginator.get_page(page_number)

    context = {
        'active_section': 'alerts',
        'alerts_page': alerts_page,
        'severity_filter': severity_filter,
        'status_filter': status_filter,
        'severities': AlertSeverity.choices,
        'page_title': 'System Alerts',
    }
    return render(request, 'admin_panel/alerts/alerts.html', context)


@require_POST
@platform_admin_required
def resolve_alert(request, alert_id):
    """Mark an administrative alert as resolved."""
    alert = get_object_or_404(AdminAlert, id=alert_id)
    alert.is_resolved = True
    alert.resolved_by = request.user
    alert.resolved_at = timezone.now()
    alert.save(update_fields=['is_resolved', 'resolved_by', 'resolved_at'])

    AuditLogService.log(
        action='ALERT_RESOLVED',
        actor=request.user,
        target_type='AdminAlert',
        target_id=str(alert.id),
        target_repr=alert.title,
        ip_address=get_client_ip(request),
    )
    messages.success(request, f"Alert '{alert.title}' marked as resolved.")
    return redirect('admin_panel:alerts_list')


@require_POST
@platform_admin_required
def sync_alerts(request):
    """Manually trigger dynamic alert synchronization."""
    SystemHealthService.sync_dynamic_alerts()
    AuditLogService.log(
        action='ALERTS_SYNCHRONIZED',
        actor=request.user,
        target_type='System',
        target_repr='System Alerts Sync',
        ip_address=get_client_ip(request),
    )
    messages.success(request, "System alerts synchronized successfully with live platform state.")
    return redirect('admin_panel:alerts_list')


@require_POST
@platform_admin_required
def test_integration(request, key):
    """Run an on-demand real health check on an integration (e.g. postgres, storage)."""
    if key == 'postgres':
        latency, status = SystemHealthService.get_database_latency_ms()
        if latency is not None:
            AuditLogService.log(
                action='INTEGRATION_TEST_PASSED',
                actor=request.user,
                target_type='Integration',
                target_repr='Supabase PostgreSQL',
                ip_address=get_client_ip(request),
                metadata={'latency_ms': latency, 'status': status}
            )
            messages.success(request, f"PostgreSQL health check passed ({latency:.2f} ms latency).")
        else:
            AuditLogService.log(
                action='INTEGRATION_TEST_FAILED',
                actor=request.user,
                target_type='Integration',
                target_repr='Supabase PostgreSQL',
                status=AuditActionStatus.FAILURE,
                ip_address=get_client_ip(request),
                metadata={'error': status}
            )
            messages.error(request, f"PostgreSQL health check failed: {status}")
    elif key == 'storage':
        res = StorageSyncService.audit_storage_sync(limit=100)
        if res.get('is_healthy'):
            messages.success(request, f"Storage check passed: {res.get('synced_count')} files verified in storage.")
        else:
            messages.warning(request, f"Storage check completed with {res.get('missing_count')} missing files.")
    else:
        messages.error(request, f"No automated health check available for '{key}'.")
    return redirect('admin_panel:integrations')


# -------------------------------------------------------------------------
# Search-First People Search API Endpoint (Mandatory Rule)
# -------------------------------------------------------------------------

@platform_admin_required
def api_people_search(request):
    """
    Search-first people selector API.
    Mandatory rule:
    - Empty query / whitespace query / missing query strictly returns EMPTY list.
    - Never dumps complete user directory on modal open.
    - Only queries once characters are typed.
    - Searches by contributor_id, name, email, or username.
    """
    q = request.GET.get('q', '').strip()
    active_only = request.GET.get('active_only') == '1'
    allow_empty = request.GET.get('allow_empty') == 'true'
    if not q and not (active_only and allow_empty):
        return JsonResponse({'status': 'ok', 'users': []})

    users = User.objects.all()
    if active_only:
        users = users.filter(is_active=True)
    if q:
        users = users.filter(
            Q(contributor_id__icontains=q) |
            Q(full_name__icontains=q) |
            Q(email__icontains=q) |
            Q(username__icontains=q)
        )
    users = users.order_by('full_name', 'email')[:(10 if not q else 20)]

    user_data = []
    for u in users:
        display_name = u.full_name or u.email.split('@')[0]
        initials = ''.join([p[0].upper() for p in display_name.split()[:2]]) or display_name[:1].upper()
        user_data.append({
            'id': str(u.id),
            'contributor_id': u.contributor_id,
            'full_name': display_name,
            'initials': initials,
            'email': u.email,
            'role': u.get_role_display(),
            'role_display': u.get_role_display(),
            'approval_status': u.approval_status,
            'approval_status_display': u.get_approval_status_display(),
            'is_active': u.is_active,
            'is_verified': u.is_verified,
            'avatar': u.avatar,
        })

    return JsonResponse({'status': 'ok', 'users': user_data})


# -------------------------------------------------------------------------
# 16. Module & Feature Status Management
# -------------------------------------------------------------------------

@platform_admin_required
def module_status_list(request):
    """
    Platform feature & module status management view.
    Allows Platform Administrators to toggle module availability, activate maintenance mode,
    and configure custom public messages with server-side enforcement.
    """
    from core.models import ModuleStatus

    # Ensure all registered modules have database records
    for key, name in ModuleStatus.MODULE_CHOICES:
        ModuleStatus.objects.get_or_create(
            module_key=key,
            defaults={
                'name': name,
                'status': ModuleStatus.STATUS_AVAILABLE,
                'public_message': f"{name} is fully operational."
            }
        )

    modules = ModuleStatus.objects.select_related('updated_by').order_by('name')

    total_modules = modules.count()
    available_count = modules.filter(status=ModuleStatus.STATUS_AVAILABLE).count()
    maintenance_count = modules.filter(status=ModuleStatus.STATUS_MAINTENANCE).count()
    coming_soon_count = modules.filter(status=ModuleStatus.STATUS_COMING_SOON).count()

    context = {
        'active_section': 'modules',
        'page_title': 'Module Maintenance & Availability',
        'modules': modules,
        'total_modules': total_modules,
        'available_count': available_count,
        'maintenance_count': maintenance_count,
        'coming_soon_count': coming_soon_count,
        'status_choices': ModuleStatus.STATUS_CHOICES,
    }
    return render(request, 'admin_panel/modules/module_list.html', context)


@require_POST
@platform_admin_required
def update_module_status(request, module_key):
    """
    Server-side handler to update a module's operational status and messaging.
    Only authorized Platform Administrators can change global module status.
    """
    from core.models import ModuleStatus

    try:
        module = ModuleStatus.objects.get(module_key=module_key)
    except ModuleStatus.DoesNotExist:
        messages.error(request, f"Module '{module_key}' was not found.")
        return redirect('admin_panel:module_status_list')

    new_status = request.POST.get('status', '').strip()
    public_message = request.POST.get('public_message', '').strip()
    maintenance_explanation = request.POST.get('maintenance_explanation', '').strip()

    valid_statuses = [s[0] for s in ModuleStatus.STATUS_CHOICES]
    if new_status not in valid_statuses:
        messages.error(request, f"Invalid status '{new_status}' provided.")
        return redirect('admin_panel:module_status_list')

    old_status = module.status
    module.status = new_status
    module.public_message = public_message
    module.maintenance_explanation = maintenance_explanation
    module.updated_by = request.user
    module.save()

    # Record platform audit log
    AuditLogService.log(
        action='MODULE_STATUS_CHANGED',
        actor=request.user,
        target_repr=f"Module {module.name}",
        status=AuditActionStatus.SUCCESS,
        ip_address=get_client_ip(request),
        metadata={
            'module_key': module.module_key,
            'module_name': module.name,
            'old_status': old_status,
            'new_status': new_status,
            'public_message': public_message,
        }
    )

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or 'application/json' in request.headers.get('accept', ''):
        return JsonResponse({
            'status': 'ok',
            'module_key': module.module_key,
            'new_status': module.status,
            'status_display': module.get_status_display(),
            'message': f"Module '{module.name}' updated successfully.",
        })

    messages.success(request, f"Module '{module.name}' status changed to '{module.get_status_display()}'.")
    return redirect('admin_panel:module_status_list')


# -------------------------------------------------------------------------
# 17. Email System Previews (Phase B Developer & Admin QA)
# -------------------------------------------------------------------------

@platform_admin_required
def email_preview_index(request):
    """Catalog index of all AetherSpace email templates for visual and QA verification."""
    from .email_preview import get_preview_catalog
    catalog = get_preview_catalog()
    return render(request, 'admin_panel/emails/preview_index.html', {
        'page_title': 'Email Design System & Previews',
        'active_section': 'emails',
        'catalog': catalog,
    })


@platform_admin_required
def email_preview_detail(request, template_key):
    """Interactive preview canvas with desktop, mobile, and plaintext viewer."""
    from .email_preview import get_preview_catalog, render_preview
    catalog = get_preview_catalog()
    if template_key not in catalog:
        messages.error(request, f"Email preview '{template_key}' does not exist.")
        return redirect('admin_panel:email_preview_index')

    item = catalog[template_key]
    text_content = render_preview(template_key, as_text=True)

    return render(request, 'admin_panel/emails/preview_detail.html', {
        'page_title': f"Preview: {item['title']}",
        'active_section': 'emails',
        'template_key': template_key,
        'item': item,
        'catalog': catalog,
        'text_content': text_content,
    })


@platform_admin_required
@xframe_options_sameorigin
def email_preview_render(request, template_key):
    """Renders raw HTML or plain-text stream of the preview email for iframe insertion."""
    from .email_preview import render_preview
    as_text = request.GET.get('format') == 'text'
    content = render_preview(template_key, as_text=as_text)
    if content is None:
        return HttpResponse("Email template preview not found.", status=404)

    content_type = 'text/plain; charset=utf-8' if as_text else 'text/html; charset=utf-8'
    return HttpResponse(content, content_type=content_type)


# -------------------------------------------------------------------------
# 18. Internal Engineering Documentation Viewer (Admin-Only HTML Format)
# -------------------------------------------------------------------------

@platform_admin_required
def internal_docs_index(request):
    """Redirect legacy /admin-panel/docs/ URL to the standalone Internal Engineering Docs portal."""
    query = request.GET.get('q', '').strip()
    target = reverse('core:internal_docs')
    if query:
        from urllib.parse import urlencode
        target = f"{target}?{urlencode({'q': query})}"
    return redirect(target)


@platform_admin_required
def internal_docs_detail(request, doc_path):
    """Redirect legacy /admin-panel/docs/<path>/ URL to the standalone Internal Engineering Docs portal."""
    return redirect('core:internal_docs_detail', doc_path=doc_path)


# -------------------------------------------------------------------------
# 19. Platform Support Requests Triage (Admin Only)
# -------------------------------------------------------------------------

@platform_admin_required
def support_requests_list(request):
    """
    Master Admin Panel queue listing all platform-level SupportRequests (/admin-panel/support/).
    """
    q = request.GET.get('q', '').strip()
    category_filter = request.GET.get('category', '').strip()
    status_filter = request.GET.get('status', '').strip()
    priority_filter = request.GET.get('priority', '').strip()
    workspace_filter = request.GET.get('workspace', '').strip()

    qs = SupportRequest.objects.select_related('requester', 'workspace').order_by('-created_at')
    if category_filter and category_filter in dict(SupportCategory.choices):
        qs = qs.filter(category=category_filter)
    if status_filter and status_filter in dict(SupportStatus.choices):
        qs = qs.filter(status=status_filter)
    if priority_filter and priority_filter in dict(SupportPriority.choices):
        qs = qs.filter(priority=priority_filter)
    if workspace_filter == '__platform__':
        qs = qs.filter(workspace__isnull=True)
    elif workspace_filter:
        import uuid as uuid_lib
        try:
            qs = qs.filter(workspace__id=uuid_lib.UUID(workspace_filter))
        except (ValueError, TypeError):
            qs = qs.none()
    if q:
        qs = qs.filter(
            Q(ticket_code__icontains=q) |
            Q(subject__icontains=q) |
            Q(full_name__icontains=q) |
            Q(email__icontains=q) |
            Q(contributor_id__icontains=q) |
            Q(workspace__name__icontains=q)
        )

    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get('page'))

    counts = {
        'open': SupportRequest.objects.filter(status=SupportStatus.OPEN).count(),
        'in_progress': SupportRequest.objects.filter(status=SupportStatus.IN_PROGRESS).count(),
        'critical_high': SupportRequest.objects.filter(
            priority__in=[SupportPriority.HIGH, SupportPriority.CRITICAL]
        ).exclude(status__in=[SupportStatus.RESOLVED, SupportStatus.CLOSED]).count(),
        'resolved': SupportRequest.objects.filter(status=SupportStatus.RESOLVED).count(),
    }

    return render(request, 'admin_panel/support_requests.html', {
        'page_title': 'Support Requests',
        'active_section': 'support',
        'page_obj': page_obj,
        'counts': counts,
        'query': q,
        'category_filter': category_filter,
        'status_filter': status_filter,
        'priority_filter': priority_filter,
        'workspace_filter': workspace_filter,
        'workspace_choices': Workspace.objects.filter(status=WorkspaceStatus.ACTIVE).order_by('name'),
        'category_choices': SupportCategory.choices,
        'status_choices': SupportStatus.choices,
        'priority_choices': SupportPriority.choices,
    })


@platform_admin_required
def support_request_detail(request, ticket_code):
    """
    Platform Administrator triage, public response, isolated private notes,
    and manual GitHub Issue escalation view (/admin-panel/support/<ticket_code>/).
    """
    ticket = get_object_or_404(
        SupportRequest.objects.select_related('requester', 'workspace').prefetch_related(
            'responses__author',
            'internal_notes__author',
            'activities__actor',
        ),
        ticket_code=ticket_code.upper(),
    )

    if request.method == 'POST':
        form = AdminSupportUpdateForm(request.POST)
        if form.is_valid():
            apply_support_triage_update(request, ticket, form)
            messages.success(request, f"Support request {ticket.ticket_code} updated.")
            return redirect('admin_panel:support_request_detail', ticket_code=ticket.ticket_code)
    else:
        form = AdminSupportUpdateForm(initial={
            'status': ticket.status,
            'priority': ticket.priority,
            'github_issue_url': ticket.github_issue_url,
            'resolution_summary': ticket.resolution_summary,
        })

    return render(request, 'admin_panel/support_detail.html', {
        'page_title': f"Support {ticket.ticket_code}",
        'active_section': 'support',
        'ticket': ticket,
        'form': form,
        'status_choices': SupportStatus.choices,
        'priority_choices': SupportPriority.choices,
    })


# ==============================================================================
# 20. MEET SERVICE GOVERNANCE & ANALYTICS (ASP-PROP-MEET-001)
# ==============================================================================

@platform_admin_required
def meet_governance_dashboard(request):
    """Platform Admin-only Meet Service Governance & Internal Analytics console."""
    import json
    from django.contrib.auth import get_user_model
    from meetings.models import (
        MeetAccessRestriction, MeetRestrictionStatus,
        MeetViolationLog, MeetAccessAppeal, MeetUsageAlertLog,
    )
    from meetings.governance import (
        get_meet_analytics_data, get_mau_governance_summary, MAU_ALERT_THRESHOLDS,
    )
    from admin_panel.models import AuditLog
    from workspaces.models import Workspace

    import uuid as uuid_lib
    User = get_user_model()
    raw_range = request.GET.get('range', '30')
    try:
        range_days = int(raw_range or 30)
    except (ValueError, TypeError):
        range_days = 30
    if range_days not in (7, 30, 90):
        range_days = max(1, min(range_days, 365))

    raw_ws = (request.GET.get('workspace') or '').strip()
    workspace_id = None
    if raw_ws:
        try:
            workspace_id = str(uuid_lib.UUID(raw_ws))
        except (ValueError, TypeError):
            workspace_id = None

    raw_user = (request.GET.get('user') or '').strip()
    user_id = None
    if raw_user:
        try:
            user_id = str(uuid_lib.UUID(raw_user))
        except (ValueError, TypeError):
            user_id = None

    meeting_type = request.GET.get('type', 'ALL')

    analytics = get_meet_analytics_data(
        range_days=range_days,
        workspace_id=workspace_id,
        user_id=user_id,
        meeting_type=meeting_type,
    )
    active_restrictions = MeetAccessRestriction.objects.filter(
        status=MeetRestrictionStatus.RESTRICTED
    ).select_related('user', 'restricted_by')

    # Un-sliced authoritative pending counts (ADM-FIN-01)
    open_violations_count = MeetViolationLog.objects.filter(status='PENDING').count()
    pending_appeals_count = MeetAccessAppeal.objects.filter(status='PENDING').count()

    # Paginated governance tables (25 per page, preserving tab & filter params)
    restriction_history_page = Paginator(
        MeetAccessRestriction.objects.exclude(
            status=MeetRestrictionStatus.RESTRICTED
        ).select_related('user', 'restricted_by', 'lifted_by').order_by('-restricted_at'),
        25,
    ).get_page(request.GET.get('hpage'))
    violations_page = Paginator(
        MeetViolationLog.objects.select_related('user', 'workspace', 'reviewed_by').order_by('-created_at'),
        25,
    ).get_page(request.GET.get('vpage'))
    appeals_page = Paginator(
        MeetAccessAppeal.objects.select_related('user', 'restriction', 'reviewed_by').order_by('-created_at'),
        25,
    ).get_page(request.GET.get('apage'))
    mau_alerts_page = Paginator(
        MeetUsageAlertLog.objects.order_by('-year_month', '-threshold'),
        25,
    ).get_page(request.GET.get('mpage'))
    governance_audit_logs_page = Paginator(
        AuditLog.objects.filter(action__startswith='MEET_').select_related('actor').order_by('-created_at'),
        25,
    ).get_page(request.GET.get('gpage'))

    activity_series = {
        'daily': analytics['daily_series'],
        'weekly': analytics['weekly_series'],
        'monthly': analytics['monthly_series'],
    }

    mau_summary = get_mau_governance_summary()
    filter_user_obj = User.objects.filter(id=user_id).first() if user_id else None
    requested_tab = (request.GET.get('tab') or 'overview').strip()
    allowed_tabs = {'overview', 'analytics', 'access', 'violations', 'appeals', 'usage', 'history'}
    active_tab = requested_tab if requested_tab in allowed_tabs else 'overview'

    return render(request, 'admin_panel/meet_governance.html', {
        'page_title': 'Meet Service Governance & Analytics',
        'active_section': 'meet_governance',
        'active_tab': active_tab,
        'analytics': analytics,
        'activity_series': activity_series,
        'active_restrictions': active_restrictions,
        'restriction_history': restriction_history_page,
        'violations': violations_page,
        'appeals': appeals_page,
        'mau_alerts': mau_alerts_page,
        'mau_thresholds': MAU_ALERT_THRESHOLDS,
        'mau_summary': mau_summary,
        'mau_threshold_rows': mau_summary['threshold_rows'],
        'mau_limit': mau_summary['mau_limit'],
        'mau_utilization_pct': mau_summary['utilization_pct'],
        'mau_remaining': mau_summary['remaining'],
        'next_mau_threshold': mau_summary['next_threshold'],
        'last_mau_eval_at': mau_summary['last_evaluated_at'],
        'governance_audit_logs': governance_audit_logs_page,
        'open_violations_count': open_violations_count,
        'pending_appeals_count': pending_appeals_count,
        'workspaces': Workspace.objects.order_by('name'),
        'filter_user_obj': filter_user_obj,
        'filter_range': range_days,
        'filter_workspace': workspace_id or '',
        'filter_user': user_id or '',
        'filter_type': meeting_type,
    })


@platform_admin_required
@require_POST
def meet_governance_restrict(request):
    """Issue a 31-day Meet & Chat Call restriction for a user."""
    from django.contrib.auth import get_user_model
    from meetings.governance import restrict_user_meet_access, DEFAULT_RESTRICTION_DAYS

    User = get_user_model()
    target_id = (request.POST.get('user_id') or '').strip()
    if not target_id:
        messages.error(request, "Please search and select an eligible user.")
        return redirect('admin_panel:meet_governance')
    target = get_object_or_404(User, id=target_id, is_active=True)
    reason = request.POST.get('reason', '')
    evidence = request.POST.get('evidence_reference', '')
    try:
        restrict_user_meet_access(
            target_user=target,
            actor=request.user,
            reason=reason,
            evidence_reference=evidence,
            days=DEFAULT_RESTRICTION_DAYS,
        )
        messages.success(request, f"Restricted Meet & Chat calling access for {target.email} for 31 days.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect('admin_panel:meet_governance')


@platform_admin_required
@require_POST
def meet_governance_restore(request, restriction_id):
    """Manually restore a user's Meet & Chat Call access."""
    from meetings.models import MeetAccessRestriction
    from meetings.governance import restore_user_meet_access

    restriction = get_object_or_404(MeetAccessRestriction, id=restriction_id)
    lift_reason = request.POST.get('lift_reason', 'Manual Platform Admin restoration')
    restore_user_meet_access(restriction, actor=request.user, lift_reason=lift_reason)
    messages.success(request, f"Restored Meet access for {restriction.user.email}.")
    return redirect('admin_panel:meet_governance')


@platform_admin_required
@require_POST
def meet_governance_violation_decide(request, violation_id):
    """Manually confirm or dismiss a Meet violation."""
    from meetings.models import MeetViolationLog
    from meetings.governance import review_meet_violation

    violation = get_object_or_404(MeetViolationLog, id=violation_id)
    decision = request.POST.get('decision', '')
    reason = request.POST.get('restriction_reason', '')
    try:
        review_meet_violation(violation, actor=request.user, decision=decision, restriction_reason=reason)
        if getattr(violation, '_already_restricted', False):
            until_str = violation._existing_restricted_until.strftime('%b %d, %Y')
            messages.warning(
                request,
                f"Violation {violation.id} marked {decision}. User already has an active restriction until {until_str}."
            )
        elif getattr(violation, '_restriction_applied', False):
            messages.success(request, f"Violation {violation.id} marked {decision} and 31-day Meet restriction applied.")
        else:
            messages.success(request, f"Violation {violation.id} marked {decision}.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect('admin_panel:meet_governance')


@platform_admin_required
@require_POST
def meet_governance_appeal_decide(request, appeal_id):
    """Approve (early restoration) or reject a Meet access appeal."""
    from meetings.models import MeetAccessAppeal
    from meetings.governance import decide_meet_appeal

    appeal = get_object_or_404(MeetAccessAppeal, id=appeal_id)
    decision = request.POST.get('decision', '')
    notes = request.POST.get('decision_notes', '')
    try:
        decide_meet_appeal(appeal, actor=request.user, decision=decision, notes=notes)
        messages.success(request, f"Appeal {appeal.id} marked {decision}.")
    except Exception as exc:
        messages.error(request, str(exc))
    return redirect('admin_panel:meet_governance')




