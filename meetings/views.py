import re
import json
import logging
from datetime import timedelta
from urllib.parse import urlencode
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.urls import reverse
from django.http import JsonResponse, HttpResponseBadRequest, HttpResponseForbidden
from django.utils import timezone
from django.conf import settings
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.db.models import Q

from django.views.decorators.http import require_POST
from django.core.exceptions import ValidationError, PermissionDenied
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer

from workspaces.permissions import workspace_member_required, resolve_user_active_workspace_or_raise
from core.utils import safe_redirect
from workspaces.models import Workspace, WorkspaceMembership, MembershipStatus
from chat.models import Channel, DirectMessageConversation

from .models import (
    Meeting, MeetingParticipant, MeetingInvite,
    MeetingType, MeetingStatus, ParticipantRole,
    CallSession, CallStatus, CallEndedReason,
    MeetAccessAppeal, MeetAppealStatus,
)
from .governance import check_user_meet_access, parse_client_metadata, submit_meet_appeal
from .forms import StartMeetingForm, ScheduleMeetingForm, JoinMeetingForm
from .services import (
    create_instant_meeting, create_chat_call, schedule_meeting,
    start_meeting, end_meeting, cancel_meeting,
    sync_meeting_to_calendar,
    record_participant_join, record_participant_leave,
    expire_meeting_if_grace_elapsed,
    initiate_call_session, accept_call_session, decline_call_session,
    cancel_call_session, timeout_call_session, mark_call_connected,
    generate_jaas_jwt, get_jaas_status, validate_jaas_credentials,
    extract_meeting_code, get_meethub_meetings_base_queryset, user_can_access_meeting,
    is_private_chat_call, grant_meeting_admission, has_meeting_admission, clear_meeting_admission,
)


logger = logging.getLogger(__name__)


def _clean_code(meeting_code):
    """Safely extracts a valid meeting code from URL, fragment, or raw input."""
    return extract_meeting_code(meeting_code)


from core.models import ModuleStatus


def check_meetings_maintenance(request, slug=None):
    """Checks whether the meetings module is currently under maintenance or coming soon."""
    status_obj = ModuleStatus.get_status_obj('meetings')
    if status_obj and not status_obj.is_available:
        return render(request, 'core/module_maintenance.html', {
            'module_status': status_obj,
            'workspace_slug': slug,
        }, status=503)
    return None


def _render_meet_restricted(request, restriction):
    pending_appeal = MeetAccessAppeal.objects.filter(
        user=request.user, status=MeetAppealStatus.PENDING
    ).first()
    return render(request, 'meetings/meet_restricted.html', {
        'restriction': restriction,
        'pending_appeal': pending_appeal,
    }, status=403)


@login_required
@require_POST
def meeting_appeal_submit_view(request):
    """Allow a restricted user to submit a single pending Meet access appeal."""
    _, msg = submit_meet_appeal(request.user, request.POST.get('message', ''))
    messages.info(request, msg)
    return redirect('meetings:meet_router')


@login_required
def meet_router(request):
    """
    Global entry point: redirects authenticated users to their active workspace's Meet Hub,
    to workspace creation for unassigned Admins/Managers, or 403 for unassigned Contributors.
    """
    ws = resolve_user_active_workspace_or_raise(request, module_label="Meet Hub")
    if ws:
        return redirect('meetings:meet_hub', slug=ws.slug)

    messages.info(request, "Please select or create a workspace to access Meet Hub.")
    return redirect('workspaces:create')


def get_meethub_meetings_queryset(workspace):
    """
    Returns the authoritative queryset of meetings belonging to Meet Hub:
    exclusively instant and scheduled conferences, excluding chat-initiated calls.
    """
    return get_meethub_meetings_base_queryset(workspace=workspace)


def cleanup_stale_meetings(workspace):
    """
    Lazily enforce the 180s participant heartbeat freshness window and the
    600s empty-room grace period across LIVE meetings in a workspace.
    No background workers or artificial keepalive requests are used.
    """
    now = timezone.now()
    active_meetings = Meeting.objects.filter(
        workspace=workspace,
        status__in=[MeetingStatus.LIVE, MeetingStatus.SCHEDULED]
    )
    for m in active_meetings:
        if m.status == MeetingStatus.LIVE or (m.scheduled_end and m.scheduled_end <= now):
            expire_meeting_if_grace_elapsed(m, now=now)


@workspace_member_required
def meet_hub_view(request, slug):
    """
    Primary Meet Hub dashboard: live active calls, scheduled conferences,
    metric cards, and quick start/join controls matching Screen 1 reference design.
    """
    meet_allowed, restriction = check_user_meet_access(request.user)
    if not meet_allowed and restriction:
        return _render_meet_restricted(request, restriction)
    workspace = request.workspace
    membership = request.membership

    now = timezone.now()
    local_now = timezone.localtime(now)
    today_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    today_end = today_start + timedelta(days=1)

    # Auto-close stale or abandoned live meetings
    cleanup_stale_meetings(workspace)

    # Authoritative Meet Hub meetings queryset: instant & scheduled only, chat calls excluded
    meethub_meetings = get_meethub_meetings_queryset(workspace)

    # 1. Live Meetings in this workspace:
    # Genuinely active Meet Hub conferences with at least one active participant online right now
    # Meeting must have had heartbeat activity within the presence window (180s) or be freshly created (<120s)
    heartbeat_freshness_cutoff = now - timedelta(seconds=180)
    live_meetings = meethub_meetings.filter(
        status=MeetingStatus.LIVE,
        participants__left_at__isnull=True
    ).filter(
        Q(updated_at__gte=heartbeat_freshness_cutoff) |
        Q(created_at__gte=now - timedelta(seconds=120))
    ).distinct().select_related('host').prefetch_related('participants__user', 'invites__user')

    # 2. Upcoming & Scheduled Meetings:
    # Strictly SCHEDULED future meetings (never LIVE active meetings, never ended, never instant calls)
    upcoming_qs = meethub_meetings.filter(
        status=MeetingStatus.SCHEDULED,
        scheduled_start__isnull=False
    ).filter(
        Q(scheduled_start__gte=now) |
        Q(scheduled_start__lt=now, scheduled_end__gte=now)
    ).select_related('host').prefetch_related('participants__user', 'invites__user').order_by('scheduled_start')
    upcoming_meetings = upcoming_qs[:10]

    # 3. Scheduled Meetings for Today
    today_meetings = meethub_meetings.filter(
        status=MeetingStatus.SCHEDULED,
        scheduled_start__gte=today_start,
        scheduled_start__lt=today_end
    ).select_related('host').order_by('scheduled_start')

    # 4. Recent Completed Meetings
    recent_ended = meethub_meetings.filter(
        status=MeetingStatus.ENDED
    ).select_related('host').order_by('-actual_end', '-created_at')[:6]

    # Metrics: Strictly scoped to Meet Hub meetings (chat calls excluded)
    metrics = {
        'live_count': live_meetings.count(),
        'today_count': today_meetings.count(),
        'upcoming_count': upcoming_qs.count(),
        'completed_count': meethub_meetings.filter(status=MeetingStatus.ENDED).count(),
        'total_meetings': meethub_meetings.count(),
    }

    start_form = StartMeetingForm()
    join_form = JoinMeetingForm()

    meetings_status = ModuleStatus.get_status_obj('meetings')
    is_maintenance = bool(meetings_status and not meetings_status.is_available)

    workspace_members = WorkspaceMembership.objects.filter(
        workspace=workspace,
        status=MembershipStatus.ACTIVE
    ).select_related('user', 'user__profile').order_by('user__first_name', 'user__username')[:10]

    context = {
        'workspace': workspace,
        'membership': membership,
        'live_meetings': live_meetings,
        'upcoming_meetings': upcoming_meetings,
        'upcoming_cards': upcoming_meetings,
        'today_meetings': today_meetings,
        'recent_ended': recent_ended,
        'recent_history': recent_ended,
        'recent_meetings_list': recent_ended,
        'workspace_members': workspace_members,
        'members': workspace_members,
        'metrics': metrics,
        'stats': metrics,
        'start_form': start_form,
        'join_form': join_form,
        'MeetingType': MeetingType,
        'meetings_status': meetings_status,
        'is_maintenance': is_maintenance,
    }
    return render(request, 'meetings/meet_hub.html', context)



