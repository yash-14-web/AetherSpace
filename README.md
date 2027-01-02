<div align="center">

  <img src="static/images/logo.png" alt="AetherSpace logo" width="88" />

  <h1>AetherSpace</h1>

  <strong>One workspace. Every conversation, task, and milestone.</strong>

  <p>A lightweight collaboration and agile project management platform built for teams of 5–15 people.</p>

  <a href="https://github.com/yash-14-web/AetherSpace"><img alt="Repository" src="https://img.shields.io/badge/GitHub-AetherSpace-181717?logo=github"></a>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/License-MIT-38a169"></a>
  <img alt="Stack: Django" src="https://img.shields.io/badge/Backend-Django-092e20?logo=django">
  <img alt="Database: PostgreSQL" src="https://img.shields.io/badge/Database-PostgreSQL-4169e1?logo=postgresql&logoColor=white">
  <img alt="Real-time: WebSockets" src="https://img.shields.io/badge/Real--time-WebSockets-2563eb">

  <p>
    <a href="#what-you-can-do">Explore features</a> ·
    <a href="#product-demo">Product demo</a> ·
    <a href="#getting-started">Get started</a> ·
    <a href="#documentation">Documentation</a>
  </p>

</div>

---

## Built for the way small teams work

Managing projects shouldn't mean losing context between multiple tools. AetherSpace brings work planning, bug tracking, communication, meetings, files and progress visibility into a single role-aware environment.

From creating a task to discussing a bug, reviewing code, sharing a file or checking team progress, the goal is a connected workflow with clear ownership and a consistent experience.

| Plan and deliver | Connect and collaborate | Stay in control |
| :--- | :--- | :--- |
| Organize tasks, backlogs and sprints. Track bugs and code reviews. | Keep discussions, meetings, calendar events and attachments connected to team work. | Use workspace permissions, dashboards, activity history and administration to make progress visible. |

## Product demo

<div align="center">

<a href="https://github.com/yash-14-web/AetherSpace/releases/download/product-demo-v2/AetherSpace_Official_Product_Launch_V2_Web_1080p.mp4" title="Download AetherSpace — Official Product Showcase (1080p MP4, 02:40)">
  <img src="static/images/product-launch-v2-poster.jpg" alt="Download the AetherSpace product showcase — 1080p MP4, 02:40" width="840" />
</a>

<p>
  <a href="https://github.com/yash-14-web/AetherSpace/releases/download/product-demo-v2/AetherSpace_Official_Product_Launch_V2_Web_1080p.mp4"><strong>Download the showcase (1080p MP4, 40.9 MiB)</strong></a>
  · <a href="https://github.com/yash-14-web/AetherSpace/releases/tag/product-demo-v2">GitHub pre-release</a>
</p>

<p><em><strong>AetherSpace Official Product Launch V2 (02:40)</strong> — Full walkthrough covering workspaces, Task Hub, Bug Hub, independent Code Reviews, Team Chat, Meet Hub (simulated preview), Calendar, Files, Time Tracking, and governance.</em></p>

<sub>For in-page playback, use <strong>Watch Product Demo</strong> on a configured landing page. See the <a href="docs/09_DEPLOYMENT_RENDER_AND_SUPABASE.md#product-demo-video">video setup guide</a>.</sub>

</div>

## What you can do

| Module | Highlights |
| --- | --- |
| **Workspaces & team management** | Organize multiple workspaces, manage members and assign role-based access. |
| **Dashboards** | Track work and team activity across the Master, Workspace and Admin dashboards. |
| **Task Hub** | Create and assign tasks, organize sprints/backlogs, track subtasks, comments, attachments and activity. |
| **Bug Hub** | Report and triage defects, prioritize issues, assign ownership and track resolution. |
| **Code reviews** | Track review requests, reviewers, PR references and review progress. |
| **Team Chat & DMs** | Discuss work in channels or direct messages, share attachments and maintain collaboration context. |
| **Meet Hub** | Organize meetings and 1:1 calls through the integrated conferencing workflow. |
| **Calendar** | Schedule events and milestones and manage attendance through the integrated RSVP flow. |
| **Files & attachments** | Share and organize workspace files, versions and attachments with controlled access. |
| **Time tracking** | Record work sessions and time spent on project activities. |
| **Notifications** | Stay informed about relevant updates and team activity. |
| **People & profile** | Discover teammates, manage profile details and view presence information. |
| **Administration & settings** | Manage platform controls, application settings, workspace governance and user preferences. |

