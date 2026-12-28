from functools import wraps
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from core.utils import redirect_to_login_with_next
from .models import Workspace, WorkspaceMembership, MembershipStatus, WorkspaceRole, WorkspaceStatus


def get_workspace_and_membership(user, slug):
    """
    Helper to fetch a workspace and user's active membership.
    Returns (workspace, membership). If user is not an active member,
    membership will be None unless the user has global platform admin privileges.
    """
    workspace = get_object_or_404(Workspace, slug=slug)

    if not user.is_authenticated:
        return workspace, None

    # Global platform admins / superusers have full administrative access across all workspaces
    if user.is_superuser or getattr(user, 'is_admin_role', False):
        membership = workspace.memberships.filter(user=user).first()
        if not membership:
            # Synthetic membership for platform admin view
            membership = WorkspaceMembership(
                workspace=workspace,
                user=user,
                role=WorkspaceRole.ADMIN,
                status=MembershipStatus.ACTIVE
            )
        return workspace, membership

    membership = workspace.memberships.filter(
        user=user,
        status=MembershipStatus.ACTIVE
    ).first()

    return workspace, membership


def has_active_workspace_access(user, workspace):
    """
    Centralized predicate returning True iff `user` is active, approved, and
    currently holds active authorization in `workspace`.
    Preserves Platform Admin/superuser semantics while rejecting suspended,
    removed, inactive, and unapproved users. Uses minimal column projection so
    the least-privilege `aetherspace_digest_worker` PostgreSQL role can execute
    the exact same authorization check without extra table/column grants.
    """
    if not user or not workspace or not getattr(user, 'is_active', False):
        return False
    if getattr(user, 'approval_status', 'APPROVED') != 'APPROVED':
        return False
    if getattr(user, 'is_superuser', False) or getattr(user, 'is_admin_role', False):
        membership = WorkspaceMembership.objects.only('id', 'status').filter(
            workspace_id=workspace.id,
            user_id=user.id,
        ).order_by().first()
        if membership is None:
            return True
        return membership.status == MembershipStatus.ACTIVE
    return WorkspaceMembership.objects.filter(
        workspace_id=workspace.id,
        user_id=user.id,
        status=MembershipStatus.ACTIVE,
    ).exists()


def workspace_member_required(view_func):
    """
    Decorator for views that require active membership in the workspace.
    Raises PermissionDenied (403) if the user is authenticated but not a member.
    Attaches `request.workspace` and `request.membership` to the request.
    """
    @wraps(view_func)
    def _wrapped_view(request, slug, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login_with_next(request)

        workspace, membership = get_workspace_and_membership(request.user, slug)

        if not membership:
            # User is authenticated but not permitted in this workspace -> 403
            raise PermissionDenied(
                f"You do not have access to the '{workspace.name}' workspace. Please request access."
            )

        request.workspace = workspace
        request.membership = membership
        return view_func(request, slug, *args, **kwargs)

    return _wrapped_view


def workspace_admin_required(view_func):
    """
    Decorator for views that require ADMIN role in the workspace.
    Raises PermissionDenied (403) if member is only Manager or Contributor.
    """
    @wraps(view_func)
    def _wrapped_view(request, slug, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login_with_next(request)

        workspace, membership = get_workspace_and_membership(request.user, slug)

        if not membership or not membership.can_manage_workspace:
            raise PermissionDenied(
                "Workspace administrator privileges are required to perform this action."
            )

        request.workspace = workspace
        request.membership = membership
        return view_func(request, slug, *args, **kwargs)

    return _wrapped_view


def workspace_manager_required(view_func):
    """
    Decorator for views that require at least MANAGER role in the workspace.
    """
    @wraps(view_func)
    def _wrapped_view(request, slug, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login_with_next(request)

        workspace, membership = get_workspace_and_membership(request.user, slug)

        if not membership or not membership.can_manage_content:
            raise PermissionDenied(
                "Workspace Manager or Admin privileges are required to perform this action."
            )

        request.workspace = workspace
        request.membership = membership
        return view_func(request, slug, *args, **kwargs)

    return _wrapped_view


def can_user_perform_action(user, workspace, action, target_resource_id=None, membership=None):
    """
    Evaluates whether a user is authorized to perform an action in a workspace.
    Authoritatively checks:
    1. Superuser / Platform Admin
    2. Active WorkspaceMembership role permissions
    3. Active TemporaryAccessGrant for this specific action & workspace
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or getattr(user, 'is_admin_role', False):
        return True

    # Reuse already-resolved active membership when passed to avoid redundant queries
    if membership is None and workspace:
        membership = workspace.memberships.filter(user=user, status=MembershipStatus.ACTIVE).first()

    # Check if active membership already grants the capability before hitting TemporaryAccessGrant
    if membership and membership.status == MembershipStatus.ACTIVE:
        if action in ['bug.create', 'file.upload', 'calendar.create', 'meeting.create', 'task.edit', 'bug.edit']:
            return True
        if action in ['task.create', 'task.delete', 'bug.delete', 'sprint.manage']:
            if membership.role in [WorkspaceRole.ADMIN, WorkspaceRole.MANAGER]:
                return True
        elif action in ['workspace.manage', 'member.manage', 'workspace.delete']:
            if membership.role == WorkspaceRole.ADMIN:
                return True

    # Check active temporary grant if membership role alone didn't authorize
    from .models import TemporaryAccessGrant
    if TemporaryAccessGrant.has_active_grant(user, workspace, action, target_resource_id):
        return True

    return False


def resolve_user_active_workspace_or_raise(request, module_label="this workspace module"):
    """
    Resolve the authenticated user's active session workspace or primary membership.
    - Admins/Managers with zero workspaces return None (caller redirects to workspaces:create).
    - Contributors with zero workspaces raise PermissionDenied (HTTP 403).
    """
    user = request.user
    active_slug = request.session.get('active_workspace_slug')
    if active_slug:
        ws = Workspace.objects.filter(
            slug=active_slug,
            status=WorkspaceStatus.ACTIVE,
            memberships__user=user,
            memberships__status=MembershipStatus.ACTIVE,
        ).first()
        if ws:
            return ws

    first_membership = WorkspaceMembership.objects.filter(
        user=user,
        status=MembershipStatus.ACTIVE,
        workspace__status=WorkspaceStatus.ACTIVE,
    ).select_related('workspace').first()
    if first_membership:
        return first_membership.workspace

    is_admin_or_manager = (
        user.is_superuser or
        getattr(user, 'is_admin_role', False) or
        getattr(user, 'is_manager_role', False) or
        getattr(user, 'role', None) in ('ADMIN', 'MANAGER')
    )
    if is_admin_or_manager:
        if user.is_superuser or getattr(user, 'is_admin_role', False):
            first_active = Workspace.objects.filter(status=WorkspaceStatus.ACTIVE).first()
            if first_active:
                return first_active
        return None

    raise PermissionDenied(
        f"You are not assigned to any workspace yet. Please ask an Administrator or Manager to add you to a workspace to access {module_label}."
    )

