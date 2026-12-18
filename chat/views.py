import datetime
import json
import logging
import re
import uuid
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse, HttpResponseForbidden, HttpResponseRedirect, HttpResponse, Http404, FileResponse
from django.core.files.storage import default_storage
from files.services import SupabaseStorageService
from django.views.decorators.http import require_POST
from django.db import transaction
from django.db.models import Q, Max, Count
from django.utils import timezone
from django.contrib.auth import get_user_model
from accounts.models import ApprovalStatus

from django.core.exceptions import PermissionDenied, ValidationError
from workspaces.models import Workspace, WorkspaceMembership, MembershipStatus, WorkspaceRole
from workspaces.permissions import workspace_member_required
from .models import (
    Channel, ChannelMembership, ChannelRole, PostingPermission,
    DirectMessageConversation, Message, MessageAttachment, MessageReaction
)
from .forms import ChannelForm, MessageForm
from .services import (
    ensure_default_channels, get_or_create_dm_conversation,
    post_channel_message, post_direct_message,
    edit_message, delete_message_for_everyone,
    compute_message_receipt_summary, record_message_receipts,
    serialize_chat_message, broadcast_chat_message,
    broadcast_message_edited, broadcast_message_deleted, broadcast_receipt_updated,
    toggle_pin_message, toggle_reaction, mark_channel_as_read,
    is_default_channel, can_manage_channel, can_delete_channel,
    add_channel_member, remove_channel_member, leave_channel, delete_channel,
    process_and_save_channel_avatar
)

User = get_user_model()
logger = logging.getLogger(__name__)


def get_chat_sidebar_context(workspace, user):
    """
    Common sidebar context for all chat views: channels list, DM threads, active team members.
    """
    ensure_default_channels(workspace, creator=user)

    # User's accessible channels
    membership = workspace.get_user_membership(user)
    is_privileged = membership and (membership.is_admin or membership.is_manager)

    if is_privileged:
        channels = workspace.channels.all().order_by('name')
    else:
        channels = workspace.channels.filter(
            Q(is_private=False) | Q(memberships__user=user)
        ).distinct().order_by('name')

    # DM Conversations involving user (prefetch messages + attachments to avoid N+1 queries)
    dm_conversations = DirectMessageConversation.objects.filter(
        workspace=workspace
    ).filter(
        Q(participant1=user) | Q(participant2=user)
    ).select_related('participant1', 'participant2').prefetch_related('messages__attachments').order_by('-updated_at')

    # Process DM items with other participant
    formatted_dms = []
    for dm in dm_conversations:
        other_user = dm.get_other_participant(user)
        msgs = list(dm.messages.all())
        last_msg = max(msgs, key=lambda m: (m.created_at, str(m.id))) if msgs else None
        formatted_dms.append({
            'conversation': dm,
            'other_user': other_user,
            'last_message': last_msg,
        })

    # Workspace team members for sidebar status
    active_members = workspace.memberships.filter(
        status=MembershipStatus.ACTIVE
    ).exclude(user=user).select_related('user')

    return {
        'channels': channels,
        'formatted_dms': formatted_dms,
        'active_members': active_members,
    }


@login_required
def chat_router(request):
    """
    Route /chat/ to active workspace's chat home or general channel.
    """
    workspace = getattr(request, 'workspace', None)
    if not workspace:
        first_membership = request.user.workspace_memberships.filter(status=MembershipStatus.ACTIVE).first()
        if first_membership:
            workspace = first_membership.workspace
        else:
            return redirect('workspaces:dashboard_router')

    return redirect('chat:chat_home', slug=workspace.slug)


@workspace_member_required
def chat_home_view(request, slug):
    """
    Chat Home Dashboard matching Panel 1 of mockup:
    - Welcome banner
    - 4 Metric cards (Total Channels, Total Members, Unread Messages, Mentions)
    - Recent Conversations table
    - Mentions card
    - Quick Actions (Start DM, Create Channel, Shared Files)
    """
    workspace = request.workspace
    user = request.user
    sidebar_ctx = get_chat_sidebar_context(workspace, user)

    # 4 Metric Cards with Real Authorized Data
    total_channels = workspace.channels.count()
    total_members = workspace.memberships.filter(status=MembershipStatus.ACTIVE).count()

    user_channels = sidebar_ctx.get('channels', [])

    # Calculate real unread messages count across user's channels
    unread_messages_count = 0
    channel_memberships = ChannelMembership.objects.filter(channel__workspace=workspace, user=user).select_related('channel')
    for cm in channel_memberships:
        unread_messages_count += Message.objects.filter(
            channel=cm.channel,
            created_at__gt=cm.last_read_at,
            is_deleted=False
        ).exclude(sender=user).count()

    # Calculate real user mentions count
    mention_queries = [Q(content__icontains=f"@{user.email}")]
    email_local = user.email.split('@')[0] if '@' in user.email else ''
    if email_local:
        mention_queries.append(Q(content__icontains=f"@{email_local}"))
    if getattr(user, 'username', ''):
        mention_queries.append(Q(content__icontains=f"@{user.username}"))
    if getattr(user, 'contributor_id', ''):
        mention_queries.append(Q(content__icontains=f"@{user.contributor_id}"))
    if user.first_name:
        mention_queries.append(Q(content__icontains=f"@{user.first_name}"))
    if getattr(user, 'full_name', ''):
        mention_queries.append(Q(content__icontains=f"@{user.full_name}"))

    user_mention_q = mention_queries[0]
    for q_item in mention_queries[1:]:
        user_mention_q |= q_item

    mentions_count = Message.objects.filter(
        Q(workspace=workspace) & user_mention_q & Q(is_deleted=False)
    ).count()

    # Recent Channel Activity: Only authorized channels, ordered chronologically descending
    recent_channel_messages = Message.objects.filter(
        workspace=workspace,
        channel__isnull=False,
        channel__in=user_channels,
        is_deleted=False
    ).select_related('channel', 'sender').prefetch_related('attachments').order_by('-created_at')[:8]

    first_channel_slug = user_channels[0].slug if user_channels else 'general'

    context = {
        'title': f"{workspace.name} — Chat Home — AetherSpace",
        'workspace': workspace,
        'membership': request.membership,
        'total_channels': total_channels,
        'total_members': total_members,
        'unread_messages_count': unread_messages_count,
        'mentions_count': mentions_count,
        'recent_channel_messages': recent_channel_messages,
        'first_channel_slug': first_channel_slug,
        **sidebar_ctx,
    }
    return render(request, 'chat/chat_home.html', context)


