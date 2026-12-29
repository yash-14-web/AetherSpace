import os
import io
import logging
from PIL import Image

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from files.services import (
    PrivateStorageUploadError,
    SupabaseStorageService,
    compute_sha256,
    get_workspace_storage_metrics,
    lock_workspace_for_quota,
    validate_uploaded_file,
)
from .models import (
    Channel, ChannelMembership, ChannelRole, PostingPermission,
    DirectMessageConversation, Message, MessageAttachment, MessageReaction, MessageReceipt
)

logger = logging.getLogger(__name__)

MAX_CHANNEL_AVATAR_SIZE_BYTES = 2 * 1024 * 1024  # 2 MB hard limit
ALLOWED_CHANNEL_AVATAR_EXTENSIONS = {'png', 'jpg', 'jpeg', 'webp', 'svg', 'gif'}
ALLOWED_CHANNEL_ICONS = {
    'hash', 'terminal', 'rocket', 'sparkles', 'megaphone', 'chat',
    'briefcase', 'bulb', 'bug', 'folder', 'lock', 'globe', 'shield', 'cube'
}


def ensure_default_channels(workspace, creator=None):
    """
    Ensure standard default channels exist for the workspace:
    - #general: General workspace-wide team chat
    - #project-updates: Important milestone and sprint updates
    """
    defaults = [
        {
            'name': 'general',
            'topic': 'General team discussions, announcements, and watercooler chat.',
            'description': 'Default public channel for all team members.',
            'who_can_post': PostingPermission.ALL,
        },
        {
            'name': 'project-updates',
            'topic': 'All important updates, sprint milestones, and deployment announcements.',
            'description': 'Channel dedicated to project status and delivery updates.',
            'who_can_post': PostingPermission.ADMIN_ONLY,
        },
    ]

    channels = []
    for d in defaults:
        channel, created = Channel.objects.get_or_create(
            workspace=workspace,
            slug=d['name'],
            defaults={
                'name': d['name'],
                'topic': d['topic'],
                'description': d['description'],
                'is_private': False,
                'who_can_post': d['who_can_post'],
                'created_by': creator,
            }
        )
        if created and creator:
            ChannelMembership.objects.get_or_create(
                channel=channel,
                user=creator,
                defaults={'role': ChannelRole.OWNER}
            )
        channels.append(channel)
    return channels


def get_or_create_dm_conversation(workspace, user_a, user_b):
    """
    Deterministically retrieve or create a 1-on-1 direct message conversation
    between two registered users within a workspace chat context.
    Does NOT auto-enroll external participants into the workspace membership roster.
    """
    if user_a.id == user_b.id:
        raise ValidationError("Cannot create a direct message conversation with oneself.")

    p1, p2 = (user_a, user_b) if str(user_a.id) < str(user_b.id) else (user_b, user_a)

    conversation, _ = DirectMessageConversation.objects.get_or_create(
        workspace=workspace,
        participant1=p1,
        participant2=p2,
    )
    return conversation



def _normalize_client_msg_id(client_msg_id):
    raw = str(client_msg_id or '').strip()
    return raw[:64] if raw else None


def _find_existing_idempotent_message(sender, clean_cid, channel=None, conversation=None):
    """Look up an existing message matching (sender, client_msg_id) scoped to the target conversation."""
    if not clean_cid:
        return None
    qs = Message.objects.select_related('sender', 'channel', 'conversation').prefetch_related(
        'attachments', 'reactions', 'receipts__user'
    ).filter(sender=sender, client_msg_id=clean_cid)
    if channel is not None:
        qs = qs.filter(channel=channel)
    elif conversation is not None:
        qs = qs.filter(conversation=conversation)
    return qs.first()


def _validate_chat_files(workspace, files):
    """Validate all chat attachment files and cumulative workspace quota before persisting."""
    file_list = list(files or [])
    if not file_list:
        return []

    validated = []
    total_size = 0
    for f in file_list:
        is_valid, cleaned_name, mime_type, err = validate_uploaded_file(f, workspace=workspace, current_file_size=0)
        if not is_valid:
            raise ValidationError(err or "Invalid attachment.")
        total_size += int(getattr(f, 'size', 0) or 0)
        validated.append((f, cleaned_name, mime_type))

    metrics = get_workspace_storage_metrics(workspace)
    quota_bytes = metrics.get('quota_bytes', 0)
    if quota_bytes > 0 and total_size > metrics.get('remaining_bytes', 0):
        raise ValidationError(f"Attachments exceed workspace storage quota ({metrics.get('quota_label', 'quota')}).")

    return validated


