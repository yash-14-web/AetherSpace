# AetherSpace Troubleshooting & Operations Runbook

This runbook provides structured **Error -> Cause -> Resolution -> Escalation** diagnostics for runtime, cloud-provider, WebSocket, storage, and Meet Hub incidents across AetherSpace.

---

## 1. Database & Persistence Issues

### 1.1 `OperationalError: could not connect to server` / Supabase Auto-Pause
* **Error / Symptom**: `django.db.utils.OperationalError` during startup or page loads after prolonged inactivity.
* **Likely Causes**:
  1. Supabase Free Tier project **auto-paused after 1 week** without database activity (`500 MB` DB / `2`-project limit).
  2. Direct connection (`db.[REF].supabase.co:5432`) blocked by IPv6-only DNS on Render or PgBouncer pool saturation.
  3. Special characters in `DATABASE_URL` password not percent-encoded, or missing `?sslmode=require`.
* **Step-by-Step Resolution**:
  1. Sign in to the Supabase Dashboard and click **Resume project** if paused.
  2. Use IPv4-compatible Supabase pooler endpoint (Session Pooler port `5432` or Transaction Pooler port `6543` with `CONN_MAX_AGE=0`).
  3. Percent-encode special password characters (e.g., `@` -> `%40`) and keep `?sslmode=require`.
  4. Verify connectivity locally: `python manage.py check --database default`.
* **Escalation**: If resumed and connectivity still fails for `> 5 min`, capture anonymized error logs and consult [17_STAGING_AND_LAUNCH_RUNBOOK.md](17_STAGING_AND_LAUNCH_RUNBOOK.md).

### 1.2 `UndefinedTable: relation ... does not exist`
* **Error / Symptom**: PostgreSQL reports missing table or column during request handling.
* **Likely Causes**: Pending migrations (`files.0004`, `meetings.0005`, `meetings.0006`, etc.) were not applied to the target database.
* **Step-by-Step Resolution**: Inspect `python manage.py showmigrations` and apply approved migrations (`python manage.py migrate`) against the confirmed target database.
* **Escalation**: Never apply unapproved destructive migrations; escalate migration conflicts to the project owner.

---

## 2. Real-Time WebSockets, Caching & Render Spin-Down

### 2.1 In-Chat Messages Require Reload / Incoming Call Modal Fails to Appear
* **Error / Symptom**: Browser developer console shows `WebSocket handshake failed`; live messages and ringtones require manual refresh.
* **Likely Causes**:
  1. Local instance was launched with synchronous `manage.py runserver` instead of Daphne ASGI.
  2. Render Free instance spun down after **15 minutes** of idle time (`~45–60s` wake-up cold start).
  3. Multiple Render workers configured while `REDIS_CHANNEL_LAYER_ENABLED=False` (`InMemoryChannelLayer` is single-process only).
* **Step-by-Step Resolution**:
  1. Locally, stop `runserver` and start Daphne ASGI (`daphne -b 127.0.0.1 -p 8000 aetherspace.asgi:application`).
  2. On Render Free, keep **1 web worker** while `REDIS_CHANNEL_LAYER_ENABLED=False`; allow Chat's built-in reconnect backoff and visible-tab `2500 ms` polling to bridge brief wakeups.
* **Escalation**: Confirm WebSocket `101 Switching Protocols` on `/ws/calls/global/` and check Render logs for OOM (`512 MB RAM` limit).

### 2.2 WebSocket Disconnects with Code `4003`
* **Error / Symptom**: Chat socket closes immediately with code `4003` (`Forbidden`).
* **Likely Causes**: User lacks active `WorkspaceMembership` / `ChannelMembership`, or module is under server-side `ModuleStatus` maintenance (`ADM-MOD-01`).
* **Step-by-Step Resolution**: Verify active membership in Workspace Team settings and check `/admin-panel/modules/` operational flags.
* **Escalation**: If a valid member still receives `4003`, audit `WorkspaceMembership.status` and channel ACLs in the Admin Panel.

### 2.3 HTTP `429 Too Many Requests` Auth Cooldown or Redis Fallback
* **Error / Symptom**: Auth screen displays rate-limit cooldown alert with `Retry-After` seconds (`Login 5/15m`, `Register 5/1h`, `Reset 3/15m`, `Verify 5/15m`, `Resend 3/15m`).
* **Likely Causes**: User exceeded allowed attempts, Upstash Redis (`500k` cmds/mo Free quota) was temporarily unreachable (safely falling back to `caches['local']`), or `USE_X_FORWARDED_HOST` was misconfigured behind Render's proxy causing shared proxy IP buckets.
* **Step-by-Step Resolution**:
  1. Wait out the displayed `Retry-After` cooldown.
  2. Verify `USE_X_FORWARDED_HOST=True` in production so `get_client_ip()` resolves `X-Forwarded-For` cleanly behind Render rather than batching all users onto one proxy IP.
  3. Confirm Upstash `rediss://` connectivity via a minimal Redis `PING` / cache check (see [guides/03_UPSTASH_REDIS_AND_RATE_LIMITING.md](guides/03_UPSTASH_REDIS_AND_RATE_LIMITING.md)).
* **Escalation**: If Upstash monthly quota nears `500k` commands, review heartbeat debounce (`60s`) and upgrade to Upstash PAYG.

---

## 3. Meet Hub, Calls & Ringtone Issues

