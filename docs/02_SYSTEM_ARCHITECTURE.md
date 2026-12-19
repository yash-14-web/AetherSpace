# AetherSpace System Architecture

## 1. Plain-English Overview: What the Architecture Does & Why

AetherSpace is structured as a single, maintainable web monolith built with Django and Django Channels so small teams (5–15 people) get fast server-rendered pages alongside live team chat, incoming 1-on-1 call signaling, and instant presence updates without microservice operational overhead. All permanent state lives outside the ephemeral application server: relational business data sits in Supabase PostgreSQL (with Row-Level Security on internal outbox and governance tables), sensitive uploaded workspace files sit in a private Supabase storage bucket accessed through short-lived authorized links, and authentication cooldowns run on TLS-secured Upstash Redis with automatic local fallback during outages.

```mermaid
flowchart TB
    subgraph Client["Client Browser"]
        HTML["Django SSR + Tailwind"]
        Alpine["Alpine.js UI Controls"]
        Jitsi["Jitsi / 8x8 JaaS Frame"]
        WS["WebSocket Client"]
    end

    subgraph Server["Render Singapore Container (Daphne ASGI)"]
        Daphne["Daphne ASGI Server"]
        HTTPRouter["HTTP Request Pipeline"]
        WSRouter["Channels WebSocket Router"]
        ORM["Django ORM"]
    end

    subgraph Data["Supabase Mumbai + Upstash Singapore"]
        Postgres[("PostgreSQL 15+ & RLS")]
        PrivateStorage[("Private Bucket: aetherspace-private")]
        PublicStorage[("Public Branding: Aether Space 1")]
        Redis[("Upstash Redis (TLS rediss://)")]
    end

    subgraph External["Email & Conferencing"]
        Brevo["Brevo SMTP Relay"]
        JitsiSFU["8x8 JaaS / Jitsi Media SFU"]
    end

    HTML -->|HTTPS| Daphne
    WS -->|WSS| Daphne
    Jitsi -->|WebRTC SFU Media| JitsiSFU
    Daphne --> HTTPRouter
    Daphne --> WSRouter
    HTTPRouter --> ORM
    WSRouter --> ORM
    ORM --> Postgres
    HTTPRouter -->|Private Signed URLs| PrivateStorage
    HTTPRouter -->|Public Logos/Avatars| PublicStorage
    HTTPRouter -->|Auth Rate Limits| Redis
    HTTPRouter -->|72h RSVP Mail| Brevo
```

<details>
<summary>Technical Reference: ASGI Pipeline, Channel Layers & Concurrency Controls</summary>

* **Runtime Stack:** Python 3.12+ / 3.13, Django 5.2 LTS (`STORAGES` configured), Django Channels 4, Daphne 4.x (`Procfile` / `render.yaml`), WhiteNoise static compression.
* **Redis Flags (`aetherspace/settings.py`):** `REDIS_CACHE_ENABLED=True` attaches native `RedisCache` (`Upstash` TLS) for authentication cooldowns and debounced presence; `REDIS_CHANNEL_LAYER_ENABLED=False` preserves single-worker `InMemoryChannelLayer` initially to conserve free-tier quota (`500k` commands/month).
* **Concurrent Call Serialization (`meetings/services.py`):** `initiate_call_session()` pairs deterministic `User.objects.select_for_update().order_by('id')` row locking with partial unique indexes (`uniq_active_call_per_caller`, `uniq_active_call_per_recipient`) to prevent simultaneous cross-calling or multi-caller race conditions. Note: Live multi-user, PostgreSQL concurrency, and cross-browser QA remain pending staging deployment.
* **Phase A Request, Presence & Display Caching (2026-12-18):**
  * **Batched Presence (`core/cache_utils.py`, `accounts/models.py`):** `get_users_availability_map()` / `attach_users_availability()` batch `user_last_seen_<id>` lookups via one Redis `MGET` (`safe_cache_get_many`) plus `<=2` SQL queries (`get_active_meeting_user_ids`) and populate `_availability_status_cache` and `_status_message_cache` on each `User` instance.
  * **Module Status Reuse & Live Enforcement (`core/models.py`, `core/middleware.py`, `core/context_processors.py`):** `ModuleMaintenanceMiddleware` skips DB queries on non-enforced paths (`is_enforced_module_path`) and reads authoritative DB status (`use_cache=False`) on enforced module routes, sharing `request._module_statuses` with `aetherspace_global_context()` (`0` extra queries). `ModuleStatus.get_status_obj()` / `is_module_available()` query DB directly without process-local cache so enforcement never uses stale local state; `caches['local']` (30s TTL) is reserved strictly for unauthenticated public UI rendering.
  * **Read-Only Storage Display Cache (`files/services.py`, `files/apps.py`, `workspaces/context_processors.py`):** Sidebar/display callers pass `use_cache=True, include_shared_count=False` to cache `ws_storage_display_v1:<workspace_id>` in `caches['local']` (`30s` TTL, invalidated by `FilesConfig.ready()` `post_save`/`post_delete` signals across `StoredFile`, `Folder`, `PendingStorageDeletion`, `FileVersion`, `MessageAttachment`), while transactional quota enforcement keeps `use_cache=False`.