def _store_chat_attachments(message, validated_files):
    """
    Upload validated chat attachments to the private Supabase bucket using deterministic
    attachment-specific paths. Fail-closed (no local fallback) with compensating cleanup.
    """
    if not validated_files:
        return

    import uuid as _uuid

    private_bucket = SupabaseStorageService.get_private_bucket()
    scope_id = message.channel_id or message.conversation_id
    uploaded_keys = []

    try:
        for f, cleaned_name, mime_type in validated_files:
            att_id = _uuid.uuid4()
            det_path = f"chat/{message.workspace_id}/{scope_id}/{att_id}/{cleaned_name}"
            file_hash = compute_sha256(f)
            stored_path = SupabaseStorageService.upload_file(
                f,
                message.workspace_id,
                cleaned_name,
                content_type=mime_type,
                bucket=private_bucket,
                storage_path=det_path,
                allow_local_fallback=False,
                upsert=True,
            )
            uploaded_keys.append(stored_path)
            is_img = bool(mime_type and mime_type.startswith('image/'))
            MessageAttachment.objects.create(
                id=att_id,
                message=message,
                file=None,
                storage_path=stored_path,
                storage_bucket=private_bucket,
                sha256=file_hash,
                file_name=cleaned_name,
                file_size=f.size,
                mime_type=mime_type[:100],
                is_image=is_img,
            )
    except Exception as exc:
        for path in uploaded_keys:
            SupabaseStorageService.delete_file(path, bucket=private_bucket, allow_local=False)
        if isinstance(exc, PrivateStorageUploadError):
            raise ValidationError("Unable to store attachment in private cloud storage. Please try again.") from exc
        raise


@transaction.atomic
def post_channel_message(channel, sender, content='', files=None, client_msg_id=None):
    """
    Send a message to a workspace channel with permission validation and durable idempotency.
    """
    if not channel.can_post(sender):
        raise PermissionDenied("You do not have permission to post in this channel.")

    clean_cid = _normalize_client_msg_id(client_msg_id)
    existing = _find_existing_idempotent_message(sender, clean_cid, channel=channel)
    if existing:
        existing._idempotent_duplicate = True
        return existing

    clean_content = (content or '').strip()
    if not clean_content and not files:
        raise ValidationError("Message content or attachment is required.")

    validated_files = []
    if files:
        lock_workspace_for_quota(channel.workspace)
        validated_files = _validate_chat_files(channel.workspace, files)

    try:
        with transaction.atomic():
            message = Message.objects.create(
                workspace=channel.workspace,
                channel=channel,
                sender=sender,
                content=clean_content,
                client_msg_id=clean_cid,
            )
    except IntegrityError:
        existing = _find_existing_idempotent_message(sender, clean_cid, channel=channel)
        if existing:
            existing._idempotent_duplicate = True
            return existing
        raise

    message._idempotent_duplicate = False

    if validated_files:
        _store_chat_attachments(message, validated_files)

    # Update sender's last_read_at in channel
    ChannelMembership.objects.filter(channel=channel, user=sender).update(last_read_at=timezone.now())

    # Detect mentions in message content
    try:
        import re
        from django.contrib.auth import get_user_model
        from notifications.services import create_notification
        from notifications.models import NotificationCategory, NotificationType
        User = get_user_model()

        mentions = re.findall(r'@([a-zA-Z0-9_.+-]+)', clean_content)
        if mentions:
            sender_name = sender.full_name or sender.get_full_name() or sender.username or sender.email
            for m in set(mentions):
                user_match = User.objects.filter(
                    Q(username__iexact=m) | Q(contributor_id__iexact=m) | Q(email__iexact=m) | Q(first_name__iexact=m) | Q(full_name__iexact=m),
                    workspace_memberships__workspace=channel.workspace,
                    workspace_memberships__status='ACTIVE'
                ).exclude(id=sender.id).first()

                if user_match:
                    create_notification(
                        recipient=user_match,
                        category=NotificationCategory.MENTION,
                        notification_type=NotificationType.CHAT_MENTION,
                        title=f"{sender_name} mentioned you in #{channel.name}",
                        body=clean_content[:120],
                        workspace=channel.workspace,
                        actor=sender,
                        action_url=f"/chat/w/{channel.workspace.slug}/c/{channel.slug}/"
                    )
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning(f"Failed to create chat mention notification: {e}")

    return message


