---
title: Upstash Redis & Quota-Safe Caching Guide
category: Service Integration Guides
order: 3
last_reviewed: 18 Dec 2026
---

# Upstash Redis & Quota-Safe Caching Guide

## 1. Purpose & Quota-Conscious Design

Upstash Redis powers shared **authentication rate limiting** (`SEC-01`) and **debounced presence / WebSocket reference counters** (`SEC-04`) across container restarts without exceeding free-tier allowances. Feature flags deliberately separate Django Cache (`REDIS_CACHE_ENABLED=True`) from Channels Pub/Sub (`REDIS_CHANNEL_LAYER_ENABLED=False`) because single-worker ASGI can use `InMemoryChannelLayer` safely while saving substantial monthly Redis commands.

### Free-Tier Command Budget (`500,000 commands/month`)

* **Baseline calculation (15 users x 8 hrs x 60 mins x 22 workdays):** `158,400` user-minutes/month.
* With debounced presence TTL updates and batched presence reads instead of per-click heartbeats, normal team usage stays comfortably within **500,000 commands/month**.

## 2. Free Tier vs. Pay-As-You-Go Comparison *(Verified 18 Dec 2026)*

| Tier | Pricing | Limits & Specs | Notes |
|---|---|---|---|
| **Free Tier** | **$0/mo** | **500,000 commands/month**, **250 MB storage**, **10 GB monthly bandwidth**, up to **10,000 cmds/sec** | Current provisioned tier (`AWS Singapore`, TLS enabled). |
| **Pay-As-You-Go (PAYG)** | **$0.20 per 100k commands** | `$0.25/GB` storage; `200 GB` free bandwidth ($0.03/GB overage); configurable monthly budget cap | Recommended before setting `REDIS_CHANNEL_LAYER_ENABLED=True` for multi-worker scaling. |

## 3. Outage Safety & Fallback Behavior

If Redis becomes temporarily unreachable in production, `core/cache_utils.py` logs the failure and falls back cleanly: presence/socket helpers remain non-blocking, while security authentication throttling switches to per-process `caches['local']` rather than silently bypassing login protections.

<details markdown="1">
<summary>Technical Reference: Environment Flags, Cache Utilities & Rate Limits</summary>

* **Environment Flags (Do NOT commit `REDIS_URL`):** `REDIS_URL=rediss://...`, `REDIS_CACHE_ENABLED=True`, `REDIS_CHANNEL_LAYER_ENABLED=False` (optional initial default).
* **Django Backend (`aetherspace/settings.py`):** Uses native `django.core.cache.backends.redis.RedisCache` whenever `REDIS_URL` starts with `redis://` or `rediss://` and `REDIS_CACHE_ENABLED=True` outside `test`.
* **Throttling Scopes (`accounts/views.py` + `core/cache_utils.py:check_auth_rate_limit()`):** Login (`5/900s`), Registration (`5/3600s`), Forgot Password (`3/900s`), Email Verification (`5/900s`), Verification Resend (`3/900s`). Tracks both normalized client IP and normalized identifier independently.

</details>

## 4. Official Provider References

* [Upstash Redis Documentation](https://upstash.com/docs/redis/overall/getstarted)
* [Upstash Pricing](https://upstash.com/pricing/redis)
