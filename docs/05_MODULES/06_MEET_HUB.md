# Module 06: Meet Hub & Video Conferencing

> [!NOTE]
> **RUNTIME & VERIFICATION STATUS**: All 8 platform modules—including **Meet Hub** (`core.ModuleStatus`)—currently hold `AVAILABLE` status in the live database (`core_modulestatus`), with `GOV-01`–`03` owner-approved, `CALL-CC-01`–`07` & `M3.7` implemented, and single-user 1-on-1 calling verified. **Multi-user concurrent calling, cross-browser ringtone coordination, and multi-party room QA remain pending staging deployment** (`DEP-GATE` confirms pre-launch release gate status).

---

## 1. Purpose
Provides standup video conferencing, audio calls, in-chat calling, and screen sharing for agile teams. Built upon a hybrid architecture pairing a robust Django/Channels application shell with Jitsi Meet's WebRTC SFU engine.

---

## 2. Implementation & Verification Status
* **Backend Architecture**: **Implemented and Tested (Verified)**: Backend unit tests passing in `meetings` (including full JaaS RS256 JWT token generation, cryptographic validation, room routing, call sessions, and WebSocket signaling consumers).
* **Hardware & Audio Media**: **1-on-1 Single-User Calling Verified; Multi-User / Multi-Party Staging Pending** — Owner manually verified single-user DM calling and `"In a meeting"` presence; **multi-user concurrent calls (`CALL-CC`), cross-user `M3.7`, and multi-party scheduled rooms remain pending staging verification**.
* **Unified Presence (`M3.7` — Implemented, Cross-User QA Pending)**: `record_participant_join`, `record_participant_leave`, `end_meeting`, `accept_call_session`, `mark_call_connected`, `end_call_session_for_meeting`, `reconcile_and_prune_stale_calls`, and `cleanup_stale_meetings` trigger centralized `broadcast_user_presence()` (`transaction.on_commit`), deriving generic `"In a meeting"` presence without overwriting manual availability preferences or exposing meeting titles.
* **Private Call Access Hardening (`REL-04` — Implemented & Tightened `20 Dec 2026`, Owner Verification Pending)**: `user_can_access_meeting()` (`meetings/services.py`) enforces fail-closed privacy: `CallSession`-backed calls allow only designated `caller`/`recipient`, channel calls require `channel.has_member(user)`, and legacy/fallback `CHAT_CALL` rows without `channel` or `CallSession` allow strictly `host_id` (never granting access solely from a `MeetingParticipant` attendance row).
* **Rejoin Session Duration Integrity (`REL-07` — Implemented `20 Dec 2026`, Owner Verification Pending)**: `record_participant_join()` reuses an existing `MeetingParticipant` row only when `left_at__isnull=True`, creating a new session row on rejoin after leaving so gaps spent outside the room are never counted as attended time and historical session records are preserved.
* **Runtime Availability & Pre-Launch Gate**: **All Modules `AVAILABLE` in Live DB; `DEP-GATE` Staging Sign-Off Pending** (`check_meetings_maintenance()` enforces gating whenever `ModuleStatus` is switched to `COMING_SOON` or `MAINTENANCE`).
* **JaaS (8x8) Integration**: **Implemented and Tested (Verified)**: Server-side RS256 JWT signing, tenant App ID room prefixing (`${JAAS_APP_ID}/${room_name}`), moderator privilege claims (`context.user.moderator`), anti-fallback security isolation, placeholder key detection, and companion workspace navigation.

---

## 3. Two Distinct Calling Call Paths

AetherSpace implements two clearly separated calling paths depending on the context:

### Path A: 1-on-1 Direct Message Instant Calling (Global Ringing Modal)
* **Trigger**: Click Voice or Video Call in Direct Message header (`direct_message.html`).
* **Mechanism**: Dispatches `aetherspace:initiate_call` DOM CustomEvent.
* **Signaling**: Handled by `GlobalCallConsumer` over WebSocket at `/ws/calls/global/`.
* **Behavior**:
  - Caller sees optimistic outgoing modal while recipient hears the unmodified `static/audio/Ready_State.mp3` ringtone loop on the single lock-holding tab (with DND mute and autoplay unlock fallback).
  - Callee receives real-time incoming ringtone modal across **any** authenticated page of AetherSpace.
  - Callee clicks "Accept & Join" -> Both peers navigate to the generated meeting room.
  - State machine: `RINGING` -> `ACCEPTED` -> `CONNECTED` -> `ENDED` (or `DECLINED` / `MISSED` / `CANCELLED`).