AetherSpace also includes consistent light and dark themes, responsive layouts, centralized markdown and mentions, and role-aware navigation. Feature availability depends on configuration, permissions and release gates.

## Under the hood

| Layer | Technology |
| --- | --- |
| Application | Python 3.12 / 3.13 · Django 5.2 LTS (`requirements.txt` updated to `>=5.2.20,<6.0.0`) · custom `accounts.User` |
| User interface | Django templates · HTML5 · Tailwind CSS 3 · Alpine.js 3 · `CHAT-UI-01` V2 shell · Orbit 3D auth and About scenes |
| Relational data | Supabase PostgreSQL 15+ in Mumbai · `DATABASE_URL` with `sslmode=require` · `CONN_MAX_AGE=0` · RLS on outbox, governance and support tables |
| File storage | Supabase Storage · private `aetherspace-private` for uploads up to 20 MB · public `Aether Space 1` for branding and avatars |
| Real-time communication | Django Channels 4 · WebSockets · one Daphne ASGI worker with `InMemoryChannelLayer` while `REDIS_CHANNEL_LAYER_ENABLED=False` |
| Cache and throttling | Upstash Redis in AWS Singapore over `rediss://` · atomic authentication cooldowns with `caches['local']` outage fallback · 60-second presence debounce |
| Meetings | Jitsi Meet External API · `meet.jit.si` demo fallback or 8x8 JaaS on `8x8.vc` with RS256 JWTs and 31-day governance restrictions |
| Transactional email | Brevo SMTP · signed Calendar and Meet RSVP links valid for 72 hours |
| Deployment | Render web service in Singapore · Free or Starter |
| Development & version control | Git · GitHub |

AetherSpace uses a modular Django application, server-side access checks and shared services. Supabase Storage holds the files. PostgreSQL holds their metadata.

The [staging runbook](docs/17_STAGING_AND_LAUNCH_RUNBOOK.md) records the free-tier budgets used for planning, including 300 Brevo emails per day and 25 JaaS monthly active users. Verify allowances before deployment.

For the complete architecture, see the [system architecture](docs/02_SYSTEM_ARCHITECTURE.md) and [architecture decisions](docs/decisions/ARCHITECTURE_DECISIONS.md).

## Getting started