@workspace_member_required
def meeting_start_view(request, slug):
    """
    Instant meeting launcher view.
    Creates an immediate LIVE meeting and redirects user directly to the room.
    """
    meet_allowed, restriction = check_user_meet_access(request.user)
    if not meet_allowed and restriction:
        return _render_meet_restricted(request, restriction)
    workspace = request.workspace

    maintenance_resp = check_meetings_maintenance(request, slug=workspace.slug)
    if maintenance_resp:
        return maintenance_resp

    if request.method == 'POST':
        form = StartMeetingForm(request.POST)
        if form.is_valid():
            title = form.cleaned_data['title']
            m_type = form.cleaned_data.get('meeting_type') or MeetingType.INSTANT
            camera_on = request.POST.get('camera_enabled') in ('true', 'True', '1', 'on')
            mic_on = request.POST.get('mic_enabled') in ('true', 'True', '1', 'on')
            is_audio_only = (
                (request.POST.get('call_mode') == 'AUDIO') or
                form.cleaned_data.get('is_audio_only', False)
            )

            meeting = create_instant_meeting(
                workspace=workspace,
                host=request.user,
                title=title,
                meeting_type=m_type,
                is_audio_only=is_audio_only,
                add_host_participant=False,
            )
            request.session[f'meeting_media_{meeting.meeting_code}'] = {
                'video_muted': bool(is_audio_only or not camera_on),
                'audio_muted': bool(not mic_on),
            }
            start_url = reverse('meetings:meeting_start', kwargs={'slug': workspace.slug})
            return redirect(f"{start_url}?created={meeting.meeting_code}")
    else:
        initial_title = f"{request.user.first_name or request.user.email.split('@')[0]}'s Quick Meeting"
        form = StartMeetingForm(initial={'title': initial_title})

    created_meeting = None
    shareable_url = None
    created_code = _clean_code(request.GET.get('created', ''))
    if created_code:
        candidate = Meeting.objects.filter(
            workspace=workspace,
            meeting_code__iexact=created_code,
        ).first()
        if candidate and not expire_meeting_if_grace_elapsed(candidate):
            candidate.refresh_from_db()
            if candidate.status == MeetingStatus.LIVE:
                created_meeting = candidate
                shareable_url = request.build_absolute_uri(
                    reverse('meetings:meeting_room_global', kwargs={'meeting_code': candidate.meeting_code})
                )

    context = {
        'workspace': workspace,
        'membership': request.membership,
        'form': form,
        'created_meeting': created_meeting,
        'shareable_url': shareable_url,
    }
    return render(request, 'meetings/meeting_start.html', context)


@workspace_member_required
def meeting_chat_call_view(request, slug, target_type=None, target_id=None, call_mode=None):
    """
    Endpoint for Google Chat style In-Chat Audio / Video Calls.
    Initiates an instant call bound to a Channel or Direct Message.
    Supports invocation via URL routes or POST body.
    """
    workspace = request.workspace
    maintenance_resp = check_meetings_maintenance(request, slug=workspace.slug)
    if maintenance_resp:
        return maintenance_resp

    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    mode = (call_mode or request.POST.get('call_type', 'video')).lower()
    is_audio_only = (mode == 'audio')

    channel_id = request.POST.get('channel_id')
    conversation_id = request.POST.get('conversation_id')

    if target_type == 'channel' and target_id:
        channel_id = target_id
    elif target_type == 'dm' and target_id:
        conversation_id = target_id

    channel = None
    conversation = None

    if channel_id:
        channel = get_object_or_404(Channel, id=channel_id, workspace=workspace)
        if not channel.has_member(request.user):
            return HttpResponseForbidden("You do not have access to this channel.")
    elif conversation_id:
        try:
            conversation = DirectMessageConversation.objects.get(id=conversation_id, workspace=workspace)
            if not conversation.has_participant(request.user):
                return HttpResponseForbidden("You do not have access to this conversation.")
        except (DirectMessageConversation.DoesNotExist, ValueError):
            # Might be other_user ID passed from chat header
            from django.contrib.auth import get_user_model
            other_user = get_object_or_404(get_user_model(), id=conversation_id)
            conversation = DirectMessageConversation.objects.filter(
                workspace=workspace
            ).filter(
                (Q(participant1=request.user) & Q(participant2=other_user)) |
                (Q(participant2=request.user) & Q(participant1=other_user))
            ).first()
            if not conversation:
                conversation = DirectMessageConversation.objects.create(
                    workspace=workspace,
                    participant1=request.user,
                    participant2=other_user
                )

    try:
        meeting = create_chat_call(
            workspace=workspace,
            host=request.user,
            channel=channel,
            conversation=conversation,
            is_audio_only=is_audio_only
        )
    except PermissionError as e:
        err_msg = str(e)
        if request.headers.get('accept') == 'application/json' or request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({'success': False, 'error': err_msg}, status=403)
        messages.error(request, err_msg)
        return redirect('meetings:meet_hub', slug=workspace.slug)
    except ValidationError as e:
        err_msg = e.message if hasattr(e, 'message') else str(e)
        if request.headers.get('accept') == 'application/json' or request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({'success': False, 'error': err_msg}, status=409)
        messages.error(request, err_msg)
        return redirect('meetings:meet_hub', slug=workspace.slug)

    room_url = reverse('meetings:meeting_room', kwargs={'slug': workspace.slug, 'meeting_code': meeting.meeting_code})
    if request.headers.get('accept') == 'application/json' or request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.POST.get('format') == 'json':
        return JsonResponse({
            'success': True,
            'meeting_code': meeting.meeting_code,
            'room_url': room_url,
        })

    return redirect('meetings:meeting_room', slug=workspace.slug, meeting_code=meeting.meeting_code)


def _resolve_accessible_meeting_for_user(raw_input, user, preferred_workspace=None):
    """
    Resolve a meeting code or room link across preferred_workspace or any workspace
    the user actively belongs to, enforcing private call/channel access control.
    Returns (meeting, error_message).
    """
    code_to_check = extract_meeting_code(raw_input)
    if not code_to_check:
        return None, "Please enter a valid meeting code or link."

    meeting = None
    if preferred_workspace is not None:
        meeting = Meeting.objects.select_related('workspace', 'channel').filter(
            workspace=preferred_workspace,
            meeting_code__iexact=code_to_check
        ).first()

    if not meeting:
        user_ws_ids = WorkspaceMembership.objects.filter(
            user=user,
            status=MembershipStatus.ACTIVE
        ).values_list('workspace_id', flat=True)
        meeting = Meeting.objects.select_related('workspace', 'channel').filter(
            workspace_id__in=user_ws_ids,
            meeting_code__iexact=code_to_check
        ).first()

    if not meeting:
        return None, f"No accessible meeting found with code '{code_to_check}'."

    allowed, denial_reason = user_can_access_meeting(meeting, user)
    if not allowed:
        return None, denial_reason

    if meeting.status == MeetingStatus.CANCELLED:
        return None, f"Meeting '{meeting.title}' was cancelled by the host."

    if expire_meeting_if_grace_elapsed(meeting):
        meeting.refresh_from_db()
        return None, f"Meeting '{meeting.title}' has ended or its scheduled window has expired."

    return meeting, None


@login_required
def meeting_join_global_view(request):
    """
    Global Join Meeting router (/meetings/join/).
    Resolves a meeting code/link across any workspace the user belongs to,
    or falls back to the active workspace's join page.
    """
    workspace = resolve_user_active_workspace_or_raise(request, module_label="Meet Hub")
    if not workspace:
        messages.info(request, "Please join or create a workspace to join meetings.")
        return redirect('workspaces:create')

    if request.method == 'POST':
        raw_input = (request.POST.get('meeting_code') or request.POST.get('meeting_link') or '').strip()
        meeting, error_message = _resolve_accessible_meeting_for_user(raw_input, request.user, preferred_workspace=workspace)
        if meeting:
            custom_name = (request.POST.get('display_name') or '').strip()
            if custom_name:
                request.session[f'meeting_display_name_{meeting.meeting_code}'] = custom_name[:120]
            return redirect('meetings:meeting_room', slug=meeting.workspace.slug, meeting_code=meeting.meeting_code)
        messages.error(request, error_message)

    code_param = (request.GET.get('code') or request.GET.get('link') or '').strip()
    join_base_url = reverse('meetings:meeting_join', kwargs={'slug': workspace.slug})
    target_url = f"{join_base_url}?{urlencode({'code': code_param})}" if code_param else join_base_url
    return safe_redirect(request, target_url, fallback=join_base_url)


@login_required
def meeting_room_global_view(request, meeting_code):
    """
    Global room link shortcut (/meetings/room/<meeting_code>/).
    Routes authorized members directly into the workspace-scoped meeting room.
    """
    meeting, error_message = _resolve_accessible_meeting_for_user(meeting_code, request.user)
    if meeting:
        return redirect('meetings:meeting_room', slug=meeting.workspace.slug, meeting_code=meeting.meeting_code)
    messages.error(request, error_message or "Meeting not found or inaccessible.")
    return redirect('meetings:meet_router')


