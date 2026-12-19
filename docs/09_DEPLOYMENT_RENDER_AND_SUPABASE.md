# AetherSpace Deployment Guide: Render & Supabase

This document details the production deployment architecture, cloud service configurations, build pipelines, and free-tier sustainability strategies for AetherSpace.

---

## 1. Cloud Architecture Overview

AetherSpace runs cleanly on free-tier-capable cloud services tuned for small teams (5–15 users). For step-by-step free vs. paid tier comparisons and setup checklists, see `docs/guides/01` through `05`.

- **Application Runtime**: Render Cloud Web Service (Singapore region, Daphne ASGI + WhiteNoise, 1 worker while `REDIS_CHANNEL_LAYER_ENABLED=False`).
- **Relational Database**: PostgreSQL 15+ hosted on Supabase Cloud Mumbai (`ap-south-1`).
- **Object Storage**: Two Supabase buckets: private workspace bucket `aetherspace-private` (`20 MB` cap, short-lived signed URLs, transactional `PendingStorageDeletion` outbox) and public branding bucket `'Aether Space 1'` (logos/avatars only).
- **Cache & Auth Throttling**: Upstash Redis (`AWS Singapore`, TLS `rediss://`, `500k` commands/mo free tier).
- **Email & Video**: Brevo SMTP (`300/day` free cap, `72h` signed RSVP links) + Jitsi Meet / 8x8 JaaS (`25` free MAUs/month with RS256 JWTs).

```mermaid
flowchart TB
    Browser["Client Browser (HTTPS / WSS)"]

    subgraph Render["Render Singapore (Free or Starter)"]
        LoadBalancer["Render Edge Router & SSL"]
        DaphneContainer["Daphne ASGI Service"]
        WhiteNoise["WhiteNoise Static Engine"]
    end

    subgraph Supabase["Supabase Mumbai Infrastructure"]
        PostgresDB[("PostgreSQL 15+ & RLS")]
        PrivateBucket[("Private Bucket: aetherspace-private")]
        PublicBucket[("Public Branding: Aether Space 1")]
    end

    subgraph External["Upstash Redis, Brevo SMTP & Jitsi/8x8"]
        Redis["Upstash Redis (TLS rediss://)"]
        Brevo["Brevo SMTP Relay"]
        JitsiEngine["8x8 JaaS / Jitsi Media SFU"]
    end

    Browser -->|HTTPS / WSS| LoadBalancer
    LoadBalancer --> DaphneContainer
    DaphneContainer --> WhiteNoise
    DaphneContainer -->|DATABASE_URL SSL| PostgresDB
    DaphneContainer -->|Private Signed URLs| PrivateBucket
    DaphneContainer -->|Public Branding| PublicBucket
    DaphneContainer -->|Cache & Rate Limits| Redis
    DaphneContainer -->|SMTP| Brevo
    Browser -->|WebRTC Media| JitsiEngine
```

---

## 2. Render Web Service Configuration

The repository contains an authoritative `render.yaml` specification and `Procfile`:

### 2.1 `render.yaml` Parameters & Verified Plan Constraints
* **Service Type**: `web`
* **Environment**: `python`
* **Region**: `singapore` (`render.yaml`)
* **Plan**: `free` (`512 MB RAM`, `<1 CPU`, `750` free instance hours/month per workspace; Hobby workspace includes **`5 GB/month` outbound bandwidth**)

<details markdown="1">
<summary>Technical Reference: Render Build & Start Commands</summary>

* **Python Version**: `3.13.2`
* **Build Command**: `pip install -r requirements.txt && python manage.py collectstatic --noinput && python manage.py migrate`
* **Start Command**: `daphne -b 0.0.0.0 -p $PORT aetherspace.asgi:application`
* **Health Check Path**: `/` (`WhiteNoise` `CompressedManifestStaticFilesStorage` with `STATIC_ASSET_VERSION`)

</details>