### Path B: Channel & Scheduled Group Meetings (In-Chat Meeting Cards)
* **Trigger**: Click Call button in Channel header (`channel_view.html`) or "Start Instant Meeting" in Meet Hub.
* **Mechanism**: Submits form POST to `meeting_chat_call_routed` / `meeting_start_view`.
* **Behavior**:
  - System creates `Meeting` with `meeting_type = 'CHAT_CALL'`.
  - Automatically posts a joinable meeting card into the channel's message stream so all channel members can join.
  - Creator is redirected immediately into the meeting room as the Host.

---

## 4. Call Sequence & Lifecycle Diagram

```mermaid
sequenceDiagram
    autonumber
    actor Caller as Caller (User A)
    participant ModalA as Outgoing Call Modal (User A)
    participant WS_A as GlobalCallConsumer (User A)
    participant Services as Meeting & Call Services
    participant DB as Supabase PostgreSQL
    participant WS_B as GlobalCallConsumer (User B)
    participant ModalB as Incoming Call Modal (User B)
    actor Callee as Recipient (User B)
    participant Jitsi as Jitsi Meet SFU (IFrame)

    Caller->>ModalA: Clicks Voice / Video Call in DM
    ModalA->>ModalA: Optimistically opens outgoing modal & plays ringback
    ModalA->>WS_A: WS send: {"action": "initiate", "recipient_id": "B", "call_mode": "AUDIO"}
    
    WS_A->>Services: initiate_call_session(workspace, caller=A, recipient=B)
    Services->>Services: reconcile_and_prune_stale_calls(A, B)
    Services->>DB: Create Meeting(type='CHAT_CALL') + CallSession(status=RINGING)
    DB-->>Services: CallSession ID, Meeting Code
    
    Services->>WS_A: group_send("user_calls_A", "call_outgoing", ...)
    Services->>WS_B: group_send("user_calls_B", "call_incoming", ...)
    
    WS_B-->>ModalB: JSON: {"type": "call_incoming", "caller": "A", "call_id": "...", ...}
    ModalB-->>Callee: Plays Ready_State.mp3 in single owner tab & shows modal on any active page
    
    alt Callee Accepts
        Callee->>ModalB: Clicks "Accept & Join"
        ModalB->>WS_B: WS send: {"action": "accept", "call_id": "..."}
        WS_B->>Services: accept_call_session(call_id, user=B)
        Services->>DB: CallSession.status = ACCEPTED
        Services->>WS_A: group_send("user_calls_A", "call_accepted", room_url)
        Services->>WS_B: group_send("user_calls_B", "call_accepted", room_url)
        WS_A-->>ModalA: JSON: {"type": "call_accepted", "room_url": "/meetings/w/.../room/..."}
        WS_B-->>ModalB: JSON: {"type": "call_accepted", "room_url": "/meetings/w/.../room/..."}
        ModalA-->>Caller: Redirects browser to meeting room
        ModalB-->>Callee: Redirects browser to meeting room
        Note over Caller, Callee: Multi-user Staging QA Pending: Live WebRTC Audio/Video Media Exchange
        Caller->>Jitsi: Joins Jitsi Meet room
        Callee->>Jitsi: Joins Jitsi Meet room
    else Callee Declines
        Callee->>ModalB: Clicks "Decline"
        ModalB->>WS_B: WS send: {"action": "decline", "call_id": "..."}
        WS_B->>Services: decline_call_session(call_id)
        Services->>DB: CallSession.status = DECLINED
        Services->>WS_A: group_send("user_calls_A", "call_declined")
        WS_A-->>ModalA: JSON: {"type": "call_declined"}
        ModalA-->>Caller: Stops tone & dismisses modal
    else Ringing Times Out (45s Ring / 30s Accept Grace)
        ModalA->>WS_A: WS send: {"action": "timeout", "call_id": "..."}
        WS_A->>Services: mark_call_missed(call_id)
        Services->>DB: CallSession.status = MISSED
        Services->>WS_A: group_send("user_calls_A", "call_missed")
        Services->>WS_B: group_send("user_calls_B", "call_missed")
        ModalA-->>Caller: Shows "Call Unanswered"
        ModalB-->>Callee: Shows "Missed Call" toast
    end
```

---

## 5. Phase 3.1 Forensic Remediation Findings

During actual two-user manual testing, several critical defects were identified and remediated in code:

