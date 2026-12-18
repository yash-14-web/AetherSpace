from .models import Workspace, WorkspaceMembership, MembershipStatus, WorkspaceStatus


def workspace_context(request):
    """
    Context processor providing the user's accessible workspaces,
    active workspace context, and current membership across templates.
    """
    if not request.user.is_authenticated:
        return {
            'user_workspaces': [],
            'current_workspace': None,
            'current_membership': None,
            'storage_metrics': None,
        }

    memberships = getattr(request, '_user_memberships', None)
    if memberships is None:
        memberships = list(
            WorkspaceMembership.objects.filter(
                user=request.user,
                status=MembershipStatus.ACTIVE,
                workspace__status=WorkspaceStatus.ACTIVE
            ).select_related('workspace')
        )
        request._user_memberships = memberships

    # Global platform admins / superusers can access all active workspaces
    user_workspaces = getattr(request, '_user_workspaces', None)
    if user_workspaces is None:
        if request.user.is_superuser or getattr(request.user, 'is_admin_role', False):
            user_workspaces = list(
                Workspace.objects.filter(status=WorkspaceStatus.ACTIVE).order_by('name')
            )
        else:
            user_workspaces = sorted(
                [m.workspace for m in memberships],
                key=lambda w: w.name.lower()
            )
        request._user_workspaces = user_workspaces

    current_workspace = getattr(request, 'workspace', None)
    current_membership = getattr(request, 'membership', None)

    # Active fallback if request is outside a workspace-specific route
    active_workspace = current_workspace or (user_workspaces[0] if user_workspaces else None)
    active_membership = current_membership
    if not active_membership and active_workspace:
        active_membership = next((m for m in memberships if m.workspace_id == active_workspace.id), None)

    can_create_task = False
    if active_workspace:
        from .permissions import can_user_perform_action
        can_create_task = can_user_perform_action(
            request.user,
            active_workspace,
            'task.create',
            membership=active_membership,
        )

    storage_metrics = None
    if current_workspace:
        metrics_cache = getattr(request, '_workspace_storage_metrics', None) or {}
        if current_workspace.id in metrics_cache:
            storage_metrics = metrics_cache[current_workspace.id]
        else:
            from files.services import get_workspace_storage_metrics
            storage_metrics = get_workspace_storage_metrics(
                current_workspace,
                user=None,
                use_cache=True,
                include_shared_count=False,
            )

    return {
        'user_workspaces': user_workspaces,
        'current_workspace': current_workspace,
        'current_membership': current_membership,
        'active_workspace': active_workspace,
        'active_membership': active_membership,
        'can_create_task': can_create_task,
        'storage_metrics': storage_metrics,
    }
