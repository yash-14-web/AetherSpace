---
title: Staging & Launch Operational Runbook
category: Architecture & Operations
order: 17
last_reviewed: 18 Dec 2026
---

# AetherSpace Staging & Launch Operational Runbook

This runbook governs pre-launch staging validation, security verification, provider quota readiness, backup/rollback procedures, and post-launch operational monitoring for AetherSpace.

> **Lifecycle Distinction:**
> * **Implemented & Owner Approved / Accepted:** Core multi-tenant apps, `M3.1` private storage, `GOV-01`–`03` Meet Governance, Workspace/Master Dashboards (single-user), Admin Panel Phase A/B, Orbit 3D auth/about, `CHAT-UI-01` V2, `ASP-PROP-DOC-001` (`DOC-R01`–`DOC-R04`), and `LEGAL-01` (`DOC-AUD-17` Privacy Policy & Terms sync).
> * **Implemented — Pending Multi-User / Staging Verification:** `CALL-CC-01`–`07` two-user concurrent calls & `Ready_State.mp3` multi-tab coordination, cross-user `M3.7` presence, live Brevo `EML-01`–`04` RSVP inbox flow, `M1.5` concurrent quota runtime checks, `M1.9`/`M2.1`/`M2.2` staging validation, cross-user Dashboard routing, `M1.10`/`AUDIT-051` adversarial XSS checks, and `DEP-GATE` live module status confirmation.
> * **Deferred:** `GOV-04` (8x8 JaaS webhooks) and paid-tier background worker schedulers.

---

## 1. Environment Configuration & Deployment Prerequisites

Before deploying to Render (`singapore`, Free or Starter plan), verify that all environment variables are entered strictly in the cloud host dashboard—never committed to Git or placed inside `render.yaml`:

1. **Core Django & Security Flags:** Set `DJANGO_DEBUG=False`, a unique high-entropy `DJANGO_SECRET_KEY`, exact `ALLOWED_HOSTS`, exact HTTPS `CSRF_TRUSTED_ORIGINS` (no wildcards), and `USE_X_FORWARDED_HOST=True` so reverse-proxy headers and client-IP rate limiting resolve accurately.
2. **PostgreSQL Connection (`Supabase Mumbai`):** Configure `DATABASE_URL` with `?sslmode=require` (Session Pooler port `5432` or Transaction Pooler port `6543`), `CONN_MAX_AGE=0`, and `DB_CONNECT_TIMEOUT=60`.
3. **Dual-Bucket Storage:** Configure `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, server-only `SUPABASE_SECRET_KEY`, `SUPABASE_PRIVATE_BUCKET=aetherspace-private`, `SUPABASE_STORAGE_BUCKET="Aether Space 1"`, `SUPABASE_SIGNED_URL_TTL=60`, and `SUPABASE_STORAGE_READY=True`.
4. **Redis Cache & Single-Worker ASGI:** Set `REDIS_URL=rediss://...`, `REDIS_CACHE_ENABLED=True`, and keep `REDIS_CHANNEL_LAYER_ENABLED=False` with **1 Daphne web worker** (`daphne -b 0.0.0.0 -p $PORT aetherspace.asgi:application`) while operating on single-instance free/starter hosting.
5. **Email & Video:** Set verified `DEFAULT_FROM_EMAIL` (placeholders fail startup when `DEBUG=False`), Brevo SMTP credentials, `SITE_URL=https://<your-domain>`, and optionally 8x8 JaaS (`JAAS_APP_ID`, `JAAS_API_KEY_ID`, `JAAS_PRIVATE_KEY`) to lift `meet.jit.si` 5-minute demo limits.

<details markdown="1">
<summary>Technical Reference: Environment Verification Commands & Render Build Spec</summary>

* **Build Command (`render.yaml`):** `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate`
* **Start Command (`Procfile` / `render.yaml`):** `daphne -b 0.0.0.0 -p $PORT aetherspace.asgi:application`
* **Authoritative Settings Module:** `aetherspace/settings.py` (rejects empty `DATABASE_URL`, missing `DJANGO_SECRET_KEY`, invalid `DEFAULT_FROM_EMAIL`, or insecure hosts when `DJANGO_DEBUG=False`).