| Defect Observed in Manual Testing | Root Cause Diagnosed | Verified Code Remediation |
|---|---|---|
| **Call Disappearance (~1s)** | Form submit event race bypassed JavaScript CustomEvent; stale orphaned `CallSession` in DB blocked new calls with validation error. Outgoing modal dismissed immediately on error. | 1. Replaced `<form>` buttons with `type="button"` dispatching `aetherspace:initiate_call`.<br/>2. Added `reconcile_and_prune_stale_calls()` to auto-prune stale sessions.<br/>3. Outgoing modal retains error notices for 3.0s prior to dismissal. |
| **Phantom Participant ("AetherSpace Contributor")** | `configOverwrite.defaultRemoteDisplayName` was hardcoded to "AetherSpace Contributor"; stale tabs or iframe double initialization rendered extra peers. | 1. Changed `defaultRemoteDisplayName` to "Team Member".<br/>2. Replaced static DB participant badge with dynamic `jitsiApi.getNumberOfParticipants()` listener. |
| **Acoustic Feedback / Audio Echo** | Multiple browser tabs open to the same room on the same machine accessing microphone/speaker simultaneously. | 1. Implemented `BroadcastChannel('aether_meet_<code>')` detecting another active tab and displaying an amber warning banner. **Critical implementation behavior**: The warning mitigates accidental duplicate sessions but does not hard-abort Jitsi initialization merely because the warning appears; a second tab may therefore still create an additional media session if the warning is ignored.<br/>2. Enforced Jitsi `enableEchoCancellation: true` and `enableNoiseSuppression: true`. |
| **5-Minute Disconnection Warning** | 8x8's public `meet.jit.si` domain enforces a mandatory 5-minute timeout on all anonymous iframe embeds. | Added informational banner in room view explaining the public demo mode constraint; prepared JaaS RS256 migration plan. |
| **Moderator Login Prompt** | 8x8's public domain requires moderator login for new anonymous rooms to prevent abuse. | Documented that this external infrastructure limitation is resolved upon JaaS JWT activation (where moderator rights are provided in token claims, e.g. `context.user.moderator: true` [Needs verification against active provider schema]). |

---

<details markdown="1">
<summary>Technical Reference: 8x8 JaaS Configuration, JWT Signing, Calling Locks & Services</summary>

## 6. JaaS (8x8) Integration Architecture & Configuration

AetherSpace includes a production-grade 8x8 JaaS integration that eliminates meeting duration caps and anonymous login barriers while preserving free-tier fallback.

### Configuration Settings & Environment Variables:
* `JAAS_APP_ID`: 8x8 JaaS App ID / tenant identifier (e.g. `vpaas-magic-cookie-...`).
* `JAAS_API_KEY_ID`: 8x8 JaaS API Key identifier (e.g. `vpaas-magic-cookie-.../key-id`).
* `JAAS_PRIVATE_KEY` / `JAAS_PRIVATE_KEY_PATH`: RSA private key (PEM format) used for RS256 token signing. Stored strictly in `.env` / secure environment and never exposed to client-side JavaScript.
* `JAAS_JWT_EXP_SECONDS`: JWT expiration duration (defaults to 7200 seconds / 2 hours).
* `JITSI_DOMAIN`: Automatically resolves to `8x8.vc` when JaaS is configured, or `meet.jit.si` in open-source/free-tier mode.

### Server-Side RS256 JWT Generation (`meetings/services.py`):
1. **Zero External JWT Dependency**: Uses Python's standard `cryptography` primitives (`rsa`, `hashes.SHA256()`, `padding.PKCS1v15()`) to produce RFC 7519 compliant RS256 JWTs without third-party token library drift.
2. **Standard 8x8 JaaS Claims**:
   - `iss`: `"chat"`
   - `aud`: `"jitsi"`
   - `sub`: Tenant App ID (`JAAS_APP_ID`)
   - `room`: Meeting room name (un-prefixed in payload claims)
   - `nbf` / `exp`: Issued with 10-second clock skew tolerance and configurable expiration window.
   - `context.user`: Includes `id`, `name`, `email`, `avatar`, and `moderator` (set to `True` for workspace host/manager, `False` for contributors).
   - `context.features`: Enables recording, live streaming, and file uploads for moderators.
3. **Tenant Room Prefixing**:
   - When JaaS is active, the iframe loads room `f"{JAAS_APP_ID}/{meeting.jitsi_room_name}"` from `https://8x8.vc/external_api.js`.
