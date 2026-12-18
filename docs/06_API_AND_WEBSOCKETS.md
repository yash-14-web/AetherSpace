# AetherSpace HTTP Endpoints & WebSocket Reference

This document enumerates the HTTP endpoints and real-time WebSocket channels active in the AetherSpace codebase.

---

## 1. WebSocket Routes & Channel Consumers

Real-time communication in AetherSpace is orchestrated via Daphne ASGI and Django Channels 4.

```
ProtocolTypeRouter -> AllowedHostsOriginValidator -> AuthMiddlewareStack -> URLRouter (aetherspace/asgi.py):
chat.routing.websocket_urlpatterns + meetings.routing.websocket_urlpatterns
```

### 1.1 `GlobalCallConsumer`
* **Route**: `ws/calls/global/`
* **Auth Requirement**: Authenticated user session (`AuthMiddlewareStack`).
* **Purpose**: Universal real-time incoming call signaling, ringing modal dispatch, and call state transitions across *any* active page of the platform.
* **Channel Group**: `user_calls_<uuid:user_id>`
* **Handled Client Actions**:
  | Action | Payload Fields | Description | Server Response / Broadcast |
  |---|---|---|---|
  | `initiate` | `recipient_id`, `call_mode` ('AUDIO'/'VIDEO'), `workspace_slug` | Starts a 1-on-1 call session. | Emits `call_outgoing` to caller, `call_incoming` to recipient. |
  | `accept` | `call_id` | Recipient accepts ringing call. | Updates DB status to `ACCEPTED`; broadcasts `call_accepted` with `room_url`. |
  | `decline` | `call_id` | Recipient declines ringing call. | Updates DB status to `DECLINED`; broadcasts `call_declined` to caller. |
  | `cancel` | `call_id` | Caller cancels unanswered call. | Updates DB status to `CANCELLED`; broadcasts `call_cancelled` to callee. |
  | `timeout` | `call_id` | Ringing expires without answer. | Updates DB status to `MISSED`; broadcasts `call_missed` to both peers. |
  | `connected`| `call_id` | Both peers entered meeting room. | Updates DB status to `CONNECTED`. |
  | `end` | `call_id` | Either peer hangs up call. | Updates DB status to `ENDED`; broadcasts `call_ended`. |
* **Server Broadcast Events**:
  - `call_incoming`: Plays the unmodified `static/audio/Ready_State.mp3` loop in a single lock-holding browser tab (via `localStorage` + `BroadcastChannel`, muting in DND with autoplay-unlock fallback) and renders the incoming call modal globally.
  - `call_accepted`: Closes ringing modal and redirects the single call-owning tab to the room URL.
  - `call_declined` / `call_cancelled` / `call_missed`: Stops ringtone cleanly, displays outcome notice, and dismisses modals.
  - `call_error`: Shows busy/unavailable notice (`409` / opaque `403` `"Recipient is unavailable for calls."`) cleanly prior to dismissal.

### 1.2 `ChatConsumer`
* **Routes**:
  - `ws/chat/c/<uuid:channel_id>/` (Channel messages)
  - `ws/chat/dm/<uuid:conversation_id>/` (1-on-1 Direct messages)
* **Auth Requirement**: Authenticated workspace member with access to the channel/conversation.
* **Purpose**: Real-time team chat message exchange, typing indicators, and emoji reaction synchronization.
* **Channel Group**: `chat_<uuid:channel_id>` or `dm_<uuid:conversation_id>`
* **Handled Client Events**:
  - `chat_message`: Persists `Message` record and broadcasts to group.
  - `typing_indicator`: Relays ephemeral typing banner (`"Alex Chen is typing..."`).
  - `reaction_add` / `reaction_remove`: Toggles `MessageReaction` and updates counts.

### 1.3 `MeetingSignalingConsumer`
* **Route**: `ws/meetings/<slug>/<meeting_code>/`
* **Auth Requirement**: Authenticated workspace member.
* **Purpose**: Attendance tracking, hand-raising events, and meeting termination signals.

---

## 2. Key HTTP API & Asynchronous View Endpoints

AetherSpace utilizes server-side rendered Django views with targeted JSON API endpoints for dynamic interactions:

