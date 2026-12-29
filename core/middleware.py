import logging
import secrets
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse, Http404
from django.shortcuts import render

logger = logging.getLogger('aetherspace.errors')


class RateLimitExceeded(Exception):
    """Raised when an operation or IP exceeds configured rate limit threshold."""
    def __init__(self, message="Too Many Requests", retry_after=60):
        super().__init__(message)
        self.retry_after = retry_after


class RequestTimeoutException(Exception):
    """Raised when an external service or long-running query exceeds client timeout."""
    def __init__(self, message="Request Timed Out"):
        super().__init__(message)


class ServiceUnavailableException(Exception):
    """Raised when an essential external provider or service dependency is offline."""
    def __init__(self, message="Service Unavailable"):
        super().__init__(message)


class AetherSpaceGlobalErrorMiddleware:
    """
    Global error handling middleware for AetherSpace.
    - Standardizes AJAX / API error responses into structured JSON.
    - Handles custom application exceptions (RateLimitExceeded, RequestTimeoutException, ServiceUnavailableException).
    - Generates production-safe correlation Error IDs (ERR-500-XXXXXXXX) without leaking internals.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        # Ensure AJAX / API requests always receive JSON on error codes (>= 400)
        # instead of unstyled raw HTML snippets injected into client components.
        if response.status_code >= 400 and self.is_ajax_or_api(request):
            content_type = response.headers.get('Content-Type', '')
            if 'text/html' in content_type or not content_type or 'text/plain' in content_type:
                error_messages = {
                    400: 'Invalid Request — The request could not be processed due to invalid parameters.',
                    401: 'Authentication Required — Please sign in to continue.',
                    403: 'Access Restricted — You do not have the required permissions for this resource.',
                    404: 'Page Not Found — The requested resource does not exist or has been moved.',
                    408: 'Request Timed Out — The request took too long to complete. Please try again.',
                    429: "Too Many Requests — You've made too many requests in a short period.",
                    500: 'Internal Server Error — Something went wrong on our end.',
                    503: 'Service Unavailable — AetherSpace is temporarily unable to process your request.',
                }
                msg = error_messages.get(response.status_code, 'An error occurred while processing the request.')
                
                # Check if view provided custom error string in response body
                if response.content:
                    try:
                        raw_body = response.content.decode('utf-8').strip()
                        if raw_body and len(raw_body) < 300 and '<html' not in raw_body.lower():
                            msg = raw_body
                    except Exception:
                        pass

                json_data = {
                    'error': msg,
                    'status_code': response.status_code,
                    'path': request.path,
                }
                if response.status_code == 429 and hasattr(response, 'retry_after'):
                    json_data['retry_after'] = response.retry_after
                
                json_resp = JsonResponse(json_data, status=response.status_code)
                if response.status_code == 429:
                    json_resp['Retry-After'] = str(getattr(response, 'retry_after', 60))
                return json_resp

        # Intercept plain-text / default HttpResponseForbidden on browser requests
        # and render the designed AetherSpace 403 page while preserving the permission reason.
        if response.status_code == 403 and not self.is_ajax_or_api(request):
            content_type = response.headers.get('Content-Type', '')
            # If not already an AetherSpace rendered HTML page
            if 'text/plain' in content_type or (response.content and b'<!DOCTYPE html>' not in response.content and b'<html' not in response.content.lower()):
                plain_msg = None
                try:
                    raw_text = response.content.decode('utf-8', errors='ignore').strip()
                    if raw_text:
                        plain_msg = raw_text
                except Exception:
                    pass
                from core.views import error_403
                return error_403(request, message=plain_msg)

        return response

    def process_exception(self, request, exception):
        """Handle custom and unexpected exceptions gracefully."""
        if isinstance(exception, RateLimitExceeded):
            if self.is_ajax_or_api(request):
                resp = JsonResponse({
                    'error': "Too Many Requests — You've made too many requests in a short period. Please wait a moment and try again.",
                    'message': "Too Many Requests — You've made too many requests in a short period. Please wait a moment and try again.",
                    'status_code': 429,
                    'retry_after': exception.retry_after,
                }, status=429)
                resp['Retry-After'] = str(exception.retry_after)
                return resp
            from core.views import error_429
            return error_429(request, exception=exception)

        if isinstance(exception, RequestTimeoutException):
            if self.is_ajax_or_api(request):
                return JsonResponse({
                    'error': 'Request Timed Out — The request took too long to complete. Please try again.',
                    'message': 'Request Timed Out — The request took too long to complete. Please try again.',
                    'status_code': 408,
                }, status=408)
            from core.views import error_408
            return error_408(request, exception=exception)

        if isinstance(exception, ServiceUnavailableException):
            if self.is_ajax_or_api(request):
                return JsonResponse({
                    'error': 'Service Unavailable — AetherSpace is temporarily unable to process your request. We are working to restore service.',
                    'message': 'Service Unavailable — AetherSpace is temporarily unable to process your request. We are working to restore service.',
                    'status_code': 503,
                }, status=503)
            from core.views import error_503
            return error_503(request, exception=exception)

        if isinstance(exception, PermissionDenied):
            ex_msg = str(exception).strip()
            safe_msg = ex_msg if (ex_msg and "\n" not in ex_msg and not any(kw in ex_msg.lower() for kw in ("traceback", "file \"", "select ", "from "))) else 'Access Restricted — You do not have the required permissions.'
            if self.is_ajax_or_api(request):
                return JsonResponse({
                    'error': safe_msg,
                    'message': safe_msg,
                    'status_code': 403,
                }, status=403)
            from core.views import error_403
            return error_403(request, exception=exception, message=safe_msg)

        if isinstance(exception, Http404):
            if self.is_ajax_or_api(request):
                return JsonResponse({
                    'error': 'Page Not Found — The requested resource does not exist.',
                    'message': 'Page Not Found — The requested resource does not exist.',
                    'status_code': 404,
                }, status=404)
            from core.views import error_404
            return error_404(request, exception=exception)

        # Unhandled server exceptions
        logger.exception("Unhandled server exception on %s %s: %s",
                         request.method, request.path, exception)

        if self.is_ajax_or_api(request):
            error_id = secrets.token_hex(4).upper()
            return JsonResponse({
                'status': 'error',
                'error': 'Internal Server Error — Something went wrong on our end.',
                'message': 'Internal Server Error — Something went wrong on our end.',
                'status_code': 500,
                'error_id': f'ERR-500-{error_id}',
            }, status=500)

        if not settings.DEBUG:
            error_id = secrets.token_hex(4).upper()
            from core.views import error_500
            return error_500(request, error_id=error_id)

        return None

    @staticmethod
    def is_ajax_or_api(request):
        """Determines whether a request expects a JSON response."""
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return True
        if request.path.startswith('/api/') or '/api/' in request.path:
            return True
        accept = request.headers.get('accept', '')
        if 'application/json' in accept and 'text/html' not in accept:
            return True
        return False


class ModuleMaintenanceMiddleware:
    """
    Global Server-Side Module Maintenance Enforcement Middleware.
    Inspects requests to operational modules and blocks unauthorized access, direct URL bypasses,
    and action invocations when a module is marked UNDER MAINTENANCE or COMING SOON.
    """

    # Modules and their specific action paths that are blocked during maintenance
    MAINTENANCE_BLOCKED_SUBPATHS = {
        'meetings': [
            '/start/',
            '/join/',
            '/room/',
            '/chat-call/',
            '/api/',
        ],
    }

    # Modules where the entire URL prefix is restricted during maintenance
    STRICT_PREFIX_MODULES = {
        'chat': ('/chat/',),
        'calendars': ('/calendar/', '/calendars/'),
        'files': ('/files/',),
        'tasks': ('/tasks/',),
        'bugs': ('/bugs/',),
        'notifications': ('/notifications/',),
        'timetracking': ('/timetracking/',),
    }

    def __init__(self, get_response):
        self.get_response = get_response

    def is_enforced_module_path(self, path):
        if path.startswith('/meetings/'):
            is_blocked_action = any(sub in path for sub in self.MAINTENANCE_BLOCKED_SUBPATHS['meetings'])
            return is_blocked_action or ('/room/' in path)
        for prefixes in self.STRICT_PREFIX_MODULES.values():
            if any(path.startswith(prefix) for prefix in prefixes):
                return True
        return False

    def __call__(self, request):
        # 1. Always bypass static assets, media, favicon, and cloud healthchecks
        path = request.path
        if (path.startswith('/static/') or path.startswith('/media/') or 
            path == '/favicon.ico' or path.startswith('/healthz')):
            return self.get_response(request)

        # 2. Always bypass admin panel, django-admin, essential authentication, and account recovery routes
        if (
            path.startswith('/admin/')
            or path.startswith('/admin-panel/')
            or path.startswith('/django-admin/')
            or path.startswith('/accounts/')
            or path.startswith('/auth/')
        ):
            return self.get_response(request)

        # 3. Skip DB lookup cleanly when request path does not target an enforced module
        if not self.is_enforced_module_path(path):
            return self.get_response(request)

        # 4. Enforce live authoritative DB status (no stale process-local cache) and share on request
        from core.models import ModuleStatus
        module_statuses = ModuleStatus.get_all_statuses(request=request, use_cache=False)

        # Check Meetings Module (preserves Meet Hub overview banner while blocking live/join/room/call/API paths)
        meetings_status = module_statuses.get('meetings')
        if meetings_status and not meetings_status.is_available:
            if path.startswith('/meetings/'):
                is_blocked_action = any(sub in path for sub in self.MAINTENANCE_BLOCKED_SUBPATHS['meetings'])
                is_room_url = '/room/' in path
                if is_blocked_action or is_room_url:
                    return self.render_maintenance_response(request, meetings_status)

        # Check remaining operational modules across their URL prefixes
        for module_key, prefixes in self.STRICT_PREFIX_MODULES.items():
            mod_status = module_statuses.get(module_key)
            if mod_status and not mod_status.is_available:
                if any(path.startswith(prefix) for prefix in prefixes):
                    return self.render_maintenance_response(request, mod_status)

        return self.get_response(request)

    def render_maintenance_response(self, request, module_status):
        """Render standard 503 response in JSON or HTML matching AetherSpace design."""
        is_ajax = AetherSpaceGlobalErrorMiddleware.is_ajax_or_api(request)
        if is_ajax:
            return JsonResponse({
                'error': module_status.effective_message,
                'module': module_status.name,
                'status': module_status.status,
                'status_code': 503,
            }, status=503)

        workspace_slug = None
        parts = [p for p in request.path.strip('/').split('/') if p]
        if len(parts) >= 3 and parts[1] == 'w':
            workspace_slug = parts[2]

        return render(request, 'core/module_maintenance.html', {
            'module_status': module_status,
            'workspace_slug': workspace_slug,
        }, status=503)


class UserActivityMiddleware:
    """
    Middleware that records user activity heartbeat in cache.
    Keeps user availability status active ('available' / 'away' / etc.)
    and marks users 'offline' when no requests are received for > 5 minutes.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            hasattr(request, 'user')
            and request.user.is_authenticated
            and request.path != '/auth/api/heartbeat/'
        ):
            try:
                from core.cache_utils import record_user_activity_debounced
                record_user_activity_debounced(request.user.id, min_interval_seconds=60, ttl=360)
            except Exception:
                pass
        return self.get_response(request)