@transaction.atomic
def post_direct_message(conversation, sender, content='', files=None, client_msg_id=None):
    """
    Send a 1-on-1 direct message between workspace participants with durable idempotency.
    """
    if not conversation.has_participant(sender):
        raise PermissionDenied("You are not a participant in this direct message conversation.")

    clean_cid = _normalize_client_msg_id(client_msg_id)
    existing = _find_existing_idempotent_message(sender, clean_cid, conversation=conversation)
    if existing:
        existing._idempotent_duplicate = True
        return existing

    clean_content = (content or '').strip()
    if not clean_content and not files:
        raise ValidationError("Message content or attachment is required.")

    validated_files = []
    if files:
        lock_workspace_for_quota(conversation.workspace)
        validated_files = _validate_chat_files(conversation.workspace, files)
    recipient = conversation.get_other_participant(sender)

    try:
        with transaction.atomic():
            message = Message.objects.create(
                workspace=conversation.workspace,
                conversation=conversation,
                sender=sender,
                recipient=recipient,
                content=clean_content,
                client_msg_id=clean_cid,
            )
    except IntegrityError:
        existing = _find_existing_idempotent_message(sender, clean_cid, conversation=conversation)
        if existing:
            existing._idempotent_duplicate = True
            return existing
        raise

    message._idempotent_duplicate = False

    if validated_files:
        _store_chat_attachments(message, validated_files)

    # Touch conversation updated_at for ordering
    conversation.updated_at = timezone.now()
    conversation.save(update_fields=['updated_at'])

    # Notify DM recipient
    try:
        from notifications.services import create_notification
        from notifications.models import NotificationCategory, NotificationType
        sender_name = sender.full_name or sender.get_full_name() or sender.username or sender.email
        create_notification(
            recipient=recipient,
            category=NotificationCategory.MENTION,
            notification_type=NotificationType.CHAT_DM,
            title=f"New message from {sender_name}",
            body=clean_content[:120] if clean_content else "Sent an attachment",
            workspace=conversation.workspace,
            actor=sender,
            action_url=f"/chat/w/{conversation.workspace.slug}/dm/{sender.id}/"
        )
    except Exception:
        pass

    return message


def toggle_pin_message(message, user):
    """
    Toggle pinned status of a message.
    Admins, managers, or channel owners/admins can pin channel messages.
    Either participant can pin in a DM conversation.
    """
    membership = message.workspace.get_user_membership(user)
    if not membership:
        raise PermissionDenied("You must be a member of the workspace.")

    if message.channel:
        can_pin = (
            membership.is_admin or
            membership.is_manager or
            message.channel.created_by_id == user.id or
            message.channel.memberships.filter(user=user, role__in=[ChannelRole.OWNER, ChannelRole.ADMIN]).exists()
        )
        if not can_pin:
            raise PermissionDenied("Only workspace Admins, Managers, or channel moderators can pin messages.")
    elif message.conversation:
        if not message.conversation.has_participant(user):
            raise PermissionDenied("You must be a participant to pin messages in this conversation.")

    if message.is_pinned:
        message.is_pinned = False
        message.pinned_by = None
        message.pinned_at = None
    else:
        message.is_pinned = True
        message.pinned_by = user
        message.pinned_at = timezone.now()

    message.save(update_fields=['is_pinned', 'pinned_by', 'pinned_at'])
    return message.is_pinned


@transaction.atomic
def edit_message(message, user, new_content):
    """Edit a chat message's text content; strictly restricted to the original sender."""
    if message.sender_id != user.id:
        raise PermissionDenied("Only the sender can edit this message.")
    if message.is_deleted:
        raise ValidationError("Deleted messages cannot be edited.")
    if (message.content or '').startswith(('CALL_INVITE:', 'CALL_ENDED:')):
        raise ValidationError("Call event messages cannot be edited.")

    clean_content = (new_content or '').strip()
    if not clean_content:
        raise ValidationError("Message content cannot be empty.")

    message.content = clean_content
    message.edited_at = timezone.now()
    message.save(update_fields=['content', 'edited_at'])
    return message


@transaction.atomic
def delete_message_for_everyone(message, user):
    """Soft-delete a message for all participants; strictly restricted to the original sender."""
    if message.sender_id != user.id:
        raise PermissionDenied("Only the sender can delete this message.")
    if message.is_deleted:
        return message

    attachment_targets = [
        (
            att.storage_bucket or SupabaseStorageService.get_private_bucket(),
            att.storage_path,
            att.file.name if att.file else '',
            int(att.file_size or 0),
        )
        for att in message.attachments.all()
    ]

    message.is_deleted = True
    message.deleted_at = timezone.now()
    message.content = ''
    message.is_pinned = False
    message.pinned_by = None
    message.pinned_at = None
    message.save(update_fields=['is_deleted', 'deleted_at', 'content', 'is_pinned', 'pinned_by', 'pinned_at'])
    MessageReaction.objects.filter(message=message).delete()
    message.attachments.all().delete()

    if attachment_targets:
        from files.services import enqueue_pending_storage_deletion

        for bucket_name, cloud_path, legacy_name, att_size in attachment_targets:
            if cloud_path:
                enqueue_pending_storage_deletion(
                    bucket=bucket_name,
                    storage_path=cloud_path,
                    workspace=message.workspace,
                    schedule_cleanup=True,
                    size_bytes=att_size,
                )
            if legacy_name:
                enqueue_pending_storage_deletion(
                    bucket=bucket_name,
                    storage_path=legacy_name,
                    workspace=message.workspace,
                    schedule_cleanup=True,
                    size_bytes=att_size,
                )

    return message


