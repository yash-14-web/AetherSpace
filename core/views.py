from datetime import timedelta
import os
import re
from pathlib import Path
from urllib.parse import urlsplit
from django.conf import settings
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseForbidden, HttpResponseNotFound, HttpResponseServerError, Http404, JsonResponse, StreamingHttpResponse
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from admin_panel.permissions import get_client_ip
from core.docs_engine import (
    PUBLIC_DOC_SLUG_ALIASES,
    INTERNAL_DOC_PATH_ALIASES,
    get_public_docs,
    get_public_doc_by_slug,
    get_internal_docs,
    get_internal_doc_by_path,
)
from core.forms import RequesterReplyForm, SupportRequestForm
from core.models import (
    SupportActivity,
    SupportCategory,
    SupportRequest,
    SupportResponse,
    SupportStatus,
    generate_unique_support_code,
)
from core.utils import redirect_to_login_with_next
from notifications.email_service import (
    send_support_admin_alert_email,
    send_support_confirmation_email,
)

from workspaces.models import (
    Workspace, WorkspaceMembership, MembershipStatus,
    GlobalAccessRequest, AccessRequestAction, AccessRequestUrgency, AccessRequestStatus,
)
from tasks.models import Task
from bugs.models import Bug
from files.models import StoredFile
from accounts.models import User, ApprovalStatus


def _get_local_demo_video_path():
    """Return the fixed local web-optimized demo MP4 path inside MEDIA_ROOT/marketing if present."""
    filename = getattr(settings, 'PRODUCT_DEMO_LOCAL_FILENAME', 'AetherSpace_Official_Product_Launch_V2_Web_1080p.mp4')
    candidate = Path(settings.MEDIA_ROOT) / 'marketing' / filename
    return candidate if candidate.is_file() else None


def _is_safe_demo_media_url(raw_url):
    """Validate that a configured demo media URL is a clean http(s) URL or local relative path."""
    val = str(raw_url or '').strip()
    if not val or val.startswith(('//', '/\\')) or '\\' in val:
        return False
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in val):
        return False
    if any(ch in val for ch in ('<', '>', '"', "'", '`')):
        return False
    parsed = urlsplit(val)
    if parsed.scheme:
        return parsed.scheme in ('https', 'http') and bool(parsed.netloc)
    return val.startswith('/') and not parsed.netloc


def get_product_demo_context():
    """Resolve centralized launch video and poster URLs without blocking initial page load."""
    from django.templatetags.static import static

    configured_video = getattr(settings, 'PRODUCT_DEMO_VIDEO_URL', '').strip()
    video_url = ''
    if _is_safe_demo_media_url(configured_video):
        video_url = configured_video
    elif _get_local_demo_video_path() is not None:
        video_url = reverse('core:product_demo_stream')

    configured_poster = getattr(settings, 'PRODUCT_DEMO_POSTER_URL', '').strip()
    poster_url = configured_poster if _is_safe_demo_media_url(configured_poster) else static('images/product-launch-v2-poster.jpg')

    return {
        'product_demo_video_url': video_url,
        'product_demo_poster_url': poster_url,
        'product_demo_duration': '02:40',
    }


def product_demo_stream_view(request):
    """Stream the web-optimized launch video locally with HTTP Range (206) support."""
    video_path = _get_local_demo_video_path()
    if video_path is None:
        raise Http404("Local product demo video is not configured.")

    file_size = os.path.getsize(video_path)
    range_header = request.META.get('HTTP_RANGE', '').strip()
    content_type = 'video/mp4'

    start = 0
    end = file_size - 1
    status_code = 200

    if range_header:
        match = re.match(r'^bytes=(\d*)-(\d*)$', range_header)
        if not match or (not match.group(1) and not match.group(2)):
            resp = HttpResponse(status=416)
            resp['Content-Range'] = f'bytes */{file_size}'
            return resp

        if match.group(1) and match.group(2):
            start = int(match.group(1))
            end = min(int(match.group(2)), file_size - 1)
        elif match.group(1):
            start = int(match.group(1))
            end = file_size - 1
        else:
            suffix = int(match.group(2))
            if suffix <= 0:
                resp = HttpResponse(status=416)
                resp['Content-Range'] = f'bytes */{file_size}'
                return resp
            start = max(0, file_size - suffix)
            end = file_size - 1

        if start > end or start >= file_size:
            resp = HttpResponse(status=416)
            resp['Content-Range'] = f'bytes */{file_size}'
            return resp
        status_code = 206

    length = (end - start) + 1
    chunk_size = 65536

    def _file_iterator(path, offset, remaining):
        with open(path, 'rb') as fp:
            fp.seek(offset)
            while remaining > 0:
                data = fp.read(min(chunk_size, remaining))
                if not data:
                    break
                remaining -= len(data)
                yield data

    response = StreamingHttpResponse(
        _file_iterator(video_path, start, length),
        status=status_code,
        content_type=content_type,
    )
    response['Content-Length'] = str(length)
    response['Accept-Ranges'] = 'bytes'
    response['Cache-Control'] = 'public, max-age=3600'
    if status_code == 206:
        response['Content-Range'] = f'bytes {start}-{end}/{file_size}'
    return response


