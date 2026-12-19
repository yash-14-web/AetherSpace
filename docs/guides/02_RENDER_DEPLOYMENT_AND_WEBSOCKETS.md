---
title: Render Hosting, ASGI & WebSocket Deployment Guide
category: Service Integration Guides
order: 2
last_reviewed: 18 Dec 2026
---

# Render Hosting, ASGI & WebSocket Deployment Guide

## 1. Why Render Hosts AetherSpace This Way

AetherSpace deploys as a single **Render Web Service (Singapore region)** running **Daphne ASGI** so one container serves standard Django HTML views alongside Django Channels WebSockets (live Team Chat, incoming 1-on-1 call modals, and real-time `"In a meeting"` presence) while WhiteNoise serves compiled static assets directly without a separate CDN setup.

```mermaid
flowchart LR
    Users["Team Browsers"] -->|"HTTPS + WSS"| Edge["Render Singapore Edge"]
    Edge --> Daphne["Daphne ASGI Server"]
    Daphne --> Static["WhiteNoise StaticFiles"]
    Daphne --> Channels["Channels Layer"]
    Daphne --> Supabase["Supabase DB & Storage"]
```

## 2. Free Tier vs. Paid Plan Comparison *(Verified 18 Dec 2026)*

| Tier | Cost | Compute, RAM & Bandwidth | Operational Tradeoff for AetherSpace |
|---|---|---|---|
| **Free Web Service** | **`$0/mo`** (`750` workspace free hrs/mo) | **`512 MB RAM`**, `<1 CPU`, **`5 GB/mo`** Hobby workspace outbound bandwidth; spins down after **15 min** idle (`~1 min` cold start); ephemeral disk | Binary files must live in Supabase Storage. In-process cron is unavailable on free spin-down; trigger `process_pending_deletions` manually or via external cron. |
| **Starter Web Service** | **`$7/mo`** (prorated) | **`512 MB RAM`**, **`0.5 CPU`**, **Always-On** (zero idle spin-down; Pro workspace `$25/mo` raises bandwidth to `25 GB/mo`, `$0.15/GB` overage) | Eliminates cold starts and ensures instant 1-on-1 incoming call WebSocket readiness. |
| **Standard Web Service** | **`$25/mo`** | **`2 GB RAM`**, **`1 CPU`**, Always-On | Smooth headroom when scaling to multiple Daphne workers alongside `REDIS_CHANNEL_LAYER_ENABLED=True`. |

## 3. Operational Setup Rules

1. Keep the web service pinned to **1 ASGI worker** while `InMemoryChannelLayer` is active (`REDIS_CHANNEL_LAYER_ENABLED=False`).
2. Store all secrets exclusively in Render's Environment tab (never inside `render.yaml` or Git).
3. Because free-tier instances have ephemeral local storage and spin down when idle, clean pending storage deletions via manual/scheduled external trigger calling `process_pending_deletions` rather than relying on in-process daemons.
4. To enable the landing page showcase, set `PRODUCT_DEMO_VIDEO_URL` to the [public 1080p MP4](https://github.com/yash-14-web/AetherSpace/releases/download/product-demo-v2/AetherSpace_Official_Product_Launch_V2_Web_1080p.mp4). Follow the [video setup and playback checks](../09_DEPLOYMENT_RENDER_AND_SUPABASE.md#product-demo-video).

<details markdown="1">
<summary>Technical Reference: Procfile, Build, ASGI & Security Settings</summary>

* **Entrypoint:** `daphne -b 0.0.0.0 -p $PORT aetherspace.asgi:application` (`Procfile` / `render.yaml`).
* **Production Hardening Env Vars:** `DJANGO_DEBUG=False`, `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `SECURE_PROXY_SSL_HEADER`, `USE_X_FORWARDED_HOST=True` (controls `X-Forwarded-For` parsing inside `core/cache_utils.py:get_client_ip()`).
* **Static Assets:** `whitenoise.storage.CompressedManifestStaticFilesStorage`; run `python manage.py collectstatic --noinput` at build time.

</details>

## 4. Official Provider References

* [Render Web Services Documentation](https://render.com/docs/web-services)
* [Render Free Tier Limitations](https://render.com/docs/free)
* [Render Pricing](https://render.com/pricing)