4. **Anti-Fallback Security Isolation**:
   - If `JAAS_APP_ID` is configured but private keys are missing or invalid, the room view disables the media engine and surfaces an error banner. It **never** silently falls back to unauthenticated public Jitsi with sensitive workspace meetings.
   - When JaaS is unconfigured (`JAAS_APP_ID=""`), the platform defaults to standard Jitsi (`meet.jit.si` or self-hosted) for free-tier sustainability.
5. **Placeholder Detection & Diagnostics**:
   - `validate_jaas_credentials()` and `_is_placeholder_key_id()` detect unconfigured placeholder strings (such as `your_api_key_id`), providing clear administrative diagnostics.
6. **Workspace Companion Navigation**:
   - Embedded navigation drawer (`workspace_nav`) allows active meeting participants to view tasks, project details, calendar, and chat without interrupting their audio/video connection.
7. **Join with Code/Link & Privacy Isolation**:
   - Meet Hub and the sidebar expose `meetings:meeting_join`, alongside global shortcuts `/meetings/join/` and `/meetings/room/<meeting_code>/`. Cross-workspace meeting links route authorized active members directly to the target workspace room.
   - `meet_router` and `meeting_join_global_view` use `resolve_user_active_workspace_or_raise()` so Contributors with zero workspaces receive HTTP `403 Access Restricted` rather than redirecting into `workspaces:create`.
   - `user_can_access_meeting()` enforces 1-on-1 `CallSession` isolation (caller & recipient only) and Channel call isolation across room views, join, detail, signaling APIs, and WebSockets.
   - `get_meethub_meetings_base_queryset()` excludes `CHAT_CALL`, `channel`, and `CallSession` records from Meet Hub, Master Dashboard, and Workspace Dashboard. Meeting History defaults to Scheduled & Instant meetings (`scope=meetings`) and offers a privacy-scoped `My Chat & 1-on-1 Calls` view (`scope=chat_calls`) showing only calls the current user participated in.
