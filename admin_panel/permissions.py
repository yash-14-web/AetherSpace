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

        # Check platform admin authority: role == ADMIN or superuser
        is_platform_admin = (
            getattr(request.user, 'is_admin_role', False) or
            getattr(request.user, 'role', '') == 'ADMIN' or
            request.user.is_superuser
        )

        if not is_platform_admin:
            raise PermissionDenied(
                "Access Restricted — Platform Administrator privileges are required to access the Admin Panel."
            )

        return view_func(request, *args, **kwargs)

    return _wrapped_view