def landing(request):
    """Public landing page introducing AetherSpace."""
    if request.user.is_authenticated:
        if getattr(request.user, 'approval_status', None) == 'PENDING':
            return redirect('accounts:pending_approval')
        return redirect('workspaces:dashboard')
    return render(request, 'core/landing.html', {
        'title': 'AetherSpace — Next-Gen Agile Collaboration Platform',
        **get_product_demo_context(),
    })


def about_view(request):
    """Public About page providing a comprehensive guide to AetherSpace."""
    return render(request, 'core/about.html', {
        'title': 'About AetherSpace — High-Performance Team Collaboration',
    })


def privacy_view(request):
    """Public Privacy Policy page (/privacy/)."""
    return render(request, 'core/privacy.html', {
        'title': 'Privacy Policy — AetherSpace',
    })


def terms_view(request):
    """Public Terms of Service & MIT License page (/terms/)."""
    return render(request, 'core/terms.html', {
        'title': 'Terms of Service — AetherSpace',
    })


def _resolve_initial_support_category(raw_category):
    if not raw_category:
        return ''
    clean = raw_category.strip()
    valid_keys = {c[0] for c in SupportCategory.choices}
    if clean in valid_keys:
        return clean
    label_to_key = {str(label).lower(): key for key, label in SupportCategory.choices}
    return label_to_key.get(clean.lower(), '')


def contact_view(request):
    """
    Public & authenticated Native Contact & Support portal (/contact/).
    Enforces rate limiting, honeypot spam protection, duplicate throttling,
    collision-safe SUP-#### generation, and non-blocking centralized email dispatch.
    """
    submitted_ticket = request.session.pop('last_support_ticket', None)
    is_authed = request.user.is_authenticated

    initial_data = {}
    if is_authed:
        initial_data = {
            'full_name': request.user.full_name or request.user.username or request.user.email,
            'email': request.user.email,
            'contributor_id': getattr(request.user, 'contributor_id', '') or '',
        }
    req_cat = _resolve_initial_support_category(request.GET.get('category', ''))
    if req_cat:
        initial_data['category'] = req_cat

    http_status = 200
    if request.method == 'POST':
        post_data = request.POST.copy()
        if is_authed:
            post_data['full_name'] = (request.user.full_name or post_data.get('full_name') or request.user.email).strip()
            post_data['email'] = request.user.email
            post_data['contributor_id'] = getattr(request.user, 'contributor_id', '') or ''

        form = SupportRequestForm(post_data, user=request.user)
        if form.is_valid():
            client_ip = get_client_ip(request)
            now = timezone.now()
            window_15m = now - timedelta(minutes=15)
            window_5m = now - timedelta(minutes=5)
            sub_email = form.cleaned_data['email']
            sub_subject = form.cleaned_data['subject']

            ip_count = SupportRequest.objects.filter(submitted_ip=client_ip, created_at__gte=window_15m).count()
            email_count = SupportRequest.objects.filter(email__iexact=sub_email, created_at__gte=window_15m).count()
            dup_exists = SupportRequest.objects.filter(
                email__iexact=sub_email,
                subject__iexact=sub_subject,
                created_at__gte=window_5m,
            ).exists()

            if ip_count >= 5 or email_count >= 4:
                form.add_error(
                    None,
                    "Too many support requests submitted recently. Please wait a few minutes before submitting again.",
                )
                http_status = 429
            elif dup_exists:
                form.add_error(
                    None,
                    "A support request with this subject was already submitted recently. Please wait before resending.",
                )
                http_status = 400
            else:
                ticket = None
                for _attempt in range(5):
                    try:
                        with transaction.atomic():
                            ticket = form.save(commit=False)
                            ticket.ticket_code = generate_unique_support_code()
                            ticket.submitted_ip = client_ip
                            if is_authed:
                                ticket.requester = request.user
                            ticket.save()
                            ws_note = f" [{ticket.workspace.name}]" if ticket.workspace_id else ""
                            SupportActivity.objects.create(
                                support_request=ticket,
                                actor=request.user if is_authed else None,
                                action=f"Support request {ticket.ticket_code} submitted via /contact/{ws_note}",
                            )
                        break
                    except IntegrityError:
                        ticket = None
                        continue

                if ticket is None:
                    form.add_error(None, "Unable to allocate a support ticket ID right now. Please try again.")
                    http_status = 500
                else:
                    # Centralized email notifications must never lose an accepted support request
                    try:
                        send_support_confirmation_email(ticket)
                    except Exception:
                        pass
                    try:
                        send_support_admin_alert_email(ticket)
                    except Exception:
                        pass

                    request.session['last_support_ticket'] = {
                        'ticket_code': ticket.ticket_code,
                        'category': ticket.get_category_display(),
                        'subject': ticket.subject,
                        'workspace_name': ticket.workspace.name if ticket.workspace else '',
                        'is_authenticated': is_authed,
                    }
                    return redirect('core:contact')
        else:
            http_status = 400
    else:
        form = SupportRequestForm(initial=initial_data, user=request.user)
        req_ws_slug = request.GET.get('workspace', '').strip()
        if is_authed and req_ws_slug and 'workspace' in form.fields:
            matched_ws = form.fields['workspace'].queryset.filter(slug=req_ws_slug).first()
            if matched_ws:
                form.initial['workspace'] = matched_ws.pk

    return render(request, 'core/contact.html', {
        'title': 'Contact & Support — AetherSpace',
        'form': form,
        'submitted_ticket': submitted_ticket,
        'is_authed': is_authed,
    }, status=http_status)