8. **Room Lifecycle, Pre-Join Sharing, RSVP & Moderation**:
   - Instant meeting creation (`meeting_start_view` / `meeting_start.html`) renders a pre-join sharing panel (`?created=<code>`) with **Copy Code**, canonical **Copy Link** (`/meetings/room/<meeting_code>/`), and **Join Meeting Now** before entering the room.
   - Pre-join camera/microphone switches and `is_audio_only` map to Jitsi `startWithAudioMuted` / `startWithVideoMuted`.
   - Scheduled meetings support full editing/rescheduling (`meeting_edit_view`), invitee RSVP (`Accept` / `Decline` via `meeting_rsvp_view`), cancellation (`meeting_confirm_cancel.html`), and host re-opening (`meeting_reopen_view`, clearing `empty_since`).
   - **Calendar Sync & Expired Scheduled Meetings (`M3.4` / `M0.5`)**: `sync_meeting_to_calendar()` (`meetings/services.py`) keeps scheduled Meet Hub meetings synchronized with `CalendarEvent` (`update_or_create(linked_meeting=meeting)`) across schedule, edit, end, and cancel flows—preserving existing `CalendarEventAttendee` RSVP responses (`get_or_create`), removing obsolete attendees (`exclude(user_id__in=invite_user_ids).delete()`), and excluding linked meetings from the standalone `Meeting` fallback in `calendars/services.py` to prevent duplicate events. Past-due `SCHEDULED` meetings (`scheduled_end <= now`) are lazily closed by `expire_meeting_if_grace_elapsed()` before direct link/code admission. (Calendar RSVP and Calendar-to-Meeting edit sync remain tracked separately under `M3.4`.)
   - **Meet Service Governance (`ASP-PROP-MEET-001` — `GOV-01`–`GOV-03` Owner Approved; `meetings.0005` & `notifications.0003` Applied)**:
     - Implemented in `meetings/governance.py`, `meetings/services.py`, `meetings/views.py`, `admin_panel/views.py`, `templates/meetings/meet_restricted.html`, and `templates/admin_panel/meet_governance.html`.
     - **Enforcement & JWT Limitation:** `check_user_meet_access()` (`select_for_update()`) is enforced across all Meet Hub views, `create_instant_meeting`, `create_chat_call`, `initiate_call_session`, `accept_call_session`, `generate_jaas_jwt()`, `MeetingRoomConsumer`, and `GlobalCallConsumer` call actions (while keeping normal Chat messaging, notifications, and global WebSocket connectivity intact). *Known Limitation:* An already-issued 8x8 JaaS JWT loaded inside an active browser iframe remains valid until its `exp` (default `7200s`) unless kicked; new admissions, heartbeats, and JWT issuance are blocked immediately.
     - **31-Day Restrictions, Idempotent Restoration & Appeals:** Platform Admin-only restriction/restoration/violation/appeal controls (`AuditLog`-backed), 31-day default duration, lazy auto-expiry with `restoration_notified_at` idempotency guard, single pending appeal per user, and retained restriction history.
     - **Internal Analytics & 90-Day Lazy Cleanup:** `get_meet_analytics_data()` + `purge_expired_client_metadata()` lazily clear `client_browser`/`client_os`/`client_device_type` after 90 days (no extra heartbeats/workers); `record_participant_join()`, `meeting_ping_api`, and `MeetingRoomConsumer.record_join()` all propagate coarse HTTP/WebSocket `User-Agent` metadata cleanly and upgrade `Unknown` when real browser headers arrive (historical blank rows display `"Unknown"` without fabricating data). `meet_governance.html` provides tabbed Governance Navigation (`Overview`, `Meet Analytics`, `Meet Access` with `people_search_select.html` + `admin_panel:api_people_search?active_only=1` & `min-w-[280px]` dropdown, `Violations`, `Appeals`, `MAU Usage` automatic status indicators + utilization/remaining/next-threshold/last-evaluated metrics, and `History`). `evaluate_and_alert_mau_thresholds()` runs automatically during `record_participant_join()` on real admissions and alerts Platform Admins once per month at `10, 15, 20, 23, 25` estimated MAUs without blocking (`GOV-04` JaaS webhooks remain deferred).
   - **600-Second Empty-Room Grace & Separate Leave/End**: `Leave Meeting` (`action='leave'`) only marks the caller's `left_at` and starts `Meeting.empty_since` once when the room becomes empty (never extending on repeated leaves, and never terminating other active participants on host leave). `End Meeting for Everyone` (`action='end'`) is restricted to Host/Admin/Manager and immediately ends the session. `expire_meeting_if_grace_elapsed()` (`meetings/services.py`) uses `select_for_update()` to lazily enforce the `180s` participant heartbeat freshness window and `600s` empty-room grace period (with safe `updated_at`/`created_at` fallback for legacy `NULL` `empty_since` rows) before admitting participants, accepting heartbeats, or rendering Meet Hub—without background workers or artificial keepalives.
   - `meeting_room.html` connects to `ws/meetings/<slug>/<meeting_code>/` for instant end/kick updates and uses CSRF-tokenized `FormData` with `navigator.sendBeacon` on tab close.
9. **Concurrent Call Handling, Multi-Tab Coordination & `Ready_State.mp3` Ringtone (`CALL-CC-01`–`07`)**:
   - **Atomic Admission & Cross-Calling Protection (`CALL-CC-01`, `CALL-CC-02`, `CALL-CC-07`):** `initiate_call_session()` and channel `create_chat_call()` acquire deterministic ascending `User.objects.select_for_update().order_by('id')` locks inside `@transaction.atomic`, reconcile stale calls/meetings, enforce busy-user detection across personal `CallSession`s, Channel `CHAT_CALL`s, and live Meet Hub `MeetingParticipant` rooms, preserve the first call on simultaneous `A ↔ B` cross-calling or third-party `A+C → B` attempts (HTTP `409 Conflict` / WS `call_error`, never auto-connecting or replacing), return opaque `403` `"Recipient is unavailable for calls."` when `check_user_meet_access(recipient)` is restricted, and enforce DB invariants via `meetings.0006` partial `UniqueConstraint`s (`uniq_active_call_per_caller`, `uniq_active_call_per_recipient`).
   - **Lifecycle, Timers, Presence & Room Termination (`CALL-CC-03`, `CALL-CC-04`):** Ringing sessions no longer create premature `MeetingParticipant` rows or `"In a meeting"` status; `decline`, `cancel`, `timeout` (authorized to `caller`/`recipient` with server-authoritative `45s` check), and `reconcile_and_prune_stale_calls` lock `CallSession` rows, close backing `Meeting` rows, maintain the `30s` `ACCEPTED` join grace period and `600s` instant empty-room grace, broadcast `presence_change` after commit, and emit `room_call_ended` cleanly from `leave_meeting_api` / `meeting_heartbeat_api(action='leave')`.
   - **Multi-Tab, Ringtone & Card Synchronization (`CALL-CC-05`, `CALL-CC-06`):** `globalCallManager()` in `templates/components/incoming_call_modal.html` plays unmodified `static/audio/Ready_State.mp3` using `localStorage` + `BroadcastChannel('aether_call_sync')` single-tab ringtone locking with autoplay-blocked unlock fallback, displays server-authoritative countdown TTLs (`remaining_ttl_seconds`), enforces strict `call_id` matching across WebSocket/HTTP events, retains `ownedCallId` / `sessionStorage('aether_owned_call_id')` single-tab join navigation, and updates DM `CALL_INVITE` cards + `scope=chat_calls` history outcomes cleanly (`direct_message.html`, `meeting_tags.py`, `chat/services.py`, `aether_chat_stream.js`). Atomic cache counter adjustments (`core/cache_utils.py:safe_cache_adjust`) prevent multi-tab socket ref-count drift.
   - **`GlobalCallConsumer` Handshake Optimization (`PERF-PHASE-B`, `meetings/consumers.py`, `core/cache_utils.py`):** `GlobalCallConsumer.connect()` batches `workspace_ids`, fast `CallSession.exists()` pre-check (invoking full `get_active_call_for_user()` locking only when an active call exists), and `assume_online` derived `presence_info` into `_bootstrap_connect()` on one PG connection, executing it concurrently (`asyncio.gather`) with `incr`-first `record_socket_connect_cache()` (cutting warm multi-tab handshake from `1102.4ms` to `678.7ms` and eliminating ~`400ms` idle post-accept call locking).
   - `meeting_room.html` clears its Jitsi `pollTimer` inside the `load` and `error` listeners with `{ once: true }` so media initialization never overlaps.

