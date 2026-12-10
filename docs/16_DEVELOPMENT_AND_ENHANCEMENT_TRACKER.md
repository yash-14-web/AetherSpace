# 16. AetherSpace Development & Enhancement Tracker

**Purpose:** Single source of truth for completing all remaining fixes from [`Complete_Audit.md`](../Complete_Audit.md) and feature enhancements one milestone at a time, designed so **2 developers** can collaborate cleanly without merge conflicts.

**Last Updated:** 2026-12-10  
**Current Branch Baseline:** `staging/meet-hub-test` (Phase 0 Checkpoint Reconciled)

---

## 1. Two-Developer Workflow & Onboarding Guide

### Team Lanes (Parallel Without Conflicts)
Split work cleanly across non-overlapping files whenever both developers work simultaneously:

| Track | Focus Area | Primary Apps & Files |
|---|---|---|
| **Track A (Platform, Auth, Workspaces & Infra)** | Security config, RBAC, Admin Panel, Chat storage, ASGI/WebSockets, Context performance, Deploy/Deps | `aetherspace/`, `accounts/`, `admin_panel/`, `workspaces/`, `notifications/`, `user_settings/`, `core/`, `requirements.txt`, `render.yaml`, `.env.example` |
| **Track B (Product Modules & UI/UX)** | Tasks, Code Reviews, Bugs, Calendar, Files, Profiles, Time Tracking, Frontend CSS/Templates | `tasks/`, `bugs/`, `calendars/`, `files/`, `timetracking/`, `templates/tasks/`, `templates/bugs/`, `templates/profile/`, `templates/calendars/`, `templates/files/`, `static/` |

> **Shared File Rule:** Never edit `aetherspace/settings.py`, `aetherspace/urls.py`, `templates/base.html`, `templates/components/sidebar.html`, or `static/css/dist/styles.css` in two open branches at once. Coordinate first or merge Track A before Track B pulls.

### Git Branching Rules
1. Create one short branch per ticket or sub-milestone:
   * `fix/m1-security-hardening`
   * `fix/m1-broken-routes`
   * `feat/m3-calendar-rsvp`
2. Never commit directly to `main` (or push broken migrations).
3. Before opening a PR/merging, pull the latest shared branch, run `npm.cmd run build:css` (if templates changed), run `python manage.py check`, run relevant tests, and check off your ticket `[x]` in this tracker.

### New Teammate Day-1 Onboarding Checklist
- [ ] Read [`docs/08_LOCAL_DEVELOPMENT_SETUP.md`](08_LOCAL_DEVELOPMENT_SETUP.md), [`AGENTS.md`](../AGENTS.md), and [`docs/04_AUTHENTICATION_AND_RBAC.md`](04_AUTHENTICATION_AND_RBAC.md).
- [ ] Set up local `.env` (never commit `.env` or real keys) and verify `python manage.py check` passes.
- [ ] Verify existing baseline tests pass (`python manage.py test accounts notifications meetings`).
- [ ] Pick the next `READY` item in **Track A** or **Track B** below, mark it `IN PROGRESS` with your name & branch, and keep changes scoped to that ticket.

### Ticket Status Key
* `[x]` **DONE** — Implemented, tested, and verified
* `[~]` **IN PROGRESS** — Assigned and actively being worked on
* `[ ]` **TODO** — Queued for implementation
* `[?]` **NEEDS REVIEW** — Check if partial working-tree changes already cover this

---

## 2. Progress Snapshot (Reconciled Phase 0 Baseline — 2026-12-10)