### 3.1 `409 Conflict` / `call_error` or Blocked Dialing
* **Error / Symptom**: Dialing a teammate returns busy notice or `"Recipient is unavailable for calls."`.
* **Likely Causes**: Caller or callee already holds an active `RINGING`/`ACCEPTED`/`CONNECTED` `CallSession`, is live in a Meet room (`CALL-CC-01`/`02`), or recipient has an active 31-day Meet Governance restriction (deliberately surfaced opaquely).
* **Step-by-Step Resolution**: Confirm neither party is in another tab/room or wait for the `45s` ring timeout / `30s` accept grace to reconcile automatically via `reconcile_and_prune_stale_calls()`.
* **Escalation**: Check `/admin-panel/meet-governance/` if a legitimate user suspects a restriction or stale session.

### 3.2 "5-Minute Disconnection Warning" or "Log in as Moderator" Prompt
* **Error / Symptom**: Embedded conference room warns of a 5-minute demo cap or requests moderator sign-in.
* **Likely Causes**: `JAAS_APP_ID` is unset or misconfigured, causing fallback to unauthenticated public `meet.jit.si`.
* **Step-by-Step Resolution**: Configure `JAAS_APP_ID`, `JAAS_API_KEY_ID`, and `JAAS_PRIVATE_KEY` (`meetings/services.py` issues RS256 signed JWTs automatically — see [guides/05_JITSI_AND_8X8_JAAS_SETUP.md](guides/05_JITSI_AND_8X8_JAAS_SETUP.md)). Never disable the anti-fallback guard when `JAAS_APP_ID` is set with an invalid key.
* **Escalation**: Inspect Platform Admin -> Integrations (`test_integration`) and 8x8 JaaS console if monthly active users exceed `25` MAU.

### 3.3 No Ringtone Audio / Duplicate Tab Acoustic Echo
* **Error / Symptom**: Incoming modal appears silently, or two tabs produce echo.
* **Likely Causes**: Browser autoplay blocked `Ready_State.mp3` prior to gesture, another open AetherSpace tab owns the `BroadcastChannel('aether_call_sync')` lock, profile status is `dnd`, or duplicate room tabs both open the mic.
* **Step-by-Step Resolution**: Click **Tap to enable sound** on the modal, check other AetherSpace tabs for the active audio owner, or close duplicate room tabs when the amber `BroadcastChannel` banner appears.
* **Escalation**: Verify `/static/audio/Ready_State.mp3` returns `200 OK` without WhiteNoise manifest errors.

---

## 4. User Access, Quotas & Storage Outbox

### 4.1 Registered User Stuck in "Pending Approval" or Workspace `403`
* **Error / Symptom**: New account redirects to `/auth/pending-approval/`, or user receives `403 Forbidden` on a workspace URL.
* **Likely Causes**: Self-registered accounts default to `PENDING` until Platform Admin review; non-members lack an active `WorkspaceMembership`.
* **Step-by-Step Resolution**: Platform Admin opens `/admin-panel/users/` (`admin_panel:user_list`) to approve `PENDING`/`REJECTED` users (after checking email verification), or Workspace Admin invites/grants access in `/workspaces/w/<slug>/team/`. Unreviewed `GlobalAccessRequest` / `WorkspaceAccessRequest` entries expire cleanly after `7 days`.
* **Escalation**: Review `AuditLog` in `/admin-panel/audit-logs/` if an expected grant expired or was revoked.

### 4.2 `ValidationError: Workspace storage quota exceeded` or Stale Outbox Usage
* **Error / Symptom**: Upload or Trash restore rejected even after deleting large files.
* **Likely Causes**: `M1.5` accounting counts active files, historical `FileVersion` rows, Chat attachments, Trash items (`is_trashed=True`), and unresolved `PendingStorageDeletion` records until physical deletion in `aetherspace-private` succeeds; Workspace Admins cannot alter quotas (`M1.5-01`).
* **Step-by-Step Resolution**: Permanently empty Trash, replace large docs with `0`-byte external links, run `python manage.py process_pending_deletions` to clear queued bucket deletions, or request a **Platform Admin** to expand `storage_quota_mb` in `/admin-panel/workspaces/<slug>/`.
* **Escalation**: Platform Admin inspects `/admin-panel/storage/` (`storage_sync_audit`) for orphaned objects or failed Supabase Storage deletes.

### 4.3 SQLite `manage.py test` Fails on RLS Migrations (`files.0003` / `meetings.0005`)
* **Error / Symptom**: `manage.py test` using SQLite fails on Postgres-specific `ENABLE ROW LEVEL SECURITY` SQL.
* **Likely Causes**: `files.0003` and `meetings.0005` target Supabase PostgreSQL RLS & role grants (`PUBLIC`, `anon`, `authenticated`).
* **Step-by-Step Resolution**: Execute tests against PostgreSQL or a vendor-guarded runner as documented in [10_TESTING_AND_QA.md](10_TESTING_AND_QA.md).
* **Escalation**: Never strip RLS statements from production migrations.

<details markdown="1">
<summary>Technical Reference: Diagnostic CLI Commands & Key Endpoints</summary>

```powershell
# Django system & deployment checks
python manage.py check --deploy
python manage.py showmigrations

# Process queued private storage deletions
python manage.py process_pending_deletions
```

* Admin Approval Queue: `/admin-panel/users/` (`admin_panel:user_list`, `approve_user`)
* Admin Integrations & Storage Sync: `/admin-panel/integrations/`, `/admin-panel/storage/`
* Admin Module Toggles: `/admin-panel/modules/` (`AVAILABLE` / `MAINTENANCE` / `COMING_SOON`)
* JaaS Token Service: `meetings/services.py` (`generate_jaas_jwt()`, `validate_jaas_credentials()`)

</details>