### 2.1 Workspace Endpoints (`workspaces/urls.py`)
| Endpoint | Method | Purpose | Auth & RBAC | Status Codes |
|---|:---:|---|---|:---:|
| `/workspaces/dashboard/` | GET | Role-aware Dashboard Router (`M3.3`) | Authenticated | 302 |
| `/workspaces/master/` | GET | Master Dashboard (cross-workspace) | Eligible Admin / Manager / Multi-Workspace Member | 200, 302 |
| `/workspaces/w/<slug>/` | GET | Workspace Tactical Dashboard | `@workspace_member_required` | 200, 403, 404 |
| `/workspaces/w/<slug>/team/` | GET | Workspace Team Directory | `@workspace_member_required` | 200, 403 |
| `/workspaces/w/<slug>/settings/` | GET, POST | Workspace Settings & Branding *(Quotas Read-Only)* | Workspace Admin Only | 200, 302, 403 |
| `/workspaces/w/<slug>/team/invite/` | POST | Send Member Email Invitation | Workspace Admin Only | 302, 400, 403 |
| `/workspaces/w/<slug>/request-access/` | POST | Submit Workspace Access Request | Authenticated User | 302, 400 |

### 2.2 Task & Chat Endpoints
| Endpoint | Method | Purpose | Auth & RBAC | Status Codes |
|---|:---:|---|---|:---:|
| `/tasks/w/<slug>/` | GET | Sprint Kanban & Backlog | `@workspace_member_required` | 200, 403 |
| `/tasks/w/<slug>/<task_code>/` | GET | Task Cockpit & Optional Subtasks | `@workspace_member_required` | 200, 404 |
| `/tasks/w/<slug>/create/` | GET, POST | Create 6-Digit Task (`######`) | `@workspace_member_required` + Role/Grant | 200, 302, 400 |
| `/tasks/w/<slug>/<task_code>/status/` | POST | Transition Status (Kanban API) | `@workspace_member_required` | 200, 400, 403 |
| `/tasks/w/<slug>/<task_code>/subtask/toggle/`| POST | Toggle Subtask Completion | `@workspace_member_required` | 200, 400 |
| `/tasks/w/<slug>/<task_code>/review/` | POST | Submit PR Code Review (`CR-######`) | `@workspace_member_required` | 200, 302 |
| `/chat/w/<slug>/api/messages/<id>/edit/` | POST | Edit Own Chat Message | Conversation Member & Author | 200, 403 |
| `/chat/w/<slug>/api/messages/<id>/delete/` | POST | Soft-Delete Own Message + Queue Files | Conversation Member & Author | 200, 403 |

### 2.3 Bug Endpoints (`bugs/urls.py`)
| Endpoint | Method | Purpose | Auth & RBAC | Status Codes |
|---|:---:|---|---|:---:|
| `/bugs/w/<slug>/` | GET | Defect Triage Register | `@workspace_member_required` | 200, 403 |
| `/bugs/w/<slug>/<bug_code>/` | GET | Defect Details & Repro Steps | `@workspace_member_required` | 200, 404 |
| `/bugs/w/<slug>/create/` | GET, POST | Raise Defect (`B-######`) | `@workspace_member_required` | 200, 302, 400 |
| `/bugs/w/<slug>/<bug_code>/status/` | POST | Transition Bug Status | `@workspace_member_required` | 200, 400 |

### 2.4 Meet Hub & Calendar RSVP Endpoints (`meetings/urls.py`, `calendars/urls.py`)
| Endpoint | Method | Purpose | Auth & RBAC | Status Codes |
|---|:---:|---|---|:---:|
| `/meetings/w/<slug>/` | GET | Meet Hub Standup Dashboard | `@workspace_member_required` + Governance/Maintenance | 200, 403, 503 |
| `/meetings/w/<slug>/room/<code/>` | GET | Jitsi Media Room (`600s` empty grace) | `@workspace_member_required` + Meet Access | 200, 403, 503 |
| `/meetings/w/<slug>/call/initiate/` | POST | Atomic 1-on-1 Call Initiation | `@workspace_member_required` + Meet Access | 200, 403, 409 |
| `/meetings/w/<slug>/call/chat-call/` | POST | Atomic Channel Call Room | `@workspace_member_required` + Meet Access | 200, 302, 409 |
| `/meetings/w/<slug>/api/<code/>/end/` | POST | End Meeting for Everyone / Leave | Host/Admin/Manager (End) or Participant (Leave) | 200, 403 |
| `/meetings/w/<slug>/api/<code/>/ping/` | POST | Participant Freshness Heartbeat (`180s`) | Room Participant + Non-Expired Room | 200, 400, 410 |
| `/calendar/rsvp/<token>/` | GET, POST | Signed 72h Email RSVP Confirmation & Commit | Authenticated + Recipient-Bound Token | 200, 302, 403 |