* **Total Unique Work Items:** **52** (`Implemented`: **13**, `In Progress`: **3**, `Not Started`: **36**, `Blocked`: **0**)
* **Implementation Completion:** **25.0%** (`13 / 52`, partial work tracked separately)
* **Unresolved P0 Reconciled Count:** **5 open P0 implementation blockers** (`M1.1`, `M1.2`, `M1.7`, `MIG-011`, `DEP-BKT`) + `M6.3` live multi-user QA gate (`7` total P0 items across register: `2` implemented [`M0.4`, `M1.8`], `5` pending implementation)
* **Owner Decisions Recorded (Dec 10, 2026):**
  1. Meet Hub launch requires successful **multi-party manual verification** (`M0.5` / `DEP-GATE`).
  2. **Preserve** existing verified **one-to-one DM calling** functionality.
  3. **No post-launch deferrals** are approved yet.
  4. Render **heartbeat optimization** (`DEP-HB`) must preserve essential presence and incoming call functionality while allowing natural sleep when idle.
* **Infrastructure & Migration Baseline Notes:**
  - Pending un-generated migration: `tasks/migrations/0011_alter_taskcomment_system_event_type.py` (`choices`-only `TASK_ASSIGNED` sync — deferred to Phase 1 authorization).
  - Live Supabase Storage bucket mismatch verified: `'Aether Space 1'` (`200 OK`, holds active objects) vs `'aetherspace-storage'` (`200 OK`, empty, configured in `render.yaml`).

| Milestone / Track | Scope | Implemented | In Progress | Not Started | Total |
|---|---|---:|---:|---:|---:|
| **M0 — Foundation & Feature Upgrades** | Dashboards, Comments, CR Phase 3, Email Hardening, Meet Hub, 3D Landing | 6 | 0 | 0 | 6 |
| **Post-Dec-5 — Public, Support & Docs** | `/privacy/`, `/terms/`, `/contact/`, Native Support + Workspace Routing, Hybrid Docs (`/docs/` & `/internal-docs/`) | 4 | 0 | 0 | 4 |
| **M1 — Critical Security & Crash Hotfixes** | Secret key, `direct_add_member` lock, Admin demote, SVG XSS, `openpyxl`, `/test/*`, Profile links (`M1.8` done) | 1 | 1 | 8 | 10 |
| **M2 + MIG-011 — Workflows, Files & DB Sync** | Quick-create membership, CR advancement/gates, File version checks, ID retries, Bug blob cleanup, `tasks.0011` | 0 | 0 | 7 | 7 |
| **M3 — Cross-Module & Real-Time Security** | Chat → Supabase Storage, ASGI `AllowedHostsOriginValidator`, Master Dashboard gate, Calendar RSVP, Chat edit/delete | 0 | 0 | 6 | 6 |
| **M4 — Performance & Query Optimization** | Context processor caching, SQL aggregation replacing N+1 loops | 0 | 0 | 2 | 2 |
| **M5 — UI/UX Polish & Cleanup** | Webhooks stub cleanup, app skip link (`M5.2` partial), Bug/Timesheet states, `input.css` dedup (`M5.4` partial) | 0 | 2 | 2 | 4 |
| **M6 — Docs Sync & Pre-Launch QA** | Schema sync (`M6.1`), Hybrid Docs & `.env.example` (`M6.2`), Live staging & multi-party Meet Hub QA (`M6.3`) | 2 | 0 | 1 | 3 |
| **LND / Deploy Reconciliation** | `?v={% now 'U' %}` cache fix, Three.js SRI, Heartbeat/WS wake-up recovery, Bucket sync, Media/SEO, Mobile QA (`LND-18`) | 0 | 0 | 10 | 10 |
| **RECONCILED TOTAL** | **All Unique Work Items** | **13** | **3** | **36** | **52** |

---

## 3. Milestone Tracker (Complete Sequentially)

