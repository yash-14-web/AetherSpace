---
title: Staging & Launch Operational Runbook
category: Architecture & Operations
order: 17
last_reviewed: 20 Dec 2026
---

# AetherSpace Staging & Launch Operational Runbook

This runbook governs pre-launch staging validation, security verification, provider quota readiness, backup/rollback procedures, and post-launch operational monitoring for AetherSpace.

> **Lifecycle Distinction:**
> * **Implemented & Owner Approved / Accepted:** Core multi-tenant apps, `M3.1` private storage, `GOV-01`–`03` Meet Governance, Workspace/Master Dashboards (single-user), Admin Panel Phase A/B, Orbit 3D auth/about, `CHAT-UI-01` V2, `ASP-PROP-DOC-001` (`DOC-R01`–`DOC-R04`), `LEGAL-01` (`DOC-AUD-17` Privacy Policy & Terms sync), and **`TIME-FINAL-01`** (atomic timer lifecycle, daily rollover, consolidated logs, analytics, scoped-CSS layout polish, PR #3 review fixes, and `timetracking.0005` + `timetracking.0006` applied to Supabase — persistent `pause_reason` `DEFAULT ''::character varying`, `58` rows, `0` nulls, `RLS=True`).
> * **Implemented — Pending Multi-User / Staging Verification:** `CALL-CC-01`–`07` two-user concurrent calls & `Ready_State.mp3` multi-tab coordination, cross-user `M3.7` presence, live Brevo `EML-01`–`04` RSVP inbox flow, `M1.5` concurrent quota runtime checks, `M1.9`/`M2.1`/`M2.2` staging validation, cross-user Dashboard routing, `M1.10`/`AUDIT-051` adversarial XSS checks, and `DEP-GATE` live module status confirmation.
> * **Deferred:** `GOV-04` (8x8 JaaS webhooks) and paid-tier background worker schedulers.

---

## 1. Environment Configuration & Deployment Prerequisites

Before deploying to Render (`singapore`, Free or Starter plan), verify that all environment variables are entered strictly in the cloud host dashboard—never committed to Git or placed inside `render.yaml`:

1. **Core Django & Security Flags:** Set `DJANGO_DEBUG=False`, a unique high-entropy `DJANGO_SECRET_KEY`, exact `ALLOWED_HOSTS`, exact HTTPS `CSRF_TRUSTED_ORIGINS` (no wildcards), and `USE_X_FORWARDED_HOST=True` so reverse-proxy headers and client-IP rate limiting resolve accurately.
2. **PostgreSQL Connection (`Supabase Mumbai`):** Configure `DATABASE_URL` with `?sslmode=require` (Session Pooler port `5432` or Transaction Pooler port `6543`), `CONN_MAX_AGE=0`, and `DB_CONNECT_TIMEOUT=60`.
3. **Dual-Bucket Storage:** Configure `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, server-only `SUPABASE_SECRET_KEY`, `SUPABASE_PRIVATE_BUCKET=aetherspace-private`, `SUPABASE_STORAGE_BUCKET="Aether Space 1"`, `SUPABASE_SIGNED_URL_TTL=60`, and `SUPABASE_STORAGE_READY=True`.
4. **Redis Cache & Single-Worker ASGI:** Set `REDIS_URL=rediss://...`, `REDIS_CACHE_ENABLED=True`, and keep `REDIS_CHANNEL_LAYER_ENABLED=False` with **1 Daphne web worker** (`daphne -b 0.0.0.0 -p $PORT aetherspace.asgi:application`) while operating on single-instance free/starter hosting.
5. **Email & Video (Render Free):** Set verified `DEFAULT_FROM_EMAIL` (placeholders fail startup when `DEBUG=False`), Brevo SMTP credentials with **`EMAIL_PORT=2525`**, **`EMAIL_USE_TLS=True`**, **`EMAIL_USE_SSL=False`** (Render Free blocks outbound port `587`; live delivery from Render must be verified post-deploy — fallback plan is Brevo HTTPS transactional API), `SITE_URL=https://<your-domain>`, and 8x8 JaaS (`JAAS_APP_ID`, `JAAS_API_KEY_ID`, `JAAS_PRIVATE_KEY`, `JITSI_DOMAIN=8x8.vc`, `JITSI_MEET_ENABLED=True`, `JAAS_JWT_EXP_SECONDS=7200`) to lift `meet.jit.si` 5-minute demo limits.
6. **Blueprint & Storage Flags (`render.yaml`):** Service name **`aetherspace-app`** (expected production URL: **`https://aetherspace-app.onrender.com`**, `ALLOWED_HOSTS=aetherspace-app.onrender.com`, `CSRF_TRUSTED_ORIGINS=https://aetherspace-app.onrender.com`, `SITE_URL=https://aetherspace-app.onrender.com`). Explicitly uses `runtime: python`, `branch: main`, `autoDeployTrigger: checksPass`, `region: singapore`, `plan: free`, `SUPABASE_STORAGE_READY=True`, `REDIS_CACHE_ENABLED=True`, and `REDIS_CHANNEL_LAYER_ENABLED=False` (1 Daphne ASGI worker). *(Note: `healthCheckPath: /` renders the landing page — verify HTTP `200` on Render initial boot without `301` redirect loops.)*
7. **Fresh Pre-Deployment Encrypted Backup (`25 Dec 2026`):** `C:\Users\M.Yaswanth\AetherSpace_Backups\20261225T062214Z\aetherspace_db_20261225T062214Z.dump.gpg` (`243,501 B`, raw `783,105 B`, `SHA256: 6B3F1F77DC0D4E48...`, plaintext deleted); storage archive verified at `20261220T100431Z\storage_objects_20261220T100431Z.tar.gz.gpg` (`SHA256: 717A678449065606...`).

<details markdown="1">
<summary>Technical Reference: Environment Verification Commands & Render Build Spec</summary>

* **Build Command (`render.yaml`):** `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate`
* **Start Command (`Procfile` / `render.yaml`):** `daphne -b 0.0.0.0 -p $PORT aetherspace.asgi:application`
* **Authoritative Settings Module:** `aetherspace/settings.py` (rejects empty `DATABASE_URL`, missing `DJANGO_SECRET_KEY`, invalid `DEFAULT_FROM_EMAIL`, or insecure hosts when `DJANGO_DEBUG=False`).

</details>

---

## 2. Security & Database Verification

Complete every database and security gate before admitting external staging testers:

### Phase 1D — Email Digest Scheduler Activation & Emergency Rollback (`.github/workflows/email-digest.yml`)

- **Current State:** 🟠 **DISABLED** (`schedule:` commented out, `EMAIL_DIGEST_ENABLED=False`). Least-privilege role `aetherspace_digest_worker` is live on Supabase (`LOGIN` enabled & verified over **TLS 1.3**, `NOBYPASSRLS`, `14` targeted RLS policies). GitHub Environment `email-digest` (`main`-only) has **12 variables + 4 secrets** configured, and Actions are pinned to verified 40-char commit SHAs. Manual `workflow_dispatch` defaults to `dry_run: true` and refuses live sends unless `vars.EMAIL_DIGEST_ENABLED == 'True'`. **Tracked in [PR #7](https://github.com/yash-14-web/AetherSpace/pull/7) (commit `398e3be`).**
- **Proposed Cadence:** `7,22,37,52 * * * *` (every 15 minutes, staggered off `:00/:15/:30/:45`; ~2,880 billed min/mo — free while repo is `PUBLIC`).
- **Activation Sequence (Only After Owner Approval & Merge to `main`):**
  1. **Execute additive worker column grant on Supabase** (owner approval required): run `docs/sql/aetherspace_digest_worker_upgrade_admin_cols.sql` (`GRANT SELECT (role, is_superuser) ON TABLE public.accounts_user TO aetherspace_digest_worker;`; rollback: `docs/sql/aetherspace_digest_worker_rollback_admin_cols.sql`).
  2. Verify repo visibility (`PUBLIC`) — `actions/checkout` and `actions/setup-python` are already pinned to full 40-char commit SHAs.
  3. Confirm GitHub Environment `email-digest` secrets (`DATABASE_URL`, `DJANGO_SECRET_KEY`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`) and variables (`EXPECTED_DB_HOST`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `SITE_URL`, `DEFAULT_FROM_EMAIL`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `BREVO_DAILY_LIMIT`, `BREVO_DAILY_SOFT_LIMIT`, `EMAIL_DIGEST_ENABLED=False`).
  4. Run manual `workflow_dispatch` with `dry_run=true` on `main` and verify exit `0`.
  5. Enable `BREVO_API_KEY` on Render (for Admin Panel monitoring only) and set `EMAIL_DIGEST_ENABLED=True` on Render and GitHub Environment `email-digest`.
  6. Uncomment `schedule:` on `main` via PR and monitor `/admin-panel/integrations/` + `EmailDigestRun`.
- **Emergency Disable / Rollback:**
  1. Set GitHub Environment variable `EMAIL_DIGEST_ENABLED=False` (immediately forces `--dry-run`).
  2. Disable workflow in GitHub Actions UI or comment out `schedule:`.
  3. Set `EMAIL_DIGEST_ENABLED=False` on Render (preserves pending items safely without instant email blasts).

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

* **Admin Panel Backups:** `/admin-panel/backup/` (`export_workspace_backup`, `preview_backup_restore`, `confirm_backup_restore`)
* **Admin Alerts & Meet Governance:** `/admin-panel/alerts/`, `/admin-panel/meet-governance/`

</details>

---

## 7. Final Operational Readiness Plan (Proposed — Not Yet Activated)

> **Pre-Activation Status (`20 Dec 2026`):**
> * **Repository Visibility:** **`PUBLIC`** (`yash-14-web/AetherSpace`, default branch `main`) — unlimited free GitHub Actions minutes; GitHub Environment `production-cleanup` supports required reviewers & scoped secrets under GitHub Free.
> * **Workflow File Created (DRY-RUN ONLY):** `.github/workflows/pending-deletions.yml` contains **NO `schedule:` trigger**, enforces `--dry-run`, and uploads **NO raw log artifacts** (since artifacts on public repos are readable by signed-in users).
> * **Read-Only Backup & RLS Check (`20 Dec 2026`):** `63/64` tables have RLS enabled (`0` permissive policies, `0` `anon`/`authenticated` grants on sensitive tables); **`1` table flagged without RLS: `chat_messagereceipt`**. Encrypted AES-256-GCM DB metadata snapshot (`7,302 B`) + Storage archive (`238,792 B`, `1/1` active object `240,919 B`, `size_match: true`) both passed SHA-256 + in-memory decrypt verification.
> * **Local Host CLI Gap:** `pg_dump`, `pg_restore`, `gpg`, `age`, and `openssl` are not installed on this Windows host (Python `cryptography`, `psycopg2`, `requests`, and `tar` are available).
> * No live deletions, production restores, commits, or pushes executed.

### 7.1 Proposed Daily Storage Cleanup Workflow (`process_pending_deletions --limit 50`)

Designed for **GitHub Actions** (Free Tier: `2,000 min/mo` for private repos; unlimited for public repos). Estimated runtime: `~1–2 min/day` (`~45 min/mo`, `<3%` of private Free quota).

**Key Safeguards:**
- **Concurrency protection:** `concurrency: { group: pending-deletions-cleanup, cancel-in-progress: false }` prevents overlapping cleanup runs.
- **Target verification:** Fails fast unless `EXPECTED_DB_HOST` matches the configured `DATABASE_URL` hostname and `SUPABASE_PRIVATE_BUCKET` matches `aetherspace-private`.
- **Manual dry-run support:** `workflow_dispatch` accepts `dry_run` (default `true`) and `limit` (default `50`, capped safely `1–200`).
- **Least-privilege permissions:** `permissions: { contents: read }` only.
- **Failure logging:** Captures sanitized summary output to `$GITHUB_STEP_SUMMARY` and uploads only non-secret stdout/stderr log artifacts on failure (`retention-days: 7`). Never prints `DATABASE_URL`, `SUPABASE_SECRET_KEY`, or tokens.

<details markdown="1">
<summary>Reference Workflow YAML (Save as <code>.github/workflows/pending-deletions.yml</code> Only Upon Activation)</summary>

```yaml
name: Pending Storage Deletions Cleanup

on:
  schedule:
    - cron: '15 2 * * *' # Daily 02:15 UTC (07:45 IST)
  workflow_dispatch:
    inputs:
      dry_run:
        description: 'Run dry-run only (no remote deletions)'
        required: true
        type: boolean
        default: true
      limit:
        description: 'Max outbox rows to process (1-200)'
        required: true
        type: string
        default: '50'

permissions:
  contents: read

concurrency:
  group: pending-deletions-cleanup
  cancel-in-progress: false

jobs:
  cleanup:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    environment: production-cleanup
    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Set up Python 3.13
        uses: actions/setup-python@v5
        with:
          python-version: '3.13'
          cache: 'pip'

      - name: Install dependencies
        run: |
          python -m pip install --upgrade pip
          pip install -r requirements.txt

      - name: Verify target database and bucket (no secrets logged)
        env:
          DATABASE_URL: ${{ secrets.DATABASE_URL }}
          EXPECTED_DB_HOST: ${{ vars.EXPECTED_DB_HOST }}
          SUPABASE_PRIVATE_BUCKET: ${{ vars.SUPABASE_PRIVATE_BUCKET }}
        run: |
          python - <<'PY'
          import os, sys
          from urllib.parse import urlparse
          db_host = urlparse(os.environ.get('DATABASE_URL', '')).hostname or ''
          expected = (os.environ.get('EXPECTED_DB_HOST') or '').strip()
          bucket = (os.environ.get('SUPABASE_PRIVATE_BUCKET') or '').strip()
          if not expected or db_host != expected:
              print('ABORT: DATABASE_URL host does not match EXPECTED_DB_HOST.', file=sys.stderr)
              sys.exit(1)
          if bucket != 'aetherspace-private':
              print('ABORT: Unexpected SUPABASE_PRIVATE_BUCKET.', file=sys.stderr)
              sys.exit(1)
          print('Target verification passed.')
          PY

      - name: Execute process_pending_deletions
        env:
          DJANGO_DEBUG: 'False'
          DJANGO_SECRET_KEY: ${{ secrets.DJANGO_SECRET_KEY }}
          ALLOWED_HOSTS: ${{ vars.ALLOWED_HOSTS }}
          CSRF_TRUSTED_ORIGINS: ${{ vars.CSRF_TRUSTED_ORIGINS }}
          DEFAULT_FROM_EMAIL: ${{ vars.DEFAULT_FROM_EMAIL }}
          DATABASE_URL: ${{ secrets.DATABASE_URL }}
          SUPABASE_URL: ${{ secrets.SUPABASE_URL }}
          SUPABASE_SECRET_KEY: ${{ secrets.SUPABASE_SECRET_KEY }}
          SUPABASE_PRIVATE_BUCKET: ${{ vars.SUPABASE_PRIVATE_BUCKET }}
          SUPABASE_STORAGE_BUCKET: ${{ vars.SUPABASE_STORAGE_BUCKET }}
          REDIS_CACHE_ENABLED: 'False'
          REDIS_CHANNEL_LAYER_ENABLED: 'False'
        run: |
          DRY_FLAG=""
          if [ "${{ github.event_name }}" = "workflow_dispatch" ] && [ "${{ inputs.dry_run }}" = "true" ]; then
            DRY_FLAG="--dry-run"
          fi
          LIMIT="50"
          if [ "${{ github.event_name }}" = "workflow_dispatch" ]; then
            LIMIT="${{ inputs.limit }}"
          fi
          echo "Running process_pending_deletions --limit ${LIMIT} ${DRY_FLAG}" | tee -a cleanup.log
          python -B manage.py process_pending_deletions --limit "${LIMIT}" ${DRY_FLAG} 2>&1 | tee -a cleanup.log
          cat cleanup.log >> "$GITHUB_STEP_SUMMARY"

      - name: Upload failure log
        if: failure()
        uses: actions/upload-artifact@v4
        with:
          name: pending-deletions-failure-${{ github.run_id }}
          path: cleanup.log
          retention-days: 7
```

</details>

### 7.2 PostgreSQL Schema & Data Backup Procedure (Separate from Storage Objects)

Supabase Free Tier does **not** include automated point-in-time recovery (PITR) or downloadable daily backups. Use scheduled/pre-release logical backups encrypted offline:

1. **Logical Schema + Data Dump:**
   ```bash
   # Use PostgreSQL client matching server major version (PG 15+)
   pg_dump "$DATABASE_URL" --format=custom --no-owner --no-acl \
     --file="aetherspace_db_$(date -u +%Y%m%dT%H%M%SZ).dump"
   ```
2. **SHA-256 Checksum:**
   ```bash
   sha256sum aetherspace_db_*.dump > aetherspace_db_*.dump.sha256
   ```
3. **Encrypt Before Retention (AES-256 via `age` or `gpg`):**
   ```bash
   gpg --symmetric --cipher-algo AES256 aetherspace_db_*.dump
   rm -f aetherspace_db_*.dump
   ```
4. **Retention Policy (Zero-Cost):** Store encrypted `.gpg` + `.sha256` files in an off-site private location (`7` daily + `4` weekly snapshots; never commit to Git or upload into `Aether Space 1`).
5. **Isolated Restore Verification (Never Target Production):**
   ```bash
   sha256sum -c aetherspace_db_*.dump.sha256
   gpg --decrypt aetherspace_db_*.dump.gpg > verify_restore.dump
   createdb aetherspace_restore_verify
   pg_restore --clean --if-exists --no-owner --no-acl -d aetherspace_restore_verify verify_restore.dump
   # Verify row counts (accounts_user, tasks_task, bugs_bug, files_storedfile, files_fileversion, timetracking_timeentry)
   rm -f verify_restore.dump
   ```

### 7.3 Separate Supabase Storage Object Backup Procedure

PostgreSQL backups contain **metadata only** (`StoredFile`, `FileVersion`, `MessageAttachment`), **never** binary objects.

1. **Inventory Active Objects (Read-Only):** Export the authoritative `(bucket, storage_path, size_bytes)` manifest from PostgreSQL for `aetherspace-private` (non-trashed + trashed `StoredFile`, `FileVersion`, non-deleted `MessageAttachment`) and `'Aether Space 1'` (avatars/logos/banners).
2. **Mirror Binary Objects via Authenticated Storage API:** Download objects using server-only `SUPABASE_SECRET_KEY` into a dated backup directory mirroring `<bucket>/<storage_path>`.
3. **Checksum Manifest:** Generate `storage_manifest.sha256` covering every downloaded file and compare total byte count against `StorageSyncService.get_storage_metrics()`.
4. **Encrypted Archive & Retention:** Compress (`tar.gz`), encrypt (`gpg --symmetric --cipher-algo AES256`), retain off-site (`4` weekly archives), and delete plaintext staging files immediately.
5. **Isolated Restore Verification:** Decrypt into a temporary folder, run `sha256sum -c storage_manifest.sha256`, and verify sample files open cleanly and match PostgreSQL `size_bytes`. Never overwrite live bucket objects during verification.

### 7.4 Free-Tier Compatibility, Limitations & Rollback

| Component | Free-Tier Status | Operational Limitation & Upgrade Trigger |
|---|---|---|
| **GitHub Actions** | Compatible (`~45 min/mo` for daily cleanup) | Public repo unlimited; private repo `2,000 min/mo` cap. |
| **Supabase Free** | Compatible (`500 MB` DB, `1 GB` Storage) | **No automated PITR / daily backups**; pauses after `7` days inactivity; upgrade to **Pro (`$25/mo`)** before storing critical production data. |
| **Render Free** | Compatible (`512 MB RAM`, `5 GB/mo` bandwidth) | Sleeps after `15 min` idle; keep `1` Daphne worker; **Starter (`$7/mo`)** eliminates cold starts. |
| **Upstash Redis Free** | Compatible (`500k cmds/mo`, `250 MB`) | Keep `REDIS_CHANNEL_LAYER_ENABLED=False` initially; monitor monthly command counter. |
| **Brevo Free** | Compatible (`300 emails/day`) | No rollover; verify SPF/DKIM before launch. |
| **8x8 JaaS Dev Free** | Compatible (`25 MAU/mo`) | Non-blocking internal alerts at `10/15/20/23/25` MAU; `meet.jit.si` fallback caps embeds at `5 min`. |

**Recovery Limitations:**
- Logical `pg_dump` captures state at dump time only (**RPO = up to 24h** for daily dumps; no continuous WAL replay on Free Tier).
- Admin Panel `.xlsx` workspace backups (`<= 2 MB`) do **not** include Chat history or binary Supabase Storage blobs.
- Permanent user account deletion is intentionally **not implemented** (`64` FK relations: `1 PROTECT`, `30 SET_NULL`, `33 CASCADE`); use deactivation (`is_active=False`).

**Rollback Procedures:**
1. **Cleanup Workflow Rollback:** Disable the workflow in GitHub Actions UI (`Disable workflow`) — already-resolved outbox records retain full audit history (`resolved_at`, `attempts`, `last_error`).
2. **Application Rollback:** Render Dashboard → **Events → Rollback** to prior verified commit.
3. **Database Rollback:** Restore encrypted `.dump` into a **new/isolated** Supabase/PostgreSQL instance first, verify schema & RLS, then switch `DATABASE_URL` only after owner sign-off. Prefer forward-fix migrations over destructive rollbacks.

**First Durable Backup Executed & GPG-Encrypted (`20 Dec 2026`, Outside Git Repo):**
- Location: `%USERPROFILE%\AetherSpace_Backups\20261220T100431Z` (outside repository; **4/4 plaintext files deleted** after decrypt SHA-256 match).
- `aetherspace_db_20261220T100431Z.dump.gpg`: `234,159 B` (raw `772,474 B`, `1,252` TOC / `105` `TABLE DATA`), `ORIG==DEC SHA256: 15BF79F4A5D772F2...`
- `roles_rls_grants_20261220T100431Z.json.gpg`: `4,756 B` (`14` roles, `64` tables, `63` RLS, `896` grants), `ORIG==DEC SHA256: E9F5B85BE0CB5B95...`
- `storage_objects_20261220T100431Z.tar.gz.gpg`: `272,943 B` (`2/2` objects: `aetherspace-private` + `Aether Space 1`, `FAILED: 0`), `ORIG==DEC SHA256: 96746326CC0EA229...`
- `storage_manifest_20261220T100431Z.json.gpg`: `489 B` (`274,940 B` raw total), `ORIG==DEC SHA256: 0C2B41130F988C7C...`
- `encrypted_checksums.sha256` saved alongside `.gpg` archives.
- **Isolated Restore Verification (`23 Dec 2026` — COMPLETE PASS):** Executed full single-process lifecycle (`curl.exe` + `tar.exe` + Gpg4win decrypt + `initdb` + `pg_ctl start` + `pg_restore` + `psql` verify + Storage verify + `pg_ctl stop` + cleanup) on **`127.0.0.1:55432/aetherspace_restore_verify`**:
  - `4/4` `.gpg` archives decrypted cleanly via owner pinentry prompt.
  - **`pg_restore`:** `TABLES_TOTAL = 64`, `RLS_ENABLED = 63` (`NO_RLS_TABLE = chat_messagereceipt`, `CHAT_MIGRATION_MAX = 0004_messageattachment_sha256_and_more` — exact match to pre-`chat.0005` backup; live Supabase is **`64/64`**). Only `3` expected Supabase-managed warnings: `supabase_vault` extension / `vault.secrets` absent on vanilla PG 17 (**0** AetherSpace `public` schema/data errors).
  - **All `11` row counts matched snapshot:** `accounts_user=12`, `workspaces_workspace=3`, `tasks_task=6`, `bugs_bug=2`, `files_storedfile=2`, `files_fileversion=1`, `files_pendingstoragedeletion=10`, `chat_message=109`, `chat_messageattachment=1`, `timetracking_timeentry=46`, `chat_messagereceipt=51`.
  - **Constraints & types:** `unique_file_version_number=u`, `timetracking_timeentry.description=text`.
  - **Storage (`OK=2, FAILED=0`):** `240,919 B` (`d6460a0ba25f1440...`) + `34,021 B` (`7b50d87e6bd7d144...`). `roles_rls_grants.json`: `14`/`64`/`896`.
  - **Cleanup:** `server stopped`, `temp_dir_exists=False`, `orig_backup_exists=True`. *(Note: `--no-owner --no-acl` excludes Supabase-managed roles `anon`/`authenticated`/`service_role` and internal schemas `auth`/`storage`/`realtime`/`vault`.)*

### 7.5 Windows Backup Tooling Installation & Durable Encrypted Backup Procedure

**Step 1 — Install PostgreSQL Client Tools & GnuPG on Windows (PowerShell):**

```powershell
# PostgreSQL 17 client tools (compatible with PG 15+ Supabase servers; provides pg_dump & pg_restore)
winget install --id PostgreSQL.PostgreSQL.17 --exact

# GnuPG (provides gpg for AES-256 symmetric encryption)
winget install --id GnuPG.Gpg4win --exact

# Restart PowerShell, then verify versions (adjust path if bin\ is not yet on PATH)
pg_dump --version
pg_restore --version
gpg --version
```

*(Optional PATH addition if `pg_dump` is not found: add `C:\Program Files\PostgreSQL\17\bin` to User Environment `PATH`.)*

**Step 2 — Durable Encrypted Full Database Backup (Schema + Data + RLS):**

```powershell
$ts = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
$dir = "$env:USERPROFILE\AetherSpace_Backups\$ts"
New-Item -ItemType Directory -Force -Path $dir | Out-Null

# Load DATABASE_URL strictly from your local password manager / environment without echoing it
pg_dump "$env:DATABASE_URL" --format=custom --no-owner --no-acl --file="$dir\aetherspace_db_$ts.dump"
(Get-FileHash "$dir\aetherspace_db_$ts.dump" -Algorithm SHA256).Hash | Out-File "$dir\aetherspace_db_$ts.dump.sha256"

# Encrypt with AES-256 passphrase (store passphrase ONLY in your password manager, never beside the archive)
gpg --symmetric --cipher-algo AES256 --output "$dir\aetherspace_db_$ts.dump.gpg" "$dir\aetherspace_db_$ts.dump"
Remove-Item -Force "$dir\aetherspace_db_$ts.dump"
```

**Step 3 — Separate Physical Supabase Storage Object Backup:**
- Query PostgreSQL read-only for all unique `(bucket, storage_path, size_bytes)` across `StoredFile` (non-external), `FileVersion`, non-deleted `MessageAttachment`, and public branding (`'Aether Space 1'`).
- Download objects via authenticated `GET /storage/v1/object/authenticated/<bucket>/<path>` using server-only `SUPABASE_SECRET_KEY`.
- Generate per-file SHA-256 manifest, reconcile byte totals against `StorageSyncService.get_storage_metrics()`, pack with `tar -czf`, encrypt with `gpg --symmetric --cipher-algo AES256`, and remove plaintext staging files immediately.

**Step 4 — Isolated Restore & Permissions/RLS Verification (Never Target Production):**

### 7.6 Legacy Access-Request Evidence Compatibility & Migration Plan (`H4`, `29 Dec 2026`)
- Direct `/media/evidence/*` **and** normalized path-bypass attempts (`/media//evidence/`, dot-segments, backslashes, percent-encoded separators across `chat`, `workspaces`, `evidence`) are blocked with `403 Forbidden` via `_serve_public_media()` even in `DEBUG=True` (**PR #11** merged `9abbb61`, final head `f223a86`, deployed).
- New evidence uploads accept **raster images only (`PNG`, `JPG/JPEG`, `WEBP`, `GIF`, `<= 5 MB`)** and store `private:evidence/<user_id>/<uuid32>.<ext>` inside `aetherspace-private` (zero DB migration; `60s` signed URLs via `workspaces:access_request_evidence` restricted to requester & Platform Admin). New PDF uploads are rejected (`400`).
- Verification (`29 Dec 2026`, PR #11 `9abbb61`): local manual QA **`7/7` PASS** (submission, valid image upload, authorized admin download, `/media/evidence/` `403`, unauthorized contributor `403`, anonymous `302` to login, expired signed URL `400 InvalidJWT`); **production verification PASS** (direct `/media/evidence/` & repeated-slash bypass returned `403`, evidence upload/download & duplicate request rejection verified).
- Orphan cleanup & retry safety: `require_cloud_confirmation=True` on `aetherspace-private` prevents unavailable cloud storage from reporting false-positive deletions; ambiguous upload failures (network timeout / HTTP `5xx` / `408`) attempt cleanup and enqueue durable `PendingStorageDeletion` rows outside rolled-back transactions while `is_storage_object_referenced()` protects active `GlobalAccessRequest.evidence_file` objects.
- Pre-H4 legacy records (bare `evidence/<filename>`, including legitimate legacy PDFs) remain untouched and require **explicit owner approval** before any production migration or deletion. While on disk, authorized requesters/Platform Admins can retrieve them safely via `workspaces:access_request_evidence` (`Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`, `LEGACY_EVIDENCE_SAFE_MIMES`, `application/octet-stream` for non-allowlisted types).
- **Safe future migration procedure (owner approval required):** (1) inventory `GlobalAccessRequest.objects.exclude(evidence_file='').exclude(evidence_file__startswith='private:')` read-only, (2) verify matching files on disk/backup, (3) validate content & upload to `aetherspace-private`, (4) verify SHA-256 checksum & signed URL retrieval, (5) update `evidence_file` to `private:evidence/...`, and (6) only then delete legacy local copies after backup retention.

### 7.7 Phase 1D Email Digest Scheduler Activation & Google Search Console (`29 Dec 2026`)
- **`MAIL-DIG-04` / Phase 1D:** 🟢 **COMPLETED & ACTIVATED** — PR #9 (`f27187f`) merged, automatic dry-runs passed, and `EMAIL_DIGEST_ENABLED=True` is active in both GitHub and Render. Scheduled **Email Digest Dispatch** [run #4](https://github.com/yash-14-web/AetherSpace/actions/runs/52565890013) (`2026-12-29T16:39:44Z` / **10:09 PM IST**, `event=schedule`, `conclusion=success`) ran in live mode (`EMAIL_DIGEST_ENABLED: True`, `recipients=0`, `digests_sent=0`, `items_sent=0`, `items_failed=0`, `backend_unavailable=False`). Keep automatic delivery with eligible notifications under live monitoring.
- **Google Search Console (`PROD-CHAT-SEC-01`):** 🟡 **IN PROGRESS (External Review)** — Sitemap submitted **29 Dec 2026** (`23` discovered pages, indexing count unverified). Security reassessment submitted by the Project Owner (not cleared).
```powershell
gpg --decrypt --output "$dir\verify.dump" "$dir\aetherspace_db_$ts.dump.gpg"
createdb aetherspace_restore_verify
pg_restore --clean --if-exists --no-owner --no-acl -d aetherspace_restore_verify "$dir\verify.dump"
psql -d aetherspace_restore_verify -c "SELECT COUNT(*) AS tables, COUNT(*) FILTER (WHERE relrowsecurity) AS rls_enabled FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind='r';"
dropdb aetherspace_restore_verify
Remove-Item -Force "$dir\verify.dump"
```

---

## 8. Phase 1D Email Digest — Test SMTP Isolation & Controlled Smoke-Test Plan (`28 Dec 2026`, `main` `51bdf2f`)

- 🟩 **MERGED:** PR #7 merged to `main` (`51bdf2f`, incl. `43dede6`). `EMAIL_DIGEST_ENABLED` remains **`False`** and `.github/workflows/email-digest.yml` `schedule:` remains **commented out / disabled** in all environments.
- 🟢 **COMPLETED / VERIFIED — Fail-Closed Test SMTP Network Isolation (`MAIL-TEST-ISO`):**
  - **Root cause:** Thread-unsafe `patch()` inside standalone script `verify_pg17_latest3.py:submit_worker()` allowed the winning `200` thread to trigger `on_commit` after the losing `409` thread unpatched `send_notification_email()`, while `load_dotenv()` pulled real `.env` Brevo credentials, causing Brevo to reject two synthetic access-request emails from unvalidated `noreply@aetherspace.app`.
  - **Controls implemented:** `notifications/email_backend.py` (`install_smtp_network_guard()` blocking `smtp.EmailBackend.open`, `smtplib.SMTP.connect`, `smtplib.SMTP_SSL._get_socket`), `aetherspace/test_runner.py` (`FailClosedEmailTestRunner`), `aetherspace/settings.py` (clears `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `BREVO_API_KEY`, defaults to `locmem`, installs guard when `_is_test_run`), and RFC 2606 `noreply@example.invalid` in test suites/scripts. Production email delivery is untouched (`PROD_EMAIL_UNTOUCHED_AND_CHECK_DEPLOY_OK`).
- 🚀 **LIVE VERIFIED (`28 Dec 2026`, `main` `6f02db6`):** Controlled one-time `--recipient-id` production digest smoke test **PASSED** via restricted `aetherspace_digest_worker` role (`10/10` `accounts_user` cols granted, `14` RLS policies): **1 email delivered, 3 items sent, 0 failures, 0 other recipients affected**.
- 🔵 **IMPLEMENTED (Configuration-Only Commit on `staging/production-improvements`):** Renamed `.github/workflows/email-digest.yml` to **`Email Digest Dispatch`** and enabled `7,22,37,52 * * * *` cron while preserving manual `dry_run` default (`true`), restricted worker `EXPECTED_DB_HOST` check, `main` branch guard, Brevo quota caps, concurrency lock, pinned Action SHAs, SMTP pre-flight guard, and `EMAIL_DIGEST_ENABLED` kill switch.
- 🟠 **PENDING (Activation Gate):** Keep `EMAIL_DIGEST_ENABLED=False` in **both** GitHub Environment `email-digest` and Render until this configuration merges to `main` and the **first automatic cron dry-run succeeds**. Flip to `True` only upon separate owner sign-off.