def _normalize_origin(raw_value):
    """Return a clean https://host[:port] origin string or None."""
    if not raw_value or not isinstance(raw_value, str):
        return None
    from urllib.parse import urlparse

    candidate = raw_value.strip()
    if not candidate:
        return None
    parsed = urlparse(candidate if '://' in candidate else f'https://{candidate}')
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        return None
    # Strip any userinfo/path/query/fragment and reject whitespace or semicolons
    origin = f'{parsed.scheme}://{parsed.netloc}'
    if any(ch in origin for ch in (' ', ';', '"', "'", '\r', '\n')):
        return None
    return origin


def _build_security_origins():
    """Collect trusted Jitsi and Supabase origins from Django settings."""
    jitsi_exact = ['https://meet.jit.si', 'https://8x8.vc']
    custom_jitsi = _normalize_origin(getattr(settings, 'JITSI_DOMAIN', ''))
    if custom_jitsi and custom_jitsi not in jitsi_exact:
        jitsi_exact.append(custom_jitsi)

    jitsi_csp = list(jitsi_exact) + ['https://*.8x8.vc']

    supabase_csp = ['https://*.supabase.co']
    custom_supabase = _normalize_origin(getattr(settings, 'SUPABASE_URL', ''))
    if custom_supabase and custom_supabase not in supabase_csp:
        supabase_csp.append(custom_supabase)

    return jitsi_exact, jitsi_csp, supabase_csp