### Milestone 0: Completed Recent Work
- [x] **M0.1** Code Reviews Phase 3 — Review decision endpoint, task activity audit, and notifications (`tasks/`)
- [x] **M0.2** Task Detail Comments Tab — Live `@mention` autocomplete, threaded replies, reactions, layout gap fix (`tasks/`, `templates/tasks/task_detail.html`)
- [x] **M0.3** Master Dashboard & Workspace Dashboard — Executive KPIs, Cross-Workspace Workload bar chart, Stream Ratio donut, 7-Week Throughput chart, Contributor Activity breakdown bar chart, sidebar sync (`workspaces/`, `templates/workspaces/`)
- [x] **M0.4** Email Delivery Hardening — Fixed 404 task/bug links, wired signup verification & admin resend invitation emails, 24h `PASSWORD_RESET_TIMEOUT`, email-bound verification token hash, gated dev links behind `DEBUG` (`accounts/`, `notifications/`, `admin_panel/`, `render.yaml`) — *Clears `FINDING-ACC-VIEW-01/02`, `FINDING-TPL-FORGOT-01`, `FINDING-TPL-VERIFY-01`*
- [x] **M0.5** Meet Hub Audit Remediation — Fixed Cancel 500 crash, wired room WebSocket, added Join with Code/Link (Hub bar, sidebar, global/cross-workspace links), excluded Chat/1-on-1 calls from Meet Hub & Dashboards, added History `My Chat Calls` scope, RSVP, Re-open, Edit/Reschedule, Camera/Mic mute propagation (`meetings/`, `workspaces/views.py`) — *Clears `FINDING-06`, `FINDING-07`*
- [x] **M0.6** Next-Generation 3D Landing Page — Full-viewport Three.js 3D WebGL spatial canvas, layered 3D hero perspective switcher, interactive 8-module Workspace Ecosystem, live Kanban/Bug/PR/Comms/Time-Tracking showcases, 6-stage morphing Engineering Lifecycle, interactive About section, and live Django auth/about bindings (`templates/core/landing.html`, `static/css/landing.css`, `static/js/landing.js`, `static/images/landing/`, `core/tests.py`)

---

### Milestone 1: Critical Security & Instant Crash Hotfixes (Priority 1)
*Target: Clear all immediate launch blockers before staging/teammate feature work.*

| ID | Task & Audit Ref | Track | Files Affected | Owner | Status |
|---|---|---|---|---|---|
| **M1.1** | Fail fast if `DJANGO_SECRET_KEY` missing in production (`FINDING-SET-01`) | Track A | `aetherspace/settings.py` | Unassigned | `[ ]` |
| **M1.2** | Block Workspace Managers from adding/promoting `ADMIN` in `direct_add_member` & UI (`WS-SEC-004`, `WS-SEC-011`) | Track A | `workspaces/views.py`, `templates/workspaces/team.html` | Unassigned | `[ ]` |
| **M1.3** | Revoke `is_staff` / `is_superuser` when demoting an Admin role (`FINDING-ACC-MOD-01`) + check >150 char username overflow (`FINDING-ACC-MOD-02`) | Track A | `accounts/models.py` | Unassigned | `[ ]` |
| **M1.4** | Strip SVG event handlers (`onload`, `onerror`) & external script tags (`WS-SEC-008`) | Track A | `workspaces/services.py` | Unassigned | `[ ]` |
| **M1.5** | Restrict `max_seats` and `storage_quota_mb` edits strictly to Platform Admin (`SET-SEC-001`) | Track A | `user_settings/views.py` | Unassigned | `[ ]` |
| **M1.6** | Fix reflected XSS in `pending_approval.html` (`SEC-TPL-01`) & gate error-test routes in `core/urls.py` (`AUDIT-054`) | Track A | `templates/accounts/pending_approval.html`, `core/urls.py`, `core/views.py` | Unassigned | `[ ]` |
| **M1.7** | Add `openpyxl>=3.1.2` to `requirements.txt` (`FINDING-DP-01`) | Track A | `requirements.txt` | Unassigned | `[ ]` |
| **M1.8** | Replace broken `workspaces:workspace_list` 500 crashes with `resolve_user_active_workspace_or_raise()` (`403` for unassigned Contributors, `workspaces:create` for unassigned Admins/Managers) on `/calendar/`, `/files/`, `/meetings/`, and `/meetings/join/` (`FINDING-BL-01`, `FINDING-BL-02`) | Track B | `workspaces/permissions.py`, `calendars/views.py`, `files/views.py`, `meetings/views.py` | Antigravity | `[x]` |
| **M1.9** | Fix Profile 404 links using UUID instead of `task_code` / `bug_code` (`FINDING-BL-03` to `BL-06`) | Track B | `templates/profile/my_tasks.html`, `my_bugs.html`, `my_profile.html` | Unassigned | `[ ]` |
| **M1.10** | Sanitize fallback markdown link XSS regex (`AUDIT-051`) | Track B | `static/js/aether_markdown.js` | Unassigned | `[ ]` |