@workspace_member_required
def meeting_join_view(request, slug):
    """
    Join meeting by human-facing meeting code (e.g. meet-k7xp-2m9q) or pasted room URL.
    Supports cross-workspace links for workspaces the user belongs to.
    """
    meet_allowed, restriction = check_user_meet_access(request.user)
    if not meet_allowed and restriction:
        return _render_meet_restricted(request, restriction)
    workspace = request.workspace
    maintenance_resp = check_meetings_maintenance(request, slug=workspace.slug)
    if maintenance_resp:
        return maintenance_resp

    error_message = None

    if request.method == 'POST':
        form = JoinMeetingForm(request.POST)
        raw_input = (request.POST.get('meeting_code') or request.POST.get('meeting_link') or '').strip()
        meeting, error_message = _resolve_accessible_meeting_for_user(
            raw_input, request.user, preferred_workspace=workspace
        )
        if meeting:
            custom_name = (request.POST.get('display_name') or '').strip()
            if custom_name:
                request.session[f'meeting_display_name_{meeting.meeting_code}'] = custom_name[:120]
            return redirect('meetings:meeting_room', slug=meeting.workspace.slug, meeting_code=meeting.meeting_code)
    else:
        raw_code = (request.GET.get('code') or request.GET.get('link') or '').strip()
        if raw_code:
            form = JoinMeetingForm(initial={'meeting_code': raw_code})
            meeting, error_message = _resolve_accessible_meeting_for_user(
                raw_code, request.user, preferred_workspace=workspace
            )
            if meeting:
                return redirect('meetings:meeting_room', slug=meeting.workspace.slug, meeting_code=meeting.meeting_code)
        else:
            form = JoinMeetingForm()

    context = {
        'workspace': workspace,
        'membership': request.membership,
        'form': form,
        'error_message': error_message,
    }
    return render(request, 'meetings/meeting_join.html', context)


@workspace_member_required
def meeting_room_view(request, slug, meeting_code):
    """
    Active Video/Audio Meeting Room with Jitsi Meet External API integration
    and local WebRTC room controls.
    """
    workspace = request.workspace
    membership = request.membership

    maintenance_resp = check_meetings_maintenance(request, slug=workspace.slug)
    if maintenance_resp:
        return maintenance_resp

    clean_code = _clean_code(meeting_code)

    meeting = Meeting.objects.select_related('workspace', 'host', 'channel').prefetch_related('participants__user').filter(
        workspace=workspace,
        meeting_code__iexact=clean_code
    ).first()

    if not meeting:
        messages.error(request, f"Meeting '{clean_code}' was not found in this workspace.")
        return redirect('meetings:meet_hub', slug=workspace.slug)

    meet_allowed, restriction = check_user_meet_access(request.user)
    if not meet_allowed and restriction:
        return _render_meet_restricted(request, restriction)

    allowed, denial_reason = user_can_access_meeting(meeting, request.user)
    if not allowed:
        messages.error(request, denial_reason)
        return redirect('meetings:meet_hub', slug=workspace.slug)

    # If meeting was cancelled, render cancelled notice
    if meeting.status == MeetingStatus.CANCELLED:
        return render(request, 'meetings/meeting_room_status.html', {
            'workspace': workspace,
            'meeting': meeting,
            'status_reason': 'cancelled',
            'status_heading': 'Meeting Cancelled',
            'status_message': 'This meeting was cancelled by the host and cannot be joined.',
            'can_reopen': False
        })

    # Check lazy 600s empty-room grace expiry or expired scheduled window before admitting
    if meeting.status in (MeetingStatus.LIVE, MeetingStatus.SCHEDULED):
        expire_meeting_if_grace_elapsed(meeting)
        meeting.refresh_from_db()

    # If meeting was ended, check if user can re-open or view details
    if meeting.status == MeetingStatus.ENDED:
        is_host = (meeting.host == request.user or membership.can_manage_content)
        return render(request, 'meetings/meeting_room_status.html', {
            'workspace': workspace,
            'meeting': meeting,
            'status_reason': 'ended',
            'status_heading': 'Meeting Ended',
            'status_message': f"This meeting ended at {meeting.actual_end.strftime('%I:%M %p') if meeting.actual_end else 'an earlier time'}.",
            'can_reopen': is_host
        })

    # Determine whether this is a direct Chat Hub call (bypasses pre-join) or a Meet Hub meeting
    is_private_call = is_private_chat_call(meeting)
    is_host = (meeting.host == request.user or membership.can_manage_content)

    # Format meeting code like abc-defg-hij if matching 9+ alpha characters
    code_raw = meeting.meeting_code
    if len(code_raw) >= 9 and '-' not in code_raw:
        meeting_code_formatted = f"{code_raw[:3]}-{code_raw[3:7]}-{code_raw[7:]}".lower()
    else:
        meeting_code_formatted = code_raw.lower()

    default_user_name = request.user.full_name or request.user.get_full_name() or request.user.username or request.user.email.split('@')[0]
    custom_display_name = request.session.get(f'meeting_display_name_{meeting.meeting_code}', '').strip()
    user_name = custom_display_name or default_user_name
    user_initials = ''.join([part[0].upper() for part in user_name.split()[:2]]) or user_name[:1].upper()
    user_role_label = 'Meeting host' if is_host else ('Manager' if getattr(membership, 'role', '') == 'manager' else 'Contributor')
    user_avatar_url = request.user.avatar if getattr(request.user, 'avatar', None) and not request.user.avatar.startswith('preset:') else ''

    jitsi_domain = getattr(settings, 'JITSI_DOMAIN', 'meet.jit.si')
    jitsi_meet_enabled = getattr(settings, 'JITSI_MEET_ENABLED', True)
    jaas_app_id = getattr(settings, 'JAAS_APP_ID', '').strip()
    is_jaas = bool(jaas_app_id)
    jaas_jwt = None
    jaas_error = None

    if is_jaas:
        configured_domain = getattr(settings, 'JITSI_DOMAIN', '')
        jitsi_domain = configured_domain if configured_domain and configured_domain != 'meet.jit.si' else '8x8.vc'
        jitsi_room_name = f"{jaas_app_id}/{meeting.jitsi_room_name}"
        jaas_script_url = f"https://{jitsi_domain}/external_api.js"
    else:
        jitsi_domain = getattr(settings, 'JITSI_DOMAIN', 'meet.jit.si')
        jitsi_room_name = meeting.jitsi_room_name
        jaas_script_url = f"https://{jitsi_domain}/external_api.js"

    shareable_url = request.build_absolute_uri(
        reverse('meetings:meeting_room_global', kwargs={'meeting_code': meeting.meeting_code})
    )

    def _sanitize_device_label(raw_val):
        val = (raw_val or '').strip()
        if not val or len(val) > 128 or any(ord(ch) < 32 or ord(ch) == 127 for ch in val):
            return ''
        return val

    def _build_prejoin_context(error_msg=None, http_status=200):
        return render(request, 'meetings/meeting_prejoin.html', {
            'workspace': workspace,
            'membership': membership,
            'meeting': meeting,
            'is_host': is_host,
            'user_role_label': user_role_label,
            'is_jaas': is_jaas,
            'jaas_error': error_msg,
            'jitsi_meet_enabled': bool(jitsi_meet_enabled and not error_msg),
            'jitsi_domain': jitsi_domain,
            'meeting_code_formatted': meeting_code_formatted,
            'user_display_name': user_name,
            'user_initials': user_initials,
            'user_avatar': user_avatar_url,
            'shareable_url': shareable_url,
            'room_join_url': reverse('meetings:meeting_room', kwargs={'slug': workspace.slug, 'meeting_code': meeting.meeting_code}),
            'cancel_url': reverse('meetings:meet_hub', kwargs={'slug': workspace.slug}),
            'is_audio_only': bool(meeting.is_audio_only),
        }, status=http_status)

    # ------------------------------------------------------------------
    # MEET-PREJOIN-01: Meet Hub meetings (Scheduled & Instant) require
    # explicit user consent on the pre-join screen before attendance,
    # presence broadcasts, JWT issuance, WebSocket connect, or heartbeats.
    # Direct Chat Hub calls (is_private_call=True) remain unchanged.
    # ------------------------------------------------------------------
    preferred_audio_device_label = ''
    preferred_video_device_label = ''
    preferred_speaker_device_label = ''

    if not is_private_call and request.method != 'POST':
        prejoin_jaas_error = None
        if is_jaas:
            creds_ok, creds_diag = validate_jaas_credentials()
            if not creds_ok:
                prejoin_jaas_error = creds_diag
        return _build_prejoin_context(error_msg=prejoin_jaas_error, http_status=200)

    if not is_private_call and request.method == 'POST':
        submitted_name = (request.POST.get('display_name') or '').strip()
        if submitted_name:
            user_name = submitted_name[:120]
            user_initials = ''.join([part[0].upper() for part in user_name.split()[:2]]) or user_name[:1].upper()
            request.session[f'meeting_display_name_{meeting.meeting_code}'] = user_name

        mic_on = request.POST.get('mic_enabled') in ('true', 'True', '1', 'on')
        cam_on = (not meeting.is_audio_only) and (request.POST.get('camera_enabled') in ('true', 'True', '1', 'on'))
        start_audio_muted = not mic_on
        start_video_muted = bool(meeting.is_audio_only or not cam_on)

        # Transient labels only (never persisted in session; resolved in provider iframe origin)
        preferred_audio_device_label = '' if start_audio_muted else _sanitize_device_label(request.POST.get('audio_device_label'))
        preferred_video_device_label = '' if start_video_muted else _sanitize_device_label(request.POST.get('video_device_label'))
        preferred_speaker_device_label = _sanitize_device_label(request.POST.get('speaker_device_label'))

        request.session[f'meeting_media_{meeting.meeting_code}'] = {
            'audio_muted': start_audio_muted,
            'video_muted': start_video_muted,
        }
    else:
        # Direct Chat Hub call path (unchanged behavior)
        media_prefs = request.session.get(f'meeting_media_{meeting.meeting_code}', {}) or {}
        start_audio_muted = bool(media_prefs.get('audio_muted', False))
        start_video_muted = bool(meeting.is_audio_only or media_prefs.get('video_muted', False))

    # SECURITY: Validate/generate JaaS JWT BEFORE recording attendance so failed
    # provider initialization never leaves false attendance or presence records.
    if is_jaas:
        jaas_jwt, jaas_error = generate_jaas_jwt(
            meeting=meeting,
            user=request.user,
            is_moderator=is_host
        )
        if jaas_error:
            jitsi_meet_enabled = False

    if not is_private_call and (jaas_error or not jitsi_meet_enabled):
        provider_err = jaas_error or "The conference media engine is currently disabled in workspace settings."
        return _build_prejoin_context(error_msg=provider_err, http_status=503)

    # Record join session with coarse admission metadata (no fingerprinting)
    client_meta = parse_client_metadata(request.META.get('HTTP_USER_AGENT', ''))
    record_participant_join(meeting, request.user, client_meta=client_meta)
    mark_call_connected(meeting.meeting_code, request.user)
    if not is_private_call:
        grant_meeting_admission(request.session, meeting)

    participants = meeting.participants.select_related('user').order_by('joined_at')
    workspace_members = WorkspaceMembership.objects.filter(
        workspace=workspace,
        status=MembershipStatus.ACTIVE
    ).select_related('user')

    # Build dynamic active participants list
    import json
    active_participants_qs = meeting.participants.filter(left_at__isnull=True).select_related('user').order_by('joined_at')
    active_participants_list = []
    has_self = False

    for p in active_participants_qs:
        is_self = (p.user == request.user)
        if is_self:
            has_self = True
        p_name = user_name if is_self else (p.user.full_name or p.user.get_full_name() or p.user.username or p.user.email.split('@')[0])
        initials = ''.join([part[0].upper() for part in p_name.split()[:2]]) or p_name[:1].upper()
        p_is_host = (p.role == ParticipantRole.HOST or p.user == meeting.host)
        p_role_label = 'Meeting host' if p_is_host else 'Contributor'
        p_avatar = p.user.avatar if getattr(p.user, 'avatar', None) and not p.user.avatar.startswith('preset:') else ''
        active_participants_list.append({
            'id': str(p.user.id),
            'name': p_name,
            'initials': initials,
            'email': p.user.email,
            'avatar': p_avatar,
            'role': p_role_label,
            'is_self': is_self,
            'is_camera_on': (not start_video_muted) if is_self else True,
            'is_muted': start_audio_muted if is_self else False,
            'screen_sharing': False,
        })

    if not has_self:
        active_participants_list.insert(0, {
            'id': str(request.user.id),
            'name': user_name,
            'initials': user_initials,
            'email': request.user.email,
            'avatar': user_avatar_url,
            'role': user_role_label,
            'is_self': True,
            'is_camera_on': not start_video_muted,
            'is_muted': start_audio_muted,
            'screen_sharing': False,
        })

    participants_json = json.dumps(active_participants_list)

    ice_servers = getattr(settings, 'WEBRTC_ICE_SERVERS', [
        {"urls": "stun:stun.l.google.com:19302"},
        {"urls": "stun:stun1.l.google.com:19302"},
        {"urls": "stun:stun2.l.google.com:19302"},
    ])
    ice_servers_json = json.dumps(ice_servers)

    current_user_json = json.dumps({
        'id': str(request.user.id),
        'name': user_name,
        'initials': user_initials,
        'email': request.user.email,
        'avatar': user_avatar_url,
        'role': user_role_label,
        'is_host': is_host,
    })

    jitsi_user_info = {
        'displayName': user_name,
        'email': request.user.email or '',
    }
    if user_avatar_url:
        jitsi_user_info['avatarUrl'] = user_avatar_url
    jitsi_user_info_json = json.dumps(jitsi_user_info)

    preferred_devices_json = json.dumps({
        'audioInputLabel': preferred_audio_device_label,
        'videoInputLabel': preferred_video_device_label,
        'audioOutputLabel': preferred_speaker_device_label,
    })

    # Workspace Companion Navigation Links (allows access without terminating meeting)
    workspace_nav = {
        'dashboard': reverse('workspaces:workspace_dashboard', kwargs={'slug': workspace.slug}),
        'tasks': reverse('tasks:task_list', kwargs={'slug': workspace.slug}),
        'calendar': reverse('calendars:calendar_view', kwargs={'slug': workspace.slug}),
        'chat': reverse('chat:chat_home', kwargs={'slug': workspace.slug}),
        'meet_hub': reverse('meetings:meet_hub', kwargs={'slug': workspace.slug}),
    }

    context = {
        'workspace': workspace,
        'membership': membership,
        'meeting': meeting,
        'is_host': is_host,
        'user_role_label': user_role_label,
        'is_jaas': is_jaas,
        'jaas_jwt': jaas_jwt,
        'jaas_error': jaas_error,
        'jaas_script_url': jaas_script_url,
        'jitsi_domain': jitsi_domain,
        'jitsi_room_name': jitsi_room_name,
        'jitsi_meet_enabled': jitsi_meet_enabled,
        'jitsi_user_info_json': jitsi_user_info_json,
        'preferred_devices_json': preferred_devices_json,
        'user_display_name': user_name,
        'user_initials': user_initials,
        'user_email': request.user.email,
        'user_avatar': user_avatar_url,
        'user_id_str': str(request.user.id),
        'current_user_json': current_user_json,
        'ice_servers_json': ice_servers_json,
        'meeting_code_formatted': meeting_code_formatted,
        'participants': participants,
        'participants_json': participants_json,
        'workspace_members': workspace_members,
        'workspace_nav': workspace_nav,
        'start_audio_muted': start_audio_muted,
        'start_video_muted': start_video_muted,
        'is_audio_only': bool(meeting.is_audio_only),
        'is_private_call': is_private_call,
        'shareable_url': shareable_url,
    }
    return render(request, 'meetings/meeting_room.html', context)