def compute_message_receipt_summary(message):
    """
    Compute persistent Sent / Delivered / Seen summary from MessageReceipt rows.
    Never infers Delivered or Seen from online presence or DB persistence alone.
    """
    if getattr(message, 'is_deleted', False):
        return {
            "receipt_status": "sent",
            "delivered_count": 0,
            "seen_count": 0,
            "seen_detail": "",
        }

    receipts = [r for r in message.receipts.all() if r.user_id != message.sender_id]
    delivered_receipts = [r for r in receipts if r.delivered_at is not None or r.seen_at is not None]
    seen_receipts = [r for r in receipts if r.seen_at is not None]

    if seen_receipts:
        status = "seen"
        if getattr(message, 'channel_id', None):
            count = len(seen_receipts)
            seen_detail = f"Seen by {count} member" if count == 1 else f"Seen by {count} members"
        else:
            latest_seen = max(r.seen_at for r in seen_receipts)
            seen_detail = f"Seen • {timezone.localtime(latest_seen).strftime('%I:%M %p')}"
    elif delivered_receipts:
        status = "delivered"
        if getattr(message, 'channel_id', None):
            count = len(delivered_receipts)
            seen_detail = f"Delivered to {count} member" if count == 1 else f"Delivered to {count} members"
        else:
            latest_del = max((r.delivered_at or r.seen_at) for r in delivered_receipts)
            seen_detail = f"Delivered • {timezone.localtime(latest_del).strftime('%I:%M %p')}"
    else:
        status = "sent"
        seen_detail = "Sent"

    return {
        "receipt_status": status,
        "delivered_count": len(delivered_receipts),
        "seen_count": len(seen_receipts),
        "seen_detail": seen_detail,
    }


@transaction.atomic
def record_message_receipts(user, message_ids, mark_delivered=False, mark_seen=False, channel=None, conversation=None):
    """
    Persist explicit recipient-acknowledged Delivered and/or Seen timestamps.
    Enforces room membership/participation and ignores sender's own or deleted messages.
    Returns list of updated Message objects (with prefetched receipts).
    """
    import uuid as _uuid

    if not mark_delivered and not mark_seen:
        return []
    if channel is not None and not channel.has_member(user):
        raise PermissionDenied("You do not have access to this channel.")
    if conversation is not None and not conversation.has_participant(user):
        raise PermissionDenied("You do not have access to this conversation.")

    valid_ids = []
    for raw_id in (message_ids or [])[:100]:
        try:
            valid_ids.append(_uuid.UUID(str(raw_id).strip()))
        except (ValueError, TypeError, AttributeError):
            continue
    if not valid_ids:
        return []

    qs = Message.objects.filter(id__in=valid_ids, is_deleted=False).exclude(sender=user)
    if channel is not None:
        qs = qs.filter(channel=channel)
    elif conversation is not None:
        qs = qs.filter(conversation=conversation)
    else:
        return []

    target_messages = list(qs.select_related('channel', 'conversation'))
    if not target_messages:
        return []

    now = timezone.now()
    existing_map = {
        r.message_id: r
        for r in MessageReceipt.objects.filter(message__in=target_messages, user=user)
    }

    changed_msg_ids = []
    to_create = []
    to_update = []
    for msg in target_messages:
        rec = existing_map.get(msg.id)
        if rec is None:
            to_create.append(
                MessageReceipt(
                    message=msg,
                    user=user,
                    delivered_at=now if (mark_delivered or mark_seen) else None,
                    seen_at=now if mark_seen else None,
                )
            )
            changed_msg_ids.append(msg.id)
        else:
            updated = False
            if (mark_delivered or mark_seen) and rec.delivered_at is None:
                rec.delivered_at = now
                updated = True
            if mark_seen and rec.seen_at is None:
                rec.seen_at = now
                updated = True
            if updated:
                to_update.append(rec)
                changed_msg_ids.append(msg.id)

    if to_create:
        MessageReceipt.objects.bulk_create(to_create, ignore_conflicts=True)
    if to_update:
        MessageReceipt.objects.bulk_update(to_update, ['delivered_at', 'seen_at'])

    if not changed_msg_ids:
        return []

    return list(
        Message.objects.filter(id__in=changed_msg_ids)
        .select_related('sender', 'channel', 'conversation')
        .prefetch_related('receipts__user')
    )