class SecurityHeadersMiddleware:
    """
    Applies baseline defensive HTTP response headers (PROD-CHAT-SEC-01):
    - Permissions-Policy preserving Jitsi camera/microphone/display-capture/fullscreen/autoplay.
    - Content-Security-Policy-Report-Only (Report-Only first; does not block existing features).
    - X-Robots-Tag: noindex, nofollow on authentication routes and HTTP error responses
      so search engines can crawl the directive without relying on robots.txt blocking.
    """

    NOINDEX_PREFIXES = ('/auth/', '/accounts/')
    NOINDEX_STATUS_CODES = frozenset({400, 401, 403, 404, 408, 429, 500, 503})

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        jitsi_exact, jitsi_csp, supabase_csp = _build_security_origins()

        if 'Permissions-Policy' not in response:
            jitsi_pp = ' '.join(f'"{origin}"' for origin in jitsi_exact)
            allow_media = f'(self {jitsi_pp})'
            response['Permissions-Policy'] = ', '.join([
                f'camera={allow_media}',
                f'microphone={allow_media}',
                f'display-capture={allow_media}',
                f'fullscreen={allow_media}',
                f'autoplay={allow_media}',
                'geolocation=()',
                'payment=()',
                'usb=()',
                'browsing-topics=()',
            ])

        if 'Content-Security-Policy-Report-Only' not in response:
            jitsi_src = ' '.join(jitsi_csp)
            supabase_src = ' '.join(supabase_csp)
            response['Content-Security-Policy-Report-Only'] = '; '.join([
                "default-src 'self'",
                f"script-src 'self' 'unsafe-inline' 'unsafe-eval' https://cdn.jsdelivr.net {jitsi_src}",
                "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdn.jsdelivr.net",
                "font-src 'self' data: https://fonts.gstatic.com https://cdn.jsdelivr.net",
                f"img-src 'self' data: blob: https: {supabase_src}",
                f"media-src 'self' blob: https: {supabase_src}",
                f"connect-src 'self' ws: wss: https://cdn.jsdelivr.net {jitsi_src} {supabase_src}",
                f"frame-src 'self' {jitsi_src}",
                "frame-ancestors 'none'",
                "base-uri 'self'",
                "form-action 'self'",
                "object-src 'none'",
            ])

        path = request.path or ''
        if (
            any(path.startswith(prefix) for prefix in self.NOINDEX_PREFIXES)
            or response.status_code in self.NOINDEX_STATUS_CODES
        ):
            if 'X-Robots-Tag' not in response:
                response['X-Robots-Tag'] = 'noindex, nofollow'

        return response