</details>

---

## 2. Security & Database Verification

Complete every database and security gate before admitting external staging testers:

1. **System & Migration Health:** Confirm zero Django deployment warnings, zero unapplied migrations, and clean migration consistency.
2. **PostgreSQL Row-Level Security (RLS):** Confirm RLS remains enabled with zero permissive public policies and revoked `anon`, `authenticated`, and `PUBLIC` privileges across `files_pendingstoragedeletion` (`files.0003`), Meet Governance tables (`meetings.0005`), and Support tables (`core.0005`).
3. **Secret & Header Isolation:** Verify production responses emit `HSTS`, `X-Frame-Options: DENY`, `HttpOnly` / `Secure` session cookies, zero leaked `SUPABASE_SECRET_KEY` values in browser source, and active `429` throttling behind Render's proxy.
4. **Module Status Gate (`DEP-GATE`):** Inspect `/admin-panel/modules/` to confirm intended runtime availability (`AVAILABLE` vs `COMING_SOON` / `MAINTENANCE`) before opening staging access.

<details markdown="1">
<summary>Technical Reference: Security & Migration Audit Commands</summary>

```powershell
python manage.py check --deploy
python manage.py makemigrations --check --dry-run
python manage.py showmigrations
```

* Inspect `/admin-panel/security/` and `/admin-panel/storage/` (`storage_sync_audit`) for verified bucket accessibility (`aetherspace-private` fails closed with `allow_local_fallback=False`).

</details>

---

## 3. Provider Connectivity & Free-Tier Quota Monitoring

Monitor external service allowances proactively so free-tier caps never cause silent interruptions:

| Service | Baseline Ceiling | Launch Monitoring Action | Official Reference |
|---|---|---|---|
| **Supabase** (`18 Dec 2026`) | `500 MB` DB, **`1 GB` Storage** (`50 MB` file cap), `5 GB` egress, **1-week inactivity pause** | Monitor DB/storage headroom; run `process_pending_deletions` after purging files; wake project before demos if idle `>= 7 days`. | [Supabase Pricing](https://supabase.com/pricing) |
| **Render** (`18 Dec 2026`) | `512 MB RAM`, `750 hrs/mo`, **`5 GB/mo` Hobby bandwidth**, `15-min` idle sleep | Keep `1` ASGI worker; monitor memory headroom and bandwidth under asset traffic. | [Render Free Limits](https://render.com/docs/free) |
| **Upstash Redis** (`18 Dec 2026`) | `500,000 cmds/mo`, `250 MB`, `10 GB` transfer | Verify single `PING`; keep `60s` presence debounce active and `REDIS_CHANNEL_LAYER_ENABLED=False` unless scaling. | [Upstash Pricing](https://upstash.com/pricing/redis) |
| **Brevo SMTP** (`18 Dec 2026`) | `300 emails/day` free (`1,000` retry hold) | Verify sender domain SPF/DKIM and inspect `/admin-panel/integrations/`. | [Brevo SMTP Docs](https://developers.brevo.com/docs/send-transactional-emails-via-smtp) |
| **8x8 JaaS** (`18 Dec 2026`) | `25` MAU/mo Dev Free (`~$0.99/extra MAU`) | Track automatic non-blocking `MeetUsageAlertLog` notices at `10, 15, 20, 23, 25` MAUs inside `/admin-panel/meet-governance/`. | [8x8 JaaS Pricing](https://jaas.8x8.vc/) |

---

## 4. Staging Deployment & Real-Time Testing Checklist

Execute all pending multi-user, cross-browser, and email staging scenarios using two separate accounts (`User A`, `User B`) and real browsers:

* **Concurrent Calling & Ringtone (`CALL-CC-01`–`07`):**
  - [ ] Dial `User B` from `User A` & `User C` simultaneously; confirm `User C` receives busy rejection (`409` / warning) while first call stays intact.
  - [ ] Test simultaneous `A ↔ B` cross-calling; verify first call survives without auto-bridging.
  - [ ] Confirm `Ready_State.mp3` loops in one active tab only (`DND` mutes; **Tap to enable sound** unlocks autoplay-blocked tabs) and stops immediately on accept/decline/cancel/`45s` timeout.
  - [ ] Test browser refresh (`F5`) within `30s` accept grace and `600s` instant empty-room grace, plus `"Recipient is unavailable for calls."` when dialing a restricted account.
* **Presence & Calendar Email (`M3.7`, `M3.4`, `EML-01`–`04`):**
  - [ ] Confirm generic `"In a meeting"` updates live for peers on DM sidebar & hover cards (blue indicator) and restores prior valid status on exit.
  - [ ] Send real Calendar/Meet invitation, reschedule, attendee add/remove, and cancellation emails via Brevo; verify `72h` signed `Yes`/`Maybe`/`No` confirmation links update Calendar + Meet RSVP symmetrically without scanner-triggered GET mutations.
* **Quotas, Dashboards, Tasks & Docs (`M1.5`, `WSD`, `MD`, `M1.9`, `M2.1`, `M2.2`, `ASP-PROP-DOC-001`):**
  - [ ] Confirm Platform Admin-only quota edits, active-only seat lock under concurrency, and Trash + outbox accounting.
  - [ ] Verify single-workspace Contributor redirect off Master Dashboard and Manager eligibility (`M3.3`).
  - [ ] Verify Code Review self-approval block and automatic `TESTING` transition (`M2.2`).
  - [ ] Inspect `/docs/` and `/internal-docs/` in Light & Dark themes, mobile viewport, and Zoom up to `200%`.

---

## 5. Backup, Recovery & Rollback Procedures

1. **Before Any Release or Schema Change:**
   - Export workspace Excel backups (`<= 2 MB` `.xlsx` per workspace) and platform JSON snapshots from `/admin-panel/backup/`.
   - Note: Workspace backups capture relational DB metadata and integrity SHA-256 checksums cleanly (`WorkspaceModule` disabled state, quotas, tasks, bugs, calendars, files metadata), while binary objects remain in Supabase Storage and Chat history is excluded by design.
   - Verify Supabase dashboard PostgreSQL snapshot availability before running any new schema migration.
2. **Storage Outbox Cleanup:** Run `python manage.py process_pending_deletions` whenever Trash purge volume spikes so private storage capacity releases cleanly after physical object removal.
3. **Application Rollback:**
   - On Render, roll back to the previous healthy Git commit deployment in **Events -> Rollback** if a release introduces HTTP 500 errors or asset regressions.
   - Prefer forward-fix hotfix migrations over destructive `migrate <app> zero` commands on live Supabase data; keep backwards-compatible additive columns until verified.

---

## 6. Launch Readiness & Post-Launch Monitoring

* **Go / No-Go Sign-Off Gate:** Staging verification complete, `python manage.py check --deploy` green, zero critical `AdminAlert` items, `LEGAL-01` / `DOC-AUD-17` legal pages verified live (`/privacy/` & `/terms/`), and target launch window approved.
* **Post-Launch Monitoring Cadence:**
  - Review Render logs for `ERR-500-*` correlation IDs and cold-start latency trends.
  - Monitor `/admin-panel/alerts/` and `/admin-panel/audit-logs/` for failed logins (`429` spikes), quota thresholds, and support tickets (`SUP-####`).
  - Track Upstash monthly commands and JaaS estimated MAU alerts (`10–25`), planning paid upgrades (`Render Starter $7/mo`, `Supabase Pro $25/mo`, `Upstash PAYG`, `8x8 JaaS Basic $99/mo`) cleanly before limits saturate.

<details markdown="1">
<summary>Technical Reference: Staging Smoke & Recovery Commands</summary>

```powershell
# Static collection & Daphne launch verification
python manage.py collectstatic --noinput
daphne -b 127.0.0.1 -p 8000 aetherspace.asgi:application

# Outbox cleanup & system audit
python manage.py process_pending_deletions
```

* Admin Panel Backups: `/admin-panel/backup/` (`export_workspace_backup`, `preview_backup_restore`, `confirm_backup_restore`)
* Admin Alerts & Meet Governance: `/admin-panel/alerts/`, `/admin-panel/meet-governance/`

</details>