@workspace_member_required
def meeting_schedule_view(request, slug):
    """
    Schedule a future meeting with date/time picker, agenda, and invitees.
    """
    meet_allowed, restriction = check_user_meet_access(request.user)
    if not meet_allowed and restriction:
        return _render_meet_restricted(request, restriction)
    workspace = request.workspace
    membership = request.membership

    maintenance_resp = check_meetings_maintenance(request, slug=workspace.slug)
    if maintenance_resp:
        return maintenance_resp

    if request.method == 'POST':
        form = ScheduleMeetingForm(request.POST, workspace=workspace)
        if form.is_valid():
            scheduled_start = form.cleaned_data['scheduled_start']
            duration = int(form.cleaned_data['duration_minutes'])
            scheduled_end = scheduled_start + timedelta(minutes=duration)

            meeting = schedule_meeting(
                workspace=workspace,
                host=request.user,
                title=form.cleaned_data['title'],
                scheduled_start=scheduled_start,
                duration_minutes=duration,
                scheduled_end=scheduled_end,
                meeting_type=form.cleaned_data['meeting_type'],
                description=form.cleaned_data.get('description', ''),
                invitees=form.cleaned_data.get('invitees'),
                is_audio_only=form.cleaned_data.get('is_audio_only', False)
            )
            messages.success(request, f"Meeting '{meeting.title}' scheduled for {scheduled_start.strftime('%b %d, %Y at %I:%M %p')}.")
            return redirect('meetings:meeting_detail', slug=workspace.slug, meeting_code=meeting.meeting_code)
    else:
        # Default to next hour
        now = timezone.now()
        next_hour = (now + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        form = ScheduleMeetingForm(
            workspace=workspace,
            initial={
                'scheduled_date': next_hour.date(),
                'scheduled_time': next_hour.time().strftime('%H:%M'),
                'duration_minutes': 30,
                'meeting_type': MeetingType.GENERAL
            }
        )

    workspace_members = workspace.memberships.select_related('user').filter(
        status='ACTIVE'
    ).order_by('user__first_name', 'user__username')

    context = {
        'workspace': workspace,
        'membership': membership,
        'form': form,
        'workspace_members': workspace_members,
    }
    return render(request, 'meetings/meeting_schedule.html', context)


@workspace_member_required
def meeting_detail_view(request, slug, meeting_code):
    """
    Comprehensive meeting information: host, scheduled time, participant roster,
    duration, and meeting actions.
    """
    workspace = request.workspace
    cleanup_stale_meetings(workspace)

    clean_code = _clean_code(meeting_code)
    meeting = Meeting.objects.select_related('workspace', 'host', 'channel').prefetch_related('participants__user', 'invites__user').filter(
        workspace=workspace,
        meeting_code__iexact=clean_code
    ).first()

    if not meeting:
        messages.error(request, f"Meeting '{clean_code}' was not found in this workspace.")
        return redirect('meetings:meet_hub', slug=workspace.slug)

    meet_allowed, restriction = check_user_meet_access(request.user)
    if not meet_allowed and restriction:
        return _render_meet_restricted(request, restriction)

    allowed, denial_reason = user_can_access_meeting(meeting, request.user)
    if not allowed:
        messages.error(request, denial_reason)
        return redirect('meetings:meet_hub', slug=workspace.slug)

    participants = meeting.participants.select_related('user').order_by('joined_at')
    invites = list(meeting.invites.select_related('user').all())
    user_invite = next((inv for inv in invites if inv.user_id == request.user.id), None)
    non_host_invites = [inv for inv in invites if inv.user_id != meeting.host_id]
    rsvp_counts = {
        'accepted': sum(1 for inv in non_host_invites if inv.status == 'ACCEPTED'),
        'tentative': sum(1 for inv in non_host_invites if inv.status == 'TENTATIVE'),
        'declined': sum(1 for inv in non_host_invites if inv.status == 'DECLINED'),
        'pending': sum(1 for inv in non_host_invites if inv.status not in ('ACCEPTED', 'TENTATIVE', 'DECLINED')),
    }
    is_host = (meeting.host == request.user or request.membership.can_manage_content)
    is_chat_call = (
        meeting.meeting_type == MeetingType.CHAT_CALL or
        meeting.channel_id is not None or
        CallSession.objects.filter(meeting=meeting).exists()
    )

    context = {
        'workspace': workspace,
        'membership': request.membership,
        'meeting': meeting,
        'participants': participants,
        'total_participant_count': meeting.total_participants_count,
        'invites': invites,
        'rsvp_counts': rsvp_counts,
        'user_invite': user_invite,
        'is_host': is_host,
        'can_manage': is_host,
        'is_chat_call': is_chat_call,
    }
    return render(request, 'meetings/meeting_detail.html', context)


@workspace_member_required
def meeting_edit_view(request, slug, meeting_code):
    """
    Edit meeting details and reschedule date/time/invitees (Host or Admin/Manager only).
    """
    workspace = request.workspace
    clean_code = _clean_code(meeting_code)
    meeting = get_object_or_404(Meeting, workspace=workspace, meeting_code__iexact=clean_code)

    if meeting.host != request.user and not request.membership.can_manage_content:
        return HttpResponseForbidden("You do not have permission to edit this meeting.")

    workspace_members = workspace.memberships.select_related('user').filter(
        status=MembershipStatus.ACTIVE
    ).order_by('user__first_name', 'user__username')
    existing_invitee_ids = set(str(uid) for uid in meeting.invites.values_list('user_id', flat=True))

    if request.method == 'POST':
        title = request.POST.get('title', '').strip()
        description = request.POST.get('description', '').strip()
        meeting_type = request.POST.get('meeting_type', meeting.meeting_type)
        is_audio_only = request.POST.get('is_audio_only') in ('on', 'true', '1', True)
        scheduled_date_str = request.POST.get('scheduled_date', '').strip()
        scheduled_time_str = request.POST.get('scheduled_time', '').strip()
        duration_raw = request.POST.get('duration_minutes', '').strip()

        if title:
            old_start = meeting.scheduled_start
            old_end = meeting.scheduled_end
            old_invitee_map = {
                inv.user_id: inv.user
                for inv in meeting.invites.select_related('user')
            }
            update_fields = ['title', 'description', 'meeting_type', 'is_audio_only', 'updated_at']
            meeting.title = title
            meeting.description = description
            if meeting.status == MeetingStatus.SCHEDULED:
                allowed_types = {
                    val for val, _ in MeetingType.choices
                    if val not in (MeetingType.INSTANT, MeetingType.CHAT_CALL)
                }
            else:
                allowed_types = dict(MeetingType.choices)
            if meeting_type in allowed_types:
                meeting.meeting_type = meeting_type
            meeting.is_audio_only = is_audio_only

            if scheduled_date_str and scheduled_time_str:
                try:
                    from datetime import datetime
                    parsed_dt = datetime.strptime(f"{scheduled_date_str} {scheduled_time_str}", "%Y-%m-%d %H:%M")
                    aware_start = timezone.make_aware(parsed_dt, timezone.get_current_timezone())
                    dur_mins = int(duration_raw) if duration_raw.isdigit() else (meeting.duration_minutes or 30)
                    meeting.scheduled_start = aware_start
                    meeting.scheduled_end = aware_start + timedelta(minutes=dur_mins)
                    update_fields.extend(['scheduled_start', 'scheduled_end'])
                except ValueError:
                    messages.error(request, "Invalid scheduled date or time format.")
                    return redirect('meetings:meeting_edit', slug=workspace.slug, meeting_code=meeting.meeting_code)

            added_users = []
            removed_users = []
            remaining_users = []
            from django.db import transaction
            with transaction.atomic():
                meeting.save(update_fields=update_fields)

                # Sync invitees if submitted cleanly
                submitted_invitees = request.POST.getlist('invitees')
                if 'invitees_present' in request.POST:
                    eligible_users = list(WorkspaceMembership.objects.filter(
                        workspace=workspace,
                        status=MembershipStatus.ACTIVE,
                        user_id__in=submitted_invitees
                    ).select_related('user'))
                    eligible_id_set = {m.user_id for m in eligible_users}
                    removed_ids = set(old_invitee_map.keys()) - eligible_id_set
                    removed_users = [old_invitee_map[uid] for uid in removed_ids if uid != request.user.id]
                    meeting.invites.exclude(user_id__in=eligible_id_set).delete()
                    for m in eligible_users:
                        _, created = MeetingInvite.objects.get_or_create(meeting=meeting, user_id=m.user_id)
                        if m.user_id != request.user.id:
                            if created and m.user_id not in old_invitee_map:
                                added_users.append(m.user)
                            else:
                                remaining_users.append(m.user)
                else:
                    remaining_users = [u for uid, u in old_invitee_map.items() if uid != request.user.id]

                sync_meeting_to_calendar(meeting)

                schedule_changed = (meeting.scheduled_start != old_start or meeting.scheduled_end != old_end)
                edit_status = 'rescheduled' if schedule_changed else 'updated'

                def _dispatch_meeting_edit_emails():
                    try:
                        from notifications.email_service import send_meeting_status_email
                        for u in removed_users:
                            send_meeting_status_email(meeting=meeting, recipient=u, status_change='removed', actor=request.user)
                        for u in added_users:
                            send_meeting_status_email(meeting=meeting, recipient=u, status_change='added', actor=request.user)
                        for u in remaining_users:
                            send_meeting_status_email(
                                meeting=meeting,
                                recipient=u,
                                status_change=edit_status,
                                actor=request.user,
                                old_start=old_start if schedule_changed else None,
                                old_end=old_end if schedule_changed else None,
                            )
                    except Exception:
                        pass

                transaction.on_commit(_dispatch_meeting_edit_emails)

            messages.success(request, "Meeting updated successfully.")
            return redirect('meetings:meeting_detail', slug=workspace.slug, meeting_code=meeting.meeting_code)
        else:
            messages.error(request, "Meeting title cannot be empty.")

    local_start = timezone.localtime(meeting.scheduled_start) if meeting.scheduled_start else None
    est_duration = 30
    if meeting.scheduled_start and meeting.scheduled_end:
        est_duration = max(15, int((meeting.scheduled_end - meeting.scheduled_start).total_seconds() / 60))

    meeting_type_choices = (
        [c for c in MeetingType.choices if c[0] not in (MeetingType.INSTANT, MeetingType.CHAT_CALL)]
        if meeting.status == MeetingStatus.SCHEDULED
        else list(MeetingType.choices)
    )

    context = {
        'workspace': workspace,
        'membership': request.membership,
        'meeting': meeting,
        'MeetingType': MeetingType,
        'meeting_type_choices': meeting_type_choices,
        'workspace_members': workspace_members,
        'existing_invitee_ids': existing_invitee_ids,
        'scheduled_date_val': local_start.strftime('%Y-%m-%d') if local_start else '',
        'scheduled_time_val': local_start.strftime('%H:%M') if local_start else '',
        'duration_minutes_val': est_duration,
    }
    return render(request, 'meetings/meeting_edit.html', context)


@workspace_member_required
def meeting_cancel_view(request, slug, meeting_code):
    """
    Cancel a scheduled meeting (Host or Admin/Manager only).
    """
    workspace = request.workspace
    clean_code = _clean_code(meeting_code)
    meeting = get_object_or_404(Meeting, workspace=workspace, meeting_code__iexact=clean_code)

    if meeting.host != request.user and not request.membership.can_manage_content:
        return HttpResponseForbidden("You do not have permission to cancel this meeting.")

    if request.method == 'POST':
        try:
            cancel_meeting(meeting, request.user)
            messages.success(request, f"Meeting '{meeting.title}' was cancelled.")
            return redirect('meetings:meet_hub', slug=workspace.slug)
        except ValidationError as e:
            messages.error(request, e.message if hasattr(e, 'message') else str(e))
            return redirect('meetings:meeting_detail', slug=workspace.slug, meeting_code=meeting.meeting_code)

    context = {
        'workspace': workspace,
        'membership': request.membership,
        'meeting': meeting,
    }
    return render(request, 'meetings/meeting_confirm_cancel.html', context)


@workspace_member_required
@require_POST
def meeting_reopen_view(request, slug, meeting_code):
    """
    Re-open an ended meeting (Host or Admin/Manager only).
    """
    workspace = request.workspace
    clean_code = _clean_code(meeting_code)
    meeting = get_object_or_404(Meeting, workspace=workspace, meeting_code__iexact=clean_code)

    if meeting.host != request.user and not request.membership.can_manage_content:
        return HttpResponseForbidden("Only the meeting host or workspace manager can re-open this meeting.")

    if meeting.status == MeetingStatus.CANCELLED:
        messages.error(request, "Cancelled meetings cannot be re-opened.")
        return redirect('meetings:meeting_detail', slug=workspace.slug, meeting_code=meeting.meeting_code)

    meeting.status = MeetingStatus.LIVE
    meeting.actual_end = None
    meeting.empty_since = None
    if not meeting.actual_start:
        meeting.actual_start = timezone.now()
    meeting.save(update_fields=['status', 'actual_end', 'actual_start', 'empty_since', 'updated_at'])
    record_participant_join(meeting, request.user)

    messages.success(request, f"Meeting '{meeting.title}' has been re-opened.")
    return redirect('meetings:meeting_room', slug=workspace.slug, meeting_code=meeting.meeting_code)


@workspace_member_required
@require_POST
def meeting_rsvp_view(request, slug, meeting_code):
    """
    Allow invited workspace members to accept or decline a scheduled meeting invitation.
    """
    workspace = request.workspace
    clean_code = _clean_code(meeting_code)
    meeting = get_object_or_404(Meeting, workspace=workspace, meeting_code__iexact=clean_code)

    meet_allowed, restriction = check_user_meet_access(request.user)
    if not meet_allowed and restriction:
        return _render_meet_restricted(request, restriction)

    allowed, denial_reason = user_can_access_meeting(meeting, request.user)
    if not allowed:
        raise PermissionDenied(denial_reason)

    if meeting.status in (MeetingStatus.CANCELLED, MeetingStatus.ENDED):
        messages.error(request, "Cannot RSVP to a cancelled or ended meeting.")
        return redirect('meetings:meeting_detail', slug=workspace.slug, meeting_code=meeting.meeting_code)

    decision = (request.POST.get('status') or '').strip().upper()
    if decision not in ('ACCEPTED', 'TENTATIVE', 'DECLINED'):
        messages.error(request, "Invalid RSVP choice.")
        return redirect('meetings:meeting_detail', slug=workspace.slug, meeting_code=meeting.meeting_code)

    from calendars.services import apply_meeting_or_event_rsvp
    apply_meeting_or_event_rsvp(request.user, decision, meeting=meeting)

    decision_label = {'ACCEPTED': 'Accepted', 'TENTATIVE': 'Maybe', 'DECLINED': 'Declined'}[decision]
    messages.success(
        request,
        f"RSVP updated to {decision_label} for '{meeting.title}'."
    )
    return redirect('meetings:meeting_detail', slug=workspace.slug, meeting_code=meeting.meeting_code)


@workspace_member_required
def meeting_history_view(request, slug):
    """
    Chronological meeting history view with search, meeting type filter, and pagination.
    Defaults to Scheduled & Instant conferences; includes a privacy-scoped 'chat_calls' tab
    showing only 1-on-1 & channel calls the current user participated in.
    """
    workspace = request.workspace
    membership = request.membership

    # Auto-close stale or abandoned live meetings first
    cleanup_stale_meetings(workspace)

    scope = request.GET.get('scope', 'meetings').strip().lower()
    if scope not in ('meetings', 'chat_calls'):
        scope = 'meetings'

    meethub_meetings = get_meethub_meetings_queryset(workspace)
    my_chat_calls_qs = Meeting.objects.filter(
        workspace=workspace
    ).filter(
        Q(meeting_type=MeetingType.CHAT_CALL) |
        Q(channel__isnull=False) |
        Q(call_sessions__isnull=False)
    ).filter(
        Q(host=request.user) |
        Q(call_sessions__caller=request.user) |
        Q(call_sessions__recipient=request.user) |
        Q(channel__is_private=False) |
        Q(channel__memberships__user=request.user)
    ).distinct()

    active_base_qs = my_chat_calls_qs if scope == 'chat_calls' else meethub_meetings
    meetings_qs = active_base_qs.select_related('host', 'channel').prefetch_related(
        'participants__user',
        'call_sessions__caller',
        'call_sessions__recipient',
    )

    q = request.GET.get('q', '').strip()
    if q:
        meetings_qs = meetings_qs.filter(
            Q(title__icontains=q) |
            Q(meeting_code__icontains=q) |
            Q(description__icontains=q)
        )

    m_type = request.GET.get('type', '').strip()
    if m_type and m_type != 'all':
        meetings_qs = meetings_qs.filter(meeting_type=m_type)

    status_filter = request.GET.get('status', '').strip()
    if status_filter and status_filter != 'all':
        meetings_qs = meetings_qs.filter(status=status_filter)

    # Order newest first
    meetings_qs = meetings_qs.order_by('-created_at')

    paginator = Paginator(meetings_qs, 12)
    page_number = request.GET.get('page', 1)
    try:
        page_obj = paginator.page(page_number)
    except (PageNotAnInteger, EmptyPage):
        page_obj = paginator.page(1)

    status_counts = {
        'all': active_base_qs.count(),
        'live': active_base_qs.filter(status=MeetingStatus.LIVE).count(),
        'scheduled': active_base_qs.filter(status=MeetingStatus.SCHEDULED).count(),
        'completed': active_base_qs.filter(status=MeetingStatus.ENDED).count(),
        'cancelled': active_base_qs.filter(status=MeetingStatus.CANCELLED).count(),
    }

    total_count = active_base_qs.count()
    completed_meetings = active_base_qs.filter(status=MeetingStatus.ENDED)
    total_minutes = sum([m.duration_minutes or 30 for m in completed_meetings])
    total_hours = round(total_minutes / 60.0, 1) if total_minutes else 0.0
    avg_minutes = round(total_minutes / completed_meetings.count()) if completed_meetings.exists() else 0

    stats_summary = {
        'total_meetings': total_count,
        'total_hours': total_hours,
        'avg_duration': avg_minutes,
        'completed_count': completed_meetings.count(),
    }

    context = {
        'workspace': workspace,
        'membership': membership,
        'meetings': page_obj,
        'page_obj': page_obj,
        'total_meetings_count': total_count,
        'chat_calls_count': my_chat_calls_qs.count(),
        'hub_meetings_count': meethub_meetings.count(),
        'current_scope': scope,
        'status_counts': status_counts,
        'stats_summary': stats_summary,
        'current_q': q,
        'current_type': m_type,
        'current_status': status_filter,
        'meeting_types': MeetingType.choices,
        'meeting_statuses': MeetingStatus.choices,
        'MeetingType': MeetingType,
        'MeetingStatus': MeetingStatus,
    }
    return render(request, 'meetings/meeting_history.html', context)


@workspace_member_required
def meeting_ping_api(request, slug, meeting_code):
    """
    Heartbeat and presence ping API from meeting room.
    Records active session or user departure, updates hand raise state,
    and checks if the participant has been ejected.
    """
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    workspace = request.workspace
    clean_code = _clean_code(meeting_code)
    meeting = Meeting.objects.filter(workspace=workspace, meeting_code__iexact=clean_code).first()
    if not meeting:
        return JsonResponse({'success': False, 'error': 'Meeting not found', 'status': 'ended'})

    meet_allowed, restriction = check_user_meet_access(request.user)
    if not meet_allowed and restriction:
        return _render_meet_restricted(request, restriction)

    allowed, denial_reason = user_can_access_meeting(meeting, request.user)
    if not allowed:
        return JsonResponse({'success': False, 'error': denial_reason, 'status': 'forbidden'}, status=403)

    # Enforce lazy 600s empty-room grace expiry before accepting heartbeats
    if expire_meeting_if_grace_elapsed(meeting):
        return JsonResponse({
            'success': False,
            'error': 'This meeting has ended.',
            'status': 'ended',
            'redirect_url': reverse('meetings:meet_hub', kwargs={'slug': workspace.slug}),
        })
    meeting.refresh_from_db()

    # Check if this user was removed by the host
    current_participant = MeetingParticipant.objects.filter(meeting=meeting, user=request.user).order_by('-joined_at').first()
    if current_participant and current_participant.is_removed:
        return JsonResponse({
            'success': False,
            'status': 'removed',
            'error': 'You have been removed from this meeting by the host.',
            'redirect_url': reverse('meetings:meet_hub', kwargs={'slug': workspace.slug})
        })

    import json
    action = 'ping'
    hand_raised = None
    if request.content_type == 'application/json' and request.body:
        try:
            payload = json.loads(request.body)
            action = payload.get('action', 'ping')
            if 'hand_raised' in payload:
                hand_raised = bool(payload['hand_raised'])
        except Exception:
            action = 'ping'
    else:
        action = request.POST.get('action') or 'ping'
        if 'hand_raised' in request.POST:
            hand_raised = request.POST.get('hand_raised') in ['true', '1', True]

    if action == 'leave':
        record_participant_leave(meeting, request.user, start_grace_if_empty=True)
        # Only 1-on-1 CallSession calls conclude immediately when either party leaves;
        # regular/instant meetings use the 600s empty_since grace window.
        if CallSession.objects.filter(meeting=meeting).exists():
            end_meeting(meeting, request.user)
            channel_layer = get_channel_layer()
            if channel_layer:
                async_to_sync(channel_layer.group_send)(
                    f"meeting_{meeting.id}",
                    {
                        "type": "room_call_ended",
                        "message": f"{request.user.full_name or request.user.email} has ended the call.",
                    }
                )
        else:
            expire_meeting_if_grace_elapsed(meeting)
    else:
        if not is_private_chat_call(meeting) and not has_meeting_admission(request.session, meeting):
            return JsonResponse({
                'success': False,
                'status': 'admission_required',
                'error': 'Please join through the pre-join screen before connecting.',
            }, status=403)
        # Renew admission on authorized active participant heartbeats (never grants new admission)
        if not is_private_chat_call(meeting):
            grant_meeting_admission(request.session, meeting)
        p = record_participant_join(
            meeting,
            request.user,
            client_meta=parse_client_metadata(request.META.get('HTTP_USER_AGENT', '')),
        )
        # Handle hand raise actions
        if action == 'raise_hand':
            p.is_hand_raised = True
            p.save(update_fields=['is_hand_raised'])
        elif action == 'lower_hand':
            p.is_hand_raised = False
            p.save(update_fields=['is_hand_raised'])
        elif hand_raised is not None:
            p.is_hand_raised = hand_raised
            p.save(update_fields=['is_hand_raised'])

        # Touch meeting updated_at so heartbeat freshness is preserved
        meeting.save(update_fields=['updated_at'])

    active_participants = []
    for p in meeting.participants.filter(left_at__isnull=True, is_removed=False).select_related('user').order_by('joined_at'):
        p_name = p.user.full_name or p.user.get_full_name() or p.user.username or p.user.email.split('@')[0]
        initials = ''.join([part[0].upper() for part in p_name.split()[:2]]) or p_name[:1].upper()
        p_is_host = (p.role == ParticipantRole.HOST or p.user == meeting.host)
        p_role_label = 'Meeting host' if p_is_host else 'Contributor'
        p_avatar = p.user.avatar if getattr(p.user, 'avatar', None) and not p.user.avatar.startswith('preset:') else ''
        active_participants.append({
            'id': str(p.user.id),
            'name': p_name,
            'initials': initials,
            'email': p.user.email,
            'avatar': p_avatar,
            'role': p_role_label,
            'is_self': (p.user == request.user),
            'is_hand_raised': p.is_hand_raised,
        })

    return JsonResponse({
        'success': True,
        'status': meeting.status,
        'active_count': len(active_participants),
        'participants': active_participants,
        'duration_display': meeting.duration_display
    })


@workspace_member_required
def meeting_remove_participant_api(request, slug, meeting_code, user_id=None):
    """
    Host action to eject/remove an attendee from the active meeting.
    Accepts user_id from URL parameter, form POST, or JSON body.
    """
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    workspace = request.workspace
    clean_code = _clean_code(meeting_code)
    meeting = Meeting.objects.filter(workspace=workspace, meeting_code__iexact=clean_code).first()
    if not meeting:
        return JsonResponse({'success': False, 'status': 'error', 'error': 'Meeting not found'}, status=404)

    is_host = (meeting.host == request.user or request.membership.can_manage_content)
    if not is_host:
        return JsonResponse({'success': False, 'status': 'error', 'error': 'Only the meeting host can remove participants.'}, status=403)

    target_user_id = user_id or request.POST.get('user_id')
    if not target_user_id:
        try:
            body = json.loads(request.body.decode('utf-8'))
            target_user_id = body.get('user_id')
        except Exception:
            pass

    if not target_user_id:
        return JsonResponse({'success': False, 'status': 'error', 'error': 'Missing user_id parameter.'}, status=400)

    target_participant = MeetingParticipant.objects.filter(
        meeting=meeting,
        user_id=target_user_id,
        left_at__isnull=True
    ).first()

    if target_participant:
        now = timezone.now()
        target_participant.is_removed = True
        target_participant.removed_at = now
        target_participant.left_at = now
        target_participant.is_hand_raised = False
        target_participant.save(update_fields=['is_removed', 'removed_at', 'left_at', 'is_hand_raised'])

    return JsonResponse({'success': True, 'status': 'ok', 'message': 'Participant removed from meeting.'})


@workspace_member_required
def meeting_end_api(request, slug, meeting_code):
    """
    Host action to end meeting for all, or participant leave action.
    Properly finalizes attendance for the participant, cleans up presence,
    and transitions empty instant meetings or authorized end requests to ENDED.
    """
    if request.method != 'POST':
        return HttpResponseBadRequest("POST required")

    workspace = request.workspace
    clean_code = _clean_code(meeting_code)
    meeting = Meeting.objects.filter(workspace=workspace, meeting_code__iexact=clean_code).first()
    redirect_url = reverse('meetings:meet_hub', kwargs={'slug': workspace.slug})
    if not meeting:
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.content_type == 'application/json':
            return JsonResponse({'success': True, 'redirect_url': redirect_url, 'message': 'Meeting not found or already ended.'})
        return redirect(redirect_url)

    meet_allowed, restriction = check_user_meet_access(request.user)
    if not meet_allowed and restriction:
        return _render_meet_restricted(request, restriction)

    allowed, denial_reason = user_can_access_meeting(meeting, request.user)
    if not allowed:
        return JsonResponse({'success': False, 'error': denial_reason}, status=403)

    # Determine action ('leave' vs 'end') and whether this is a page unload / beacon
    action = 'leave'
    is_unload = False
    if request.content_type == 'application/json' or request.headers.get('x-requested-with') == 'XMLHttpRequest':
        try:
            import json
            data = json.loads(request.body.decode('utf-8')) if request.body else {}
            action = data.get('action', 'leave')
            is_unload = bool(data.get('is_unload', False))
        except Exception:
            action = 'leave'
    else:
        action = request.POST.get('action', 'leave')
        is_unload = request.POST.get('is_unload') in ('true', '1', True)

    is_host_or_manager = (meeting.host == request.user or request.membership.can_manage_content)
    has_call_session = CallSession.objects.filter(meeting=meeting).exists()

    if action == 'end':
        if not is_host_or_manager:
            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.content_type == 'application/json':
                return JsonResponse({
                    'success': False,
                    'error': 'Only the meeting host or workspace manager can end the meeting for all participants.'
                }, status=403)
            messages.error(request, "Only the meeting host or manager can end the meeting for all participants.")
            return redirect(redirect_url)

        clear_meeting_admission(request.session, meeting.meeting_code)
        end_meeting(meeting, request.user)
        channel_layer = get_channel_layer()
        if channel_layer:
            async_to_sync(channel_layer.group_send)(
                f"meeting_{meeting.id}",
                {
                    "type": "room_meeting_ended",
                    "message": f"{request.user.full_name or request.user.email} ended the meeting.",
                }
            )
            async_to_sync(channel_layer.group_send)(
                f"meeting_{meeting.id}",
                {
                    "type": "room_call_ended",
                    "message": f"{request.user.full_name or request.user.email} ended the meeting.",
                }
            )
        messages.success(request, f"Meeting '{meeting.title}' has ended.")
    else:
        # MEET-PREJOIN-01: Ignore leave beacons from users who never completed pre-join admission
        has_active_participant = MeetingParticipant.objects.filter(
            meeting=meeting,
            user=request.user,
            left_at__isnull=True,
        ).exists()
        if not is_private_chat_call(meeting) and not has_meeting_admission(request.session, meeting) and not has_active_participant:
            return JsonResponse({
                'success': True,
                'status': 'not_joined',
                'redirect_url': redirect_url,
            })
        # Action is 'leave': Participant leaves conference
        # Check multi-tab presence BEFORE clearing shared session admission
        from core.cache_utils import safe_cache_get
        active_sockets = safe_cache_get(f"meeting_{meeting.id}_user_{request.user.id}_sockets", 0) or 0

        # If user still has other active tabs or sockets in this meeting (e.g. Pop-out window),
        # preserve shared admission and do not mark them as left or end the meeting.
        if active_sockets > 0:
            if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.content_type == 'application/json':
                return JsonResponse({
                    'success': True,
                    'action': 'leave',
                    'active_sockets': active_sockets,
                    'message': 'Secondary tab closed; active meeting preserved in remaining window.',
                    'redirect_url': redirect_url
                })
            return redirect(redirect_url)

        if not is_unload:
            clear_meeting_admission(request.session, meeting.meeting_code)
        record_participant_leave(meeting, request.user)

        # Notify room peers via Channels
        channel_layer = get_channel_layer()
        if channel_layer:
            async_to_sync(channel_layer.group_send)(
                f"meeting_{meeting.id}",
                {
                    "type": "room_peer_left",
                    "peer_id": str(request.user.id),
                    "peer_name": request.user.full_name or request.user.username or request.user.email,
                }
            )

        if is_unload:
            # For reload / refresh beacon (F5), preserve the meeting session so refreshing doesn't terminate it
            pass
        elif has_call_session:
            # 1-on-1 direct call concludes when either participant leaves explicitly
            end_meeting(meeting, request.user)
            channel_layer = get_channel_layer()
            if channel_layer:
                async_to_sync(channel_layer.group_send)(
                    f"meeting_{meeting.id}",
                    {
                        "type": "room_call_ended",
                        "message": f"{request.user.full_name or request.user.email} has ended the call.",
                    }
                )
            messages.success(request, f"Call '{meeting.title}' has ended.")
        else:
            # Ensure empty_since was recorded only once when room became empty,
            # and lazily expire only if the 600s grace window has already elapsed.
            expire_meeting_if_grace_elapsed(meeting)
            messages.info(request, "You have left the meeting.")

    participant = meeting.participants.filter(user=request.user).order_by('-joined_at').first()
    duration_sec = participant.duration_seconds if participant else 0

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.content_type == 'application/json':
        return JsonResponse({
            'success': True,
            'redirect_url': redirect_url,
            'action': action,
            'duration_seconds': duration_sec,
            'message': 'Attendance finalized.'
        })

    return redirect(redirect_url)


# ==============================================================================
# MEET HUB M1 — REAL-TIME CALL SESSION HTTP APIS
# ==============================================================================

@workspace_member_required
@require_POST
def call_initiate_api(request, slug):
    """
    HTTP API to initiate a 1-on-1 audio/video call session.
    Returns call_id, meeting_code, and room_url.
    """
    workspace = request.workspace
    try:
        data = json.loads(request.body) if request.body else request.POST
    except (json.JSONDecodeError, ValueError):
        data = request.POST

    recipient_id = data.get('recipient_id')
    call_mode = (data.get('call_mode') or 'VIDEO').upper()
    conversation_id = data.get('conversation_id')

    if not recipient_id:
        return JsonResponse({'success': False, 'error': 'recipient_id is required.'}, status=400)

    from django.contrib.auth import get_user_model
    User = get_user_model()
    recipient = get_object_or_404(User, id=recipient_id)

    conversation = None
    if conversation_id:
        conversation = DirectMessageConversation.objects.filter(id=conversation_id, workspace=workspace).first()

    try:
        session = initiate_call_session(
            workspace=workspace,
            caller=request.user,
            recipient=recipient,
            call_mode=call_mode,
            conversation=conversation
        )
        room_url = reverse('meetings:meeting_room', kwargs={'slug': workspace.slug, 'meeting_code': session.meeting.meeting_code})
        return JsonResponse({
            'success': True,
            'call_id': str(session.id),
            'meeting_code': session.meeting.meeting_code,
            'room_url': room_url,
        })
    except ValidationError as e:
        err_msg = e.message if hasattr(e, 'message') else str(e)
        status_code = 409 if any(
            kw in err_msg.lower()
            for kw in ('already', 'busy', 'ringing', 'another call', 'active meeting')
        ) else 400
        return JsonResponse({'success': False, 'error': err_msg}, status=status_code)
    except PermissionError as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=403)
    except Exception as e:
        logger.exception("Unexpected error initiating call session: %s", e)
        return JsonResponse({'success': False, 'error': 'Unable to initiate call right now.'}, status=500)