</details>

---

## 7. Pending Manual Verification Checklist (Owner Required)

Before Meet Hub can be ungated:
- [ ] Physical two-device audio clarity check (using headphones or separate rooms).
- [ ] Bidirectional video track delivery verified between two separate users.
- [ ] Screen sharing verified with display-capture permissions.
- [ ] Real-time two-user concurrent call QA (`A+C → B` busy rejection, `A ↔ B` cross-calling first-call preservation, Channel-call / Meet Hub room busy rejection, `Ready_State.mp3` single-tab loop & autoplay unlock across tabs/pages, 45s timeout, 30s F5 accept grace, opaque restricted-recipient message, DM `CALL_INVITE` card & `scope=chat_calls` outcome sync).
- [ ] Host meeting termination verifies that attendees are disconnected and meeting status updates to `ENDED`.
- 🟢 **`MEET-PREJOIN-01` (30 Dec 2026 — PR #13 Pending Merge):** Implementation completed, owner manual QA passed. Added shared pre-join privacy screen (`templates/meetings/meeting_prejoin.html`) with camera and microphone OFF by default, explicit permission activation, race-safe stream cleanup (`camReqSeq`/`micReqSeq`, `track.stop()` on toggle-off/device-switch/cancel/unload/join), server-side admission (`grant_meeting_admission`/`has_meeting_admission`/`clear_meeting_admission`) enforced on room `POST`, WebSocket (`4003`), heartbeat (`403`), and unadmitted leave beacons (allowing active participants to leave cleanly). Failed JaaS initialization returns `503` pre-join with zero false attendance. Preserved `is_audio_only` lock and direct Chat Hub calling bypass. Replaced `"End-to-end encrypted"` with `"Encrypted in transit (WebRTC/TLS)"` on `meeting_start.html`, filtered `INSTANT`/`CHAT_CALL` out of `ScheduleMeetingForm` & scheduled `meeting_edit`, and switched Meet Hub `today_meetings` to local timezone midnight.
- 🟢 **`MEET-RSVP-02` (30 Dec 2026 — PR #13 Pending Merge):** Implementation completed, owner manual QA and isolated PostgreSQL 17.12 concurrency verification passed. Added full **Accept / Maybe / Decline** RSVP buttons, zero-migration `MeetingInvite.status_label`, RSVP summary count chips, cancelled/ended guard, and centralized row-locked `apply_meeting_or_event_rsvp()` with immediate organizer email (`EmailEventType.MEETING_UPDATED`, `meeting_detail` CTA) and in-app notification on commit.
- 🟣 **`UI-RESP-01` (30 Dec 2026):** Broad mobile responsiveness optimization deferred to a future release (desktop-first v1.0). Pre-join privacy and RSVP controls remain functional and accessible on mobile.
