# AetherSpace Documentation & Knowledge Base

Welcome to the comprehensive, authoritative documentation for **AetherSpace**, a high-performance team collaboration and agile workspace platform built with Python, Django, PostgreSQL, and modern real-time WebSockets.

---

## Intended Audience

This documentation serves:
* **Project Owner & Product Managers**: System scope, feature taxonomy, release readiness, and capability registers.
* **Full-Stack Developers**: Architecture, request pipelines, services, database models, and coding standards.
* **QA & Test Engineers**: Automated test suites, manual verification matrices, and edge-case protocols.
* **DevOps & Infrastructure Engineers**: Render deployment, Supabase cloud configurations, and secret handling.
* **Future AI Coding Agents**: Authoritative architectural boundaries, gating policies, and verification records.

---

## Repository guidance

Start with the [README](../README.md) for product scope, setup, mandatory rules and historical records. Read [AGENTS.md](../AGENTS.md) and [CONTRIBUTING.md](../CONTRIBUTING.md) before changing the project. Follow [SECURITY.md](../SECURITY.md) for private vulnerability reports. These files live at the repository root, outside the in-app documentation viewer.

The [Development Tracker](16_DEVELOPMENT_AND_ENHANCEMENT_TRACKER.md), [active MCPT](CHAT_TRANSFER/MCPT_1_26-10-2026.md) and [consolidated handover](CHAT_TRANSFER/MCPT_DEVELOPMENT_HANDOVER_15-12-2026.md) preserve current decisions alongside the [Phase 0–20 archive](archive/README_PHASE_HISTORY_ARCHIVE.md). The [release policy](decisions/RELEASE_AND_VERIFICATION_POLICY.md) and [staging runbook](17_STAGING_AND_LAUNCH_RUNBOOK.md) govern verification.

## Quick Navigation

```mermaid
flowchart LR
    Portal["Internal Engineering Docs"] --> Core["Core Architecture & Ops 01-17"]
    Portal --> Mods["Module Specifications 05_MODULES"]
    Portal --> Guides["Cloud Service Guides 01-05"]
    Portal --> ADRs["Decisions & Policy"]
    Portal --> Diagrams["Architecture Diagrams"]
    Portal --> Proposals["Security, Legal & Governance Proposals"]
```

| Directory / File | Scope & Audience |
|---|---|
| `01_PRODUCT_OVERVIEW.md` – `04_AUTHENTICATION_AND_RBAC.md` | Product scope, UI/UX system (`CHAT-UI-01`), system architecture, database schema, custom auth & RBAC |
| `05_MODULES/` (`00_MODULE_INDEX.md` – `13_SETTINGS_AND_THEMES.md`) | Per-app workflows, roles, business rules, and collapsible technical references |
| `06_API_AND_WEBSOCKETS.md` – `14_GLOSSARY.md` & `17_STAGING_AND_LAUNCH_RUNBOOK.md` | Endpoints, security/privacy, local dev, deployment, QA, troubleshooting, env vars, glossary & staging launch runbook |
| `guides/` (`01_` – `05_`) | Verified Free vs. Paid setup guides (`18 Dec 2026`: Supabase, Render, Upstash Redis, Brevo SMTP, 8x8 JaaS) |
| `diagrams/` (`*.mmd`) | Interactive Mermaid system, component, deployment, sequence, and ER diagrams |
| `decisions/` & `proposals/` | ADRs, Release Verification Policy, the owner-approved legal sync record (`LEGAL-01` closed `18 Dec 2026`) and the [Django 5.2.20 LTS remediation record](proposals/DJANGO_5_2_REMEDIATION.md) (`staging/meet-hub-test` implemented; `main` merge/deploy pending) |
| `docs_public/*.md` | Curated **17-guide** public user knowledge base served at `/docs/` (including troubleshooting & public integrations overview) |

---

## Key System Facts & Authoritative Tech Stack

