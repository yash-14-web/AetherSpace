# Module 05: Chat & Team Messaging

## 1. Purpose
Provides real-time team communication, public/private discussion channels, 1-on-1 direct messages, file attachments, emoji reactions, message pinning, and in-chat audio/video calling triggers.

## 2. Implementation Status
* **Status**: **Implemented (`CHAT-UI-01` V2, `CHAT-01`–`08`, `M3.1` Private Storage & `M3.6` Edit/Delete Implemented — Cross-User & XSS Adversarial QA Pending)**
* **Evidence**: `chat/models.py`, `chat/views.py`, `chat/consumers.py`, `chat/routing.py`, `chat/services.py`, `static/js/aether_chat_stream.js`, `static/js/aether_chat_composer.js`, `templates/chat/base_chat.html`, `templates/chat/channel_view.html`, `templates/chat/direct_message.html`, `chat/tests.py`.
* **Security Hardening Applied**:
  - `aetherspace/asgi.py` wraps WebSocket routing with `AllowedHostsOriginValidator` (`M3.2` — Owner Verified).
  - `chat/services.py:toggle_reaction`, `chat/consumers.py:handle_reaction`, and client optimistic revert enforce conversation-level reaction authorization and block deleted messages (`CHAT-06` — Owner Verification Pending).

## 3. Main User Workflows
1. **Channel Discussion**: Team members navigate to workspace channels (`#general`, `#dev-updates`).
2. **Real-Time Messaging**: Text messages send over WebSockets (`ChatConsumer`) or AJAX HTTP fallback (`channel_view` / `direct_message_view` POST) using shared serialization (`serialize_chat_message`) and post-commit `transaction.on_commit(broadcast_chat_message)` via `CHANNEL_LAYERS` (`RedisChannelLayer` when `REDIS_URL` is configured, falling back to `InMemoryChannelLayer` otherwise). Frontend `AetherChatStream` (`static/js/aether_chat_stream.js`) reconciles optimistic `client_msg_id` frames, deduplicates by persisted `Message.id`, catches up missed messages on reconnect/visibility (`CHAT-02`), and runs visibility-gated fallback polling (`CHAT-03`). *Owner Verification Pending (`CHAT-01`–`CHAT-06`)*.
3. **1-on-1 Direct Messaging (DM)**: Users message peers directly. System maintains canonical user-pair ordering in `DirectMessageConversation`.
4. **Emoji Reactions**: Users add reactions (👍, ❤️, 🚀, 👀); reactions toggle via WebSocket (`ChatConsumer`) or HTTP (`api_toggle_reaction`).
5. **Asset Pinning & Private Attachments (`M3.1` Owner Verified & Closed)**: Important messages can be pinned (`is_pinned=True`) for quick access in Pinned Assets and Channel Details. Uploaded `MessageAttachment` binaries upload privately to `aetherspace-private` under `lock_workspace_for_quota()` and serve via authorized `/chat/w/<slug>/attachments/<id>/` signed URLs (`allow_local_fallback=False`, `20 MB` cap). Public branding assets use `'Aether Space 1'`.
6. **Channel Visual Identity**: Space owners/admins configure custom channel identity in Channel Details:
   - Curated built-in icons (14 options: `#`, `</>`, `🚀`, `✨`, `📢`, `💬`, `💼`, `💡`, `🪲`, `📁`, `🔒`, `🌐`, `🛡️`, `🧊`) selected via compact responsive grid (4 cols mobile, 6 cols desktop).
   - Custom square image uploads (PNG/JPG/WEBP/SVG up to 2MB).
   - Default initials/hash fallback with seamless one-click reset.
   - Enforced backend allowlist validation (`ALLOWED_CHANNEL_ICONS`) and server-side RBAC.
7. **In-Chat Calling Trigger**:
   - In Channels: Form submit posts a joinable meeting card to the stream and redirects host to room.
   - In DMs: Click Voice / Video button dispatches `aetherspace:initiate_call` CustomEvent, ringing peer globally.

## 4. User Roles & Permissions
* **Workspace Admin & Manager**: Can create channels, archive channels, pin messages, and post in `ADMIN_ONLY` restricted announcement channels.
* **Workspace Contributor**: Can join public channels, send messages, attach files, add reactions, and initiate 1-on-1 DMs. Private channels require an invitation.

<details markdown="1">
<summary>Technical Reference: Chat Templates, URLs, Views, Consumers, Models & Events</summary>