@login_required
def my_support_requests_view(request):
    """
    Authenticated requester portal (/support/my-requests/).
    Strictly isolated to requests submitted by request.user; excludes Admin-only notes & priority.
    Supports posting requester follow-up replies directly inside open/resolved threads.
    """
    q = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()
    active_workspace_slug = request.GET.get('ws', '').strip()
    selected_code = (request.GET.get('ticket') or request.POST.get('ticket_code') or '').strip().upper()

    reply_form = None
    if request.method == 'POST':
        reply_form = RequesterReplyForm(request.POST)
        if reply_form.is_valid():
            target_code = reply_form.cleaned_data['ticket_code']
            ticket = get_object_or_404(
                SupportRequest.objects.select_related('workspace'),
                ticket_code=target_code,
                requester=request.user,
            )
            if ticket.status == SupportStatus.CLOSED:
                reply_form.add_error(
                    None,
                    "Closed requests cannot accept new replies. Please submit a new support request referencing this ID.",
                )
            else:
                reopened = ticket.status == SupportStatus.RESOLVED
                msg_text = reply_form.cleaned_data['message']
                author_name = request.user.full_name or request.user.username or request.user.email
                if getattr(request.user, 'contributor_id', ''):
                    author_name = f"{author_name} ({request.user.contributor_id})"

                with transaction.atomic():
                    resp_obj = SupportResponse.objects.create(
                        support_request=ticket,
                        author=request.user,
                        author_label=author_name,
                        message=msg_text,
                    )
                    if reopened:
                        ticket.status = SupportStatus.OPEN
                        ticket.save(update_fields=['status', 'updated_at'])
                        SupportActivity.objects.create(
                            support_request=ticket,
                            actor=request.user,
                            action="Requester posted a follow-up reply (ticket reopened to Open)",
                        )
                    else:
                        SupportActivity.objects.create(
                            support_request=ticket,
                            actor=request.user,
                            action="Requester posted a follow-up reply",
                        )

                try:
                    send_support_admin_alert_email(ticket, followup_message=resp_obj.message)
                except Exception:
                    pass

                messages.success(request, f"Follow-up reply posted on {ticket.ticket_code}.")
                return redirect(f"{reverse('core:my_support_requests')}?ticket={ticket.ticket_code}")

    base_qs = SupportRequest.objects.filter(
        requester=request.user,
    ).select_related('workspace').prefetch_related('responses').order_by('-created_at')

    filtered_qs = base_qs
    if status_filter and status_filter in dict(SupportStatus.choices):
        filtered_qs = filtered_qs.filter(status=status_filter)
    if q:
        filtered_qs = filtered_qs.filter(
            Q(ticket_code__icontains=q) |
            Q(subject__icontains=q) |
            Q(description__icontains=q)
        )

    paginator = Paginator(filtered_qs, 12)
    page_obj = paginator.get_page(request.GET.get('page'))

    selected_ticket = None
    if selected_code:
        selected_ticket = base_qs.filter(ticket_code=selected_code).first()
    if selected_ticket is None and page_obj.object_list:
        selected_ticket = page_obj.object_list[0]

    if reply_form is None and selected_ticket:
        reply_form = RequesterReplyForm(initial={'ticket_code': selected_ticket.ticket_code})

    return render(request, 'core/my_support_requests.html', {
        'title': 'My Support Requests — AetherSpace',
        'page_obj': page_obj,
        'selected_ticket': selected_ticket,
        'reply_form': reply_form,
        'status_choices': SupportStatus.choices,
        'status_filter': status_filter,
        'active_workspace_slug': active_workspace_slug,
        'query': q,
        'total_count': base_qs.count(),
    })


