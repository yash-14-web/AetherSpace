# AetherSpace — Consolidated MCPT Development Handover (15 December 2026)

**Purpose:** Authoritative single-document continuity handover for resuming AetherSpace development in a new Antigravity account / Claude model session.
**Target Schedule:** Development Freeze **25 December 2026** · Production Deployment **26 December 2026** · Official Announcement **31 December 2026** (Render Free Tier + Supabase Free Tier)
**Active Git Branch:** `staging/meet-hub-test`
**Latest Commit Baseline:** `8d7c8c8` (synced with `origin/main` `4a35258`; working tree contains uncommitted `REL-01`–`08`, `files.0005`, `timetracking.0004`, `ADM-FIN-01`–`04`, and `ASP-PROP-DOC-001` restructuring)
**Working Tree at the 15 December handover:** `126` uncommitted entries (`git status -s`, zero merge conflicts)

### 18 December 2026 update

The owner-approved [README](../../README.md), [contributor guide](../../CONTRIBUTING.md) and [security policy](../../SECURITY.md) are integrated locally. The product demo remains a placeholder for the final owner-approved recording. The [index](../00_DOCUMENTATION_INDEX.md), [tracker](../16_DEVELOPMENT_AND_ENHANCEMENT_TRACKER.md) and [chronological MCPT](MCPT_1_26-10-2026.md) reflect this change. Earlier counts and verification results are dated snapshots.

