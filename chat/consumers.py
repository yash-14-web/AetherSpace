import json
import logging
import uuid
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from channels.db import database_sync_to_async
from django.utils import timezone
from django.core.exceptions import PermissionDenied, ValidationError
from .models import Channel, DirectMessageConversation, Message, MessageReaction
from .services import (
    compute_message_receipt_summary,
    delete_message_for_everyone,
    edit_message,
    post_channel_message,
    post_direct_message,
    record_message_receipts,
    serialize_chat_message,
    toggle_reaction,
)

logger = logging.getLogger(__name__)


class ChatConsumer(AsyncJsonWebsocketConsumer):
    """
    Real-time WebSocket consumer for AetherSpace Chat.
    Handles channel broadcasts, 1-on-1 DM streaming, typing indicators, and emoji reactions.
    """

    async def connect(self):
        self.user = self.scope.get("user")
        if not self.user or not self.user.is_authenticated:
            await self.close(code=4001)
            return

        if not await self.check_chat_module_available():
            await self.close(code=4503)
            return

        kwargs = self.scope["url_route"]["kwargs"]
        self.channel_id = kwargs.get("channel_id")
        self.conversation_id = kwargs.get("conversation_id")

        if self.channel_id:
            has_perm = await self.check_channel_access(self.channel_id, self.user)
            if not has_perm:
                await self.close(code=4003)
                return
            self.room_group_name = f"chat_channel_{self.channel_id}"

        elif self.conversation_id:
            has_perm = await self.check_dm_access(self.conversation_id, self.user)
            if not has_perm:
                await self.close(code=4003)
                return
            self.room_group_name = f"chat_dm_{self.conversation_id}"

        else:
            await self.close(code=4000)
            return

        # Join the channel layer group
        await self.channel_layer.group_add(
            self.room_group_name,
            self.channel_name
        )
        await self.accept()

        # Send connection established event
        await self.send_json({
            "type": "connection_status",
            "status": "connected",
            "user_id": str(self.user.id),
        })

    async def disconnect(self, close_code):
        if hasattr(self, "room_group_name"):
            await self.channel_layer.group_discard(
                self.room_group_name,
                self.channel_name
            )

    async def receive_json(self, content):
        if not await self.check_chat_module_available():
            await self.send_json({
                "type": "error",
                "code": "module_maintenance",
                "rejected": True,
                "message": "Team Chat is temporarily under maintenance.",
            })
            return

        msg_type = content.get("type", "chat_message")

        if msg_type in ("chat_message", "send_message"):
            raw_cid = content.get("client_msg_id")
            client_msg_id = str(raw_cid).strip()[:64] if raw_cid else None
            text = (content.get("content") or "").strip()
            if not text:
                if client_msg_id:
                    await self.send_json({
                        "type": "error",
                        "code": "rejected",
                        "rejected": True,
                        "client_msg_id": client_msg_id,
                        "message": "Message content cannot be empty.",
                    })
                return

            try:
                msg_data = await self.save_message(text, client_msg_id=client_msg_id)
            except (ValidationError, PermissionDenied) as e:
                err_text = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
                await self.send_json({
                    "type": "error",
                    "code": "rejected",
                    "rejected": True,
                    "client_msg_id": client_msg_id,
                    "message": err_text,
                })
                return
            except Exception as e:
                logger.exception("Unexpected error saving chat consumer message: %s", e)
                await self.send_json({
                    "type": "error",
                    "code": "rejected",
                    "rejected": True,
                    "client_msg_id": client_msg_id,
                    "message": "Unable to process message due to an unexpected error.",
                })
                return

            try:
                # Broadcast message to all group participants after commit
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {
                        "type": "chat_broadcast",
                        "event": "new_message",
                        "message": msg_data,
                    }
                )
            except Exception as e:
                logger.exception("Error broadcasting persisted chat message: %s", e)
                await self.send_json({
                    "type": "error",
                    "code": "uncertain",
                    "rejected": False,
                    "client_msg_id": client_msg_id,
                    "message": "Message saved, but live broadcast could not be confirmed.",
                })


        elif msg_type == "typing":
            # Broadcast typing indicator
            await self.channel_layer.group_send(
                self.room_group_name,
                {
                    "type": "chat_broadcast",
                    "event": "typing",
                    "user_id": str(self.user.id),
                    "user_name": self.user.full_name or self.user.email,
                }
            )

        elif msg_type == "reaction":
            message_id = content.get("message_id")
            emoji = (content.get("emoji") or "").strip()
            if message_id and emoji:
                try:
                    reaction_data = await self.handle_reaction(message_id, emoji)
                except (ValidationError, PermissionDenied) as e:
                    err_text = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
                    await self.send_json({
                        "type": "error",
                        "code": "reaction_rejected",
                        "message_id": str(message_id),
                        "emoji": emoji,
                        "message": err_text,
                    })
                    return
                if reaction_data:
                    await self.channel_layer.group_send(
                        self.room_group_name,
                        {
                            "type": "chat_broadcast",
                            "event": "reaction_updated",
                            "data": reaction_data,
                        }
                    )

        elif msg_type == "edit_message":
            message_id = content.get("message_id")
            new_content = content.get("content", "")
            try:
                edited_data = await self.handle_edit_message(message_id, new_content)
            except (ValidationError, PermissionDenied) as e:
                err_text = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
                await self.send_json({
                    "type": "error",
                    "code": "edit_rejected",
                    "message_id": str(message_id or ""),
                    "message": err_text,
                })
                return
            if edited_data:
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {
                        "type": "chat_broadcast",
                        "event": "message_edited",
                        "message": edited_data,
                    }
                )

        elif msg_type == "delete_message":
            message_id = content.get("message_id")
            try:
                deleted_data = await self.handle_delete_message(message_id)
            except (ValidationError, PermissionDenied) as e:
                err_text = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
                await self.send_json({
                    "type": "error",
                    "code": "delete_rejected",
                    "message_id": str(message_id or ""),
                    "message": err_text,
                })
                return
            if deleted_data:
                await self.channel_layer.group_send(
                    self.room_group_name,
                    {
                        "type": "chat_broadcast",
                        "event": "message_deleted",
                        "data": deleted_data,
                    }
                )

        elif msg_type == "ack_receipt":
            message_ids = content.get("message_ids") or []
            kind = str(content.get("kind") or "").strip().lower()
            if kind in ("delivered", "seen") and message_ids:
                try:
                    updates = await self.handle_ack_receipt(message_ids, kind)
                except (ValidationError, PermissionDenied):
                    return
                for item in updates:
                    await self.channel_layer.group_send(
                        self.room_group_name,
                        {
                            "type": "chat_broadcast",
                            "event": "receipt_updated",
                            "data": item,
                        }
                    )

    async def chat_broadcast(self, event):
        """Pass group broadcast messages down to WebSocket client."""
        await self.send_json(event)

    @database_sync_to_async
    def check_channel_access(self, channel_id, user):
        try:
            channel = Channel.objects.select_related("workspace").get(id=channel_id)
            return channel.has_member(user)
        except Channel.DoesNotExist:
            return False

    @database_sync_to_async
    def check_dm_access(self, conversation_id, user):
        try:
            conv = DirectMessageConversation.objects.select_related("workspace").get(id=conversation_id)
            return conv.has_participant(user)
        except DirectMessageConversation.DoesNotExist:
            return False

    @database_sync_to_async
    def save_message(self, text, client_msg_id=None):
        if self.channel_id:
            channel = Channel.objects.select_related("workspace").get(id=self.channel_id)
            msg = post_channel_message(channel, self.user, content=text, client_msg_id=client_msg_id)
        else:
            conv = DirectMessageConversation.objects.select_related("workspace", "participant1", "participant2").get(id=self.conversation_id)
            msg = post_direct_message(conv, self.user, content=text, client_msg_id=client_msg_id)

        return serialize_chat_message(msg, client_msg_id=client_msg_id)

    def _get_scoped_message(self, message_id):
        try:
            msg_uuid = uuid.UUID(str(message_id).strip())
        except (ValueError, TypeError, AttributeError):
            raise ValidationError("Invalid message ID.")

        try:
            msg = Message.objects.select_related("workspace", "channel", "conversation", "sender").prefetch_related(
                "attachments", "reactions", "receipts__user"
            ).get(id=msg_uuid)
        except Message.DoesNotExist:
            raise ValidationError("Message not found.")

        if self.channel_id and str(msg.channel_id) != str(self.channel_id):
            raise PermissionDenied("Message does not belong to this channel.")
        if self.conversation_id and str(msg.conversation_id) != str(self.conversation_id):
            raise PermissionDenied("Message does not belong to this conversation.")
        return msg

    @database_sync_to_async
    def handle_edit_message(self, message_id, new_content):
        msg = self._get_scoped_message(message_id)
        edit_message(msg, self.user, new_content)
        return serialize_chat_message(msg)

    @database_sync_to_async
    def handle_delete_message(self, message_id):
        msg = self._get_scoped_message(message_id)
        delete_message_for_everyone(msg, self.user)
        return {
            "message_id": str(msg.id),
            "is_deleted": True,
            "deleted_at": msg.deleted_at.isoformat() if msg.deleted_at else None,
            "sender_name": msg.sender.full_name or msg.sender.email,
        }

    @database_sync_to_async
    def handle_ack_receipt(self, message_ids, kind):
        mark_delivered = kind in ("delivered", "seen")
        mark_seen = kind == "seen"
        if self.channel_id:
            channel = Channel.objects.select_related("workspace").get(id=self.channel_id)
            updated_msgs = record_message_receipts(
                self.user, message_ids, mark_delivered=mark_delivered, mark_seen=mark_seen, channel=channel
            )
        else:
            conv = DirectMessageConversation.objects.select_related("workspace").get(id=self.conversation_id)
            updated_msgs = record_message_receipts(
                self.user, message_ids, mark_delivered=mark_delivered, mark_seen=mark_seen, conversation=conv
            )
        return [
            {"message_id": str(m.id), **compute_message_receipt_summary(m)}
            for m in updated_msgs
        ]

    @database_sync_to_async
    def handle_reaction(self, message_id, emoji):
        msg = self._get_scoped_message(message_id)

        added, count = toggle_reaction(msg, self.user, emoji)
        return {
            "message_id": str(msg.id),
            "emoji": emoji,
            "user_id": str(self.user.id),
            "added": added,
            "total_count": count,
        }

    @database_sync_to_async
    def check_chat_module_available(self):
        from core.models import ModuleStatus
        return ModuleStatus.is_module_available("chat")