def get_message_group_name(message):
    """Return the Channels group name for a channel or DM message."""
    if getattr(message, 'channel_id', None):
        return f"chat_channel_{message.channel_id}"
    if getattr(message, 'conversation_id', None):
        return f"chat_dm_{message.conversation_id}"
    return None


def serialize_chat_message(message, client_msg_id=None):
    """
    Centralized chat message serializer shared across WebSocket consumers,
    HTTP POST fallback responses, and reconnect catch-up / polling APIs.
    """
    from core.templatetags.rich_text import render_rich_text

    sender = message.sender
    sender_name = sender.full_name or sender.email
    sender_initial = sender_name[:1].upper()
    raw_avatar = (getattr(sender, "avatar", "") or "").strip()
    if raw_avatar and not raw_avatar.startswith("preset:"):
        sender_avatar = raw_avatar if (raw_avatar.startswith("http") or raw_avatar.startswith("/")) else f"/media/{raw_avatar}"
    else:
        sender_avatar = ""
    is_deleted = bool(getattr(message, 'is_deleted', False))
    rendered_content = "" if is_deleted else str(render_rich_text(message.content))

    from django.urls import reverse

    def _att_url(att):
        base = reverse(
            'chat:attachment_download',
            kwargs={'slug': message.workspace.slug, 'attachment_id': att.id},
        )
        return f"{base}?inline=1" if att.is_image else base

    attachments_data = [] if is_deleted else [
        {
            "id": str(att.id),
            "file_name": att.file_name,
            "file_url": _att_url(att),
            "formatted_size": att.formatted_size,
            "is_image": bool(att.is_image),
        }
        for att in message.attachments.all()
    ]

    reactions_data = [] if is_deleted else [
        {
            "emoji": grp["emoji"],
            "count": grp["count"],
            "user_ids": [str(uid) for uid in grp["user_ids"]],
        }
        for grp in message.grouped_reactions
    ]

    receipt_meta = compute_message_receipt_summary(message)

    call_meta = None
    if not is_deleted and (message.content or '').startswith('CALL_INVITE:'):
        try:
            from meetings.templatetags.meeting_tags import format_call_meta_for_message
            call_meta = format_call_meta_for_message(message.content)
        except Exception:
            call_meta = None

    payload = {
        "id": str(message.id),
        "content": "" if is_deleted else message.content,
        "rendered_content": rendered_content,
        "sender_id": str(message.sender_id),
        "sender_name": sender_name,
        "sender_initial": sender_initial,
        "sender_avatar": sender_avatar,
        "created_at": timezone.localtime(message.created_at).strftime("%I:%M %p"),
        "created_at_iso": message.created_at.isoformat(),
        "edited_at": timezone.localtime(message.edited_at).strftime("%I:%M %p") if message.edited_at else None,
        "is_deleted": is_deleted,
        "deleted_at": message.deleted_at.isoformat() if getattr(message, 'deleted_at', None) else None,
        "is_pinned": False if is_deleted else bool(message.is_pinned),
        "attachments": attachments_data,
        "reactions": reactions_data,
        "call_meta": call_meta,
        **receipt_meta,
    }
    if client_msg_id:
        payload["client_msg_id"] = str(client_msg_id)
    return payload


def broadcast_chat_event(group_name, payload):
    """Broadcast a JSON event payload to a Channels chat group, failing softly."""
    if not group_name:
        return False
    try:
        channel_layer = get_channel_layer()
        if not channel_layer:
            return False
        async_to_sync(channel_layer.group_send)(group_name, payload)
        return True
    except Exception as exc:
        logger.warning("Failed to broadcast chat event to %s: %s", group_name, exc)
        return False


def broadcast_chat_message(message, client_msg_id=None):
    """
    Broadcast a persisted Message to its active WebSocket group after commit.
    Fails softly with logging so an accepted message is never rolled back if
    the channel layer is temporarily unavailable.
    """
    group_name = get_message_group_name(message)
    return broadcast_chat_event(
        group_name,
        {
            "type": "chat_broadcast",
            "event": "new_message",
            "message": serialize_chat_message(message, client_msg_id=client_msg_id),
        },
    )