@workspace_member_required
def channel_view(request, slug, channel_slug):
    """
    Channel View matching Panel 2 of mockup:
    - Channel topic and presence header
    - Live WebSocket + HTTP message stream with reactions & attachments
    - Message input box
    - Collapsible 'About Channel' right drawer
    """
    workspace = request.workspace
    user = request.user
    sidebar_ctx = get_chat_sidebar_context(workspace, user)

    channel = get_object_or_404(Channel, workspace=workspace, slug=channel_slug)
    if not channel.has_member(user):
        return HttpResponseForbidden("You do not have permission to view this channel.")

    # Mark channel read for this user
    mark_channel_as_read(channel, user)

    # Handle standard POST (WebSocket fallback, AJAX, & file uploads)
    if request.method == 'POST':
        is_ajax = (
            request.headers.get('x-requested-with') == 'XMLHttpRequest'
            or 'application/json' in (request.headers.get('accept') or '')
        )
        content = request.POST.get('content', '')
        files = request.FILES.getlist('files')
        raw_cid = request.POST.get('client_msg_id', '').strip()
        client_msg_id = raw_cid[:64] if raw_cid else None
        try:
            msg = post_channel_message(channel, user, content=content, files=files, client_msg_id=client_msg_id)
            is_dup = getattr(msg, '_idempotent_duplicate', False)
            msg = Message.objects.select_related('sender').prefetch_related(
                'attachments', 'reactions', 'receipts__user'
            ).get(id=msg.id)
            if not is_dup:
                transaction.on_commit(lambda m=msg, cid=client_msg_id: broadcast_chat_message(m, client_msg_id=cid))
            if is_ajax:
                return JsonResponse({
                    'status': 'ok',
                    'message': serialize_chat_message(msg, client_msg_id=client_msg_id),
                })
            return redirect('chat:channel_view', slug=slug, channel_slug=channel_slug)
        except PermissionDenied as e:
            err_msg = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': err_msg}, status=403)
            messages.error(request, err_msg)
        except ValidationError as e:
            err_msg = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': err_msg}, status=400)
            messages.error(request, err_msg)
        except Exception as e:
            logger.exception("Failed to post channel message: %s", e)
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': "Failed to send message. An unexpected error occurred."}, status=500)
            messages.error(request, "Failed to send message. An unexpected error occurred.")

    # Fetch channel messages with attachments, reactions, and receipts
    messages_qs = list(channel.messages.select_related(
        'sender', 'pinned_by'
    ).prefetch_related(
        'attachments', 'reactions', 'reactions__user', 'receipts__user'
    ).order_by('created_at'))
    for m in messages_qs:
        summary = compute_message_receipt_summary(m)
        m.receipt_status = summary['receipt_status']
        m.seen_detail = summary['seen_detail']

    # Decorate consecutive messages from same sender within 5 minutes on same day
    prev_msg = None
    for msg in messages_qs:
        if (prev_msg and 
            prev_msg.sender_id == msg.sender_id and 
            (msg.created_at - prev_msg.created_at).total_seconds() < 300 and 
            prev_msg.created_at.date() == msg.created_at.date() and 
            not getattr(msg, 'content', '').startswith('CALL_INVITE:') and 
            not getattr(prev_msg, 'content', '').startswith('CALL_INVITE:')):
            msg.is_consecutive = True
        else:
            msg.is_consecutive = False
        prev_msg = msg

    can_manage = can_manage_channel(channel, user)
    can_delete = can_delete_channel(channel, user)
    is_default = is_default_channel(channel)
    user_channel_membership = channel.memberships.filter(user=user).first()

    # Active workspace members not in channel
    existing_member_ids = channel.memberships.values_list('user_id', flat=True)
    available_members = User.objects.filter(
        workspace_memberships__workspace=workspace,
        workspace_memberships__status=MembershipStatus.ACTIVE,
        is_active=True
    ).exclude(id__in=existing_member_ids).order_by('full_name', 'email')

    now = timezone.now()
    context = {
        'title': f"#{channel.name} — {workspace.name} — AetherSpace",
        'workspace': workspace,
        'membership': request.membership,
        'channel': channel,
        'chat_messages': messages_qs,
        'can_post': channel.can_post(user),
        'can_manage': can_manage,
        'can_delete': can_delete,
        'is_default': is_default,
        'user_channel_membership': user_channel_membership,
        'available_members': available_members,
        'today_date': now.date(),
        'yesterday_date': (now - datetime.timedelta(days=1)).date(),
        **sidebar_ctx,
    }
    return render(request, 'chat/channel_view.html', context)


