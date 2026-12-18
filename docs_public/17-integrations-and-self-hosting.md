---
title: Integrations & Self-Hosting Setup
slug: integrations-and-self-hosting
category: Reference & Governance
description: Overview of supported cloud providers, free-tier vs. paid capabilities, official setup documentation, and configuration prerequisites for deploying AetherSpace.
order: 17
icon: server
last_reviewed: 18 Dec 2026
---

# Integrations & Self-Hosting Setup

AetherSpace is architected so small teams (`5–15` members) can self-host or operate on predictable **free-tier** cloud services without enterprise infrastructure overhead. This guide explains each integration layer and points team leads to official provider setup guides.

> **Verification Date:** Provider limits and entry paid tiers summarized below were verified against official provider documentation on **18 December 2026**. Check vendor pricing pages before upgrading.

---

## 1. Supported Infrastructure Stack Overview

```mermaid
flowchart LR
    U["Team Browser (HTTPS / WSS)"] --> H["ASGI Web Host (HTTP & WebSockets)"]
    H --> DB["Managed PostgreSQL Database"]
    H --> ST["Private & Public Object Storage"]
    H --> RD["Redis Cache & Auth Throttling"]
    H --> EM["Transactional SMTP Email"]
    U --> VD["WebRTC Video Bridge"]
```

---

## 2. Cloud Service Providers & Verified Tier Limits (`18 Dec 2026`)

| Capability Layer | Supported Provider | Free Tier Baseline | Entry Paid Upgrade | Official Setup Reference |
|---|---|---|---|---|
| **Database & File Storage** | **Supabase** | `500 MB` database, **`1 GB` file storage** (`50 MB` max single file), `5 GB` egress/mo, `50,000` MAUs, `2` active projects; pauses after **1 week** of zero DB activity | **Pro (`$25/mo`)**: `8 GB` database, `100 GB` storage, `250 GB` egress, no inactivity pause | [Supabase Pricing & Limits](https://supabase.com/pricing) &bull; [Supabase Storage](https://supabase.com/docs/guides/storage) |
| **ASGI Web & WebSockets** | **Render** | **Free Web Service**: `512 MB RAM`, `<1 CPU`, `750` instance hrs/mo, sleeps after **15 min** idle, **`5 GB/mo` workspace outbound bandwidth** | **Starter (`$7/mo`)**: always-on compute (`512 MB RAM`, `0.5 CPU`), **Pro (`$25/mo`)**: `25 GB/mo` bandwidth | [Render Free Tier Limits](https://render.com/docs/free) &bull; [Render Pricing](https://render.com/pricing) |
| **Cache & Auth Cooldowns** | **Upstash Redis** | **Free Tier**: `250 MB` storage, **`500,000` commands/mo**, `10 GB` bandwidth/mo, TLS enabled | **Pay-As-You-Go**: `$0.20 per 100k commands` (no fixed monthly minimum) | [Upstash Redis Pricing](https://upstash.com/pricing/redis) &bull; [Upstash Docs](https://upstash.com/docs/redis/overall/getstarted) |
| **Email & RSVP Invitations** | **Brevo** | **Free Plan**: **`300` emails/day** (no rollover), up to `1,000` queued retries, SMTP/API included | **Starter (`~$9/mo`)**: removes `300/day` sending limit | [Brevo Pricing](https://www.brevo.com/pricing/) &bull; [Brevo SMTP Guide](https://developers.brevo.com/docs/send-transactional-emails-via-smtp) |
| **Audio / Video Rooms** | **Jitsi Meet / 8x8 JaaS** | Public fallback (`meet.jit.si`, 5-min embed cap) OR **JaaS Dev Free**: up to **`25` Monthly Active Users (`$0/mo`)** | **Basic (`$99/mo`)**: `300` MAUs (`~$0.99` extra MAU; recording billed/min) | [8x8 JaaS Overview](https://jaas.8x8.vc/) &bull; [8x8 JaaS Developer Docs](https://developer.8x8.com/jaas/docs/jaas-onboarding) |

---

## 3. High-Level Self-Hosting Setup Sequence

1. **Provision PostgreSQL & Object Storage:** Create a project on your PostgreSQL provider, configure private workspace storage (`20 MB` max upload policy recommended) and a separate public branding bucket for avatars and logos, and retain connection credentials strictly in host environment variables.
2. **Provision Redis Cache:** Create a TLS-enabled Redis database for atomic login rate-limiting and fast presence lookups (free tier sustains typical small-team traffic when WebSocket channels use single-worker mode).
3. **Configure Transactional Email (Optional Local Console Mode):** Verify a sender domain or sender address with your SMTP provider so onboarding emails, password resets, and 72-hour Calendar/Meet RSVPs reach user inboxes reliably.
4. **Configure Managed Video Conferencing (Optional):** Use standard public Jitsi rooms for quick local demos, or register an 8x8 JaaS tenant and upload a private signing key on your server to remove the 5-minute demo cap.
5. **Deploy ASGI Runtime:** Deploy using Python `3.12+`/`3.13` with an ASGI server (such as Daphne) running `1` web worker initially so WebSockets, presence, and live calling operate smoothly without Redis pub/sub overhead.

---

## 4. Security & Privacy Boundaries

* Never place API keys, signing keys, or database passwords inside client templates, public links, or Git commits.
* Uploaded team files are served through authenticated, short-lived download links (`60s` validity) rather than persistent public folder URLs.
* Teams experiencing cold-start wakeups or rate-limit cooldowns can consult the [Troubleshooting Guide](15-troubleshooting.md).

---

*Related Guides:* [Policies, Rules & Acceptable Use](14-policies-and-acceptable-use.md) &bull; [Troubleshooting Guide](15-troubleshooting.md) &bull; [Getting Started & Profile Setup](01-getting-started.md)