def broadcast_message_edited(message):
    group_name = get_message_group_name(message)
    return broadcast_chat_event(
        group_name,
        {
            "type": "chat_broadcast",
            "event": "message_edited",
            "message": serialize_chat_message(message),
        },
    )


def broadcast_message_deleted(message):
    group_name = get_message_group_name(message)
    return broadcast_chat_event(
        group_name,
        {
            "type": "chat_broadcast",
            "event": "message_deleted",
            "data": {
                "message_id": str(message.id),
                "is_deleted": True,
                "deleted_at": message.deleted_at.isoformat() if message.deleted_at else None,
                "sender_name": message.sender.full_name or message.sender.email,
            },
        },
    )


def broadcast_receipt_updated(message):
    group_name = get_message_group_name(message)
    return broadcast_chat_event(
        group_name,
        {
            "type": "chat_broadcast",
            "event": "receipt_updated",
            "data": {
                "message_id": str(message.id),
                **compute_message_receipt_summary(message),
            },
        },
    )


def toggle_reaction(message, user, emoji):
    """
    Toggle an emoji reaction on a message. Returns (added: bool, total_count: int).
    Enforces non-deleted state and conversation-level membership / participation.
    """
    if not emoji or not isinstance(emoji, str):
        raise ValidationError("Emoji reaction cannot be empty.")

    emoji = emoji.strip()
    if not emoji:
        raise ValidationError("Emoji reaction cannot be empty.")

    if len(emoji) > 32:
        raise ValidationError("Emoji reaction exceeds maximum allowed length.")

    if getattr(message, 'is_deleted', False):
        raise ValidationError("Cannot react to a deleted message.")

    if message.channel_id:
        if not message.channel.has_member(user):
            raise PermissionDenied("You do not have permission to react to messages in this channel.")
    elif message.conversation_id:
        if not message.conversation.has_participant(user):
            raise PermissionDenied("You do not have permission to react to messages in this conversation.")
    elif not message.workspace.has_user(user):
        raise PermissionDenied("User is not a member of this workspace.")

    reaction = MessageReaction.objects.filter(message=message, user=user, emoji=emoji).first()
    if reaction:
        reaction.delete()
        added = False
    else:
        MessageReaction.objects.create(message=message, user=user, emoji=emoji)
        added = True

    count = MessageReaction.objects.filter(message=message, emoji=emoji).count()
    return added, count


def mark_channel_as_read(channel, user):
    """Mark a channel as read by updating last_read_at."""
    if not user.is_authenticated:
        return
    membership, _ = ChannelMembership.objects.get_or_create(
        channel=channel,
        user=user,
        defaults={'role': ChannelRole.MEMBER}
    )
    membership.last_read_at = timezone.now()
    membership.save(update_fields=['last_read_at'])


DEFAULT_CHANNEL_SLUGS = ('general', 'project-updates')


def is_default_channel(channel):
    """Check if the channel is a protected default workspace channel."""
    return channel.slug in DEFAULT_CHANNEL_SLUGS


def can_manage_channel(channel, user):
    """
    Check if user has administrative rights over the channel:
    - Workspace Admin or Manager
    - Channel Creator
    - Channel Owner or Admin
    """
    if not user or not user.is_authenticated:
        return False
    if getattr(user, 'is_superuser', False):
        return True

    ws_membership = channel.workspace.get_user_membership(user)
    if not ws_membership or ws_membership.status != 'ACTIVE':
        return False

    if ws_membership.is_admin or ws_membership.is_manager:
        return True

    if channel.created_by_id == user.id:
        return True

    return channel.memberships.filter(
        user=user,
        role__in=[ChannelRole.OWNER, ChannelRole.ADMIN]
    ).exists()


def can_delete_channel(channel, user):
    """
    Check if user has rights to delete the space:
    - Default channels cannot be deleted
    - Must be workspace Admin/Manager, Channel Creator, or Channel Owner
    """
    if is_default_channel(channel):
        return False

    if not user or not user.is_authenticated:
        return False
    if getattr(user, 'is_superuser', False):
        return True

    ws_membership = channel.workspace.get_user_membership(user)
    if not ws_membership or ws_membership.status != 'ACTIVE':
        return False

    if ws_membership.is_admin or ws_membership.is_manager:
        return True

    if channel.created_by_id == user.id:
        return True

    return channel.memberships.filter(
        user=user,
        role=ChannelRole.OWNER
    ).exists()