@login_required
def direct_message_view(request, slug, user_id):
    """
    Direct Message View matching Panel 3 of mockup:
    - 1-on-1 private messaging stream
    - Other participant status & header actions
    - Live WebSocket + HTTP message posting
    - Does NOT auto-enroll external participants into the workspace membership
    """
    workspace = get_object_or_404(Workspace, slug=slug)
    current_user = request.user
    other_user = get_object_or_404(User, id=user_id)

    if other_user.id == current_user.id:
        messages.info(request, "You cannot start a direct message conversation with yourself.")
        return redirect('chat:chat_home', slug=slug)

    # Permission check: current_user must either be a workspace member
    # OR an existing participant of a DM with other_user in this workspace
    membership = workspace.get_user_membership(current_user)
    if not membership:
        has_dm = DirectMessageConversation.objects.filter(
            workspace=workspace
        ).filter(
            (Q(participant1=current_user) & Q(participant2=other_user)) |
            (Q(participant1=other_user) & Q(participant2=current_user))
        ).exists()
        if not has_dm:
            raise PermissionDenied(f"You do not have access to the '{workspace.name}' workspace.")

    sidebar_ctx = get_chat_sidebar_context(workspace, current_user)
    conversation = get_or_create_dm_conversation(workspace, current_user, other_user)

    # Handle standard POST (WebSocket fallback, AJAX, & file uploads)
    if request.method == 'POST':
        is_ajax = (
            request.headers.get('x-requested-with') == 'XMLHttpRequest'
            or 'application/json' in (request.headers.get('accept') or '')
        )
        content = request.POST.get('content', '')
        files = request.FILES.getlist('files')
        raw_cid = request.POST.get('client_msg_id', '').strip()
        client_msg_id = raw_cid[:64] if raw_cid else None
        try:
            msg = post_direct_message(conversation, current_user, content=content, files=files, client_msg_id=client_msg_id)
            is_dup = getattr(msg, '_idempotent_duplicate', False)
            msg = Message.objects.select_related('sender').prefetch_related(
                'attachments', 'reactions', 'receipts__user'
            ).get(id=msg.id)
            if not is_dup:
                transaction.on_commit(lambda m=msg, cid=client_msg_id: broadcast_chat_message(m, client_msg_id=cid))
            if is_ajax:
                return JsonResponse({
                    'status': 'ok',
                    'message': serialize_chat_message(msg, client_msg_id=client_msg_id),
                })
            return redirect('chat:direct_message', slug=slug, user_id=user_id)
        except PermissionDenied as e:
            err_msg = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': err_msg}, status=403)
            messages.error(request, err_msg)
        except ValidationError as e:
            err_msg = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': err_msg}, status=400)
            messages.error(request, err_msg)
        except Exception as e:
            logger.exception("Failed to post direct message: %s", e)
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': "Failed to send message. An unexpected error occurred."}, status=500)
            messages.error(request, "Failed to send message. An unexpected error occurred.")

    messages_qs = list(conversation.messages.select_related(
        'sender', 'sender__profile', 'recipient', 'pinned_by'
    ).prefetch_related(
        'attachments', 'reactions', 'reactions__user', 'receipts__user'
    ).order_by('created_at'))
    for m in messages_qs:
        summary = compute_message_receipt_summary(m)
        m.receipt_status = summary['receipt_status']
        m.seen_detail = summary['seen_detail']

    # Decorate consecutive messages from same sender within 5 minutes on same day
    prev_msg = None
    for msg in messages_qs:
        if (prev_msg and 
            prev_msg.sender_id == msg.sender_id and 
            (msg.created_at - prev_msg.created_at).total_seconds() < 300 and 
            prev_msg.created_at.date() == msg.created_at.date() and 
            not getattr(msg, 'content', '').startswith('CALL_INVITE:') and 
            not getattr(prev_msg, 'content', '').startswith('CALL_INVITE:')):
            msg.is_consecutive = True
        else:
            msg.is_consecutive = False
        prev_msg = msg

    now = timezone.now()
    context = {
        'title': f"{other_user.full_name or other_user.email} — Direct Message — AetherSpace",
        'workspace': workspace,
        'membership': membership,
        'conversation': conversation,
        'other_user': other_user,
        'chat_messages': messages_qs,
        'today_date': now.date(),
        'yesterday_date': (now - datetime.timedelta(days=1)).date(),
        **sidebar_ctx,
    }
    return render(request, 'chat/direct_message.html', context)