@workspace_member_required
@require_POST
def call_accept_api(request, slug, call_id):
    """
    HTTP API for recipient to accept an incoming call.
    Transitions CallSession from RINGING to ACCEPTED.
    """
    try:
        success, msg, room_url = accept_call_session(call_id, request.user)
        if success:
            return JsonResponse({'success': True, 'room_url': room_url})
        return JsonResponse({'success': False, 'error': msg}, status=400)
    except PermissionError as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=403)
    except Exception as e:
        logger.exception("Unexpected error accepting call %s: %s", call_id, e)
        return JsonResponse({'success': False, 'error': 'Unable to accept call right now.'}, status=500)


@workspace_member_required
@require_POST
def call_decline_api(request, slug, call_id):
    """
    HTTP API for recipient to decline an incoming call.
    Transitions CallSession from RINGING to DECLINED.
    """
    reason = request.POST.get('reason', 'declined')
    reason_val = CallEndedReason.BUSY if reason == 'busy' else CallEndedReason.DECLINED
    try:
        success, msg = decline_call_session(call_id, request.user, reason=reason_val)
        if success:
            return JsonResponse({'success': True, 'message': msg})
        return JsonResponse({'success': False, 'error': msg}, status=400)
    except PermissionError as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=403)
    except Exception as e:
        logger.exception("Unexpected error declining call %s: %s", call_id, e)
        return JsonResponse({'success': False, 'error': 'Unable to decline call right now.'}, status=500)