@transaction.atomic
def add_channel_member(channel, user_to_add, added_by, role=ChannelRole.MEMBER):
    """
    Add a user to a channel.
    - User must be a member of the workspace.
    - If private channel, added_by must have permission to manage the channel.
    """
    if not channel.workspace.has_user(user_to_add):
        raise ValidationError("User is not an active member of this workspace.")

    if channel.is_private and not can_manage_channel(channel, added_by):
        raise PermissionDenied("You do not have permission to invite members to this private space.")

    membership, created = ChannelMembership.objects.get_or_create(
        channel=channel,
        user=user_to_add,
        defaults={'role': role}
    )

    if not created and membership.role != role:
        membership.role = role
        membership.save(update_fields=['role'])

    # Optional: Send notification
    try:
        from notifications.services import create_notification
        from notifications.models import NotificationCategory, NotificationType
        actor_name = added_by.full_name or added_by.email
        create_notification(
            recipient=user_to_add,
            category=NotificationCategory.WORKSPACE,
            notification_type=NotificationType.WORKSPACE_INVITE,
            title=f"Added to #{channel.name}",
            body=f"{actor_name} added you to the #{channel.name} space.",
            workspace=channel.workspace,
            actor=added_by,
            action_url=f"/chat/w/{channel.workspace.slug}/c/{channel.slug}/"
        )
    except Exception:
        pass

    return membership, created


@transaction.atomic
def remove_channel_member(channel, user_to_remove, removed_by):
    """
    Remove a member from a channel.
    - removed_by must have permission to manage the channel.
    - Cannot remove the channel creator or sole owner.
    """
    if not can_manage_channel(channel, removed_by):
        raise PermissionDenied("You do not have permission to remove members from this space.")

    if channel.created_by_id == user_to_remove.id:
        raise ValidationError("The space creator cannot be removed from the channel.")

    mem = channel.memberships.filter(user=user_to_remove).first()
    if not mem:
        return False

    if mem.role == ChannelRole.OWNER:
        owner_count = channel.memberships.filter(role=ChannelRole.OWNER).count()
        if owner_count <= 1:
            raise ValidationError("Cannot remove the sole space owner. Transfer ownership first.")

    mem.delete()
    return True


@transaction.atomic
def leave_channel(channel, user):
    """
    Voluntarily leave a channel.
    - Cannot leave default channels (#general, #project-updates).
    - Sole owner of a private channel cannot leave without transferring ownership.
    """
    if is_default_channel(channel):
        raise ValidationError("You cannot leave default workspace channels.")

    mem = channel.memberships.filter(user=user).first()
    if not mem:
        return False

    if mem.role == ChannelRole.OWNER:
        owner_count = channel.memberships.filter(role=ChannelRole.OWNER).count()
        if owner_count <= 1:
            raise ValidationError("You are the sole owner of this space. Please assign another owner or delete the space.")

    mem.delete()
    return True


@transaction.atomic
def delete_channel(channel, deleted_by):
    """
    Delete a channel and all associated resources.
    - Default channels cannot be deleted.
    - deleted_by must have deletion rights.
    """
    if is_default_channel(channel):
        raise ValidationError("Default workspace channels (#general, #project-updates) cannot be deleted.")

    if not can_delete_channel(channel, deleted_by):
        raise PermissionDenied("You do not have permission to delete this space.")

    channel_name = channel.name
    channel.delete()
    return channel_name