@workspace_member_required
def channel_create_view(request, slug):
    """
    Create Channel View matching Panel 4 of mockup:
    - Channel Name, Topic, Description
    - Channel Type: Public vs Private
    - Posting permissions selector
    """
    workspace = request.workspace
    user = request.user
    sidebar_ctx = get_chat_sidebar_context(workspace, user)

    if request.method == 'POST':
        form = ChannelForm(request.POST, workspace=workspace)
        if form.is_valid():
            channel = form.save(commit=False)
            channel.workspace = workspace
            channel.created_by = user
            channel.save()

            # Handle Channel Identity (curated icon or image upload)
            avatar_file = request.FILES.get('avatar_file') or request.FILES.get('avatar')
            selected_icon = request.POST.get('selected_icon', '').strip()
            avatar_url = request.POST.get('avatar_url', '').strip()

            if avatar_file:
                process_and_save_channel_avatar(channel, file_obj=avatar_file)
            elif selected_icon:
                process_and_save_channel_avatar(channel, icon_key=selected_icon)
            elif avatar_url:
                process_and_save_channel_avatar(channel, avatar_url=avatar_url)

            # Add creator as Owner of the channel
            ChannelMembership.objects.create(
                channel=channel,
                user=user,
                role=ChannelRole.OWNER
            )
            messages.success(request, f"Channel #{channel.name} created successfully!")
            return redirect('chat:channel_view', slug=slug, channel_slug=channel.slug)
    else:
        form = ChannelForm(workspace=workspace)

    context = {
        'title': f"Create Channel — {workspace.name} — AetherSpace",
        'workspace': workspace,
        'membership': request.membership,
        'form': form,
        **sidebar_ctx,
    }
    return render(request, 'chat/channel_create.html', context)


@workspace_member_required
def channel_details_view(request, slug, channel_slug):
    """
    Channel Details View matching Panel 5 of mockup:
    - Tabs: Overview, Members, Pinned, Files, Settings
    - Channel Info sidebar & Identity Configuration
    """
    workspace = request.workspace
    user = request.user
    sidebar_ctx = get_chat_sidebar_context(workspace, user)

    channel = get_object_or_404(Channel, workspace=workspace, slug=channel_slug)
    if not channel.has_member(user):
        return HttpResponseForbidden("You do not have permission to view this channel.")

    can_manage = can_manage_channel(channel, user)

    # Handle Identity update on POST
    invalid_selected_icon = None
    identity_error_msg = None

    if request.method == 'POST':
        action = request.POST.get('action', '').strip()
        if action == 'update_identity' or 'selected_icon' in request.POST or 'avatar_file' in request.FILES or request.POST.get('remove_avatar') == '1':
            if not can_manage:
                raise PermissionDenied("You do not have permission to modify channel identity.")

            avatar_file = request.FILES.get('avatar_file') or request.FILES.get('avatar')
            selected_icon = request.POST.get('selected_icon', '').strip()
            remove_avatar = request.POST.get('remove_avatar') in ['1', 'true', 'True']

            if remove_avatar:
                success, msg = process_and_save_channel_avatar(channel, remove_avatar=True)
                if success:
                    messages.success(request, msg)
                    return redirect('chat:channel_details', slug=slug, channel_slug=channel.slug)
                else:
                    messages.error(request, msg)
                    identity_error_msg = msg
            elif avatar_file:
                success, msg = process_and_save_channel_avatar(channel, file_obj=avatar_file)
                if success:
                    messages.success(request, msg)
                    return redirect('chat:channel_details', slug=slug, channel_slug=channel.slug)
                else:
                    messages.error(request, msg)
                    identity_error_msg = msg
            elif selected_icon:
                success, msg = process_and_save_channel_avatar(channel, icon_key=selected_icon)
                if success:
                    messages.success(request, msg)
                    return redirect('chat:channel_details', slug=slug, channel_slug=channel.slug)
                else:
                    messages.error(request, msg)
                    invalid_selected_icon = selected_icon
                    identity_error_msg = msg
            else:
                messages.info(request, "No identity changes were submitted.")
                return redirect('chat:channel_details', slug=slug, channel_slug=channel.slug)

    # Members list
    memberships = channel.memberships.select_related('user').order_by('-role', 'joined_at')

    # Pinned messages in channel
    pinned_messages = channel.messages.filter(is_pinned=True, is_deleted=False).select_related('sender', 'pinned_by')

    # Files in channel
    files = MessageAttachment.objects.filter(message__channel=channel, message__is_deleted=False).select_related('message', 'message__sender')

    can_delete = can_delete_channel(channel, user)
    is_default = is_default_channel(channel)
    user_channel_membership = channel.memberships.filter(user=user).first()

    # Active workspace members not in channel
    existing_member_ids = channel.memberships.values_list('user_id', flat=True)
    available_members = User.objects.filter(
        workspace_memberships__workspace=workspace,
        workspace_memberships__status=MembershipStatus.ACTIVE,
        is_active=True
    ).exclude(id__in=existing_member_ids).order_by('full_name', 'email')

    context = {
        'title': f"#{channel.name} Details — {workspace.name} — AetherSpace",
        'workspace': workspace,
        'membership': request.membership,
        'channel': channel,
        'memberships': memberships,
        'pinned_messages': pinned_messages,
        'files': files,
        'can_manage': can_manage,
        'can_delete': can_delete,
        'is_default': is_default,
        'user_channel_membership': user_channel_membership,
        'available_members': available_members,
        'invalid_selected_icon': invalid_selected_icon,
        'error_msg': identity_error_msg,
        **sidebar_ctx,
    }
    return render(request, 'chat/channel_details.html', context)