def _group_docs_by_category(docs):
    grouped = {}
    for doc in docs:
        grouped.setdefault(doc.category, []).append(doc)
    return list(grouped.items())


def docs_index_view(request):
    """Public User Documentation Hub auto-rendered from `docs_public/*.md`."""
    query = request.GET.get('q', '').strip()
    all_docs = get_public_docs()
    matching_docs = get_public_docs(query=query) if query else all_docs
    pending_internal_req = None
    if request.user.is_authenticated and not getattr(request.user, 'has_internal_docs_access', False):
        pending_internal_req = GlobalAccessRequest.objects.filter(
            user=request.user,
            action=AccessRequestAction.DOCS_INTERNAL,
            status=AccessRequestStatus.PENDING,
        ).first()
    return render(request, 'core/docs/index.html', {
        'title': 'Documentation — AetherSpace User & Team Guides',
        'query': query,
        'docs': matching_docs,
        'all_docs': all_docs,
        'grouped_docs': _group_docs_by_category(matching_docs),
        'total_guides': len(all_docs),
        'pending_internal_req': pending_internal_req,
    })


def docs_detail_view(request, slug):
    """Individual public documentation guide page auto-rendered from Markdown."""
    canonical_slug = PUBLIC_DOC_SLUG_ALIASES.get(slug)
    if canonical_slug and canonical_slug != slug:
        return redirect('core:docs_detail', slug=canonical_slug, permanent=True)

    doc, prev_doc, next_doc, all_docs = get_public_doc_by_slug(slug)
    if doc is None:
        raise Http404("Documentation guide not found.")
    related_docs = [
        item for item in all_docs
        if item.category == doc.category and item.slug != doc.slug
    ][:3]
    return render(request, 'core/docs/detail.html', {
        'title': f"{doc.title} — AetherSpace Docs",
        'doc': doc,
        'prev_doc': prev_doc,
        'next_doc': next_doc,
        'related_docs': related_docs,
        'all_docs': all_docs,
        'grouped_docs': _group_docs_by_category(all_docs),
    })


def _render_internal_docs_access_required(request, status_code=403):
    """Render access-gate page where unauthorized users can raise an Internal Docs request."""
    pending_request = GlobalAccessRequest.objects.filter(
        user=request.user,
        action=AccessRequestAction.DOCS_INTERNAL,
        status=AccessRequestStatus.PENDING,
    ).order_by('-created_at').first()

    latest_request = pending_request or GlobalAccessRequest.objects.filter(
        user=request.user,
        action=AccessRequestAction.DOCS_INTERNAL,
    ).order_by('-created_at').first()

    return render(request, 'core/internal_docs/access_required.html', {
        'title': 'Internal Documentation Access Required — AetherSpace',
        'pending_request': pending_request,
        'latest_request': latest_request,
    }, status=status_code)


def internal_docs_index_view(request):
    """Standalone Internal Engineering Docs portal gated by per-user Admin permission."""
    if not request.user.is_authenticated:
        return redirect_to_login_with_next(request)
    if not getattr(request.user, 'has_internal_docs_access', False):
        return _render_internal_docs_access_required(request, status_code=403)

    query = request.GET.get('q', '').strip()
    all_docs = get_internal_docs()
    filtered_docs = get_internal_docs(query=query) if query else all_docs
    return render(request, 'core/internal_docs/index.html', {
        'title': 'Internal Engineering Docs — AetherSpace',
        'query': query,
        'docs': filtered_docs,
        'all_docs': all_docs,
        'grouped_docs': _group_docs_by_category(filtered_docs),
        'total_docs': len(all_docs),
    })