@workspace_member_required
@require_POST
def call_cancel_api(request, slug, call_id):
    """
    HTTP API for caller to cancel an outgoing ringing call.
    Transitions CallSession from RINGING to CANCELLED.
    """
    try:
        success, msg = cancel_call_session(call_id, request.user)
        if success:
            return JsonResponse({'success': True, 'message': msg})
        return JsonResponse({'success': False, 'error': msg}, status=400)
    except PermissionError as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=403)
    except Exception as e:
        logger.exception("Unexpected error cancelling call %s: %s", call_id, e)
        return JsonResponse({'success': False, 'error': 'Unable to cancel call right now.'}, status=500)


@workspace_member_required
def call_status_api(request, slug, call_id):
    """
    HTTP API to inspect current state of a CallSession with server-authoritative TTLs.
    """
    from .services import CALL_RINGING_TIMEOUT_SECONDS, CALL_ACCEPTED_JOIN_GRACE_SECONDS, reconcile_and_prune_stale_calls
    workspace = request.workspace
    session = get_object_or_404(CallSession, id=call_id, workspace=workspace)
    if request.user.id not in (session.caller_id, session.recipient_id):
        return HttpResponseForbidden("Not a participant in this call.")

    reconcile_and_prune_stale_calls(request.user)
    session.refresh_from_db()

    now = timezone.now()
    remaining_ttl = 0
    if session.status == CallStatus.RINGING:
        elapsed = (now - (session.ringing_at or session.created_at)).total_seconds()
        remaining_ttl = max(0, int(round(CALL_RINGING_TIMEOUT_SECONDS - elapsed)))
    elif session.status == CallStatus.ACCEPTED:
        elapsed = (now - (session.accepted_at or session.created_at)).total_seconds()
        remaining_ttl = max(0, int(round(CALL_ACCEPTED_JOIN_GRACE_SECONDS - elapsed)))

    room_url = reverse('meetings:meeting_room', kwargs={'slug': workspace.slug, 'meeting_code': session.meeting.meeting_code})
    return JsonResponse({
        'call_id': str(session.id),
        'status': session.status,
        'ended_reason': session.ended_reason,
        'meeting_code': session.meeting.meeting_code,
        'room_url': room_url,
        'timeout_seconds': CALL_RINGING_TIMEOUT_SECONDS,
        'remaining_ttl_seconds': remaining_ttl,
        'duration_display': session.meeting.duration_display if session.meeting else '—',
    })