@require_POST
@workspace_member_required
def channel_delete_view(request, slug, channel_slug):
    """
    Delete a space/channel with strict permissions:
    - Default channels cannot be deleted
    - Must be workspace Admin/Manager, Channel Creator, or Channel Owner
    """
    workspace = request.workspace
    channel = get_object_or_404(Channel, workspace=workspace, slug=channel_slug)

    try:
        channel_name = delete_channel(channel, request.user)
        messages.success(request, f"Space #{channel_name} was deleted successfully.")
        return redirect('chat:chat_home', slug=slug)
    except (PermissionDenied, ValidationError) as e:
        messages.error(request, str(e))
        return redirect('chat:channel_view', slug=slug, channel_slug=channel_slug)


@require_POST
@workspace_member_required
def channel_add_members_view(request, slug, channel_slug):
    """
    Add member(s) to a space/channel.
    Accepts user_ids (list) or single user_id and role.
    Supports both standard form POST and JSON AJAX.
    """
    workspace = request.workspace
    channel = get_object_or_404(Channel, workspace=workspace, slug=channel_slug)

    user_ids = request.POST.getlist('user_ids')
    single_user_id = request.POST.get('user_id')
    if single_user_id and single_user_id not in user_ids:
        user_ids.append(single_user_id)

    role_str = request.POST.get('role', ChannelRole.MEMBER).upper()
    role = ChannelRole.ADMIN if role_str in ['ADMIN', 'OWNER'] else ChannelRole.MEMBER

    if not user_ids:
        if request.content_type == 'application/json':
            try:
                data = json.loads(request.body)
                user_ids = data.get('user_ids', [])
                if data.get('user_id'):
                    user_ids.append(data.get('user_id'))
                if data.get('role'):
                    role = ChannelRole.ADMIN if data.get('role').upper() == 'ADMIN' else ChannelRole.MEMBER
            except Exception:
                pass

    fallback_details_url = f"/chat/w/{slug}/c/{channel_slug}/details/"
    from core.utils import safe_redirect

    if not user_ids:
        if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.content_type == 'application/json':
            return JsonResponse({'status': 'error', 'message': 'No members selected.'}, status=400)
        messages.warning(request, "No members were selected to add.")
        return safe_redirect(request, request.META.get('HTTP_REFERER'), fallback=fallback_details_url)

    added_count = 0
    errors = []
    for uid in user_ids:
        try:
            target_user = User.objects.get(id=uid)
            add_channel_member(channel, target_user, request.user, role=role)
            added_count += 1
        except User.DoesNotExist:
            continue
        except (PermissionDenied, ValidationError) as e:
            logger.warning("Failed to add member %s to channel %s: %s", uid, channel.slug, e)
            errors.append("Unable to add specified member to channel.")

    if added_count > 0:
        messages.success(request, f"Added {added_count} member(s) to #{channel.name}.")
    if errors:
        messages.warning(request, " ".join(set(errors)))

    if request.headers.get('x-requested-with') == 'XMLHttpRequest' or request.content_type == 'application/json':
        return JsonResponse({'status': 'ok', 'added': added_count, 'errors': errors})

    return safe_redirect(request, request.META.get('HTTP_REFERER'), fallback=fallback_details_url)


@require_POST
@workspace_member_required
def channel_remove_member_view(request, slug, channel_slug, user_id):
    """
    Remove a member from a space/channel.
    Only authorized space managers/owners can remove members.
    """
    workspace = request.workspace
    channel = get_object_or_404(Channel, workspace=workspace, slug=channel_slug)
    target_user = get_object_or_404(User, id=user_id)

    try:
        remove_channel_member(channel, target_user, request.user)
        target_name = target_user.full_name or target_user.email
        messages.success(request, f"Removed {target_name} from #{channel.name}.")
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({'status': 'ok'})
    except (PermissionDenied, ValidationError) as e:
        logger.warning("Failed to remove member %s from channel %s: %s", user_id, channel.slug, e)
        safe_msg = "Unable to remove member from channel."
        messages.error(request, safe_msg)
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({'status': 'error', 'message': safe_msg}, status=403)

    from core.utils import safe_redirect
    return safe_redirect(request, request.META.get('HTTP_REFERER'), fallback=f"/chat/w/{slug}/c/{channel_slug}/details/")


@require_POST
@workspace_member_required
def channel_leave_view(request, slug, channel_slug):
    """
    Voluntarily leave a space/channel.
    """
    workspace = request.workspace
    channel = get_object_or_404(Channel, workspace=workspace, slug=channel_slug)

    try:
        leave_channel(channel, request.user)
        messages.info(request, f"You left #{channel.name}.")
        return redirect('chat:chat_home', slug=slug)
    except (PermissionDenied, ValidationError) as e:
        messages.error(request, str(e))
        return redirect('chat:channel_view', slug=slug, channel_slug=channel_slug)