**Owner-approved Django 5.2.20 LTS + CodeQL (`CODEQL-PR1-AUDIT`, `49` PR #1 alerts) remediations implemented on `staging/meet-hub-test` (18 December 2026).** `requirements.txt` (`Django>=5.2.20,<6.0.0`, `defusedxml>=0.7.1`) and `aetherspace/settings.py` (`STORAGES`, `parseaddr` `DEFAULT_FROM_EMAIL` check) alongside Priority 1–3 CodeQL fixes across JS/templates/views (`84/84` focused security tests passing under `.venv_dj52` `:memory:` SQLite, `pip check` 0 broken, `manage.py check` 0 issues, `doc_live_check.py` passing) are complete pending owner manual verification and PR #1 CodeQL re-scan. Default-branch (`main`) Dependabot alerts #4–#9 remain open pending approved merge and GitHub rescan. Retain existing approval gates and staging QA below.

---

## 1. Project Overview

* **Mission:** AetherSpace is a lightweight, high-performance team collaboration and agile workspace platform for small engineering teams (~5–15 members), unifying Jira-style tasks/sprints/code reviews/bugs, Slack-style chat/DMs, Drive/Notion-style files, Calendar, Time Tracking, and Jitsi/8x8 JaaS Meet Hub.
* **Architecture & Core Stack:**
  * **Backend:** Python 3.13 + Django 5.2.20 LTS (`requirements.txt` updated on `staging/meet-hub-test`; global Python `3.13.2` synchronized at `5.2.20` and isolated `.venv_dj52` preserved) monolith (`aetherspace/`, modular apps: `core`, `accounts`, `workspaces`, `tasks`, `bugs`, `chat`, `meetings`, `calendars`, `files`, `timetracking`, `notifications`, `user_settings`, `admin_panel`).
  * **Frontend:** Django Server-Side Templates (`templates/`), HTML5, Tailwind CSS (`static/css/src/input.css` -> `static/css/dist/styles.css`), Alpine.js, and centralized Markdown (`core/templatetags/rich_text.py`, `static/js/aether_markdown.js`).
  * **Database & Realtime:** Supabase PostgreSQL (`65.0.195.55:5432`) + Django Channels (`InMemoryChannelLayer` locally; Redis/ASGI Daphne in production via `render.yaml`).
  * **Storage:** Dual-bucket Supabase Storage:
    * Public branding bucket: `Aether Space 1` (500 KB limit; logos, avatars, banners).
    * Private workspace bucket: `aetherspace-private` (20 MB limit, `public=False`, 60s signed URLs via `files/services.py`).
  * **Video Conferencing:** 8x8 JaaS (`8x8.vc` with RS256 JWTs scoped to `meeting.jitsi_room_name`) or public `meet.jit.si` demo mode when `JAAS_APP_ID` is unset.
  * **Email:** Brevo SMTP / transactional email engine (`notifications/email_service.py`).
* **Deployment Strategy:** Free-tier friendly on Render Free Tier + Supabase Free Tier. Render Free Tier sleeps when idle (`DEP-HB` heartbeat optimization preserves presence/call functionality without artificial keepalive pinging).

---

## 2. Mandatory Development Rules

1. **Read Docs Before Major Modules:** Consult `AGENTS.md`, `docs/05_MODULES/`, `docs/03_DATABASE_SCHEMA.md`, and `docs/16_DEVELOPMENT_AND_ENHANCEMENT_TRACKER.md` before implementing any module.
2. **Stack & UI Constraints:**
   * Keep Django templates + Tailwind + Alpine.js (never replace with React).
   * Support both Obsidian Dark (`#09090b` / `#18181b`) and Clean Slate Light (`#f8fafc` / `#ffffff`) modes.
   * Avoid dense side-by-side card-heavy layouts; prefer clean vertically stacked sections, `divide-y` / `border-b` dividers, and approved plain horizontal underline inputs (`tasks/forms.py`, `bugs/forms.py`).
   * Preserve loading, empty, validation/error, and 403 states on every page.
3. **Security, RBAC & Data Rules:**
   * Enforce workspace-level RBAC (`ADMIN`, `MANAGER`, `CONTRIBUTOR`) and Platform Admin (`role == 'ADMIN'` or `is_superuser`) server-side; never rely on hidden UI elements.
   * Never store uploaded binary files in PostgreSQL; store binaries in Supabase Storage (`aetherspace-private` for private files) and metadata in PostgreSQL.
   * Never expose Supabase service-role/secret keys, `.env` values, or raw credentials in client JS, logs, or docs.
   * Enable Row Level Security (`ENABLE ROW LEVEL SECURITY`) with zero permissive client policies and `REVOKE ALL ... FROM PUBLIC, anon, authenticated` on sensitive/governance/outbox tables.
   * Use `@transaction.atomic`, `select_for_update()` for quota/seat/lifecycle/governance races, `select_related` / `prefetch_related`, and pagination.
4. **Centralized Components (Reuse, Do Not Duplicate):**
   * Markdown: `core/templatetags/rich_text.py:render_rich_text` + `static/js/aether_markdown.js`
   * People Search Picker: `templates/components/people_search_select.html` (`workspaces:api_workspace_members_search` or `admin_panel:api_people_search`)
   * Storage & Quota: `files/services.py` (`store_private_workspace_file`, `lock_workspace_for_quota`, `get_workspace_storage_metrics`, `enqueue_pending_storage_deletion`)
   * Presence: `accounts/models.py:is_user_in_active_meeting()` + `meetings/services.py:broadcast_user_presence()`
   * Meet Governance: `meetings/governance.py` (`check_user_meet_access`, `get_mau_governance_summary`)
5. **Approval Gates, Protected Files, Testing & Git Restrictions:**
   * **Design Gate:** Produce an interactive HTML mockup under `design-previews/<feature>/index.html` and obtain owner approval before production UI changes when redesigning/adding UI flows.
   * **Schema & Migration Gate:** Present exact model fields, constraints, indexes, dependencies, and SQL impact for explicit owner approval before modifying models/generating migrations, and **stop again** before applying migrations to Supabase.
   * **Protected Files (Do NOT modify without explicit owner authorization):** `static/css/dist/styles.css`, `static/css/src/input.css`, `static/js/aether_markdown.js`, `tasks/models.py`, `templates/base.html`, `templates/components/universal_hover_card.html`.
   * **Git & Testing:** Never run `git commit`, `git push`, `git merge`, `git reset`, `git checkout`, or `git clean`, and never run automated test suites (`manage.py test` / Playwright) unless explicitly authorized by the owner.
   * **Mandatory Documentation Sync:** Update the relevant `docs/05_MODULES/*.md`, `docs/03_DATABASE_SCHEMA.md` (if schema changed), `docs/16_DEVELOPMENT_AND_ENHANCEMENT_TRACKER.md`, and active handover/MCPT upon every change.

---

## 3. Development Progress

### Reconciled Tracker Statistics (Updated 15 December 2026)
* **Reconciled Snapshot in `docs/16_DEVELOPMENT_AND_ENHANCEMENT_TRACKER.md` (Section 2 & Section 3 synchronized):**
  * **Total Unique Work Items:** **`65`**
  * **Implemented:** **`41 / 65` (`63.1%`)** (`41 / 64 = 64.1%` active pre-launch scope excluding deferred `GOV-04`)
  * **In Progress:** **`3`** (`M1.10` [functional Chat URL auto-linking & wrapping owner-approved; XSS security verification pending], `M5.2` [partial], `M5.4` [partial])
  * **Pending:** **`21`** (`20` active + `1` deferred `GOV-04`)
  * **Schedule Targets:** Development Freeze **25 December 2026** | Launch **31 December 2026**
  * **Blocked:** **`0`**
* **Previous Tracker Discrepancies Resolved (15 December 2026):**
  1. Synchronized Section 2 total denominator (`61` -> `65`) and implemented count (`36` -> `39`) to include `ASP-PROP-MEET-001` (`GOV-01`–`GOV-03` `[x]` Owner Approved; `GOV-04` `[ ]` Deferred).
  2. Aligned `M5.2` and `M5.4` checkboxes in Section 3 to `[~]` matching Section 2's In Progress count, and normalized `[x]` checkboxes on `M1.7` and `DEP-BKT`.
  3. Updated `M1.10` to `[~]` In Progress — recording owner approval of Chat bare HTTP/HTTPS URL auto-linking and long-URL wrapping for the verified functional/layout scope without claiming unverified adversarial XSS security cases (`AUDIT-051`).

### Status Breakdown by Classification
* **Owner-Approved & Completed:**
  * **Phase 0 & Milestone 0 (`M0.1`–`M0.6`):** Code Reviews Phase 3, Task Detail Comments, Master/Workspace Dashboards (note: Workspace Dashboard audit is the next task), Email Delivery Hardening, Meet Hub Audit Remediation (prior baseline), 3D Landing Page (`LND-01`–`LND-05` public `/privacy/`, `/terms/`, `/contact/` + native Support System + Hybrid Docs `/docs/` & `/internal-docs/`).
  * **Phase 1A (`M1.1`–`M1.4`, `M2.4`, `M3.2`):** Fail-fast `DJANGO_SECRET_KEY`, Manager `ADMIN` role-assignment lock, Admin demotion `is_staff`/`is_superuser` sync, SVG XML validation, File Version validation/RBAC, WebSocket `AllowedHostsOriginValidator`.
  * **Phase 1B (`MIG-011`):** `tasks.0011` applied cleanly (`0` physical DDL).
  * **Phase 1C Chat (`CHAT-01`–`CHAT-10`, `M3.6`, `M3.5`):** Live DM/Channel delivery, reconnect catch-up, transport indicator, HTTP fallback broadcast, failed-send states (durable mid-flight retry deferred), reaction auth, Edit/Delete for everyone, Delivered/Seen receipts (`chat.0003`), Global Workspace Sidebar (`M3.5`).
  * **Phase 1C Storage (`M3.1`):** Private bucket `aetherspace-private`, `chat.0004`, `files.0002` (`PendingStorageDeletion` outbox), `files.0003` RLS, legacy `migrate_chat_attachments` (1/1) & `migrate_workspace_files` (5/5 SHA-256 verified), 2 migrated public objects removed from `Aether Space 1`.
  * **Meet Service Governance (`GOV-01`, `GOV-02`, `GOV-03`):** `meetings.0005` & `notifications.0003` applied with RLS + grant revocation; Platform Admin-only 31-day restrictions, manual evidence review, lazy auto-expiry + idempotent notifications, single pending appeal, Admin Meet Analytics (with fixed charts, `people_search_select.html`, coarse admission metadata + 90-day lazy cleanup), MAU monitoring (`10/15/20/23/25` alerts only), public Jitsi guide/AUP/privacy disclosure.
* **Implemented — Partial / Pending Owner Manual Verification:**
  * `M1.5` (Quota Governance, `files.0004`): Platform Admin/Workspace Admin quota UI verified; runtime checks pending for seat-full invitation/direct-add/access-approval rejections, Trash/Outbox quota consistency, and `file_restore` `405`/`403`.
  * `M1.6`: Production-mode (`DEBUG=False`) Daphne verification of custom error pages & `/test/*` disablement pending.
  * `M1.7` (`openpyxl>=3.1.2`) & `DEP-BKT` (bucket `'Aether Space 1'` + prod config hardening): Implemented in Phase 1B, owner verification pending.
  * `M3.7` (Unified `"In a meeting"` presence): Owner verified `"In a meeting"` display on join; multi-participant & cross-user real-time verification + restoration pending.
  * **Meet Hub Instant Sharing & 600s Lifecycle Grace (`meetings.0004`):** Completed; real-time multi-participant verification pending due to participant unavailability.
  * **`M3.4` (`CAL-M34-01`–`04` Calendar–Meet Hub Integration):** Implemented (`calendars/urls.py`, `calendars/views.py`, `calendars/services.py`, `calendars/forms.py`, `calendars/models.py`, `meetings/services.py`, `meetings/views.py`, `templates/calendars/event_detail.html`); owner verification pending.
  * **Chat Long URL Overflow & Bare HTTP/HTTPS Auto-Linking:** **Owner Approved for Verified Functional/Layout Scope** (`base_chat.html`, `direct_message.html`, `channel_view.html`, `core/templatetags/rich_text.py`, `static/js/aether_markdown.js`); adversarial XSS scheme/payload verification remains open under `M1.10`.
  * **Workspace Dashboard Phase A & B + Final UI Fixes (`WSD-01`–`WSD-10` under `M0.3`):** **Owner Approved** (`workspaces/views.py`, `workspaces/models.py`, `core/templatetags/rich_text.py`, `templates/workspaces/workspace_dashboard.html`, `templates/components/contributor_breakdown_chart.html`).
  * **Master Dashboard `MD-01`–`MD-06` & `M3.3`:** **Owner Satisfied** (`workspaces/views.py`, `files/services.py` `get_workspaces_storage_bytes_map`, `templates/workspaces/master_dashboard.html`); cross-user Contributor redirect & single-workspace Manager routing verification retained separately.
* **In Progress (Tracker Section 2 & 3):** `M1.10` (XSS security verification pending), `M5.2` (partial), `M5.4` (partial).
* **Deferred:**
  * `GOV-04` (Signed 8x8 JaaS Webhooks & authoritative provider analytics).
  * `CHAT-05` durable server-side retry across mid-flight network drops (requires `Message` migration).

---

## 4. Pending Development

| ID | Priority / Phase | Description | Dependencies / Notes |
|---|---|---|---|
| **M1.9** | P1 / M1 | Fix Profile 404 links using UUID instead of `task_code` / `bug_code` (`my_tasks.html`, `my_bugs.html`, `my_profile.html`) | Track B |
| **M1.10** | P1 / M1 | Confirm/verify `static/js/aether_markdown.js` fallback link XSS & bare-URL auto-linking (`AUDIT-051`) | Code updated `2026-12-14`; tracker row needs verification sign-off |
| **M2.1** | P1 / M2 | Validate active workspace membership on `sprint_quick_create_task_view` assignee & enforce subtask rule | Track B (`tasks/views.py`, `tasks/services.py`) |
| **M2.2** | P1 / M2 | Lock down code review status update endpoint, block requester/assignee self-approval, advance Task -> `TESTING` on `APPROVED` | Track B (`tasks/views.py`, `tasks/services.py`) |
| **M2.3** | P2 / M2 | Persist Code Review Quality Gates in PostgreSQL instead of `localStorage` | Requires `tasks` migration approval |
| **M2.5** | P1 / M2 | Add DB lock / `IntegrityError` retry to task & contributor ID generators; sync `Task.sprint` with `Task.sprint_ref` | Track B (`tasks/`, `accounts/`) |
| **M2.6** | P2 / M2 | Clean up orphaned `StoredFile` / Supabase blobs when deleting bug attachments (`bugs/views.py`) | Needs review (`[?]`) against `M3.1` outbox |
| **M3.3** | P2 / 1C | Single-workspace Manager Master Dashboard routing & eligibility (`MD-01`–`MD-06`) | Owner satisfied; cross-user verification pending |
| **M3.4** | P2 / 1C | Remaining scope (`CAL-M34-01`–`04`): POST RSVP, bidirectional Calendar<->Meet sync, cancellation confirmation, same-ws validation | Implemented; owner verification pending |
| **M4.1** | P2 / M4 | Cache `can_user_perform_action` & unread notification counts per request/cache (`WS-PERF-001`, `NOTIF-PERF-001`) | Track A |
| **M4.2** | P2 / M4 | Replace N+1 `COUNT(*)` loops with SQL conditional aggregations (`Sprint.task_status_breakdown`, Kanban, Chat unread, Timesheets) | Track B |
| **M5.1** | P3 / M5 | Wire or remove stub webhook settings UI (`templates/settings/integrations.html`) | Track A |
| **M5.2** | P2 / M5 | Add `<a href="#main-content">` skip link (`base.html` — protected), wire/hide `403` Request Access modal, standardize `400` button order | Partial; `base.html` requires approval |
| **M5.3** | P2 / M5 | Fix Bug Dashboard empty red-alert styling, Timesheet empty state/scroll, and **Task Activity & History incorrect `All Events` count** | Track B |
| **M5.4** | P3 / M5 | Deduplicate verbatim markdown CSS in `static/css/src/input.css` (protected) & clean dead footer/terms links | Partial; `input.css` requires approval |
| **M6.3** | Release Gate | Full automated regression suite + live two-device Meet Hub QA (`DEP-GATE`) + live Brevo email test + mandatory Chat QA (`CHAT-01`–`06`, `M3.1`) | Final pre-launch gate |
| **LND / Deploy** | Pre-Launch | Remaining 9 items: `?v={% now 'U' %}` cache fix, Three.js SRI, Render heartbeat (`DEP-HB`)/WS wake-up recovery, Media/SEO, Mobile QA (`LND-18`) | Render Free Tier readiness |
| **GOV-04** | Deferred | Signed 8x8 JaaS Webhook Receiver (`USAGE`, `ROOM_*`) with `idempotencyKey` deduplication | Explicitly deferred |

### Pending Manual Verifications & Documentation Approvals
* **Pending Owner Manual Verifications:** `M1.6` (`DEBUG=False` Daphne), `M1.7`/`DEP-BKT`, `M1.5` (seat-full/trash-outbox/restore runtime checks), `M3.3` (cross-user Contributor redirect & single-workspace Manager routing), `M3.7` (multi-user live `"In a meeting"` & restoration), Meet Hub instant sharing + 600s grace + `M3.4`/`M0.5`, `GOV-03` fresh admission `client_browser`/`client_os`/`client_device_type` capture, and `DEP-GATE` multi-party WebRTC/JaaS call.
* **Pending Documentation Approvals:** Privacy Policy 90-day coarse Meet admission metadata retention policy (`templates/core/privacy.html`) and formal legal entity/jurisdiction review prior to Jan 1, 2027 public go-live.

---

## 5. Current Technical State

* **Git State:** Branch `staging/meet-hub-test` | Latest commit `5ed0e6d` | `126` uncommitted entries (`git status -s`) | `0` merge conflicts.
* **Environment:** Local `.env` configured with `DJANGO_DEBUG=True`, `SUPABASE_STORAGE_BUCKET=Aether Space 1`, `SUPABASE_PRIVATE_BUCKET=aetherspace-private`, `SUPABASE_SIGNED_URL_TTL=60` (secrets omitted).
* **Database & Migrations (Supabase PostgreSQL `postgres:5432`):**
  * Applied in recent phases: `tasks.0011`, `chat.0003`, `chat.0004`, `files.0002`, `files.0003` (RLS), `files.0004`, `meetings.0004` (`empty_since`), `meetings.0005` (4 governance tables with RLS + `REVOKE ALL` from `PUBLIC, anon, authenticated` + 3 `MeetingParticipant` columns), `notifications.0003` (`no-op` DDL).
  * Pending migrations (`migrate --plan`): **None (`0` unapplied migrations)**.
* **Known Technical Limitations & Deployment Risks:**
  1. **Already-Issued JaaS JWTs (`GOV-01`):** A JWT already loaded inside an active JaaS iframe remains valid until `exp` (`7200s` default) unless kicked; new admissions, heartbeats, WebSockets, and JWT issuance are blocked immediately.
  2. **Public `meet.jit.si` Demo Mode:** When `JAAS_APP_ID` is unset, `meet.jit.si` enforces an 8x8 5-minute timeout and moderator login prompt.
  3. **Render Free Tier Sleep & Outbox Cleanup:** Render sleeps when idle; `process_pending_deletions` has no always-running background worker (lightweight scheduled/manual retry required), and `InMemoryChannelLayer` is used locally (production requires Redis for multi-worker Channels).
  4. **Estimated vs. Authoritative MAUs:** Internal `get_estimated_monthly_mau()` (`25` MAU free-tier alert limit) is an internal approximation and never authoritative 8x8 JaaS billing (`GOV-04` deferred).
  5. **Local `media/` Backups & Unencrypted Chat:** `60` local `media/chat/` and `97` `media/workspaces/` files remain preserved locally; Chat `Message.content` is stored as readable text in PostgreSQL (not E2E encrypted).

---

## 6. Documentation Reference Index

* **Master Rules & Architecture:**
  * `AGENTS.md`
  * `docs/00_DOCUMENTATION_INDEX.md`
  * `docs/02_SYSTEM_ARCHITECTURE.md`
  * `docs/03_DATABASE_SCHEMA.md`
  * `docs/04_AUTHENTICATION_AND_RBAC.md`
  * `docs/decisions/ARCHITECTURE_DECISIONS.md`
  * `docs/decisions/RELEASE_AND_VERIFICATION_POLICY.md`
* **Continuity & Tracker:**
  * Original MCPT: `docs/CHAT_TRANSFER/MCPT_1_26-10-2026.md`
  * Consolidated Handover (this file): `docs/CHAT_TRANSFER/MCPT_DEVELOPMENT_HANDOVER_15-12-2026.md`
  * Development Tracker: `docs/16_DEVELOPMENT_AND_ENHANCEMENT_TRACKER.md`
* **Audit Reports:**
  * `Complete_Audit.md`
  * `scratch/audit_reports/01_accounts_auth_admin.md` through `08_cross_module_routing_docs.md`
* **Module Specifications (`docs/05_MODULES/`):**
  * `00_MODULE_INDEX.md`, `01_WORKSPACES_AND_MEMBERS.md`, `02_DASHBOARDS.md`, `03_TASK_MANAGEMENT.md`, `04_BUG_MANAGEMENT.md`, `05_CHAT_AND_MESSAGING.md`, `06_MEET_HUB.md`, `07_CALENDAR_AND_EVENTS.md`, `08_FILES_AND_ATTACHMENTS.md`, `09_NOTIFICATIONS.md`, `10_TIME_TRACKING.md`, `11_PROFILE_AND_PEOPLE.md`, `12_ADMINISTRATION.md`, `13_SETTINGS_AND_THEMES.md`
* **Public Documentation (`docs_public/` & Legal Templates):**
  * `docs_public/01-getting-started.md` through `17-integrations-and-self-hosting.md` (`17` curated guides including `15-troubleshooting.md`, `14-policies-and-acceptable-use.md`, and `09-meet-hub-and-calling.md`)
  * `templates/core/privacy.html`, `templates/core/terms.html`, `templates/core/contact.html` *(`LEGAL-01` / `DOC-AUD-17` synchronized & closed `18 Dec 2026`)*
* **Design Previews (`design-previews/`):**
  * `documentation-transformation/index.html`, `concurrent-call-handling/index.html`, `meet-service-governance/index.html`, `meet-hub-sharing-lifecycle/index.html`, `calendar-chat-presence/index.html`, `workspace-quota-governance/index.html`, `role-permission-explorer/index.html`, `workspace-sidebar/index.html`, `chat-completion/index.html`, `workspace-dashboard/index.html`, `master-dashboard/index.html`, `landing-page/`, `public-pages/`

---

## 7. Development Continuation Plan

1. **Exact Current Stopping Point (Post-`CODEQL-PR1-AUDIT` Remediation — `18 Dec 2026`):**
   * **CodeQL PR #1 Remediation (`CODEQL-PR1-AUDIT` -> Pushed at `856b0e8` on `staging/meet-hub-test` — `19 Dec 2026`):** Initial PR `#1` fixes pushed at `25199cd` reduced open alerts `49 -> 21`; follow-up DOMPurify `3.5.1` remediation (`static/js/vendor/purify.min.js`, `#105/#106`, official SHA-256 verified) plus individual Option A evidence (`19` `py/stack-trace-exposure` alerts in `docs/07_SECURITY_AND_PRIVACY.md` Section 4.1) passed `133/133` focused tests and pushed exclusively to `staging/meet-hub-test` (`856b0e8`, `0` alerts dismissed manually). Pending PR `#1` automated rescan, live browser Chat/Mermaid QA, `main` Dependabot #4–#9 merge, and **Meet Hub real-user verification**.
   * **Official Product Launch Film V2 Integration (`LAUNCH-V2-MEDIA` — Owner Approved `19 Dec 2026`, committed as `e2d47b1` on `staging/meet-hub-test`):** Owner approved `AetherSpace_Official_Product_Launch_V2.mp4` (`2m 40s`, `1.15 GB` 4K master untouched, SHA-256 `39E4EFAFAC6D213D40CAF6C2BEA72A039DE237A3224BA4AFBE6F0ABAFC54639E`). Generated separate `40.9 MiB` `1080p` `+faststart` web copy (`deliverables/launch-v2/web/` + gitignored `media/marketing/`), added single `1.13 MiB` poster (`static/images/product-launch-v2-poster.jpg`), central `PRODUCT_DEMO_VIDEO_URL`/`PRODUCT_DEMO_POSTER_URL` config (`settings.py`, `.env.example`, range-capable `/demo/video/`), `README.md` `#product-demo` preview card, and landing page hero CTA + accessible 16:9 Light/Dark modal (`preload="none"`, lazy load, zero audio autoplay, playback/volume/fullscreen/`Esc`). **Owner verified & approved (`22/22` tests & Playwright passing); public hosting verified.**
   * **Public showcase verification (19 Dec 2026).** The [pre-release](https://github.com/yash-14-web/AetherSpace/releases/tag/product-demo-v2) targets `7276b0d` and contains only the approved [1080p MP4](https://github.com/yash-14-web/AetherSpace/releases/download/product-demo-v2/AetherSpace_Official_Product_Launch_V2_Web_1080p.mp4). The anonymous download returned HTTP 200 and its SHA-256 matched the approved copy. Three byte ranges returned HTTP 206. Chrome resumed playback after seeks to 32, 96 and 155 seconds using the landing page loader in isolation. Direct links download the file. **Pending** — Configure [`PRODUCT_DEMO_VIDEO_URL`](../09_DEPLOYMENT_RENDER_AND_SUPABASE.md#product-demo-video) on Render, run production deployment and playback checks, and verify Meet Hub with real users.
   * **Bug Effort Estimation & Sprint Capacity (`BUG-EST-01` — Owner Approved `19 Dec 2026`):** Added optional `Bug.estimated_hours` (`DecimalField(5,2)`, `0 <= val <= 999.99`) matching Task Hub conventions via additive nullable migration `bugs.0005_bug_estimated_hours` applied cleanly to Supabase PostgreSQL (historical bugs preserved as `NULL`). Synchronized `Bug` forms/services (`BugActivity` audit logging), `BugDetail` (`Estimated Effort`, `Actual Time Logged`, `Remaining Est.` kept separate), `BugDashboard` (`Open Est. Effort`), `Sprint` & `Sprint Planning` combined Task+Bug effort (`committed_hours`, `completed_hours`, `remaining_hours`, `backlog_estimated_hours`, accurate `unestimated_items_count`), and workspace backup export/restore (`admin_panel/backup_service.py`). Verified with `manage.py check` (`0 silenced`), Supabase `showmigrations bugs` (`[X] 0005_bug_estimated_hours`), focused regression run (`52/52` OK across `BUGEST01BugEstimationTests`, `SprintPlanning*`, and `AdminBackupAndRestoreComprehensiveTests`), and live owner manual UI verification (**Approved**). Meet Hub real-user staging verification remains pending; uncommitted on `staging/meet-hub-test`.
   * **PR `#2` Draft Opened & CodeQL `#111` Remediated (`19 Dec 2026`):** Committed & pushed `LAUNCH-V2-MEDIA` (`e2d47b1`) and `BUG-EST-01` (`8120c5e`) to `staging/meet-hub-test` with Draft PR `#2` targeting `main`. Remediated CodeQL alert `#111` (`js/xss-through-dom`, `static/js/landing.js:1263`) via Option C (strengthened `core/views.py:_is_safe_demo_media_url()`, inert `<template id="product-demo-source-template">`, single `cloneNode`/`appendChild` on modal open; `23/23` security/core tests + Playwright pre-modal `0` requests & deduplicated `<source>` verified). [PR #2 CodeQL checks](https://github.com/yash-14-web/AetherSpace/actions/runs/50499958532) passed on `7276b0d`. Meet Hub real-user verification remains pending.
   * **Phase 1 & Phase 2 Reliability & Security (`REL-01`–`REL-08` — Implemented, Migrated & `REL-02` Verified `20 Dec 2026`, Uncommitted on `staging/meet-hub-test`):** Phase 1 (`REL-04` tightened strictly to `caller`/`recipient` or `host_id` on legacy `CHAT_CALL` without `MeetingParticipant` bypass, `REL-08` centralized `sprint.manage` RBAC, `REL-02` **functionally verified**: restored retry loop, removed shadowed duplicates, added `_is_supabase_object_not_found()` for `HTTP 400` `NoSuchKey`, resolved 3 stale `tasks/156656/*` outbox rows dropping AetherSpace Core `4,781,334` B -> **`240,919` B / `235.3 KB`, `0.5%`**, audit history `10/10` preserved, `REL-05` row-locked `Max('version_number') + 1` + `upsert=False`) and Phase 2 (`REL-01` instant meeting timestamp guard & private call exclusion from Calendar/Meet Hub, `REL-03` `TimeEntry.description` -> `TextField`, `REL-06` `?cats=meetings` includes `MEETING`/`linked_meeting` `CalendarEvent`s, `REL-07` rejoin creates new `MeetingParticipant` session row). **Applied to Supabase:** `files.0005_fileversion_unique_file_version_number` (`[X]`, `unique_file_version_number` `'u'`, `FV=1`, `dups=0`) and `timetracking.0004_alter_timeentry_description` (`[X]`, `text`, `TE=46`), RLS `True` on all checked tables. `manage.py check` (`0 silenced`) & `makemigrations --check --dry-run` clean. **Pending:** owner manual verification of `REL-01`/`03`–`08` and Meet Hub real-user verification.
   * **Final Pre-Launch Admin Panel Polish (`ADM-FIN-01`–`04` — Owner Verified `20 Dec 2026`, Uncommitted on `staging/meet-hub-test`):** Implemented per approved `design-previews/admin-panel-final-polish/index.html` (`ADM-FIN-01` exact unsliced Meet Governance counts + pagination `hpage`/`vpage`/`apage`/`mpage`/`gpage`; `ADM-FIN-02` deduplicated storage breakdown table; `ADM-FIN-03` Chat `MessageAttachment` + unresolved outbox audit report; `ADM-FIN-04` deduplicated auto-resolving stuck-deletion `AdminAlert` `attempts >= 2`). `py_compile` & `manage.py check` clean (`0 silenced`). Deferred: `ADM-FIN-05`, `ADM-FUT-01`–`03`. **Read-only account deletion audit (`20 Dec 2026`):** zero permanent deletion endpoints exist across Admin Panel, Django Admin (`accounts/admin.py` empty), or Settings; `64` FKs to `User` (`1 PROTECT`, `30 SET_NULL`, `33 CASCADE`).
   * **`ASP-PROP-DOC-001` Restructuring (`20 Dec 2026`, Owner Approved):** Reclassified `proposals/` group to **Implemented Proposals & Remediation Records**, populated `INTERNAL_DOC_PATH_ALIASES`, added copy-to-clipboard code buttons, updated public guides `04`, `07`, `10`, `11`, `13`, `15`, embedded real Task Detail screenshot, fixed **Mermaid v11 missing labels** (`convertForeignObjectLabelsToSvgText` before strict `DOMPurify`), and fixed both broken Markdown tables (`01_PRODUCT_OVERVIEW.md`, `06_API_AND_WEBSOCKETS.md`). Confidentiality scan clean.
   * **Live Meet Hub Verification (`20 Dec 2026`):** **Owner verified** multi-participant Meet Hub meetings (`2 in room`), 1-on-1 Meet Hub calls, meeting invitation email delivery, and RSVP functionality. Fixed multi-tab ringtone lock (`incoming_call_modal.html`), missing `@transaction.atomic` on call-end handlers, and `MultipleObjectsReturned` in `sync_meeting_to_calendar()` (`0` duplicate `CalendarEvent`s remaining).
   * **`OPS-READY-01` Application Restore Verification PASSED (`23 Dec 2026`):** Single-process lifecycle on `127.0.0.1:55432/aetherspace_restore_verify` decrypted `4/4` `.gpg` backups, restored `64` tables (`63` RLS pre-`chat.0005`; live Supabase is `64/64`), matched `11/11` row counts, verified `unique_file_version_number=u` & `description=text`, verified Storage `2/2` SHA-256 (`240,919 B` + `34,021 B`), and cleaned up (`temp_dir_exists=False`, `orig_backup_exists=True`). Documented Supabase compatibility/permissions limitations: `supabase_vault`/`vault.secrets` extension & `--no-owner --no-acl` managed roles/internal schemas excluded on vanilla PG 17 (recorded in `roles_rls_grants.json.gpg`). Remaining: GitHub Environment `production-cleanup` setup & manual dry-run.
   * **`PRE-EML-01` & `PRE-EML-02` Implemented (`23 Dec 2026`):** Centralized `get_canonical_site_url()` / `build_canonical_email_url()` in `notifications/email_service.py` (strict `https://` & non-loopback in prod, zero localhost/request-host fallbacks), removed `"Simulated Reset Link (Local Dev)"` UI + `last_reset_url` session (`forgot_password.html`, `accounts/views.py`), fixed missing `{% load tz %}` in `calendar_event.txt` & `meeting_event.txt`. Verified `17/17` email categories (HTML + `.txt`, `0` localhost leaks), `py_compile`, and `manage.py check` (`0 silenced`).
   * **Final Pre-Release Verification & Blocker Remediation (`23 Dec 2026` — `BLK-01`–`03` & Dependabot `#10` CLOSED, Ready for Owner Final Review Before PR `#3`):** Remediated all 3 blockers (`BLK-01` stripped dangling `purify.min.js.map` trailer preserving strict WhiteNoise manifest; `BLK-02` restored `can_allocate_sprint`/`final_sprint` in `bugs/views.py:bug_create_view` preserving `sprint.manage` RBAC; `BLK-03` replaced `DOMParser` & `.innerHTML` in `_mermaid_scripts.html` with direct `DOMPurify` `RETURN_DOM` post-processing & `document.createElement`/`replaceChildren()`) and Dependabot `#10` (`postcss-selector-parser` `7.1.6 -> 7.2.1` via targeted `package.json` override). Verified `DEBUG=False` `check --deploy` (`0` issues), isolated strict `collectstatic --noinput` (`PASS`), `81`-node migration consistency (`0` conflicts / `0` ungenerated), `PreReleaseBlockersRegressionTests` (`3/3` PASS), and reconciled all `73` baseline isolated-suite failures/errors (`977/978` PASS, `0` errors; `1` retained unweakened pre-existing security scan `test_zero_inner_html_assignments_in_all_templates` on `6` legacy lines outside `_mermaid_scripts.html`). No production writes, migrations, commits, pushes, PRs, or deployments.
   * **Owner Preliminary Manual Verification / Approvals (Preserved):** `GOV-01`–`03`, multi-participant Meet Hub meetings (`2 in room`), 1-on-1 Meet Hub calls, meeting invite email delivery & RSVP, single-user `M3.7` join (`"In a meeting"`), Chat URL auto-linking & long-URL wrapping, **Workspace Dashboard (`WSD-01`–`WSD-10`)**, **Master Dashboard (`MD-01`–`MD-06`, `M3.3`)**, **Platform Admin Panel Phase A + B + `ADM-FIN-01`–`04`**, **`CHAT-UI-01`** V2, **`LAUNCH-V2-MEDIA`**, **`BUG-EST-01`**, and **`ASP-PROP-DOC-001` + `DOC-AUD-17` / `LEGAL-01`** are **Owner Approved / Verified**; **`DJANGO-5-2-SEC` (`Django 5.2.20 LTS` + `STORAGES`)**, **`SEC-01`–`04` & Upstash `RedisCache` (`rediss://`)**, **`M3.4` (`CAL-M34-01`–`04`)**, **`EML-01`–`04`**, **`PRE-EML-01`–`02`**, **`M1.9`, `M2.1`, `M2.2`, `M2.5`, `ASP-PROP-AUTH-001`, `ASP-PROP-ABOUT-001`**, **`CALL-CC-01`–`07`**, and **`PERF-PHASE-A/B`** are implemented.
   * **Schedule Targets:** Development Freeze **25 December 2026** | Production Deployment **26 December 2026** | Official Announcement **31 December 2026**.
2. **Immediate Next Task (Owner Manual QA & Retained Staging / Security Gates):**
   * Owner manual verification of **CodeQL PR #1 security fixes** (Chat edit/delete live DOM, incoming call redirect, Mermaid docs/links/navigation, GitHub repo settings, Bug status transition, Sprint dropdown) and **Django `5.2.20 LTS`** across Auth, Task Hub, Bug Hub, Chat, Meet Hub, File Storage, and Docs, followed by authorized commit/push to `staging/meet-hub-test` so GitHub CodeQL re-scans PR #1; plus **`/privacy/` & `/terms/` (`LEGAL-01`)**, **`PERF-PHASE-A` & `PERF-PHASE-B`**, **`CALL-CC-01`–`07`**, **`M3.4` / `EML-01`–`04`**, **`M3.7`** multi-user presence & Meet Hub sharing/600s grace, Admin Panel (`M1.5`/`M1.6`/`M1.7`/`DEP-BKT`), `M1.9`/`M2.1`/`M2.2`/`M2.5`, `ASP-PROP-AUTH-001`, `ASP-PROP-ABOUT-001`, and `DEP-GATE` (plus Linux clean build, live PostgreSQL RLS verification on `core.0005`/`files.0003`/`meetings.0005`, `RemovedInDjango60Warning` & `bleach` follow-up, and `main` merge/rescan to close Dependabot #4–#9; pre-existing isolated test-suite drift recorded in `M6.3` notes). Note: `files.0003` and `meetings.0005` use Postgres-only `RunSQL` RLS statements that raise syntax errors on raw SQLite `manage.py test` runs unless Postgres vendor-guarded.
3. **Subsequent Development Priorities:**
   * Resolve remaining P1 security/functional items (`M1.9`, `M2.1`, `M2.2`, `M2.5`, `M2.6`) and `M3.3` / remaining `M3.4` Calendar RSVP & Calendar->Meeting edit sync.
   * Performance (`M4.1`, `M4.2`) and UI/UX polish (`M5.1`–`M5.4`, including `Task Activity & History` `All Events` count).
   * Render Free Tier & Landing reconciliation (`LND` / `DEP-HB` / SRI / cache-busting).
4. **Outstanding Owner Decisions:**
   * Confirm 90-day coarse Meet admission metadata retention clause and legal publication details before Jan 1, 2027.
   * Confirm whether to run `M1.6` (`DEBUG=False` Daphne) verification now or on staging, and whether any `M4`/`M5` items may be deferred post-Dec 31 if timeline tightens.
5. **December 31, 2026 Launch Readiness Requirements (`M6.3`):**
   * Complete all pending owner manual verifications (`M1.5`, `M1.6`, `M1.7`, `DEP-BKT`, `M3.7`, Meet Hub sharing/600s grace/`DEP-GATE`, Chat URL auto-linking, `GOV-03` live admission metadata).
   * Run full automated regression suite (`M6.3`) upon explicit authorization, verify Brevo live email delivery, confirm Render + Supabase production env vars, and execute clean Git commit/push when authorized.

---

## 8. Instructions for the Incoming Agent

1. **Read First:** Read `AGENTS.md`, this handover (`docs/CHAT_TRANSFER/MCPT_DEVELOPMENT_HANDOVER_15-12-2026.md`), and `docs/16_DEVELOPMENT_AND_ENHANCEMENT_TRACKER.md` before taking any action.
2. **Do Not Repeat Completed Work:** Never re-implement or re-audit completed/owner-approved items (`Phase 1A`, `M3.1`, `M3.5`, `M3.6`, `CHAT-01`–`10`, `GOV-01`–`03`) unless a specific regression is reported.
3. **Verify Before Acting:** Check `git status -s` and `docs/16_DEVELOPMENT_AND_ENHANCEMENT_TRACKER.md` before selecting a task, and note the Section 2 (`61`) vs Section 3 (`65`) tracker count discrepancy until reconciled with owner approval.
4. **Respect All Gates & Protections:**
   * Always stop for owner approval at Design, Schema, Migration-Execution, and Protected-File gates.
   * Never commit, push, reset, or run automated tests without explicit owner authorization.
   * Never expose secrets or fabricate test/verification results.
5. **Begin With:** Check owner verification feedback on **`M3.4` (`CAL-M34-01`–`04`)**, then proceed to `M1.9` / `M2.1` / `M2.2` / `M2.5` upon authorization ahead of the **25 December 2026** development freeze target.

* **23 Dec 2026 - Legacy innerHTML remediation:** all 6 remaining template `.innerHTML =` assignments replaced with safe DOM APIs / vendored DOMPurify; security scan unchanged. Awaiting owner verification of Meeting Room retry, Kanban move menu, Task comment refresh, Timesheet edit modal, Mermaid docs.
* **24 Dec 2026 - `TIME-FINAL-01` (PR #3 MERGED `186a2d2`):** `timetracking.0005` + `0006` applied to Supabase (`[X]`, `pause_reason` `DEFAULT ''::character varying`, `TOTAL=58`, `RLS=True`). Superseded `AUTO_SWITCH` finalization, `work_date` sync, and CodeQL `#112`/`#113` (`5da1cbd`, `0` PR alerts) all merged to `main`.
* **25–26 Dec 2026 (`PROD-CFG-01`, `PROD-CHAT-SEC-01`, `PROD-CHAT-UI-01`):** PR #4 (`f327132`), PR #5 (`495f921`, GSC tag — incident **OPEN** pending Google reassessment), PR #6 (`e7332dd`, Chat delete modal — owner-verified in prod) all merged to `main`. Branched `staging/production-improvements` from `e7332dd`.
* **27 Dec 2026 - Phase 1B (`notifications.0004` Applied to Supabase — `EMAIL_DIGEST_ENABLED=False`):** Full isolated PG 17 suite PASSED (`ALL_ISOLATED_PG17_CHECKS_PASSED`, cleaned up). Applied ONLY `notifications.0004` (`lock_timeout='5s'`, `TABLES_OK`, `RLS=True`, `0` grants, persistent `idempotency_key DEFAULT ''::character varying`, 5 indexes + `chk_digest_attempts_cap`, `64` rows intact). `DEBUG=False` `check --deploy`: `0` issues. Cron remains disabled; no live sends, commits, pushes, PRs, or deployments.
* **27 Dec 2026 - Phase 1B Owner QA Bug Fix (`/settings/notifications/`):** Owner verified `/admin-panel/integrations/` visual layout OK. Fixed `NameError: name 'settings' is not defined` in `user_settings/views.py:246` (`from django.conf import settings`) and latent missing `from django.db import transaction` in `workspaces/views.py:submit_access_request` found by AST audit across 10 Phase 1A/1B files. Added `EmailDigestHttpRenderingTests` in `notifications/test_digest.py`; **`11/11`** isolated tests passed (`15.292s`, `0` system check issues), verifying HTTP `200` + preference save/validation under both `EMAIL_DIGEST_ENABLED=False` and `True`.
* **27 Dec 2026 - Phase 1B Final UI & Functional Improvements (`MAIL-DIG-01`/`03`):** Conditional Alpine.js delivery day/time fields, `weekly_digest_day` (Mon–Sun, default Monday, zero migrations) in `compute_next_scheduled_for()` honoring user timezone, disabled `Workspace Activity` toggle (`Coming soon`, preserves saved value, missing producers tracked), simplified dropdown labels with dynamic help text & simplified amber notice, accurate descriptions separating optional/mandatory/in-app notifications, and interactive owner preview at `design-previews/email-digest/settings-enabled-preview.html`. Verified **`12/12`** `notifications.test_digest` tests (`17.138s`, `0` system check issues) + isolated enabled/disabled script (`ALL_ENABLED_AND_DISABLED_CHECKS_PASSED`).
* **28 Dec 2026 - Consolidated Production PR #7 🔷 PR RAISED:** Committed `398e3be` (`52` files) + SEO (`95b9c91`, `910de6c`), pushed `staging/production-improvements`, and opened **[PR #7](https://github.com/yash-14-web/AetherSpace/pull/7)** targeting `main`. Verified `core.tests.CoreViewsTest` (`15/15` w/ `'test'` in `sys.argv`), `notifications.*` (`21/21`), `check --deploy` (`0` issues), `makemigrations --check --dry-run` (`No changes detected`), secret scan (`0` real secrets). `EMAIL_DIGEST_ENABLED=False` and cron remain disabled. STOPPED for final review (no merge/deploy).
* **28 Dec 2026 - PR #7 Final Review Corrections:** Fixed bug & code-review mention metadata (`workspace`, `target_type`, `target_id`, `event_id`), `reverse('tasks:code_review_detail', ...)` URL (+ top-level `reverse` import in `tasks/services.py`), shared atomic `optional_email_quota_slot()` (`pg_advisory_xact_lock` on PG / `threading.Lock` on SQLite, zero migrations, mandatory bypass, failure release & `attempts`-preserving `quota_deferred`), GitHub Actions `env:` input hardening in `.github/workflows/email-digest.yml`, and CodeQL `#114`/`#115` via `_safe_event_log_label()`. Verified `27/27` focused tests + YAML/injection check + `makemigrations --check --dry-run`. Pushing to existing **PR #7** (no merge/deploy/cron).
* **28 Dec 2026 - PR #7 P1 Codex Reply Access Fix (🔵 IMPLEMENTED):** Guarded task & code-review `parent_comment.author` reply notifications, immediate emails, and digest enqueueing in `tasks/views.py` with `_has_active_workspace_access()` reusing centralized `workspaces.permissions.get_workspace_and_membership()` (`is_active`, `approval_status == 'APPROVED'`, `membership.status == ACTIVE`). Verified `bugs/views.py` has no reply notification path. Historical comments/replies preserved. Added regression test for active, suspended, and removed members (`7/7` `PR7ReviewCorrectionsTests`). Pushing to existing **PR #7** (no merge/deploy/cron).
* **28 Dec 2026 - PR #7 P1/P2 Codex Findings & Preventive Audit (🔵 IMPLEMENTED):** Centralized `has_active_workspace_access(user, workspace)` in `workspaces/permissions.py`; fixed P1 (`submit_code_review_decision` pre-notify + `on_commit`), P2 (`/admin-panel/workspace-requests/` → `reverse('admin_panel:workspace_requests')`), and preventive gaps across `tasks/services.py`, `bugs/services.py`, and `meetings/services.py` `on_commit` callbacks. Route-audited all remaining email action URLs (`0` broken). Verified `9/9` `PR7ReviewCorrectionsTests`. Pushing to existing **PR #7** (no merge/deploy/cron).
* **28 Dec 2026 - PR #7 Final Consolidated Codex Review #7–#9 + PG 17 Verification (🟢 CODE COMPLETE / 🟠 SUPABASE SQL UPGRADE PENDING):** Fixed Codex #7 (`reschedule_pending_digests()` w/ `pg_advisory_xact_lock` on freq/time/day/timezone changes), #8 (Platform Admin digest auth + strict DM boundary + `.only()`/`.order_by()` least-privilege fixes + review-only SQL upgrade/rollback scripts `aetherspace_digest_worker_{upgrade,rollback}_admin_cols.sql`), and #9 (`cr_dec:<review_id>:<decision_event_id>`). Verified `ALL_PG17_PR7_FINAL_CHECKS_PASSED` on isolated PG 17 as restricted worker, `DEBUG=False` `check --deploy` clean, `makemigrations --check --dry-run` clean, and CodeQL `#114`/`#115` `fixed`. Pushing to existing **PR #7** (no merge/deploy/prod SQL/cron).
* **28 Dec 2026 - PR #7 Final Consolidated Regression Audit (🟢 83/83 PASS):** All 12 failures in `notifications/test_email.py` confirmed as outdated pre-Phase-1A assertions (no functional/security regressions); updated assertions to match approved stronger behavior (`[CONSOLE_ONLY]`, event-scoped `idempotency_key`, sanitized errors, approved brand copy/colors). Wrapped `profile.save()` + `reschedule_pending_digests()` inside one `pg_advisory_xact_lock` transaction in `user_settings/views.py`. Full `notifications` suite: **`83/83` OK (`107.199s`)**. Resolved all 9 verified Codex threads + 2 CodeQL threads on **PR #7** (**GO** pending merge & owner-approved SQL upgrade).
* **28 Dec 2026 - PR #7 Latest P2 Codex Findings (🟢 FIXED & VERIFIED):** Centralized `is_platform_admin()` in `admin_panel/permissions.py` and restricted actionable `/admin-panel/requests/` access-request in-app notifications & `admin_alert` emails (with fresh DB re-query in `on_commit`) strictly to active Platform Admins/superusers (preserving requester ack). Updated `docs/sql/aetherspace_digest_worker_rollback.sql` to revoke `role, is_superuser` (exact 1:1 GRANT/REVOKE parity). Verified `14/14` `PR7ReviewCorrectionsTests` + **`ALL_PG17_FULL_ROLLBACK_AND_REPROVISION_CHECKS_PASSED`**. Pushed to existing **PR #7** & resolved both threads (no merge/deploy/prod SQL/cron).
* **28 Dec 2026 - PR #7 Root-Cause Audit — Latest 3 Codex Findings (🟢 FIXED & PG 17 VERIFIED):** (1) P1: `pg_advisory_xact_lock` duplicate pending check (`409`) & rate limits (`5/hr`, `10/day`, `429`) in `submit_access_request()`, plus `ADMIN_ALERT_CAP=5` & `DAILY_EMAIL_BUDGET=15` protecting mandatory auth emails (optional partial `UniqueConstraint` noted separately). (2) P2: Centralized `digest_recipient_lock()` wraps `account_settings`, `notification_settings`, `profile_edit_view`, and `reschedule_pending_digests()`. (3) P2: Centralized `_log_email_delivery()` + CRLF-stripping Unicode-safe `_clamp_subject()` (`<=255`) across all 16 `EmailDeliveryLog` call sites. Verified **`ALL_PG17_LATEST3_CHECKS_PASSED`** (`[200, 409]` `db_rows=1`, `logged_len=255 status=SENT`).
* **28 Dec 2026 - PR #7 Atomic Cross-User Access-Request Email Budget (🟢 VERIFIED):** Extracted centralized `_daily_quota_slot()` in `notifications/digest_service.py` backing `optional_email_quota_slot()` and `access_request_email_budget_slot()` (distinct advisory lock namespaces, zero nesting/deadlock). Verified 3-user concurrent PG 17 race (`smtp_calls=1, total_sent=2/2, suppressed=3`, `PASSWORD_RESET` unaffected) + **`88/88` `notifications` suite PASS**. Pushed to existing **PR #7** (no merge/deploy/prod SQL/cron).