---

### Milestone 2: Core Workflows, Files Security & Data Integrity
*Target: Eliminate workflow gaps, permission bypasses, and race conditions.*

| ID | Task & Audit Ref | Track | Files Affected | Owner | Status |
|---|---|---|---|---|---|
| **M2.1** | Validate active workspace membership on `sprint_quick_create_task_view` assignee & enforce subtask rule (`TSK-VIEW-SEC-001`, `Section 4`) | Track B | `tasks/views.py`, `tasks/services.py` | Unassigned | `[ ]` |
| **M2.2** | Lock down code review status update endpoint, block requester/assignee self-approval, and advance Task -> `TESTING` on `APPROVED` (`TSK-VIEW-SEC-003`, `TSK-SRV-SEC-002`) | Track B | `tasks/views.py`, `tasks/services.py` | Unassigned | `[ ]` |
| **M2.3** | Persist Code Review Quality Gates in PostgreSQL instead of browser `localStorage` (`TSK-TMP-CRD-SEC-001`, `TSK-TMP-CRD-FUNC-001`) | Track B | `tasks/models.py`, `tasks/views.py`, `templates/tasks/code_review_detail.html`, new migration | Unassigned | `[ ]` |
| **M2.4** | Verify & enforce permission checks + dangerous file extension blocking on file version upload (`FINDING-FILE-VIEW-01`, `FINDING-FILE-VIEW-02`) | Track B | `files/views.py`, `files/tests.py` | Unassigned | `[?]` |
| **M2.5** | Add DB lock / `IntegrityError` retry to task & contributor ID generators (`TSK-SRV-DATA-001`) and sync `Task.sprint` with `Task.sprint_ref` (`FINDING-CM-02`) | Track B | `tasks/services.py`, `accounts/models.py`, `tasks/models.py` | Unassigned | `[ ]` |
| **M2.6** | Clean up orphaned `StoredFile` / Supabase storage blobs when deleting bug attachments (`bugs/views.py:1120`) | Track B | `bugs/views.py`, `bugs/services.py` | Unassigned | `[?]` |

---

### Milestone 3: Cross-Module Integrations, Chat Cloud Storage & Real-Time Security
*Target: Production-safe storage, WebSocket CSWSH protection, and complete cross-module sync.*

| ID | Task & Audit Ref | Track | Files Affected | Owner | Status |
|---|---|---|---|---|---|
| **M3.1** | Migrate `chat.MessageAttachment` from ephemeral local disk to Supabase Storage (`StoredFile`) (`FINDING-CM-01`) | Track A | `chat/models.py`, `chat/views.py`, `chat/services.py` | Unassigned | `[ ]` |
| **M3.2** | Wrap WebSocket router with `AllowedHostsOriginValidator` (`Section 16`) | Track A | `aetherspace/asgi.py` | Unassigned | `[ ]` |
| **M3.3** | Allow single-workspace Managers to access Master Dashboard (`workspaces/views.py:89`) | Track A | `workspaces/views.py` | Unassigned | `[ ]` |
| **M3.4** | Implement documented Calendar RSVP API endpoint (`FINDING-MR-01`) & sync Calendar event edits back to linked `Meeting` (`CAL-FUNC-003`, `CAL-SEC-003`) | Track B | `calendars/urls.py`, `calendars/views.py`, `calendars/forms.py`, `calendars/services.py` | Unassigned | `[ ]` |
| **M3.5** | Add Calendar icon link to collapsed sidebar rail (`templates/components/sidebar.html:70-85`) | Track B | `templates/components/sidebar.html` | Unassigned | `[ ]` |
| **M3.6** | Implement Chat message edit & soft delete (`is_edited`, `edited_at`, `deleted_at`) (`Section 5`) | Track B | `chat/models.py`, `chat/views.py`, `chat/consumers.py`, templates | Unassigned | `[ ]` |