@workspace_member_required
def pinned_assets_view(request, slug):
    """
    Pinned Assets View matching Panel 6 of mockup:
    - Filter tabs: All, Messages, Files, Links
    - Cards with pinned items, pin dates, and quick unpin actions
    """
    workspace = request.workspace
    user = request.user
    sidebar_ctx = get_chat_sidebar_context(workspace, user)

    tab = request.GET.get('tab', 'all').lower()

    pinned_messages = Message.objects.filter(
        workspace=workspace,
        is_pinned=True,
        is_deleted=False
    ).select_related('sender', 'pinned_by', 'channel', 'conversation').prefetch_related('attachments').order_by('-pinned_at')

    # Filter by user access
    visible_pinned = [m for m in pinned_messages if (
        (m.channel and m.channel.has_member(user)) or
        (m.conversation and m.conversation.has_participant(user))
    )]

    # Separate into messages, files, and links
    pinned_files = []
    pinned_links = []
    pure_messages = []

    link_regex = re.compile(r'(https?://[^\s]+)')

    for m in visible_pinned:
        has_file = m.attachments.exists()
        links = link_regex.findall(m.content)

        if has_file:
            pinned_files.append(m)
        if links:
            pinned_links.append({'message': m, 'links': links})
        if not has_file and not links:
            pure_messages.append(m)

    context = {
        'title': f"Pinned Assets — {workspace.name} — AetherSpace",
        'workspace': workspace,
        'membership': request.membership,
        'tab': tab,
        'visible_pinned': visible_pinned,
        'pinned_files': pinned_files,
        'pinned_links': pinned_links,
        'pure_messages': pure_messages,
        **sidebar_ctx,
    }
    return render(request, 'chat/pinned_assets.html', context)


@workspace_member_required
def shared_files_view(request, slug):
    """
    Shared Files Gallery matching Panel 7 of mockup:
    - Filters: All Files, Images, Documents, Archive, Others
    - File cards with icon, file name, uploader, size, download button
    """
    workspace = request.workspace
    user = request.user
    sidebar_ctx = get_chat_sidebar_context(workspace, user)

    filter_type = request.GET.get('type', 'all').lower()

    # Query all attachments from accessible channels or DMs
    attachments = MessageAttachment.objects.filter(
        message__workspace=workspace,
        message__is_deleted=False
    ).select_related('message', 'message__sender', 'message__channel', 'message__conversation').order_by('-uploaded_at')

    # Enforce access boundaries
    visible_attachments = []
    for att in attachments:
        msg = att.message
        if msg.channel and msg.channel.has_member(user):
            visible_attachments.append(att)
        elif msg.conversation and msg.conversation.has_participant(user):
            visible_attachments.append(att)

    # Filter by category
    if filter_type == 'images':
        visible_attachments = [a for a in visible_attachments if a.is_image or any(a.file_name.lower().endswith(ext) for ext in ['.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg'])]
    elif filter_type == 'documents':
        visible_attachments = [a for a in visible_attachments if any(a.file_name.lower().endswith(ext) for ext in ['.pdf', '.doc', '.docx', '.txt', '.xlsx', '.csv', '.ppt', '.pptx'])]
    elif filter_type == 'archive':
        visible_attachments = [a for a in visible_attachments if any(a.file_name.lower().endswith(ext) for ext in ['.zip', '.tar', '.gz', '.7z', '.rar'])]

    context = {
        'title': f"Shared Files — {workspace.name} — AetherSpace",
        'workspace': workspace,
        'membership': request.membership,
        'filter_type': filter_type,
        'attachments': visible_attachments,
        **sidebar_ctx,
    }
    return render(request, 'chat/shared_files.html', context)


# ==========================================
# REST / AJAX API Endpoints
# ==========================================

@require_POST
@workspace_member_required
def api_toggle_pin(request, slug, message_id):
    """API endpoint to toggle pin status on a message."""
    message = get_object_or_404(Message, id=message_id, workspace=request.workspace)
    try:
        is_pinned = toggle_pin_message(message, request.user)
        return JsonResponse({'status': 'ok', 'is_pinned': is_pinned})
    except PermissionDenied as e:
        logger.warning("Permission denied toggling pin for message %s: %s", message_id, e)
        return JsonResponse({'status': 'error', 'message': 'You do not have permission to pin messages.'}, status=403)