def internal_docs_detail_view(request, doc_path):
    """Standalone HTML viewer rendering internal `docs/**/*.md` files for authorized users."""
    if not request.user.is_authenticated:
        return redirect_to_login_with_next(request)
    if not getattr(request.user, 'has_internal_docs_access', False):
        return _render_internal_docs_access_required(request, status_code=403)

    normalized_path = (doc_path or '').lstrip('/')
    canonical_internal = INTERNAL_DOC_PATH_ALIASES.get(normalized_path)
    if canonical_internal and canonical_internal != normalized_path:
        return redirect('core:internal_docs_detail', doc_path=canonical_internal, permanent=True)

    doc = get_internal_doc_by_path(doc_path)
    if doc is None:
        raise Http404("Internal engineering document not found.")

    all_docs = get_internal_docs()
    prev_doc = None
    next_doc = None
    for idx, item in enumerate(all_docs):
        if item.rel_path == doc.rel_path:
            prev_doc = all_docs[idx - 1] if idx > 0 else None
            next_doc = all_docs[idx + 1] if idx + 1 < len(all_docs) else None
            break

    return render(request, 'core/internal_docs/detail.html', {
        'title': f"{doc.title} — Internal Docs",
        'doc': doc,
        'prev_doc': prev_doc,
        'next_doc': next_doc,
        'all_docs': all_docs,
        'grouped_docs': _group_docs_by_category(all_docs),
    })


@login_required
def request_internal_docs_access_view(request):
    """Allow an approved AetherSpace user to raise a request for Internal Engineering Docs access."""
    from django.contrib import messages
    from accounts.models import UserRole

    if getattr(request.user, 'has_internal_docs_access', False):
        return redirect('core:internal_docs')

    if request.method == 'POST':
        existing_pending = GlobalAccessRequest.objects.filter(
            user=request.user,
            action=AccessRequestAction.DOCS_INTERNAL,
            status=AccessRequestStatus.PENDING,
        ).first()
        if existing_pending:
            messages.info(request, "You already have a pending Internal Engineering Docs request awaiting Admin review.")
            return redirect('core:request_internal_docs')

        reason = request.POST.get('reason', '').strip()
        urgency = request.POST.get('urgency', AccessRequestUrgency.NORMAL).strip().upper()
        if urgency not in AccessRequestUrgency.values:
            urgency = AccessRequestUrgency.NORMAL

        if len(reason) < 5:
            messages.error(request, "Please provide a brief reason (at least 5 characters) explaining why you need Internal Engineering Docs access.")
            return _render_internal_docs_access_required(request, status_code=400)

        access_req = GlobalAccessRequest.objects.create(
            user=request.user,
            workspace=None,
            action=AccessRequestAction.DOCS_INTERNAL,
            target_resource_id='/internal-docs/',
            reason=reason,
            urgency=urgency,
            status=AccessRequestStatus.PENDING,
        )

        try:
            from admin_panel.services import AuditLogService
            from admin_panel.permissions import get_client_ip
            AuditLogService.log(
                action='INTERNAL_DOCS_ACCESS_REQUESTED',
                actor=request.user,
                target_type='GlobalAccessRequest',
                target_id=str(access_req.id),
                target_repr=f"{request.user.email} -> docs.internal",
                ip_address=get_client_ip(request),
                metadata={'urgency': urgency},
            )
        except Exception:
            pass

        try:
            from notifications.models import Notification, NotificationCategory, NotificationType
            admins = User.objects.filter(role=UserRole.ADMIN, is_active=True)
            for admin_user in admins:
                Notification.objects.create(
                    recipient=admin_user,
                    actor=request.user,
                    category=NotificationCategory.SYSTEM,
                    notification_type=NotificationType.GENERAL,
                    title="Internal Docs Access Requested",
                    body=f"{request.user.full_name or request.user.email} ({request.user.contributor_id}) requested access to Internal Engineering Docs. Review in Admin Panel -> Access Requests.",
                )
        except Exception:
            pass

        messages.success(request, "Your request for Internal Engineering Docs access has been submitted to Platform Administrators.")
        return redirect('core:request_internal_docs')

    return _render_internal_docs_access_required(request, status_code=200)


@login_required
def calendar_view(request):
    """Calendar & Agenda navigation destination - redirects to active workspace calendar."""
    return redirect('calendars:calendar_router')



@login_required
def files_view(request):
    """Files & Workspace Storage navigation destination - redirects to active workspace files."""
    return redirect('files:files_router')


@login_required
def meetings_view(request):
    """Meet Hub navigation destination - redirects to workspace meet hub."""
    return redirect('meetings:meet_router')


@login_required
def chat_view(request):
    """Team Chat navigation destination - redirects to active workspace chat."""
    return redirect('chat:chat_router')


@login_required
def time_tracking_view(request):
    """Time Tracking navigation destination - redirects to active workspace timesheet."""
    return redirect('timetracking:router')


@login_required
def notifications_view(request):
    """Notification Center navigation destination - redirects to active workspace notifications."""
    return redirect('notifications:notifications_router')


@login_required
def profile_view(request):
    """User Profile & Account settings - redirects to accounts profile."""
    return redirect('accounts:profile')


import secrets


