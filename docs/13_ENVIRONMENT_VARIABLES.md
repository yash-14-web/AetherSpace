# AetherSpace Environment Variables Reference

This document provides the authoritative inventory of all configuration variables supported across AetherSpace.

---

## 1. Environment Variables Inventory

| Variable Name | Description | Default Value | Environment | Required | Secret? | Notes |
|---|---|---|---|:---:|:---:|---|
| **`DJANGO_SECRET_KEY`** | Cryptographic signing key for sessions, CSRF, and tokens. | `None` (no runtime fallback) | All (non-test) | **Yes** | **YES** | Explicitly required for normal execution (`ImproperlyConfigured` if missing; placeholders rejected in prod). |
| **`DJANGO_DEBUG`** | Toggles verbose error traces and development behavior. | `False` | All | No (Yes in Dev) | No | Defaults to `False`; local dev must explicitly set `DJANGO_DEBUG=True` in `.env` (`.env` never overrides OS env). |
| **`ALLOWED_HOSTS`** | Comma-separated list of valid Host header hostnames. | `localhost,127.0.0.1` (dev only) / `[]` (prod) | All | **Yes** | No | Production requires explicit hostnames (`*` and broad `.onrender.com` rejected). |
| **`CSRF_TRUSTED_ORIGINS`**| Comma-separated list of trusted origins for CSRF POST requests. | `http://localhost:8000,...` (dev only) / `[]` (prod) | Prod | **Yes** | No | Production requires exact origins with scheme (wildcards `*` rejected). |
| **`USE_X_FORWARDED_HOST`** | Trusts proxy `X-Forwarded-For` / host headers behind Render. | `False` (`DEBUG=True`) / `True` (`DEBUG=False`) | Prod | No | No | Enables real client IP extraction in `core.cache_utils.get_client_ip()` and reverse-proxy routing. |
| **`DATABASE_URL`** | PostgreSQL connection string (`postgresql://...`). | `None` | All | **Yes** | **YES** | Points to Supabase PostgreSQL (`sslmode=require`; Session Pooler port `5432` or Transaction Pooler port `6543`). |
| **`CONN_MAX_AGE`** | Maximum database connection lifetime in seconds. | `0` (pooler safe) | Prod | No | No | Set to `0` to prevent connection pinning on Supabase Session (`5432`) / Transaction (`6543`) poolers. |
| **`DB_CONNECT_TIMEOUT`** | Connection timeout in seconds. | `60` | Prod | No | No | Accommodates cold-start latency. |
| **`REDIS_URL`** | Upstash Redis TLS connection string (`rediss://...`). | `None` (local cache / InMemory fallback) | Prod | No | **YES** | Powers `RedisCache` auth rate limiting & presence when `REDIS_CACHE_ENABLED=True`. |
| **`REDIS_CACHE_ENABLED`** | Enables Django `RedisCache` backend when `REDIS_URL` is valid. | `'True'` if `REDIS_URL` valid, else `'False'` | All | No | No | Active outside `test` runs to conserve free-tier quota. |
| **`REDIS_CHANNEL_LAYER_ENABLED`** | Switches Channels layer from `InMemoryChannelLayer` to Redis. | `False` | Prod | No | No | Keep `False` on single-worker Render deploys; enable for multi-worker scaling. |
| **`SUPABASE_URL`** | Base URL for Supabase API (`https://<ref>.supabase.co`). | `None` | All | **Yes** | No | Used for cloud storage REST client. |
| **`SUPABASE_PUBLISHABLE_KEY`**| Supabase public anonymous API key. | `sb_publishable_placeholder` | All | **Yes** | No | Safe for client-side context if needed. |
| **`SUPABASE_SECRET_KEY`** | Supabase service-role secret key. | `sb_secret_placeholder` | All | **Yes** | **YES** | **Backend only**. Never expose to browser JavaScript. |
| **`SUPABASE_STORAGE_BUCKET`**| Public branding bucket name (logos and user avatars). | `Aether Space 1` | All | No | No | Public non-sensitive branding assets only. |
| **`SUPABASE_PRIVATE_BUCKET`**| Private encrypted workspace bucket for files & attachments. | `aetherspace-private` | All | **Yes** | No | Serves Files Hub, Tasks, Bugs & Chat via signed URLs (`20 MB` cap). |
| **`SUPABASE_SIGNED_URL_TTL`**| Signed download URL lifetime in seconds. | `60` | All | No | No | Short-lived private object access window. |
| **`SUPABASE_STORAGE_READY`**| Enables Supabase upload client readiness flag. | `true` | All | No | No | Set `false` to disable remote uploads during tests. |
| **`JITSI_DOMAIN`** | Hostname of the Jitsi Meet server. | `meet.jit.si` | All | No | No | Active in `settings.py`. Switch to self-hosted domain or `8x8.vc` when JaaS is deployed. |
| **`JITSI_MEET_ENABLED`**| Master toggle for Jitsi conferencing interface. | `True` | All | No | No | Active in `settings.py`. |
| **`JITSI_APP_ID`** | Legacy/alias App ID environment variable. | `""` | All | No | No | Consumed as fallback for `JAAS_APP_ID` (`os.environ.get('JAAS_APP_ID', os.environ.get('JITSI_APP_ID', ''))`). |
| **`JAAS_APP_ID`** | 8x8 JaaS Tenant / App ID (`vpaas-magic-cookie-...`). | `""` | Prod / Dev | No | No | Active in `settings.py`. Triggers JaaS mode when set. |
| **`JAAS_API_KEY_ID`** | 8x8 JaaS API Key Identifier (`kid` suffix). | `""` | Prod / Dev | No | No | Active in `settings.py`. Combined as `f"{JAAS_APP_ID}/{JAAS_API_KEY_ID}"` in JWT header. |
| **`JAAS_PRIVATE_KEY`** | RSA Private Key contents for signing JaaS RS256 JWTs. | `""` | Prod / Dev | No | **YES** | Multi-line PEM string (`\n` safe). Backend-only; never sent to client. |
| **`JAAS_PRIVATE_KEY_PATH`**| Local filepath to `.pk` private key file. | `""` | Prod / Dev | No | No | Filepath alternative to `JAAS_PRIVATE_KEY`. |
| **`JAAS_JWT_EXP_SECONDS`** | Validity duration of generated JaaS JWTs in seconds. | `7200` (2h) | Prod / Dev | No | No | Expiration claim (`exp = nbf + exp_seconds`). |
| **`EMAIL_BACKEND`** | Django email backend class. | `clean console` (dev) / `smtp` (prod)| All | No | No | Automatically defaults to SMTP when host, user, and password are configured; falls back to console in development. |
| **`EMAIL_HOST`** | Outbound SMTP server hostname. | `smtp-relay.brevo.com` | Prod / Dev | No | No | Brevo SMTP relay host. |
| **`EMAIL_PORT`** | Outbound SMTP server port. | `587` | Prod / Dev | No | No | Standard STARTTLS port. |
| **`EMAIL_USE_TLS`** | Whether to use STARTTLS encryption. | `True` | Prod / Dev | No | No | Enabled for port 587. |
| **`EMAIL_USE_SSL`** | Whether to use implicit SSL encryption. | `False` | Prod / Dev | No | No | Typically used for port 465 when TLS is disabled. |
| **`EMAIL_TIMEOUT`** | SMTP socket timeout in seconds. | `10` | Prod / Dev | No | No | Prevents worker stalls during slow SMTP responses. |
| **`EMAIL_HOST_USER`** | SMTP username / login. | `""` (env required for SMTP) | Prod / Dev | No | No | Brevo SMTP login identifier stored strictly in `.env` / Render secrets. |
| **`EMAIL_HOST_PASSWORD`**| SMTP master key / password. | `""` | Prod / Dev | No | **YES** | Brevo SMTP relay master key. Stored in local `.env` and Render secrets. |
| **`DEFAULT_FROM_EMAIL`** | Sender email address for system notifications. | `AetherSpace <noreply@localhost>` (dev) / Required verified sender (prod) | All | **Yes** (Prod) | No | Production (`DEBUG=False`) rejects empty or `example.com`/`example.org` placeholders. |
| **`SITE_URL`** | Base origin URL used in absolute email CTA and reset links. | `http://127.0.0.1:8000` | All | **Yes** (Prod) | No | Trailing slash stripped automatically in `settings.py`. |
| **`PASSWORD_RESET_TIMEOUT`** | Cryptographic link expiration lifetime in seconds. | `86400` (24h) | All | No | No | Governs password reset and verification token expiry. |
| **`PRODUCT_DEMO_VIDEO_URL`** | [Official showcase MP4](https://github.com/yash-14-web/AetherSpace/releases/download/product-demo-v2/AetherSpace_Official_Product_Launch_V2_Web_1080p.mp4) (1080p, fast start, 40.9 MiB). | `""` (local fallback when the web MP4 exists in `media/marketing/`) | All | No | No | Use the stable GitHub release URL. See [video setup and playback checks](09_DEPLOYMENT_RENDER_AND_SUPABASE.md#product-demo-video). |
| **`PRODUCT_DEMO_POSTER_URL`** | Optional external poster image URL for the landing page video modal. | `""` (uses `static/images/product-launch-v2-poster.jpg`) | All | No | No | Defaults to single committed high-resolution `3840x2160` JPEG (`1.13 MiB`). |

---

## 2. Safe `.env.example` Template

<details markdown="1">
<summary>Technical Reference: Copyable `.env.example` Environment Block</summary>

```ini
# Django Core Settings
DJANGO_SECRET_KEY=replace-with-strong-random-secret-key
# Production-safe default is False; set True only for local development
DJANGO_DEBUG=False
ALLOWED_HOSTS=localhost,127.0.0.1
CSRF_TRUSTED_ORIGINS=http://localhost:8000,http://127.0.0.1:8000

# Database Connection (Supabase PostgreSQL)
DATABASE_URL=postgresql://postgres:[YOUR-PASSWORD]@[YOUR-HOST]:5432/postgres?sslmode=require
CONN_MAX_AGE=0
DB_CONNECT_TIMEOUT=60

# Supabase Storage & Services
SUPABASE_URL=https://[YOUR-PROJECT-REF].supabase.co
SUPABASE_PUBLISHABLE_KEY=sb_publishable_placeholder
SUPABASE_SECRET_KEY=sb_secret_placeholder
SUPABASE_STORAGE_BUCKET=Aether Space 1
SUPABASE_PRIVATE_BUCKET=aetherspace-private
SUPABASE_SIGNED_URL_TTL=60

# Upstash Redis (Cache/Auth Throttling + Optional Multi-Worker Channels)
# REDIS_URL=rediss://default:[PASSWORD]@[HOST]:6379
# REDIS_CACHE_ENABLED=True
# REDIS_CHANNEL_LAYER_ENABLED=False

# Real-Time Conferencing (8x8 JaaS or self-hosted Jitsi)
# JITSI_DOMAIN=8x8.vc
# JAAS_APP_ID=vpaas-magic-cookie-xxxxxxxxxxxx
# JAAS_API_KEY_ID=xxxxxxxx
# JAAS_PRIVATE_KEY="-----BEGIN PRIVATE KEY-----\nMIIEvg...-----END PRIVATE KEY-----"
# JAAS_PRIVATE_KEY_PATH=/path/to/jaas_private_key.pk
# JAAS_JWT_EXP_SECONDS=7200

# Redis Configuration & Demo Media (Optional hosted video override; empty uses local media/marketing fallback)
# PRODUCT_DEMO_VIDEO_URL=https://github.com/yash-14-web/AetherSpace/releases/download/product-demo-v2/AetherSpace_Official_Product_Launch_V2_Web_1080p.mp4
# PRODUCT_DEMO_POSTER_URL=https://...

# Outbound Email Delivery (Brevo SMTP)
EMAIL_HOST=smtp-relay.brevo.com
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_HOST_USER=your-brevo-smtp-login
EMAIL_HOST_PASSWORD=your-brevo-smtp-key
# Must be set to a verified Brevo sender identity in production (example.com placeholders are rejected when DEBUG=False)
DEFAULT_FROM_EMAIL=AetherSpace <noreply@localhost>
SITE_URL=http://127.0.0.1:8000
PASSWORD_RESET_TIMEOUT=86400
```

</details>