* **Phase B Static Versioning, WebSocket Connect & Read-Only DB Pooling Evaluation (2026-12-18):**
  * **Content-Based Asset Versioning (`core/templatetags/static_assets.py`, `templates/base.html`, `templates/chat/base_chat.html`, `templates/core/landing.html`):** Replaced per-second `?v={% now 'U' %}` cache-busting with `{% asset_version '<path>' %}` (12-char SHA-256 hash cached by `(st_mtime_ns, st_size)` and auto-updated on file change).
  * **WebSocket Connect Optimization (`meetings/consumers.py`, `core/cache_utils.py`):** `GlobalCallConsumer.connect()` runs `_bootstrap_connect()` (1 PG connection combining `workspace_ids`, fast `CallSession.exists()` pre-check, and `presence_info`) in parallel (`asyncio.gather`) with `record_socket_connect_cache()` (`incr`/`decr`-first `safe_cache_adjust()` reducing Redis calls), eliminating post-accept `@transaction.atomic` call locking on idle connects.
  * **Database Endpoint Evaluation (Read-Only, Unchanged):** Live config inspects as Supabase Supavisor Session Pooler (`port=5432`, project-qualified user, `CONN_MAX_AGE=0`, `DISABLE_SERVER_SIDE_CURSORS=False`, PostgreSQL `17.11`). With `CONN_MAX_AGE=0`, each cold request or `@database_sync_to_async` hop pays ~`200ms` TLS/auth connect overhead; switching to Supavisor Transaction Mode (`port=6543`, `DISABLE_SERVER_SIDE_CURSORS=True`) or bounded persistence requires separate owner approval.

</details>

---

## 2. Request Lifecycle

### HTTP Request Lifecycle
1. **Client Request**: Browser initiates HTTPS request to Render's reverse proxy, which terminates SSL and forwards traffic to the Daphne process listening on `$PORT`.
2. **Security & Session Middleware**:
   - `SecurityMiddleware`: Validates SSL proxy headers (`HTTP_X_FORWARDED_PROTO`) and applies HSTS/X-Frame-Options headers.
   - `WhiteNoiseMiddleware`: Intercepts and serves static assets (`/static/*`) with long-lived caching headers.
   - `SessionMiddleware`: Deserializes user session from `sessionid` cookie stored in PostgreSQL.
   - `AuthenticationMiddleware`: Resolves `request.user` via the custom `accounts.User` model.
   - `CSRFViewMiddleware`: Enforces CSRF token validation on state-changing methods (`POST`, `PUT`, `DELETE`).
   - `WorkspaceMiddleware` & Decorators: Validates membership via `@workspace_member_required`.
3. **View & Service Dispatch**: The matched view function queries the database through the Django ORM using `select_related()` and `prefetch_related()` to avoid N+1 queries.
4. **Template Rendering**: The view passes Python context dictionaries to Django templates, producing the final HTML payload styled with Tailwind utility classes.
5. **Client Rehydration**: Alpine.js boots in the browser, binding interactive state (dropdowns, modals, tabs) directly to DOM attributes (`x-data`, `x-show`, `@click`).

### WebSocket Event Lifecycle
1. **Connection Handshake**: Browser opens WebSocket connection to `wss://<host>/ws/...`.
2. **Protocol Routing**: `aetherspace.asgi.py` routes the socket to `AuthMiddlewareStack`, which authenticates the user from session cookies.
3. **Consumer Execution**:
   - `/ws/chat/c/<channel_id>/` & `/ws/chat/dm/<conv_id>/`: Handled by `ChatConsumer`.
   - `/ws/calls/global/`: Handled by `GlobalCallConsumer` across all authenticated pages.
   - `/ws/meetings/<slug>/<code/>`: Handled by `MeetingSignalingConsumer`.
4. **Channel Layer Dispatch**: Events are broadcast to channel layer groups (e.g. `user_calls_<uuid>`, `chat_<uuid>`), relaying JSON payloads to connected clients instantaneously.

---

## 3. Application Boundaries & Responsibilities

The codebase is partitioned into distinct, modular Django applications:

```mermaid
flowchart LR
    accounts["accounts — Authoritative Identity"]
    core["core — Gates, Docs & Utils"]
    workspaces["workspaces — Multi-Tenancy Isolation"]
    tasks["tasks — Backlog, Sprints, Code Reviews"]
    bugs["bugs — Defects, Severity, Repro Steps"]
    chat["chat — Channels, DMs, WebSockets"]
    meetings["meetings — Jitsi Rooms, 1-on-1 Calling"]
    calendars["calendars — Milestones, RSVP & Sync"]
    files["files — Private Cloud Storage & Quotas"]
    timetracking["timetracking — Stopwatches & Effort Logs"]
    notifications["notifications — Alerts & Email Logs"]
    admin_panel["admin_panel — Governance, Quotas & Backups"]
    user_settings["user_settings — Preferences & Themes"]

    accounts --> workspaces
    core --> workspaces
    admin_panel --> workspaces
    workspaces --> tasks
    workspaces --> bugs
    workspaces --> chat
    workspaces --> meetings
    workspaces --> calendars
    workspaces --> files
    workspaces --> timetracking
    workspaces --> notifications
    user_settings --> accounts
```

