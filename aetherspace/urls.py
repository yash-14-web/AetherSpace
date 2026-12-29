"""
AetherSpace URL Configuration
"""
from django.contrib import admin
from django.urls import path, include

from django.views.generic import RedirectView
from admin_panel import views as admin_panel_views

urlpatterns = [
    path('django-admin/', admin.site.urls),
    path('admin-panel/', include('admin_panel.urls')),
    path('admin/requests/<uuid:request_id>/decision/', admin_panel_views.decide_workspace_request),
    path('admin/', RedirectView.as_view(url='/admin-panel/', permanent=False)),
    path('admin/<path:subpath>', RedirectView.as_view(url='/admin-panel/%(subpath)s', permanent=False)),
    path('auth/', include('accounts.urls')),
    path('accounts/<path:subpath>', RedirectView.as_view(url='/auth/%(subpath)s', permanent=False)),
    path('workspaces/', include('workspaces.urls')),
    path('tasks/', include('tasks.urls')),
    path('bugs/', include('bugs.urls')),
    path('chat/', include('chat.urls')),
    path('meetings/', include('meetings.urls')),
    path('calendar/', include('calendars.urls')),
    path('calendars/<path:subpath>', RedirectView.as_view(url='/calendar/%(subpath)s', permanent=False)),
    path('calendars/', RedirectView.as_view(url='/calendar/', permanent=False)),
    path('files/', include('files.urls')),
    path('notifications/', include('notifications.urls')),
    path('settings/', include('user_settings.urls')),
    path('timetracking/', include('timetracking.urls')),
    path('dashboard/', RedirectView.as_view(url='/workspaces/dashboard/', permanent=False)),
    path('', include('core.urls')),
]

import posixpath
from urllib.parse import unquote

from django.conf import settings
from django.http import HttpResponseForbidden
from django.views.static import serve
from django.urls import re_path

_BLOCKED_PRIVATE_MEDIA_PREFIXES = ('chat', 'workspaces', 'evidence')


def _block_private_chat_media(request, path=''):
    """Block direct unauthenticated/unscoped access to legacy /media/chat/ files even in DEBUG mode."""
    return HttpResponseForbidden("Direct access to private chat attachments is forbidden.")


def _block_private_workspace_media(request, path=''):
    """Block direct unauthenticated/unscoped access to private /media/workspaces/ files even in DEBUG mode."""
    return HttpResponseForbidden("Direct access to private workspace files is forbidden.")


def _block_private_evidence_media(request, path=''):
    """Block direct unauthenticated/unscoped access to access-request evidence under /media/evidence/ even in DEBUG mode."""
    return HttpResponseForbidden("Direct access to access request evidence is forbidden.")


def _serve_public_media(request, path=''):
    """
    Serve public media assets only after normalizing repeated slashes, dot-segments,
    backslashes, and percent-encoded separators so private prefixes ('chat', 'workspaces',
    'evidence') cannot be accessed via path-normalization bypasses (e.g. /media//evidence/...).
    """
    raw = path or ''
    decoded_once = unquote(raw)
    decoded_twice = unquote(decoded_once)
    for candidate in (raw, decoded_once, decoded_twice):
        normalized = posixpath.normpath('/' + candidate.replace('\\', '/')).lstrip('/')
        top_segment = normalized.split('/', 1)[0].lower() if normalized else ''
        if top_segment in _BLOCKED_PRIVATE_MEDIA_PREFIXES:
            return HttpResponseForbidden(f"Direct access to private {top_segment} files is forbidden.")
    return serve(request, path, document_root=settings.MEDIA_ROOT)


urlpatterns += [
    re_path(r'^media/chat/(?P<path>.*)$', _block_private_chat_media),
    re_path(r'^media/workspaces/(?P<path>.*)$', _block_private_workspace_media),
    re_path(r'^media/evidence/(?P<path>.*)$', _block_private_evidence_media),
    re_path(r'^media/(?P<path>.*)$', _serve_public_media),
]

# Custom Error Handlers per docs/08_ERROR_HANDLERS.md
handler400 = 'core.views.error_400'
handler403 = 'core.views.error_403'
handler404 = 'core.views.error_404'
handler500 = 'core.views.error_500'