def error_400(request, exception=None):
    """400 Bad Request error page."""
    return render(request, 'errors/400.html', {
        'status_code': 400,
        'title': 'Bad Request',
        'headline': 'Invalid Request',
        'message': 'The request could not be processed due to invalid parameters.',
    }, status=400)


def error_401(request, exception=None):
    """401 Unauthorized / Authentication Required error page."""
    return render(request, 'errors/401.html', {
        'status_code': 401,
        'title': 'Authentication Required',
        'headline': 'Authentication Required',
        'message': 'Please sign in to continue.',
    }, status=401)


def error_403(request, exception=None, message=None):
    """
    403 Forbidden / Access Restricted error page with Request Access workflow.
    Request Access button only renders when a legitimate, existing workspace is identified
    and the requesting user is authenticated but not yet a member.
    Preserves specific permission failure reasons (e.g. workspace creation restriction).
    """
    if not message and exception:
        raw_msg = str(exception).strip()
        if raw_msg and "\n" not in raw_msg and not any(kw in raw_msg.lower() for kw in ("traceback", "file \"", "line ", "syntaxerror", "operationalerror", "select ", "from ")):
            message = raw_msg
    if not message:
        message = "You do not have the required permissions to view this workspace or resource."

    ws = getattr(request, 'workspace', None)
    if not ws and request.path:
        parts = [p for p in request.path.strip('/').split('/') if p]
        if len(parts) >= 2 and parts[0] == 'workspaces':
            candidate_slug = parts[1]
            if candidate_slug not in ('dashboard', 'create', 'search', 'invitations'):
                ws = Workspace.objects.filter(slug=candidate_slug).first()

    show_request_access = False
    if ws and request.user.is_authenticated:
        # Show request access only if user is NOT an active member
        is_member = ws.memberships.filter(user=request.user, status=MembershipStatus.ACTIVE).exists()
        if not is_member:
            show_request_access = True

    return render(request, 'errors/403.html', {
        'status_code': 403,
        'title': 'Permission Denied',
        'headline': 'Access Restricted',
        'message': message,
        'show_request_access': show_request_access,
        'workspace': ws,
    }, status=403)


def error_404(request, exception=None):
    """404 Not Found error page."""
    return render(request, 'errors/404.html', {
        'status_code': 404,
        'title': 'Page Not Found',
        'headline': 'Page Not Found',
        'message': 'The task, bug, or workspace you are looking for does not exist or has been moved.',
    }, status=404)


def error_408(request, exception=None):
    """408 Request Timeout error page."""
    return render(request, 'errors/408.html', {
        'status_code': 408,
        'title': 'Request Timed Out',
        'headline': 'Request Timed Out',
        'message': 'The request took too long to complete. Please try again.',
    }, status=408)


def error_429(request, exception=None):
    """429 Too Many Requests rate-limit error page."""
    response = render(request, 'errors/429.html', {
        'status_code': 429,
        'title': 'Too Many Requests',
        'headline': 'Too Many Requests',
        'message': "You've made too many requests in a short period. Please wait a moment and try again.",
        'retry_after': getattr(exception, 'retry_after', 60),
    }, status=429)
    response['Retry-After'] = str(getattr(exception, 'retry_after', 60))
    return response


def error_500(request, error_id=None):
    """
    500 Internal Server Error page.
    Generates a secure correlation Error ID and guarantees zero leakage of stack traces or credentials.
    """
    if not error_id:
        error_id = secrets.token_hex(4).upper()
    return render(request, 'errors/500.html', {
        'status_code': 500,
        'title': 'Internal Server Error',
        'headline': 'Something Went Wrong',
        'message': 'Something went wrong on our end. Our engineering team has been notified.',
        'error_id': error_id,
    }, status=500)


def error_503(request, exception=None):
    """503 Service Unavailable error page."""
    return render(request, 'errors/503.html', {
        'status_code': 503,
        'title': 'Service Unavailable',
        'headline': 'Service Temporarily Unavailable',
        'message': 'AetherSpace is temporarily unable to process your request. We are working to restore service.',
    }, status=503)


def error_network(request):
    """Network connection failure preview and recovery destination."""
    return render(request, 'errors/network_error.html', {
        'title': 'Connection Lost — AetherSpace',
    }, status=503)


def errors_showcase_view(request):
    """
    Comprehensive Showcase Page auditing all full-page error states,
    component-level error states, file/calendar errors, and network telemetry.
    Matches AetherSpace_Designs/a_high_resolution_dark_ui_graphic_design_showcase.png
    """
    return render(request, 'errors/errors_showcase.html', {
        'title': 'Error & Empty States Showcase — AetherSpace',
    })