| Application | Domain Responsibility |
|---|---|
| **`accounts`** | Custom `User` identity, Contributor ID generation (`#####C`), registration approvals, profile avatars. |
| **`core`** | Feature availability toggles (`ModuleStatus`), base error handlers (400, 403, 404, 500), Supabase client utilities. |
| **`workspaces`** | Multi-tenant isolation boundary, `WorkspaceMembership`, role authorization, invitations, and access requests. |
| **`tasks`** | Sprint iterations, 6-digit tasks (`######`), subtasks, activity logs, task comments, and PR code reviews (`CR-######`). |
| **`bugs`** | Defect triage with B-prefix IDs (`B-######`), severities (Sev 1–4), repro steps, and bi-directional task linkages. |
| **`chat`** | Persistent channels, 1-on-1 direct messages, attachments, emoji reactions, and `ChatConsumer` WebSockets. |
| **`meetings`** | Standup conferencing, hybrid Jitsi Media IFrame, 1-on-1 `CallSession` state machine, and `GlobalCallConsumer`. |
| **`calendars`** | Standalone calendar events, milestones, work sessions, agenda tracking, and cross-entity deadline sync. |
| **`files`** | Folders, file versioning, direct user shares, external resource links, and Supabase cloud storage synchronization. |
| **`timetracking`**| Live running stopwatches, manual entries against tasks, and sprint labor accumulation analytics. |
| **`notifications`**| User-centric notifications, badge counts, and email delivery audit logging (`EmailDeliveryLog`). |
| **`admin_panel`** | System console, user approval queues, immutable `AuditLog` records, system alerts, and full JSON backups. |
| **`user_settings`**| User preferences, notification thresholds, timezone settings, and theme toggling (Obsidian Dark vs Light). |

---

## 4. Database & Storage Architecture

### Database Strategy (PostgreSQL via Supabase)
* **Authoritative Identity**: PostgreSQL is the single source of truth for all structured data.
* **UUID Primary Keys**: All internal relational models use `UUIDField(default=uuid.uuid4, editable=False)` to prevent enumeration attacks and support distributed creation.
* **Human-Facing Identifiers**:
  - Tasks: Strict 6-digit numeric IDs (e.g. `619347`).
  - Bugs: B-prefix with 6-digit numeric IDs (e.g. `B-882316`).
  - Code Reviews: CR-prefix with task code (e.g. `CR-619347`).
  - Contributor ID: 5 numeric digits + `C` suffix (e.g. `26457C`).
* **Connection Pooling**: `CONN_MAX_AGE=0` in production settings to support Supabase's transaction pooler (PgBouncer) without connection starvation.

### Storage Strategy (Two-Bucket Supabase Separation)
* **Metadata vs Binary Separation:** Binary file payloads are **never** stored inside PostgreSQL.
* **Private Workspace Bucket (`aetherspace-private`):** Files Hub, historical revisions, Task attachments, Bug evidence, and Chat uploads upload fail-closed (`20 MB` cap per file) via `store_private_workspace_file()` and `lock_workspace_for_quota()`. Access requires active workspace membership and serves short-lived signed URLs (`SUPABASE_SIGNED_URL_TTL=60`) or CSP-sandboxed SVG proxies. Deletions queue into RLS-protected `PendingStorageDeletion` until physical cleanup finishes.
* **Public Branding Bucket (`Aether Space 1`):** Holds strictly non-sensitive public branding assets (workspace logos and user avatars).
* **Quota Governance (`M1.5`):** Only Platform Administrators alter `max_seats` or `storage_quota_mb` (`/admin-panel/`); Workspace Admins inspect capacity as read-only. Active files, versions, trashed items, and pending physical deletions all consume workspace quota until physically removed.

---

## 5. Security & Isolation Boundaries

1. **Workspace Boundary**: Every core entity is foreign-keyed to `Workspace`. A user cannot view, edit, or delete any entity unless they have an active `WorkspaceMembership` in that specific workspace.
2. **Server-Side Enforcement**: All permissions are validated in Python view code and WebSocket consumers; hidden UI buttons never serve as the sole security boundary.
3. **CSRF & Input Sanitization**:
   - All state-changing forms require `{% csrf_token %}`.
   - User-submitted markdown and HTML are sanitized via `bleach` and `markdown` libraries to prevent Cross-Site Scripting (XSS).
4. **Environment Isolation**: No production passwords, secret keys, or API tokens are committed to source control. All configuration is supplied via environment variables.