### 2.2 Free-Tier Sleep, Spin-Down & Heartbeat Policy
* Render free instances spin down after **15 minutes** without inbound HTTP or WebSocket traffic (`750` free instance hours/month per workspace).
* The first incoming HTTP request wakes the instance with a ~45–60 second cold start.
* **Approved Heartbeat & Reconnect Policy (Dec 10, 2026)**: Allow the application to sleep naturally when idle rather than keeping hidden tabs pinging overnight; optimize redundant heartbeats (`120s` interval, skipped while global WebSocket is open, `60s` Redis write debounce) and maintain WebSocket cold-start reconnection resilience while **preserving essential presence and incoming call functionality** (no artificial keep-alive services).
* Daphne initializes cleanly upon wake-up; SQLite is **prohibited** in production, ensuring spin-downs cause zero relational data loss since all relational state resides in Supabase PostgreSQL and binary assets reside in private Supabase Storage (`aetherspace-private`, `M3.1` Owner Verified & Closed). Note that Supabase Free projects **auto-pause after 1 week of zero database traffic** (`500 MB` DB, `1 GB` Storage, `50 MB` single upload cap, `5 GB` egress, max `2` active projects/org).

---

## 3. Supabase Cloud Configuration

### 3.1 PostgreSQL Database Setup
1. Create a project in [Supabase](https://supabase.com).
2. Retrieve the connection string under **Project Settings -> Database**:
   - **Direct Connection**: `postgresql://postgres:[PASSWORD]@db.[REF].supabase.co:5432/postgres?sslmode=require`
   - **Transaction Pooler (PgBouncer)**: Port `6543`.
3. In `aetherspace/settings.py`, `CONN_MAX_AGE` is set to `0` when running under transaction poolers to avoid connection pinning.
4. `DB_CONNECT_TIMEOUT` is configured to `60` seconds to accommodate network latency during cold starts.

### 3.2 Storage Bucket Setup
1. Maintain **`aetherspace-private`** (private, `public=False`, `20 MB` max file size) for all workspace files, historical versions, task attachments, bug evidence, and chat uploads.
2. Maintain **`Aether Space 1`** solely for public workspace logos, user avatars, and optional web-optimized static marketing assets (`< 50 MB` Supabase Free single-file cap — e.g. the `40.9 MiB` `1080p` `+faststart` launch video copy, never the `1.15 GB` 4K master).
3. Periodically run `python manage.py process_pending_deletions` (or trigger via scheduled external job on Render Free tier) to clear `PendingStorageDeletion` outbox records.

### 3.3 Security & API Keys
* `SUPABASE_URL`: `https://[PROJECT-REF].supabase.co`
* `SUPABASE_PUBLISHABLE_KEY`: Public anonymous token (safe for public context).
* `SUPABASE_SECRET_KEY`: Service-role secret key (used strictly in backend Python code; **never exposed to browser**).

---

## 4. Production Environment Variables (Render Dashboard)

Configure all production secrets and origin flags exclusively through the Render Environment dashboard rather than committing them to version control.

<details markdown="1">
<summary>Technical Reference: Required Production Environment Variables Matrix</summary>

| Variable Name | Example Value / Purpose | Required |
|---|---|:---:|
| `DJANGO_DEBUG` | `False` | Yes *(defaults to `False` in `settings.py`)* |
| `DJANGO_SECRET_KEY` | Generate via Render "Generate Value" | Yes *(required for normal execution)* |
| `ALLOWED_HOSTS` | Exact Render hostname(s) (`sync: false` in `render.yaml`, no wildcards or `.onrender.com`) | Yes |
| `CSRF_TRUSTED_ORIGINS` | Exact origin(s) with `https://` (`sync: false` in `render.yaml`, no wildcards) | Yes |
| `USE_X_FORWARDED_HOST` | `True` (default when `DJANGO_DEBUG=False` for Render reverse proxy & client IP throttling) | No |
| `DATABASE_URL` | `postgresql://postgres:[PW]@[HOST]:5432/postgres?sslmode=require` | Yes |
| `CONN_MAX_AGE` | `0` | Yes |
| `DB_CONNECT_TIMEOUT` | `60` | Yes |
| `SUPABASE_URL` | `https://[REF].supabase.co` | Yes |
| `SUPABASE_PUBLISHABLE_KEY` | `sb_publishable_...` | Yes |
| `SUPABASE_SECRET_KEY` | `sb_secret_...` | Yes |
| `SUPABASE_STORAGE_BUCKET`| `Aether Space 1` (public logos/avatars) | Yes |
| `SUPABASE_PRIVATE_BUCKET`| `aetherspace-private` (private files & attachments) | Yes |
| `SUPABASE_SIGNED_URL_TTL`| `60` | No |
| `REDIS_URL` | Upstash TLS `rediss://...` URI | Recommended |
| `REDIS_CACHE_ENABLED` | `True` (when `REDIS_URL` configured) | No |
| `REDIS_CHANNEL_LAYER_ENABLED` | `False` (single ASGI worker initial default) | No |
| `DEFAULT_FROM_EMAIL` | Explicit verified Brevo sender identity (placeholders rejected when `DEBUG=False`) | Yes |
| `PRODUCT_DEMO_VIDEO_URL` | [Public 1080p MP4 for the landing page](#product-demo-video) | No |
| `PRODUCT_DEMO_POSTER_URL` | Optional override for `static/images/product-launch-v2-poster.jpg` | No |

</details>

### Product demo video

For **Watch Product Demo**, set this variable in the Render service environment. The [product-demo-v2 pre-release](https://github.com/yash-14-web/AetherSpace/releases/tag/product-demo-v2) hosts the 40.9 MiB web copy. Keep the 4K master outside Git and the deployment bundle.

```dotenv
PRODUCT_DEMO_VIDEO_URL=https://github.com/yash-14-web/AetherSpace/releases/download/product-demo-v2/AetherSpace_Official_Product_Launch_V2_Web_1080p.mp4
```

Use the stable GitHub URL above. The signed URL returned by the redirect expires. Leave `PRODUCT_DEMO_POSTER_URL` unset to use the bundled poster. With no video URL configured, the local fallback requires the web MP4 in `media/marketing/`.

Opening the link directly downloads the file. To check streaming, open the landing page player and seek forward. In the browser network panel, confirm the media request follows the redirect and returns `206 Partial Content` with a matching `Content-Range`.

---

## 5. Pre-Deployment Verification Checklist

Before triggering a deployment or git push:
- [ ] Run `python manage.py check --deploy`: Validates security headers, SSL proxy settings, and session cookies.
- [ ] Run `python manage.py test`: Verify 100% test pass rate across all apps.
- [ ] Confirm no unapplied migrations: `python manage.py makemigrations --check --dry-run`.
- [ ] Ensure `.env` is absent from Git staging: `git status --ignored`.
- [ ] Verify `render.yaml` buildCommand and startCommand match current Daphne configuration.

---

## 6. Post-Deployment Smoke Tests

Once Render reports "Service is live":
1. **Health Check**: Open `https://<your-app>.onrender.com/` — verifies SSL certificate and HTTP 200 response.
2. **Static Assets**: Inspect browser console — verifies WhiteNoise is serving CSS and JS with HTTP 200/304 without MIME errors.
3. **Authentication**: Log in with administrator account at `/auth/login/`.
4. **WebSocket Handshake**: Open a Chat channel or Meeting page — verify WebSocket handshake completes with HTTP 101 Switching Protocols.
5. **Database Persistence**: Create a test task `619347` — verify task persists after a page reload.
6. **File Storage**: Upload an avatar (verify in `Aether Space 1`) and a workspace file or task attachment (verify private upload in `aetherspace-private` + authorized signed download).