* **Backend Framework**: Django 5.2 LTS (`requirements.txt` updated to `>=5.2.20,<6.0.0` on `staging/meet-hub-test`; verified in an isolated Python 3.13.2 virtual environment) / Django Channels 4. See the [Django 5.2 remediation record](proposals/DJANGO_5_2_REMEDIATION.md) for remaining deployment and `main`-branch alert closure gates.
* **ASGI Server**: Daphne 4.x (HTTP + WebSockets, single worker while `REDIS_CHANNEL_LAYER_ENABLED=False`)
* **Authoritative Database**: PostgreSQL 15+ hosted on Supabase Cloud Mumbai (`DATABASE_URL`, Row-Level Security enabled on outbox & Meet Governance tables)
* **File Storage**: Two-bucket Supabase Object Storage: private workspace bucket `aetherspace-private` (`20 MB` cap, short-lived signed URLs, `PendingStorageDeletion` outbox) + public branding bucket `'Aether Space 1'` (`SUPABASE_STORAGE_BUCKET`, logos & avatars)
* **Cache & Throttling**: Upstash Redis (`AWS Singapore`, TLS `rediss://`, `REDIS_CACHE_ENABLED=True`, `500k` cmds/mo free quota) for auth rate-limits and debounced presence; `InMemoryChannelLayer` retained initially
* **Email Delivery**: Brevo SMTP (`smtp-relay.brevo.com:587`) with `72h` signed Calendar/Meet RSVP tokens (`CleanConsoleEmailBackend` local fallback)
* **Real-Time Conferencing**: Hybrid WebRTC via Jitsi Meet External API (`meet.jit.si` demo fallback / `8x8.vc` JaaS with RS256 JWT + `31-day` governance restrictions)
* **Frontend Architecture**: Django Server-Side Templates + Tailwind CSS + Alpine.js + Orbit 3D auth/about visuals
* **Documentation Architecture**: Standalone **17-guide** Public User KB (`docs_public/*.md` -> `/docs/`) + Standalone Internal Engineering Docs (`docs/**/*.md` -> `/internal-docs/`, gated by per-user `can_access_internal_docs`) with strict Mermaid rendering, collapsible `<details markdown="1">` technical sections, and Bleach XSS sanitization
* **Identity Model**: Custom `accounts.User` with UUID primary keys and 5-digit Contributor IDs (`#####C`)
* **Staging Gate**: `ModuleStatus` currently holds `AVAILABLE`; live multi-user `CALL-CC` / `M3.7` / `DEP-GATE` / `EML-01`–`04` end-to-end verification and `DEP-GATE` pre-launch check remain pending staging deployment.

---

## Getting Started Fast

1. **New Developers**: Read [08_LOCAL_DEVELOPMENT_SETUP.md](08_LOCAL_DEVELOPMENT_SETUP.md) to launch the project locally.
2. **Architecture Review**: Read [02_SYSTEM_ARCHITECTURE.md](02_SYSTEM_ARCHITECTURE.md) and [decisions/ARCHITECTURE_DECISIONS.md](decisions/ARCHITECTURE_DECISIONS.md).
3. **Database & Models**: Read [03_DATABASE_SCHEMA.md](03_DATABASE_SCHEMA.md).
4. **Security & Permissions**: Read [04_AUTHENTICATION_AND_RBAC.md](04_AUTHENTICATION_AND_RBAC.md).
5. **Testing & QA**: Read [10_TESTING_AND_QA.md](10_TESTING_AND_QA.md).
6. **Release Policy & Launch Runbook**: Read [decisions/RELEASE_AND_VERIFICATION_POLICY.md](decisions/RELEASE_AND_VERIFICATION_POLICY.md) and [17_STAGING_AND_LAUNCH_RUNBOOK.md](17_STAGING_AND_LAUNCH_RUNBOOK.md).

<details markdown="1">
<summary>Technical Reference: Public Knowledge Base Slug Index & Legacy Aliases</summary>

* Public guides `01`–`17` in `docs_public/` resolve under `/docs/<slug>/` (including `17-integrations-and-self-hosting.md` and `15-troubleshooting.md`).
* Legacy public slugs redirect permanently (`301`) via `PUBLIC_DOC_SLUG_ALIASES` (`tasks-sprints-and-reviews`, `bug-tracking`, `chat-calendar-and-files`, `meet-hub`, `shortcuts-and-faq`).
* Historical `05-09-2026` drafts and pre-streamline README logs live safely under `docs/archive/`.

</details>