@login_required
def global_search_api(request):
    """
    Global omnibar search endpoint.
    Searches tasks by 6-digit ID (#619347), bugs by code (B-882316), files, and workspaces.
    Respects strict workspace isolation and RBAC.
    """
    q = request.GET.get('q', '').strip()
    if not q:
        return JsonResponse({'status': 'ok', 'results': []})

    # Workspaces visible to user
    if getattr(request.user, 'is_admin_role', False) or request.user.is_superuser:
        workspaces_qs = Workspace.objects.all()
    else:
        workspaces_qs = Workspace.objects.filter(
            memberships__user=request.user,
            memberships__status=MembershipStatus.ACTIVE
        )

    ws_ids = list(workspaces_qs.values_list('id', flat=True))
    results = []

    # 1. Search Tasks by 6-digit task_code (#619347 / 619347) or title
    clean_task_code = q.lstrip('#').replace('T-', '').replace('t-', '').strip()
    task_filter = Q(workspace_id__in=ws_ids)
    if clean_task_code and clean_task_code.isdigit():
        task_filter &= (Q(task_code__icontains=clean_task_code) | Q(title__icontains=q))
    else:
        task_filter &= (Q(task_code__icontains=q) | Q(title__icontains=q))

    tasks = Task.objects.filter(task_filter).select_related('workspace')[:8]
    for t in tasks:
        results.append({
            'type': 'task',
            'id': str(t.id),
            'code': f"#{t.task_code}",
            'title': t.title,
            'workspace': t.workspace.name,
            'status': t.get_status_display(),
            'priority': t.get_priority_display(),
            'url': reverse('tasks:task_detail', kwargs={'slug': t.workspace.slug, 'task_code': t.task_code}),
            'icon': 'task',
        })

    # 2. Search Bugs by bug_code (B-882316 / 882316) or title
    clean_bug = q.upper().replace('B-', '').strip()
    bug_filter = Q(workspace_id__in=ws_ids)
    if clean_bug and clean_bug.isdigit():
        bug_filter &= (Q(bug_code__icontains=clean_bug) | Q(title__icontains=q))
    else:
        bug_filter &= (Q(bug_code__icontains=q) | Q(title__icontains=q))

    bugs = Bug.objects.filter(bug_filter).select_related('workspace')[:8]
    for b in bugs:
        results.append({
            'type': 'bug',
            'id': str(b.id),
            'code': b.bug_code,
            'title': b.title,
            'workspace': b.workspace.name,
            'status': b.get_status_display(),
            'severity': b.get_severity_display(),
            'url': reverse('bugs:bug_detail', kwargs={'slug': b.workspace.slug, 'bug_code': b.bug_code}),
            'icon': 'bug',
        })

    # 3. Search Workspaces by name or slug
    workspaces = workspaces_qs.filter(Q(name__icontains=q) | Q(slug__icontains=q))[:5]
    for ws in workspaces:
        results.append({
            'type': 'workspace',
            'id': str(ws.id),
            'code': f"/{ws.slug}/",
            'title': ws.name,
            'workspace': ws.name,
            'status': ws.get_status_display(),
            'url': reverse('workspaces:workspace_dashboard', kwargs={'slug': ws.slug}),
            'icon': 'workspace',
        })

    # 4. Search Files by name
    files = StoredFile.objects.filter(
        workspace_id__in=ws_ids,
        is_trashed=False,
        name__icontains=q
    ).select_related('workspace')[:5]
    for f in files:
        results.append({
            'type': 'file',
            'id': str(f.id),
            'code': f.category,
            'title': f.name,
            'workspace': f.workspace.name,
            'status': f.formatted_size,
            'url': reverse('files:file_detail', kwargs={'slug': f.workspace.slug, 'file_id': f.id}),
            'icon': 'file',
        })

    # 5. Search People by ID (#####C), Email, or Name
    clean_person_q = q.lstrip('#').lstrip('@').strip()
    digits_only = ''.join(c for c in clean_person_q if c.isdigit())

    person_q_filter = (
        Q(user__full_name__icontains=q) |
        Q(user__username__icontains=clean_person_q) |
        Q(user__email__icontains=q) |
        Q(user__contributor_id__icontains=clean_person_q)
    )
    if digits_only:
        person_q_filter |= Q(user__contributor_id__icontains=digits_only)

    user_filter = Q(workspace_id__in=ws_ids, status=MembershipStatus.ACTIVE, user__is_active=True) & person_q_filter
    memberships = WorkspaceMembership.objects.filter(user_filter).select_related('user', 'workspace')[:10]
    seen_user_ids = set()

    for m in memberships:
        u = m.user
        if u.id in seen_user_ids:
            continue
        seen_user_ids.add(u.id)
        name = u.full_name or u.email.split('@')[0]
        initials = ''.join([part[0].upper() for part in name.split()[:2]]) or name[:1].upper()
        avatar_val = str(u.avatar) if getattr(u, 'avatar', None) else ''
        if avatar_val.startswith('preset:'):
            avatar_val = ''

        profile = getattr(u, 'profile', None)
        headline = getattr(profile, 'headline', '') if profile else ''
        role_disp = m.get_role_display()
        system_role = u.get_role_display() if hasattr(u, 'get_role_display') else str(u.role)
        tagging_role = getattr(m, 'role_tag', '') or getattr(m, 'functional_role', '') or getattr(u, 'tagging_role', '')
        dm_url = reverse('chat:direct_message', kwargs={'slug': m.workspace.slug, 'user_id': u.id}) if u.id != request.user.id else None
        profile_url = reverse('accounts:public_profile', kwargs={'user_id': u.id}) if u.id != request.user.id else reverse('accounts:profile')

        results.append({
            'type': 'person',
            'id': str(u.id),
            'code': u.contributor_id or 'MEMBER',
            'title': name,
            'email': u.email,
            'username': u.username,
            'initials': initials,
            'avatar': avatar_val,
            'workspace': m.workspace.name,
            'workspace_slug': m.workspace.slug,
            'status': role_disp,
            'role': role_disp,
            'system_role': system_role,
            'tagging_role': tagging_role,
            'availability_status': getattr(u, 'availability_status', 'available'),
            'status_message': getattr(u, 'status_message', ''),
            'headline': headline,
            'dm_url': dm_url,
            'profile_url': profile_url,
            'url': profile_url,
            'icon': 'person',
        })

    # Search global approved active users by ID, email, or name if capacity allows
    if len(seen_user_ids) < 8:
        global_q_filter = (
            Q(full_name__icontains=q) |
            Q(username__icontains=clean_person_q) |
            Q(email__icontains=q) |
            Q(contributor_id__icontains=clean_person_q)
        )
        if digits_only:
            global_q_filter |= Q(contributor_id__icontains=digits_only)

        global_users = User.objects.filter(
            is_active=True,
            approval_status=ApprovalStatus.APPROVED
        ).exclude(
            id__in=seen_user_ids
        ).filter(global_q_filter)[:(8 - len(seen_user_ids))]

        for u in global_users:
            seen_user_ids.add(u.id)
            name = u.full_name or u.email.split('@')[0]
            initials = ''.join([part[0].upper() for part in name.split()[:2]]) or name[:1].upper()
            avatar_val = str(u.avatar) if getattr(u, 'avatar', None) else ''
            if avatar_val.startswith('preset:'):
                avatar_val = ''

            profile = getattr(u, 'profile', None)
            headline = getattr(profile, 'headline', '') if profile else ''
            system_role = u.get_role_display() if hasattr(u, 'get_role_display') else str(u.role)
            profile_url = reverse('accounts:public_profile', kwargs={'user_id': u.id}) if u.id != request.user.id else reverse('accounts:profile')

            results.append({
                'type': 'person',
                'id': str(u.id),
                'code': u.contributor_id or 'MEMBER',
                'title': name,
                'email': u.email,
                'username': u.username,
                'initials': initials,
                'avatar': avatar_val,
                'workspace': 'AetherSpace Network',
                'workspace_slug': '',
                'status': system_role,
                'role': system_role,
                'system_role': system_role,
                'tagging_role': getattr(u, 'tagging_role', ''),
                'availability_status': getattr(u, 'availability_status', 'available'),
                'status_message': getattr(u, 'status_message', ''),
                'headline': headline,
                'dm_url': None,
                'profile_url': profile_url,
                'url': profile_url,
                'icon': 'person',
            })

    return JsonResponse({'status': 'ok', 'query': q, 'count': len(results), 'results': results})


@login_required
def api_markdown_preview(request):
    """
    Central API endpoint for live markdown preview.
    Accepts raw markdown content and returns sanitized HTML matching the
    persisted server-side render pipeline exactly (LIVE PREVIEW == SAVED MESSAGE).
    """
    import json
    from core.templatetags.rich_text import render_rich_text
    if request.method == 'POST':
        content = ''
        if request.content_type == 'application/json':
            try:
                body = json.loads(request.body.decode('utf-8'))
                content = (
                    body.get('content') or
                    body.get('markdown') or
                    body.get('text') or
                    body.get('body') or
                    ''
                )
            except Exception:
                content = ''
        else:
            content = (
                request.POST.get('content') or
                request.POST.get('markdown') or
                request.POST.get('text') or
                ''
            )

        html = render_rich_text(content)
        return JsonResponse({'status': 'ok', 'html': str(html)})
    return HttpResponseBadRequest("POST required")