def process_and_save_channel_avatar(channel, file_obj=None, avatar_url=None, icon_key=None, remove_avatar=False):
    """
    Process, validate, compress, and store the channel avatar or selected icon:
    1. If remove_avatar is True: Clears both channel.avatar and channel.icon, restoring default identity.
    2. If icon_key is provided: Validates against ALLOWED_CHANNEL_ICONS, clears old avatar file,
       and updates channel.icon.
    3. If avatar_url is provided: Validates the external/cloud URL, clears icon, and updates channel.avatar.
    4. If file_obj is provided: Validates size (<= 2 MB) and format, optimizes raster images,
       clears icon, and stores in Supabase Storage (with local fallback).
    """
    if remove_avatar:
        old_avatar = channel.avatar
        if old_avatar and not old_avatar.startswith(('http://', 'https://')):
            try:
                clean_path = old_avatar.lstrip('/')
                if clean_path.startswith('media/'):
                    clean_path = clean_path[len('media/'):]
                if default_storage.exists(clean_path):
                    default_storage.delete(clean_path)
            except Exception as e:
                logger.warning(f"Failed deleting old avatar {old_avatar}: {e}")

        channel.avatar = ''
        channel.icon = ''
        channel.save(update_fields=['avatar', 'icon'])
        return True, "Channel visual identity reset to default."

    if icon_key is not None:
        clean_key = str(icon_key).strip().lower().replace('icon:', '')
        if clean_key:
            if clean_key not in ALLOWED_CHANNEL_ICONS:
                return False, f"Invalid icon identifier '{clean_key}'. Please select a supported icon."
            # Clear previous raster avatar file if present
            if channel.avatar:
                old_avatar = channel.avatar
                if old_avatar and not old_avatar.startswith(('http://', 'https://')):
                    try:
                        clean_path = old_avatar.lstrip('/')
                        if clean_path.startswith('media/'):
                            clean_path = clean_path[len('media/'):]
                        if default_storage.exists(clean_path):
                            default_storage.delete(clean_path)
                    except Exception as e:
                        logger.warning(f"Failed deleting old avatar {old_avatar}: {e}")
                channel.avatar = ''
            channel.icon = clean_key
            channel.save(update_fields=['icon', 'avatar'])
            return True, f"Channel icon updated to '{clean_key}'."

    if avatar_url:
        from core.utils import validate_image_url
        is_valid, clean_url, err_msg = validate_image_url(avatar_url)
        if not is_valid:
            return False, err_msg or "Please enter a valid HTTP/HTTPS image URL."
        channel.avatar = clean_url
        channel.icon = ''
        channel.save(update_fields=['avatar', 'icon'])
        return True, "Channel avatar URL updated successfully."

    if file_obj:
        if file_obj.size > MAX_CHANNEL_AVATAR_SIZE_BYTES:
            size_kb = round(file_obj.size / 1024)
            return False, f"File size ({size_kb} KB) exceeds the maximum allowed limit of 2 MB."

        ext = os.path.splitext(file_obj.name)[1].lstrip('.').lower()
        if ext not in ALLOWED_CHANNEL_AVATAR_EXTENSIONS:
            return False, f"Unsupported file format '.{ext}'. Allowed formats: PNG, JPG, WEBP, SVG, GIF."

        try:
            content_type = 'image/png'
            filename = f"avatar_{channel.slug}.png"
            final_bytes = None

            if ext == 'svg':
                from core.utils import validate_svg_bytes
                file_obj.seek(0)
                svg_content = file_obj.read()
                is_safe_svg, svg_err = validate_svg_bytes(svg_content)
                if not is_safe_svg:
                    return False, svg_err or "SVG file failed security validation."
                content_type = 'image/svg+xml'
                filename = f"avatar_{channel.slug}.svg"
                final_bytes = svg_content
            else:
                file_obj.seek(0)
                image = Image.open(file_obj)

                if image.mode in ('RGBA', 'LA') or (image.mode == 'P' and 'transparency' in image.info):
                    image = image.convert('RGBA')
                    save_format = 'PNG'
                    content_type = 'image/png'
                    filename = f"avatar_{channel.slug}.png"
                else:
                    image = image.convert('RGB')
                    save_format = 'JPEG'
                    content_type = 'image/jpeg'
                    filename = f"avatar_{channel.slug}.jpg"

                width, height = image.size
                min_dim = min(width, height)
                left = (width - min_dim) / 2
                top = (height - min_dim) / 2
                right = (width + min_dim) / 2
                bottom = (height + min_dim) / 2
                image = image.crop((left, top, right, bottom))
                image.thumbnail((256, 256), Image.Resampling.LANCZOS)

                buffer = io.BytesIO()
                if save_format == 'PNG':
                    image.save(buffer, format='PNG', optimize=True)
                else:
                    image.save(buffer, format='JPEG', quality=90, optimize=True)
                final_bytes = buffer.getvalue()

            content_file = ContentFile(final_bytes)
            uploaded_storage_path = SupabaseStorageService.upload_file(
                file_obj=content_file,
                workspace_id=str(channel.workspace_id),
                filename=filename,
                content_type=content_type
            )

            # Ensure local storage also has a copy for instant fallback & local development
            if default_storage.exists(uploaded_storage_path):
                default_storage.delete(uploaded_storage_path)
            saved_local = default_storage.save(uploaded_storage_path, ContentFile(final_bytes))

            if SupabaseStorageService.is_supabase_configured():
                from urllib.parse import quote
                base_url = settings.SUPABASE_URL.rstrip('/')
                bucket = quote(settings.SUPABASE_STORAGE_BUCKET)
                public_url = f"{base_url}/storage/v1/object/public/{bucket}/{uploaded_storage_path}"
            else:
                channel.avatar = default_storage.url(saved_local)

            channel.icon = ''
            channel.save(update_fields=['avatar', 'icon'])
            return True, "Channel avatar uploaded successfully."
        except Exception as e:
            logger.error(f"Error processing channel avatar for {channel}: {e}", exc_info=True)
            return False, f"Failed to process image: {str(e)}"

    return True, "No changes made."