## 5. Pages & Templates
* `templates/chat/_sidebar_toggle_button.html`: Shared compact, icon-only Channels & DMs collapse/expand button reused across Chat headers and non-conversation fallbacks.
* `templates/chat/channel_view.html`: Channel stream, message input, live status indicator, and header actions (icon-only toggle, audio/video calls, Pinned Messages, Shared Files, Channel Details, About drawer).
* `templates/chat/direct_message.html`: 1-on-1 DM thread with compact unified header (icon-only toggle, presence dot/badge, audio/video calling, Pinned Messages, Shared Files).
* `templates/chat/channel_details.html`: Channel members, pinned assets, and topic management.
* `templates/chat/shared_files.html`: In-chat file browser.

## 6. URLs, Views, Services & Models
* **URLs**: `chat/urls.py` (`channel_view`, `dm_view`, `create_channel`, `channel_members`, `pinned_assets`).
* **Views**: `chat/views.py` (`channel_view`, `direct_message_view`, `post_message_api`).
* **Consumers**: `chat/consumers.py` (`ChatConsumer` at `ws/chat/c/<id>/` and `ws/chat/dm/<id>/`).
* **Models**: `Channel`, `ChannelMembership`, `DirectMessageConversation`, `Message`, `MessageAttachment`, `MessageReaction`.

## 7. Business Rules & Invariants
* Deterministic DM Pairing: `DirectMessageConversation.clean()` enforces `participant1.id < participant2.id` to guarantee that exactly one conversation exists per pair.
* Message Storage & Encryption Disclosure: `Message.content` is stored as readable CommonMark/plain text in PostgreSQL (`models.TextField`). **Chat is not end-to-end encrypted**, and no encryption migration is proposed.
* Soft Deletion, Message Editing & Receipt Model (`M3.6`, `CHAT-07`, `CHAT-08` Implemented): Senders can edit messages (`api_edit_message`) and soft-delete messages for everyone (`api_delete_message`, queuing attached private objects in `PendingStorageDeletion` atomically), and receipt tracking (`MessageReceipt` / `api_ack_receipts`) powers delivered and seen checkmarks. Views and APIs exclude `is_deleted=True` rows.
* Content Sanitization: Server-rendered and live payloads use `render_rich_text` (`bleach.clean()` allowlist) and HTML-escaped JS markdown formatting before rendering.

## 8. Database Relationships
* `Channel` belongs to `Workspace` (CASCADE).
* `DirectMessageConversation` belongs to `Workspace` (CASCADE).
* `Message` belongs to `Workspace` and optionally `Channel` or `DirectMessageConversation`.
* `Message` has many `MessageAttachment` and `MessageReaction` (CASCADE).

## 9. API & WebSocket Interactions
* **WebSocket Routes**:
  - `ws/chat/c/<uuid:channel_id>/`
  - `ws/chat/dm/<uuid:conversation_id>/`
* **JSON Event Payload**:
  ```json
  {
    "type": "chat_message",
    "message": "Hello team!",
    "sender_id": "<uuid>",
    "sender_name": "Alex Chen",
    "avatar": "...",
    "created_at": "2026-10-10T12:00:00Z"
  }
  ```

</details>

## 10. Notifications & Integrations
* Mentions (`@Alex` / Contributor IDs) extract recipients and trigger `NotificationCategory.MENTION` / `CHAT_DM` alerts.
* `ChannelMembership.last_read_at` is updated on HTTP channel view load and message sends for `chat_home` unread counting, while `base_chat.html` sidebar `ch.unread_count`, DM read state, and sender-visible **Seen** (`CHAT-07`, later P2 enhancement) / recipient-acknowledged **Delivered** (`CHAT-08`, optional P3) receipts are not yet implemented.

