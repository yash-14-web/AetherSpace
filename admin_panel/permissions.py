import ipaddress
from functools import wraps
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.urls import reverse
from core.utils import redirect_to_login_with_next
from core.cache_utils import get_client_ip as _trusted_get_client_ip


def get_client_ip(request):
    """
    Extract client IP address using the centralized proxy-aware helper.
    Trusts X-Forwarded-For only when USE_X_FORWARDED_HOST is explicitly enabled,
    and normalizes invalid/missing values to None for GenericIPAddressField safety.
    """
    raw_ip = _trusted_get_client_ip(request)
    if not raw_ip or raw_ip == 'unknown':
        return None
    try:
        return str(ipaddress.ip_address(raw_ip.strip()))
    except ValueError:
        return None


def is_platform_admin(user):
    """
    Centralized predicate returning True iff `user` is an active, authenticated
    Platform Administrator (role == ADMIN or superuser).
    Reused by `platform_admin_required` and actionable Admin Panel notifications/emails.
    """
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if not getattr(user, 'is_active', False):
        return False
    return bool(
        getattr(user, 'is_admin_role', False)
        or getattr(user, 'role', '') == 'ADMIN'
        or getattr(user, 'is_superuser', False)
    )


def platform_admin_required(view_func):
    """
    Decorator for views that require Platform Administrator authority.
    - If user is not authenticated: redirects to login.
    - If user is authenticated but not a platform administrator (Managers / Contributors):
      raises PermissionDenied (HTTP 403 Forbidden).
    - Never relies solely on UI element visibility.
    """
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login_with_next(request)

        if not is_platform_admin(request.user):
            raise PermissionDenied(
                "Access Restricted — Platform Administrator privileges are required to access the Admin Panel."
            )

        return view_func(request, *args, **kwargs)

    return _wrapped_view