---

### Milestone 4: Performance & Database Efficiency
*Target: Remove per-request query storms and N+1 bottlenecks.*

| ID | Task & Audit Ref | Track | Files Affected | Owner | Status |
|---|---|---|---|---|---|
| **M4.1** | Cache `can_user_perform_action` & unread notification counts per request/cache to eliminate global query overhead (`WS-PERF-001`, `NOTIF-PERF-001`) | Track A | `workspaces/context_processors.py`, `notifications/context_processors.py` | Unassigned | `[ ]` |
| **M4.2** | Replace Python loop / property N+1 `COUNT(*)` queries with SQL conditional aggregations on `Sprint.task_status_breakdown`, Kanban cards, Chat unread counts, and Timesheets (`Section 8`) | Track B | `tasks/models.py`, `tasks/views.py`, `chat/views.py`, `timetracking/views.py` | Unassigned | `[ ]` |

---

### Milestone 5: UI/UX Polish, Accessibility & Cleanup
*Target: Clean responsive states, eliminate dead stubs, and streamline CSS.*

| ID | Task & Audit Ref | Track | Files Affected | Owner | Status |
|---|---|---|---|---|---|
| **M5.1** | Wire or remove stub webhook settings UI (`templates/settings/integrations.html`) (`Section 5`) | Track A | `user_settings/`, `templates/settings/integrations.html` | Unassigned | `[ ]` |
| **M5.2** | Add `<a href="#main-content">` Skip link (`base.html`), wire or hide dead `403` Request Access modal (`AUDIT-049`), standardize `400` button order | Track B | `templates/base.html`, `templates/errors/403.html`, `400.html` | Unassigned | `[ ]` |
| **M5.3** | Fix Bug Dashboard empty red-alert styling when 0 bugs, add Timesheet empty state + responsive table scroll (`templates/timetracking/timesheet.html`) | Track B | `templates/bugs/bug_dashboard.html`, `templates/timetracking/timesheet.html` | Unassigned | `[ ]` |
| **M5.4** | Deduplicate verbatim markdown CSS block in `static/css/src/input.css` (`AUDIT-050`) & clean dead footer/terms placeholder links (`FINDING-BL-07/08`) | Track B | `static/css/src/input.css`, `templates/core/landing.html`, `templates/accounts/register.html` | Unassigned | `[ ]` |

---

### Milestone 6: Documentation Sync & Pre-Launch QA Sign-Off
*Target: 100% doc accuracy and full 2-person production smoke test.*

| ID | Task & Audit Ref | Track | Files Affected | Owner | Status |
|---|---|---|---|---|---|
| **M6.1** | Add the 8 undocumented models (`WorkspaceInvitation`, `WorkspaceAccessRequest`, `TaskAttachment`, `BugAttachment`, `MeetingInvite`, `CalendarEventAttachment`, `FileComment`, `FileActivity`) to schema docs (`FINDING-DG-01`) | Track A/B | `docs/03_DATABASE_SCHEMA.md` | Done | `[x]` |
| **M6.2** | Sync `.env.example` & `13_ENVIRONMENT_VARIABLES.md` (sanitize SMTP/personal emails, add `SITE_URL`/`PASSWORD_RESET_TIMEOUT`), fix stale `docs/12`/`docs/15`/`docs/00`/`docs/05_MODULES/00` drift, and deploy Hybrid Public (`/docs/` -> `docs_public/*.md`) + Admin-Only Internal HTML (`/admin-panel/docs/` -> `docs/**/*.md`) viewers | Track A/B | `.env.example`, `docs/`, `docs_public/`, `core/`, `admin_panel/` | Done | `[x]` |
| **M6.3** | Full automated regression suite + live two-device Meet Hub QA (`docs/05_MODULES/06_MEET_HUB.md` Section 7) + email live delivery test | Both | All apps | Both | `[ ]` |