## 11. Error States, Edge Cases & Open Tracker Findings
* Posting to private channel without membership -> `403 Forbidden` / WebSocket close `4003`.
* Header transport pill shows accurate state (`Connecting...`, `Live`, `Reconnecting...`, `Polling`, `Offline`); visible-tab automatic incremental sync (`2500 ms` `since=<uuid>` polling, single in-flight request guard, stopped immediately when `visibilityState === 'hidden'` or on `pagehide`/`401`/`403`/terminal WS close) and reconnect catch-up run against hardened `api_channel_messages` / `api_direct_messages` (`DEP-HB` compliant):
  - **`CHAT-01` (P1, Phase 1C — Implemented & Owner Verified):** Shared `serialize_chat_message` + `transaction.on_commit(broadcast_chat_message)` + `AetherChatStream` ID deduplication across initial render, WS events, AJAX HTTP responses, and reconnect catch-up.
  - **`CHAT-02` (P1, Phase 1C — Implemented & Owner Verified):** Hardened conversation-scoped `since` UUID cursors with `(created_at, id)` pagination (`has_more`), reconnect/`visibilitychange` recovery, bounded exponential backoff, and stop on terminal auth codes (`4000`/`4001`/`4003`).
  - **`CHAT-03` (P2, Phase 1C — Implemented & Owner Verified):** Status badge accurately reflects `Connecting...`, `Live`, `Reconnecting...`, `Polling`, and `Offline` with `2500 ms` visible-tab auto-sync (`DEP-HB` compliant).
  - **`CHAT-04` (P1, Phase 1C — Implemented & Owner Verified):** AJAX HTTP fallback & attachment uploads return serialized messages and broadcast post-commit without double broadcasting; non-AJAX `POST` redirects preserved; live attachment DOM added.
  - **`CHAT-05` (P1, Phase 1C — Implemented & Owner Verified; Durable Retry Deferred):** Client `client_msg_id` correlation, server `rejected` vs `uncertain` error acks, 10s ACK timeout, safe **Retry** only on confirmed rejections before DB commit, and **Check stream / Dismiss** on unconfirmed drops (durable server-side retry/idempotency across mid-flight drops still requires a `Message` migration).
  - **`CHAT-06` (P1, Phase 1C — Implemented & Owner Verified):** `toggle_reaction` and `ChatConsumer.handle_reaction` enforce channel membership / DM participation, block deleted messages, scope WS reactions to the active room, preserve external DM participants, and revert optimistic UI on rejection.
  - **Chat UI Polish (`CHAT-09` — Owner Approved) & Viewport Flex-Chain Fix (Owner Approved) (12-12-2026):** Left sidebar Channels section (`base_chat.html`) aligned to DM row proportions (`w-8 h-8` 32px icons, `14px` channel names, matching `px-2.5 py-2` / `space-x-2.5` padding and spacing), live DM sidebar preview sync added via `reconcileIncomingMessage()` (`aether_chat_stream.js`), centralized `chat_preview` (`core/templatetags/rich_text.py` + `meetings/templatetags/meeting_tags.py`) replaces raw `CALL_INVITE`/mention syntax in previews (`base_chat.html`, `chat_home.html`, reply snippets), and Chat viewport flex chain (`base.html` `{% block main_classes %}` overridden in `base_chat.html`, plus `min-h-0` / `shrink-0` across `base_chat.html`, `channel_view.html`, and `direct_message.html`) keeps headers, sidebar footer, and message composer anchored with independent scrolling and no bottom gap — **all owner approved**.
  - **Unified Shell & Compact Chat Navigation (`CHAT-UI-01` — Implemented 18-12-2026, Owner Verification Pending):** Restructured authorized `templates/base.html` (`{% block layout %}` lines 128–146) so `templates/components/header.html` extends full viewport width (`w-full h-16 z-30`) above `templates/components/sidebar.html` (unified rail styling with duplicate rail logo removed so `images/logo.png` renders once beside `AetherSpace`). Replaced redundant desktop `"Show Channels & DMs"` row (`base_chat.html`) and `"Channels"` text pills (`channel_view.html`, `direct_message.html`) with shared icon-only `templates/chat/_sidebar_toggle_button.html` (`toggleChatNav()`, `aria-controls="chatChannelsAside"`, dynamic `aria-expanded` / `title` / `aria-label`, plus compact fallback toggle on `chat_home`/`pinned_assets`/`shared_files`), aligned both Channel and DM conversation headers with consistent 16px SVG action icons (`Audio Call`, `Video Call`, `Pinned Messages`, `Shared Files`), and verified across Light/Dark themes and `14` authenticated views.
  - **Chat Completion (`M3.6`, `CHAT-07`, `CHAT-08`, Durable `CHAT-05`) — Implemented & Owner Verified (12-12-2026):** `chat/migrations/0003_messagereceipt_message_client_msg_id_and_more.py` applied cleanly (`[X]`). Sender-only Edit/Delete for everyone (`edit_message`, `delete_message_for_everyone`, WS + HTTP `/edit/` & `/delete/`), recipient-authorized `ack_delivered`/`ack_seen` (`record_message_receipts`, WS + HTTP `/api/receipts/`), single grey `✓` / double grey `✓✓` / double blue `✓✓` ticks on SSR and live outgoing messages, durable idempotent `post_channel_message`/`post_direct_message` retries, and sidebar preview sync (`aether_chat_stream.js`, `direct_message.html`, `channel_view.html`, `base_chat.html`) are **owner verified**.
  - **`M3.1` (P1, Phase 1C — Owner Verified & Closed):** `chat.0004`, `files.0002`, and `files.0003` (RLS) applied (`OK`, `[X]`); `lock_workspace_for_quota()` transactional `select_for_update` + `PendingStorageDeletion` outbox active across Chat, Files, Tasks, and Bugs; `migrate_chat_attachments` (`1/1`) and `migrate_workspace_files` (`5/5`) verified by remote SHA-256; Step B & defect fixes (A/B/C) + Step C–E owner verified (retaining local `media/` backups, periodic `process_pending_deletions` retry scheduling, and possible refresh-dependent Chat sidebar preview as operational observations).
  - **`M3.7` (P2, Phase 1C — Implemented, Owner Verification Pending):** Derived `in_meeting` presence (`accounts/models.py:is_user_in_active_meeting`) from active `MeetingParticipant`/`CallSession` rows (never mutating `UserProfile.preferences['status']`), privacy-safe generic `"In a meeting"` `broadcast_user_presence()` (`meetings/services.py`), and live `aether:presence-change` DOM updates on DM sidebar dots (`templates/chat/base_chat.html`) and DM header dots/badges (`templates/chat/direct_message.html`), preserving message previews and timestamps.
  - **Long URL Overflow Fix (14-12-2026 — Owner Approved for Verified Scope):** Added `.aether-message-content` / `a` / `code` / `pre` `overflow-wrap: anywhere` + `min-w-0` + `overflow-x-hidden` rules across `templates/chat/base_chat.html`, `direct_message.html`, and `channel_view.html` (both SSR and live messages, plus `min-w-0 overflow-hidden` on DM sidebar rows). Confirmed the 3 `chat_message` rows containing `supabase.co` signed URLs have `0` `MessageAttachment` records (manually pasted text/links, not an attachment rendering defect; system attachment links remain `/chat/w/<slug>/attachments/<id>/`). Owner approved for the verified functional/layout scope.
  - **`CHAT-10` (Owner Verified):** Chat completion, sidebar alignment, and receipt/edit/delete UX verified alongside `M3.5` live sidebar approval (`33 / 60` = `55.0%`).