@require_POST
@workspace_member_required
def api_toggle_reaction(request, slug, message_id=None):
    """API endpoint to toggle an emoji reaction on a message."""
    raw_message_id = message_id or request.POST.get('message_id')
    raw_emoji = request.POST.get('emoji')

    if request.content_type == 'application/json':
        try:
            body_data = json.loads(request.body.decode('utf-8'))
            if not raw_message_id:
                raw_message_id = body_data.get('message_id')
            if raw_emoji is None:
                raw_emoji = body_data.get('emoji')
        except (json.JSONDecodeError, UnicodeDecodeError):
            pass

    if not raw_message_id:
        return JsonResponse({'status': 'error', 'message': 'Message ID is required.'}, status=400)

    try:
        val_uuid = uuid.UUID(str(raw_message_id).strip())
    except (ValueError, TypeError, AttributeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid message ID.'}, status=400)

    try:
        message = Message.objects.get(id=val_uuid, workspace=request.workspace)
    except Message.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Message not found.'}, status=404)

    emoji = (raw_emoji or '').strip()
    if not emoji:
        return JsonResponse({'status': 'error', 'message': 'Emoji is required.'}, status=400)

    try:
        added, count = toggle_reaction(message, request.user, emoji)
        return JsonResponse({'status': 'ok', 'emoji': emoji, 'added': added, 'count': count})
    except ValidationError as e:
        logger.warning("Validation error toggling reaction for message %s: %s", message.id, e)
        return JsonResponse({'status': 'error', 'message': 'Invalid reaction emoji or request format.'}, status=400)
    except PermissionDenied as e:
        logger.warning("Permission denied toggling reaction for message %s: %s", message.id, e)
        return JsonResponse({'status': 'error', 'message': 'You do not have permission to react to this message.'}, status=403)


def _build_incremental_messages_response(base_all_qs, since_id=None, limit=50):
    """
    Validate and apply a conversation-scoped message cursor (`since`) and return
    chronologically ordered serialized messages with pagination (`has_more`).
    """
    qs = base_all_qs.filter(is_deleted=False).select_related('sender').prefetch_related(
        'attachments', 'reactions', 'receipts__user'
    )
    if since_id:
        try:
            since_uuid = uuid.UUID(str(since_id).strip())
        except (ValueError, TypeError, AttributeError):
            return JsonResponse({'status': 'error', 'message': 'Invalid message cursor.'}, status=400)

        since_anchor = base_all_qs.filter(id=since_uuid).values('id', 'created_at').first()
        if not since_anchor:
            return JsonResponse({'status': 'error', 'message': 'Message cursor not found in this conversation.'}, status=400)

        qs = qs.filter(
            Q(created_at__gt=since_anchor['created_at']) |
            Q(created_at=since_anchor['created_at'], id__gt=since_anchor['id'])
        ).exclude(id=since_anchor['id'])

    rows = list(qs.order_by('created_at', 'id')[:limit + 1])
    has_more = len(rows) > limit
    rows = rows[:limit]

    payload = {
        'status': 'ok',
        'messages': [serialize_chat_message(m) for m in rows],
        'has_more': has_more,
    }
    if since_id:
        payload['deleted_ids'] = [
            str(mid) for mid in base_all_qs.filter(is_deleted=True).order_by('-created_at').values_list('id', flat=True)[:200]
        ]

    return JsonResponse(payload)


@workspace_member_required
def api_channel_messages(request, slug, channel_slug):
    """
    JSON endpoint for reconnect recovery and polling fallback if WebSocket is unavailable.
    """
    channel = get_object_or_404(Channel, workspace=request.workspace, slug=channel_slug)
    if not channel.has_member(request.user):
        return JsonResponse({'status': 'error', 'message': 'Forbidden'}, status=403)

    since_id = request.GET.get('since')
    return _build_incremental_messages_response(channel.messages, since_id=since_id)


@login_required
def api_direct_messages(request, slug, user_id):
    """
    JSON endpoint for DM reconnect recovery and polling fallback if WebSocket is unavailable.
    """
    workspace = get_object_or_404(Workspace, slug=slug)
    current_user = request.user
    other_user = get_object_or_404(User, id=user_id)

    membership = workspace.get_user_membership(current_user)
    conversation = DirectMessageConversation.objects.filter(
        workspace=workspace
    ).filter(
        (Q(participant1=current_user) & Q(participant2=other_user)) |
        (Q(participant1=other_user) & Q(participant2=current_user))
    ).first()

    if not conversation:
        if membership:
            return JsonResponse({'status': 'ok', 'messages': [], 'has_more': False})
        raise PermissionDenied("You do not have access to this conversation.")

    since_id = request.GET.get('since')
    return _build_incremental_messages_response(conversation.messages, since_id=since_id)


@workspace_member_required
def api_search_users(request, slug):
    """
    Real-time database user search for direct messaging.
    Searches all registered users in the database by name, email, or username.
    Strictly returns an empty list when query is empty.
    """
    q = request.GET.get('q', '').strip()
    if not q:
        return JsonResponse({'status': 'ok', 'users': []})

    workspace = request.workspace
    current_user = request.user

    users_qs = User.objects.exclude(id=current_user.id).filter(
        approval_status=ApprovalStatus.APPROVED,
        is_active=True
    ).filter(
        Q(contributor_id__icontains=q) |
        Q(full_name__icontains=q) |
        Q(email__icontains=q) |
        Q(username__icontains=q)
    ).order_by('full_name', 'email')[:20]

    users_list = list(users_qs)
    workspace_memberships = {
        m.user_id: m for m in WorkspaceMembership.objects.filter(
            workspace=workspace,
            user__in=users_list,
            status=MembershipStatus.ACTIVE
        )
    }

    results = []
    for u in users_list:
        mem = workspace_memberships.get(u.id)
        results.append({
            'id': str(u.id),
            'contributor_id': u.contributor_id or '',
            'name': u.full_name or u.email.split('@')[0],
            'email': u.email,
            'avatar': str(u.avatar) if u.avatar and not u.avatar.startswith('preset:') else '',
            'initial': (u.first_name[:1] if u.first_name else u.email[:1]).upper(),
            'is_member': mem is not None,
            'role_display': 'Workspace Member' if mem is not None else 'Direct Chat',
            'workspace_role': mem.get_role_display() if mem else '',
            'system_role': u.get_role_display() if hasattr(u, 'get_role_display') else str(u.role),
            'dm_url': f"/chat/w/{workspace.slug}/dm/{u.id}/"
        })

    return JsonResponse({'status': 'ok', 'users': results})


def _get_authorized_message_for_user(workspace_slug, message_id, user):
    workspace = get_object_or_404(Workspace, slug=workspace_slug)
    msg = get_object_or_404(
        Message.objects.select_related('workspace', 'channel', 'conversation', 'sender')
        .prefetch_related('attachments', 'reactions', 'receipts__user'),
        id=message_id,
        workspace=workspace,
    )
    if msg.channel:
        if not msg.channel.has_member(user):
            raise PermissionDenied("You do not have access to this channel.")
    elif msg.conversation:
        if not msg.conversation.has_participant(user):
            raise PermissionDenied("You do not have access to this conversation.")
    else:
        raise PermissionDenied("Message has no valid conversation.")
    return msg


@login_required
@require_POST
def api_edit_message(request, slug, message_id):
    """HTTP fallback endpoint for sender-only message editing."""
    try:
        msg = _get_authorized_message_for_user(slug, message_id, request.user)
        if request.content_type and 'application/json' in request.content_type:
            payload = json.loads(request.body.decode('utf-8') or '{}')
            new_content = payload.get('content', '')
        else:
            new_content = request.POST.get('content', '')

        edit_message(msg, request.user, new_content)
        msg = Message.objects.select_related('sender', 'channel', 'conversation').prefetch_related(
            'attachments', 'reactions', 'receipts__user'
        ).get(id=msg.id)
        transaction.on_commit(lambda m=msg: broadcast_message_edited(m))
        return JsonResponse({'status': 'ok', 'message': serialize_chat_message(msg)})
    except PermissionDenied as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=403)
    except ValidationError as e:
        err_msg = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
        return JsonResponse({'status': 'error', 'message': err_msg}, status=400)