> **Dependency status** — On `staging/meet-hub-test`, [requirements](requirements.txt) has been updated to `Django>=5.2.20,<6.0.0` with `STORAGES` configured for WhiteNoise ([remediation record](docs/proposals/DJANGO_5_2_REMEDIATION.md)). An isolated verification environment ran Django `5.2.20` on Python `3.13.2`; the default-branch (`main`) Dependabot alerts (#4–#9) remain open until approved merge, deployment, and GitHub rescan.

### Prerequisites

- Python 3.12 or 3.13 (supported by [Django 5.2 LTS](https://docs.djangoproject.com/en/5.2/faq/install/#what-python-version-can-i-use-with-django)). Create an isolated virtual environment before installing dependencies.
- Git
- An owner-approved development Supabase environment and service configuration
- Node.js if rebuilding frontend assets or preparing browser tests

Clone the repository and select the owner-approved development branch. The current integration branch is `staging/meet-hub-test`.

```bash
git clone https://github.com/yash-14-web/AetherSpace.git
cd AetherSpace
git fetch origin
git switch staging/meet-hub-test
python -m venv .venv
```

Activate the virtual environment (`.\.venv\Scripts\Activate.ps1` in Windows PowerShell or `source .venv/bin/activate` on macOS/Linux). Install the declared dependencies in that environment.

```bash
python -m pip install -r requirements.txt
```

If `.env` does not exist, create it from `.env.example` and configure your approved development services using the [environment variable reference](docs/13_ENVIRONMENT_VARIABLES.md). Keep real secrets out of Git. Follow the [local setup guide](docs/08_LOCAL_DEVELOPMENT_SETUP.md) to prepare the database, account and static assets. Obtain explicit owner approval before generating or applying migrations.

```bash
python manage.py check
daphne -b 127.0.0.1 -p 8000 aetherspace.asgi:application
```

Open **http://127.0.0.1:8000/**.

> For deployment and multi-user verification, follow the [staging and launch runbook](docs/17_STAGING_AND_LAUNCH_RUNBOOK.md) and the owner approval process.

## Documentation

The documentation is the source of truth for development, configuration and verification. Start with the [documentation index](docs/00_DOCUMENTATION_INDEX.md). Developers and AI agents must follow [AGENTS.md](AGENTS.md), the [mandatory development rules](#mandatory-development-rules) below and the engineering documentation under `docs/`.

| Resource | Purpose |
| --- | --- |
| [Product overview](docs/01_PRODUCT_OVERVIEW.md) | Product scope and capability status |
| [Module specifications](docs/05_MODULES/00_MODULE_INDEX.md) | Detailed behavior, workflows and technical contracts |
| [UI/UX design system](docs/01_UI_UX_DESIGN_SYSTEM.md) | Layout, themes and accessible interactions |
| [System architecture](docs/02_SYSTEM_ARCHITECTURE.md) · [Architecture decisions](docs/decisions/ARCHITECTURE_DECISIONS.md) | Application boundaries and accepted decisions |
| [Database schema](docs/03_DATABASE_SCHEMA.md) · [Authentication and RBAC](docs/04_AUTHENTICATION_AND_RBAC.md) | Data model, roles and access checks |
| [API and WebSockets](docs/06_API_AND_WEBSOCKETS.md) · [Error handling](docs/08_ERROR_HANDLERS.md) | HTTP and real-time interfaces |
| [Testing and QA](docs/10_TESTING_AND_QA.md) · [Troubleshooting](docs/11_TROUBLESHOOTING.md) | Regression checks and recovery |
| [Cloud service guides](docs/guides/) · [Supabase setup](docs/guides/01_SUPABASE_POSTGRES_AND_STORAGE.md) | Supabase, Render, Upstash, Brevo and JaaS |
| [Local development](docs/08_LOCAL_DEVELOPMENT_SETUP.md) | Setup requirements and local troubleshooting |
| [Security and privacy](docs/07_SECURITY_AND_PRIVACY.md) | Security design and engineering controls |
| [Deployment guide](docs/09_DEPLOYMENT_RENDER_AND_SUPABASE.md) | Cloud deployment configuration |
| [Release and verification policy](docs/decisions/RELEASE_AND_VERIFICATION_POLICY.md) | Acceptance and feature gating rules |

In a running application, the [17 public guides](docs_public/) are served at `/docs/`, with engineering documentation at the permission-gated `/internal-docs/`. Privacy and terms are available through `/privacy/` and `/terms/`.

## Development status

The [Development Tracker](docs/16_DEVELOPMENT_AND_ENHANCEMENT_TRACKER.md), [active MCPT](docs/CHAT_TRANSFER/MCPT_1_26-10-2026.md) and [consolidated handover](docs/CHAT_TRANSFER/MCPT_DEVELOPMENT_HANDOVER_15-12-2026.md) record work and verification by date.

- The owner approved the documentation remediation (`ASP-PROP-DOC-001`, `DOC-R01`–`DOC-R04`) and legal-page synchronization (`DOC-AUD-17` / `LEGAL-01`). Live verification remains part of the launch checklist.
- All eight runtime modules were recorded as `AVAILABLE` for staging evaluation. The owner still needs to verify concurrent calls and media (`CALL-CC-01`–`07`), cross-user presence (`M3.7`), live email and RSVPs (`EML-01`–`04`), quota concurrency (`M1.5`), and the other [staging checks](docs/17_STAGING_AND_LAUNCH_RUNBOOK.md). Launch requires explicit `DEP-GATE` sign-off. JaaS webhooks (`GOV-04`) remain deferred.
- The [release history](docs/12_RELEASE_HISTORY_AND_PHASES.md), [original Phase 0–20 README logs](docs/archive/README_PHASE_HISTORY_ARCHIVE.md) and [archive](docs/archive/) preserve troubleshooting records, UI inventories and owner verification queues.

## Contributing

We welcome helpful feedback and carefully scoped contributions. Start with these guides.

- [Contributing guidelines](CONTRIBUTING.md) — development workflow, pull requests and quality expectations
- [Security policy](SECURITY.md) — private vulnerability reporting and secure engineering
- [Agent and developer instructions](AGENTS.md) — mandatory project rules

### Mandatory development rules

These rules apply to all developers and AI agents without exception. Follow the [architecture decisions](docs/decisions/ARCHITECTURE_DECISIONS.md) and [release and verification policy](docs/decisions/RELEASE_AND_VERIFICATION_POLICY.md).

#### Architecture, stack and environments

1. **Consult Documentation First:** Read every file in `docs/` before implementing a major module. Consult the corresponding `docs/05_MODULES/` specification for any module change. Update that specification, this README, the tracker and the active MCPT records together.
2. **Preserve Stack:** Keep Django templates + Tailwind CSS + Alpine.js (do not introduce React/Vue unless explicitly instructed).
3. **Supabase Is Authoritative:** Never silently substitute SQLite, local PostgreSQL, or in-memory databases for the real development/production database. Keep `.env` untracked, commit zero secrets, and never expose `SUPABASE_SECRET_KEY` to browser JS.
4. **Private Storage Boundaries:** Never store binary uploads in PostgreSQL; route private assets through `aetherspace-private` with short-lived signed URLs and transactional outbox tracking (`PendingStorageDeletion`, `M3.1`/`M1.5`).
5. **Protected Files Governance:** Do not modify protected shared files (such as `templates/base.html`, `static/js/aether_markdown.js`, `templates/components/universal_hover_card.html`, legal copy in `templates/core/privacy.html` & `terms.html`) without explicit owner approval. Check the [protected file list and approval gates](docs/CHAT_TRANSFER/MCPT_DEVELOPMENT_HANDOVER_15-12-2026.md) and inspect every page using a shared component before editing it.

#### Owner approval and verification

* **No Autonomous Account/Cloud/Browser Mutations:** Never log into Supabase, Render, GitHub, Brevo, or 8x8 autonomously, enter credentials/OTPs, push/commit without instruction, or claim UI verification without owner review (only use permitted repo tools per active instructions).
* **Owner Cloud Verification Checklist:** The owner verifies Supabase buckets/RLS/project activity, GitHub commits/branches, `.env` exclusion, Render env vars/logs, and multi-user hardware media calls.
* **Testing Policy:** Maintain unit/security regression suites (`manage.py test`) and Playwright specs (`tests/e2e/`) with explicit verification reporting; never claim staging-pending multi-user features are production-verified.

#### Security, RBAC and design

* **Server-Side Isolation:** Enforce `@workspace_member_required`, CSRF protection on state-changing `POST`s, `check_user_meet_access()`, `check_meetings_maintenance()`, `ModuleMaintenanceMiddleware`, and centralized model/form validation — never rely on hidden UI controls.
* **M1.5 Quota Authority:** Only **Platform Administrators** modify `max_seats` and `storage_quota_mb`; Workspace Admins have read-only quota views.
* **Standardized IDs:** Contributor ID `#####C`, Task `######`, Bug `B-######`, Code Review `CR-######`, Support `SUP-####`, Meet `meet-xxxx-xxxx` — all generated with collision protection.
* **Theme & Shell (`CHAT-UI-01` V2):** Preserve **Obsidian Dark** (`#09090b` / `#18181b` / `#2563eb`) and **Clean Light** (`#f8fafc` / `#ffffff` / `#e2e8f0`) across every page, full-width top bar above unified sidebar with single official logo, vertically stacked sections, empty/loading/error (`400`/`401`/`403`/`404`/`408`/`429`/`500`/`503`) states, and accessible mobile layouts.

#### Development and verification commands

Run checks only in an approved environment. Automated suites and browser verification require explicit owner authorization. Record failures, skipped checks and pending manual gates. Follow the [release and verification policy](docs/decisions/RELEASE_AND_VERIFICATION_POLICY.md) and the [contribution workflow](CONTRIBUTING.md).

```powershell
# Django health & deploy configuration check
python manage.py check
python manage.py check --deploy

# Migration consistency check
python manage.py makemigrations --check --dry-run
python manage.py showmigrations

# Automated Django test suite & Playwright E2E
python manage.py test
npx playwright test

# ASGI local runtime (required for WebSockets & real-time Chat/Calls)
daphne -b 127.0.0.1 -p 8000 aetherspace.asgi:application
```

#### Definition of done and README maintenance

Every feature change must deliver schema/migration (if approved), URLs, views/services, forms/validation, server-side RBAC, templates (Light + Dark + mobile + empty/loading/error states), N+1 prevention (`select_related`/`prefetch_related`), test coverage, zero committed secrets, and synchronized updates across `docs/`, `docs/16_DEVELOPMENT_AND_ENHANCEMENT_TRACKER.md`, active MCPT documents, and this `README.md`.

### Production Milestones & Security Status (`30 Dec 2026`)

Target-scoped access-request deduplication (`452c849`) includes the exact trimmed `target_resource_id` alongside requester, workspace/global scope, action and pending status. Different targets are allowed within the unchanged per-user limits; repeated targets return `409`, overlong targets return `400`, and evidence storage is deferred until duplicate/rate checks pass.

- 🟩 **MERGED (PR #7 → `main` `51bdf2f`, incl. `43dede6`):** Email system overhaul, Brevo monitoring, consolidated digest engine & RLS schema, batched per-recipient auth (`509` items / `51` queries on PG 17), Brevo cooldown/lock/redirect backoff, fail-safe console/incomplete-SMTP digest guard, and optional Supabase API role revocations.
- 🟩 **MERGED (PR #8 → `main` `6f02db6`, incl. `5c3717f`):** Fail-closed SMTP test guard (`notifications/email_backend.py`, `aetherspace/test_runner.py`, `aetherspace/settings.py`) and strict UUID-validated `--recipient-id` digest safeguard (`send_email_digests` / `process_due_digests()` / `recover_stale_claims()`). Verified `104/104` `notifications` tests PASS and production `--recipient-id` smoke test PASS (`1` email delivered, `3` items sent, `0` failures, `0` others affected).
- 🟢 **COMPLETED & ACTIVATED (`MAIL-DIG-04` / Phase 1D — [PR #9](https://github.com/yash-14-web/AetherSpace/pull/9) merged `f27187f`):** Automatic dry-runs passed; `EMAIL_DIGEST_ENABLED=True` is active in both GitHub and Render. Scheduled **Email Digest Dispatch** [run #4](https://github.com/yash-14-web/AetherSpace/actions/runs/52565890013) succeeded at **10:09 PM IST (`2026-12-29T16:39:44Z`)** in live scheduled mode (`recipients=0 digests_sent=0 items_sent=0 items_failed=0 backend_unavailable=False`). Automatic delivery with eligible notifications remains under live monitoring.
- 🟩 **MERGED & DEPLOYED (`PROD-CHAT-SEC-01` — [PR #10](https://github.com/yash-14-web/AetherSpace/pull/10) `35c2fd5` + [PR #11](https://github.com/yash-14-web/AetherSpace/pull/11) final head `f223a86`, merge `9abbb61`):** Shipped `F1`–`F2`, `H1`–`H3` (prod security headers `10/10` PASS, `AUTH-05`/`06` PASS, password reset & Meet Hub checks PASS), Request Access modal `formEl.action` DOM shadowing fix, zero-migration **`H4`** private `aetherspace-private` evidence lifecycle (raster-only `PNG/JPG/WEBP/GIF` `<= 5 MB`, `require_cloud_confirmation` orphan & ambiguous-upload cleanup, `60s` signed URLs, RBAC requester/Platform Admin only, normalized `/media/` private-prefix blocker), and `chat/services.py` SVG `validate_svg_bytes`. **Owner QA:** local `7/7` PASS; production direct `/media/evidence/` & repeated-slash bypass returned `403`; production evidence upload/download & duplicate request rejection verified. See [`docs/07_SECURITY_AND_PRIVACY.md`](docs/07_SECURITY_AND_PRIVACY.md#6-final-prod-chat-sec-01-remediation--h4-evidence-upload-security-29-dec-2026).
- 🟢 **COMPLETED (`MEET-PREJOIN-01` — PR #13 pending merge):** Shared pre-join privacy screen (`templates/meetings/meeting_prejoin.html`) for scheduled and instant Meet Hub meetings — camera & mic OFF by default, race-safe preview stream cleanup, server-side admission enforced across room `POST`, WebSocket, and heartbeat, `is_audio_only` enforcement, failed-JaaS fail-closed `503` (zero false attendance), direct Chat Hub calls unchanged, corrected `"Encrypted in transit (WebRTC/TLS)"` copy, schedulable meeting types filtered from `INSTANT`/`CHAT_CALL`, local-timezone `today_meetings`, deprecated `browsing-topics` removed from `Permissions-Policy`, and owner manual QA passed.
- 🟢 **COMPLETED (`MEET-RSVP-02` — PR #13 pending merge):** Full **Accept / Maybe / Decline** bidirectional RSVP sync across Meet Hub, Calendar, and signed email links (fixing `meeting.calendar_events` reverse lookup and `TENTATIVE` preservation), zero-migration `MeetingInvite.status_label` + summary counts, immediate organizer email (`EmailEventType.MEETING_UPDATED`, `meeting_rsvp.html`/`.txt`, `meeting_detail` CTA) and matching in-app notification via centralized row-locked `apply_meeting_or_event_rsvp()` (`select_for_update()`). Owner manual QA passed and **isolated PostgreSQL 17.12 concurrency gate passed** (`Wave 1` Barrier=2 & `Wave 2` Barrier=3: `1` email / `1` notification per transition, `0` deadlocks, `0` HTTP 500s, `0` auto-joins).
- 🟩 **MERGED (`PROD-PERF-01`, F4–F7 — [PR #14](https://github.com/yash-14-web/AetherSpace/pull/14) merged `204cb1c`):** Constant O(1) SQL query scaling across `team_page` (`508→16`, `-96.9%`), `task_board` (`251→15`, `-94.0%`), `timesheet` (`222→30`, `-86.5%`), `admin_dashboard` (`52→26`, `-50.0%`), and `bug_list` (`33→17`, `-48.5%`) — `1,066→104` total queries (`929→1` dup), verified on isolated PG17.12, `tests.test_prod_perf_01` (`2/2` PASS), and `355/355` app regression tests PASS.
- 🟩 **MERGED (`PROD-ACCESS-01` — [PR #15](https://github.com/yash-14-web/AetherSpace/pull/15) merged `80c3efc`):** Fixed PostgreSQL `NotSupportedError: FOR UPDATE cannot be applied to the nullable side of an outer join` in `admin_panel/views.py:decide_workspace_request()` via `select_for_update(of=('self',))` on `GlobalAccessRequest` (nullable `workspace` FK) and `WorkspaceAccessRequest`, preserving transaction atomicity, seat-limit rollback, self-approval/rejection prevention, replay guards, audit logs, and mocked SMTP emails. Verified on isolated **PostgreSQL 17.12** (reproduced failure + all 9 scenarios + concurrent `Barrier(2)` double-approval race PASS), `ProdAccess01RowLockRegressionTests` (`2/2` SQLite & `2/2` PG17), `85/85` `admin_panel.tests` PASS, `check --deploy` & `makemigrations` clean, and **owner manual QA: PASS**.
- 🟢 **QA PASSED (`PROD-UI-01`, branch `hotfix/prod-ui-01`, [PR #16](https://github.com/yash-14-web/AetherSpace/pull/16)):** Fixed async `fetchData()` race conditions (`AbortController` + `activeRequestId` + `pendingTarget`/`document.contains()`), stale profile flashes, timer resets, and capture-phase `scroll` / outside-click / `Escape` / `blur` / `visibilitychange` / viewport `mouseleave` dismissal across `universal_hover_card.html` & `people_hover_card.html`. Verified **`tests/js/test_universal_hover_card.js` (`6/6` PASS)**, `5/5` module renders HTTP `200`, `check --deploy` & `makemigrations` clean, and **owner manual QA: PASS**.
- 🟡 **IN PROGRESS (`SEO-SITEMAP-01` — external review):** Render Free sleep-related crawler restriction identified; `robots.txt` recrawl submitted on **2 January 2027**, awaiting Google verification (previous sitemap submitted 29 Dec 2026 with `23` discovered pages). No SEO code changes in `PROD-ACCESS-01`.
- 🟠 **PENDING:** Legacy pre-H4 evidence migration approval; remaining `PROD-PERF-01` items (`F1`–`F3` pooling/region/polling outside Phase 1 scope).
- 🟣 **PENDING / DEFERRED:** `UI-RESP-01` (broad mobile responsiveness polish deferred to a future release — desktop-first v1.0), `19` open medium CodeQL `py/stack-trace-exposure` alerts, legacy pre-H4 evidence migration approval, pre-existing channel avatar `public_url` assignment bug (`chat/services.py:1114`), and Workspace Activity email event producers.

## Maintainer & contributors

**Yaswanth Munagoti** · Project owner and maintainer

Thank you to everyone who helps improve AetherSpace through development, review, testing and feedback.

[View repository contributors](https://github.com/yash-14-web/AetherSpace/graphs/contributors) · [Report an issue](https://github.com/yash-14-web/AetherSpace/issues)

## License

AetherSpace is distributed under the [MIT License](LICENSE).

---

<div align="center">

**AetherSpace — bring your team, work, and ideas together.**

</div>