## 12. Tests & Verification Evidence
* `chat/tests.py`: Automated tests covering channel access control, DM canonical pairing, message persistence, and emoji reactions.
* **Extended `M6.3` Manual QA Scope:** Before launch, two-account live verification must confirm `CHAT-01`–`CHAT-06` and `M3.1` (private attachment access and persistence after restart).

## 13. Known Limitations
* Rich text editor uses formatted Markdown and Alpine.js preview rather than a heavy WYSIWYG editor.
* Messages are stored as readable text in PostgreSQL and are **not end-to-end encrypted**; no encryption migration is proposed.
* **Centralized URL Auto-Linking & Plain-Text Previews (`rich_text.py`):** `core/templatetags/rich_text.py:render_rich_text()` (`bleach.Linker`, `https?://` only, `skip_tags=['pre', 'code']`) and `static/js/aether_markdown.js:fallbackClientRender()` (`__AETHER_LINK_N__` placeholder protection + trailing punctuation stripping + `break-all`) both auto-link bare HTTP/HTTPS URLs with `target="_blank" rel="noopener noreferrer"` while preserving code blocks, Markdown links, and mentions (owner approved for functional/layout scope; adversarial XSS verification remains open under `M1.10` / `AUDIT-051`). Centralized `chat_preview` (`core/templatetags/rich_text.py`) resolves structured (`@[Name](ID)`, `@CID`) and legacy `@email` mentions against an authorized workspace `member_lookup` before truncation—preserving ordinary email addresses and unresolved mentions without guessing—and strips raw Markdown syntax (`**`, `*`, `` ` ``, ```` ``` ````, headings, quotes, lists, `[label](url)`) and `CALL_INVITE:`/`CALL_ENDED:` payloads.

## 14. Future Work
* Threaded message replies (Slack-style side drawer).
* Full adversarial XSS payload verification across client/server Markdown pipelines (`M1.10` / `AUDIT-051`).
* **29 Dec 2026 (`PROD-CHAT-SEC-01`, [PR #11](https://github.com/yash-14-web/AetherSpace/pull/11) merged `9abbb61`):** 🟩 **MERGED & DEPLOYED** — Hardened `chat/services.py:process_and_save_channel_avatar()` SVG validation to use centralized `core.utils.validate_svg_bytes()` instead of naive `'<script' in svg_text.lower()` matching. 🟣 **PENDING (separate scope):** Pre-existing bug at `chat/services.py:1114` computes `public_url` when Supabase Storage is configured without assigning it to `channel.avatar`.