@login_required
@require_POST
def api_delete_message(request, slug, message_id):
    """HTTP fallback endpoint for sender-only soft deletion for everyone."""
    try:
        msg = _get_authorized_message_for_user(slug, message_id, request.user)
        delete_message_for_everyone(msg, request.user)
        transaction.on_commit(lambda m=msg: broadcast_message_deleted(m))
        return JsonResponse({
            'status': 'ok',
            'message_id': str(msg.id),
            'is_deleted': True,
            'deleted_at': msg.deleted_at.isoformat() if msg.deleted_at else None,
        })
    except PermissionDenied as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=403)
    except ValidationError as e:
        err_msg = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
        return JsonResponse({'status': 'error', 'message': err_msg}, status=400)


@login_required
@require_POST
def api_ack_receipts(request, slug):
    """Persist recipient-acknowledged Delivered and/or Seen receipts via HTTP."""
    workspace = get_object_or_404(Workspace, slug=slug)
    try:
        payload = json.loads(request.body.decode('utf-8') or '{}')
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'status': 'error', 'message': 'Invalid JSON payload.'}, status=400)

    message_ids = payload.get('message_ids') or []
    kind = str(payload.get('kind') or '').strip().lower()
    channel_id = payload.get('channel_id')
    conversation_id = payload.get('conversation_id')

    if kind not in ('delivered', 'seen'):
        return JsonResponse({'status': 'error', 'message': 'Invalid receipt kind.'}, status=400)

    try:
        channel = None
        conversation = None
        if channel_id:
            channel = get_object_or_404(Channel, id=channel_id, workspace=workspace)
        elif conversation_id:
            conversation = get_object_or_404(DirectMessageConversation, id=conversation_id, workspace=workspace)
        else:
            return JsonResponse({'status': 'error', 'message': 'Conversation target is required.'}, status=400)

        updated_msgs = record_message_receipts(
            request.user,
            message_ids,
            mark_delivered=(kind in ('delivered', 'seen')),
            mark_seen=(kind == 'seen'),
            channel=channel,
            conversation=conversation,
        )
        for m in updated_msgs:
            transaction.on_commit(lambda msg_obj=m: broadcast_receipt_updated(msg_obj))

        updates = [
            {'message_id': str(m.id), **compute_message_receipt_summary(m)}
            for m in updated_msgs
        ]
        return JsonResponse({'status': 'ok', 'updates': updates})
    except PermissionDenied as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=403)


@login_required
def attachment_download_view(request, slug, attachment_id):
    """
    Conversation-authorized attachment access endpoint.
    Issues short-lived signed URLs for private cloud attachments and serves legacy
    local attachments securely (never exposing direct /media/chat/ URLs).
    """
    workspace = get_object_or_404(Workspace, slug=slug)
    att = get_object_or_404(
        MessageAttachment.objects.select_related('message__workspace', 'message__channel', 'message__conversation'),
        id=attachment_id,
        message__workspace=workspace,
    )
    msg = att.message
    if msg.is_deleted:
        raise Http404("Attachment unavailable.")

    if msg.channel:
        if not msg.channel.has_member(request.user):
            raise PermissionDenied("You do not have access to this channel attachment.")
    elif msg.conversation:
        if not msg.conversation.has_participant(request.user):
            raise PermissionDenied("You do not have access to this conversation attachment.")
    else:
        raise PermissionDenied("Attachment has no authorized conversation.")

    inline = request.GET.get('inline') == '1'

    if att.storage_path:
        bucket = att.storage_bucket or SupabaseStorageService.get_private_bucket()
        signed_url = SupabaseStorageService.create_signed_url(
            att.storage_path,
            bucket=bucket,
            download_name=None if inline else att.file_name,
        )
        if not signed_url:
            return HttpResponse("Private storage is temporarily unavailable.", status=503)
        resp = HttpResponseRedirect(signed_url)
        resp['Cache-Control'] = 'private, no-store'
        return resp

    if att.file and att.file.name and default_storage.exists(att.file.name):
        f_handle = default_storage.open(att.file.name, 'rb')
        resp = FileResponse(
            f_handle,
            content_type=att.mime_type or 'application/octet-stream',
            as_attachment=not inline,
            filename=att.file_name,
        )
        resp['Cache-Control'] = 'private, no-store'
        return resp

    raise Http404("Attachment file not found.")