### 2.5 File Storage Endpoints (`files/urls.py`)
| Endpoint | Method | Purpose | Auth & RBAC | Status Codes |
|---|:---:|---|---|:---:|
| `/files/w/<slug>/` | GET | Folder & File Directory | `@workspace_member_required` | 200, 403 |
| `/files/w/<slug>/upload/` | POST | Upload File to Private Bucket (`20 MB`) | `@workspace_member_required` + Quota Lock | 302, 400 |
| `/files/w/<slug>/file/<id>/download/` | GET | Authenticated Signed-URL File Download | `@workspace_member_required` | 200, 302, 403, 404 |
| `/files/w/<slug>/file/<id>/preview/` | GET | In-Browser Document Preview | `@workspace_member_required` | 200, 403, 404 |

### 2.6 Time Tracking Endpoints (`timetracking/urls.py`)
| Endpoint | Method | Purpose | Auth & RBAC | Status Codes |
|---|:---:|---|---|:---:|
| `/timetracking/w/<slug>/` | GET | Time Tracking Dashboard | `@workspace_member_required` | 200, 403 |
| `/timetracking/w/<slug>/timer/start/` | POST | Start Running Stopwatch | `@workspace_member_required` | 200, 400 |
| `/timetracking/w/<slug>/timer/pause/` | POST | Pause Active Stopwatch | Entry Owner Only | 200, 400 |
| `/timetracking/w/<slug>/timer/resume/` | POST | Resume Paused Stopwatch | Entry Owner Only | 200, 400 |
| `/timetracking/w/<slug>/timer/stop/` | POST | Finalize Labor Entry | Entry Owner Only | 200, 400 |

### 2.7 Administration Endpoints (`admin_panel/urls.py`)
| Endpoint | Method | Purpose | Auth & RBAC | Status Codes |
|---|:---:|---|---|:---:|
| `/admin-panel/` | GET | Admin Governance Cockpit | Platform Admin Only | 200, 403 |
| `/admin-panel/users/` | GET | User Directory & Registration Approvals | Platform Admin Only | 200, 403 |
| `/admin-panel/users/<user_id>/approve/` | POST | Approve Registration (`PENDING`/`REJECTED`) | Platform Admin Only | 302, 403 |
| `/admin-panel/workspaces/<slug>/quota/` | POST | Modify Workspace Seat & Storage Quotas (`M1.5`) | Platform Admin Only | 302, 400, 403 |
| `/admin-panel/meet-governance/` | GET, POST | 31-Day Restrictions, Appeals, Violations & MAU | Platform Admin Only | 200, 302, 403 |
| `/admin-panel/modules/` | GET, POST | Feature Gate Toggles (`AVAILABLE`/`MAINTENANCE`/`COMING_SOON`) | Platform Admin Only | 200, 302, 403 |
| `/admin-panel/backup/` | GET, POST | JSON Snapshot & 2 MB Excel Workspace Backup/Restore | Platform Admin Only | 200, 400, 403 |

<details markdown="1">
<summary>Technical Reference: ASGI Consumer Optimizations & Channel Layer Routing</summary>

* `aetherspace/asgi.py`: `ProtocolTypeRouter` -> `AllowedHostsOriginValidator` -> `AuthMiddlewareStack` -> `URLRouter(chat.routing.websocket_urlpatterns + meetings.routing.websocket_urlpatterns)`.
* `meetings/consumers.py` (`GlobalCallConsumer`): Executes batched `_bootstrap_connect()` DB check (`CallSession.exists()` fast path + `assume_online` availability) concurrently via `asyncio.gather()` alongside `incr`-first `record_socket_connect_cache()`.
* `REDIS_CHANNEL_LAYER_ENABLED` defaults to `False` (retaining `InMemoryChannelLayer` on a single Daphne worker) while Redis cache handles auth throttling and debounced presence reads/writes.

</details>
