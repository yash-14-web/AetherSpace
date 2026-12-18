# AetherSpace Product Overview

## 1. Product Vision & Mission

**AetherSpace** is a unified team collaboration and agile execution workspace platform designed specifically for **small, focused product engineering teams**.

Small, fast-moving software teams frequently struggle with fragmented software stacks:
- **Jira** for tasks and sprints (heavyweight, complex configuration, high latency)
- **Slack** for real-time team communication (distracting context switching)
- **Google Drive / Notion** for shared design assets and files
- **Google Meet / Zoom** for standup calls and peer reviews

AetherSpace consolidates these mission-critical functions into a single, cohesive, lightning-fast platform built with clean ergonomics, obsidian dark aesthetics, and zero enterprise bloat.

---

## 2. Core Capabilities Matrix

| Module | Core Purpose | Verification Status |
|---|---|---|---|
| **Workspaces & Membership** | Multi-tenant isolation for distinct initiatives and teams; active seat limits (15 default) and storage quotas managed by Platform Admins. | **Implemented (`M1.5` Platform Admin Quotas; Runtime Quota QA Pending)** |
| **Dashboards** | Multi-tiered operational views: Master Dashboard (cross-workspace), Workspace Dashboard, and Admin Dashboard. | **Owner Accepted (Cross-User Staging QA Pending)** |
| **Task Management** | Agile sprint planning, 6-digit task tracking (`######`), optional subtasks, activity logs, and independent PR code reviews (`CR-######`). | **Implemented (`M1.9`/`M2.1`/`M2.2` Staging QA Pending)** |
| **Bug Tracking** | Defect triage with B-prefix IDs (`B-######`), severities (Sev 1–4), repro steps, and direct bi-directional task linkage. | **Owner Verified (`M3.1` Private Evidence)** |
| **Chat & Messaging** | Persistent channels (`#general`, `#dev`), 1-on-1 direct messages, private attachments, message edit/delete, read receipts, unified compact nav (`CHAT-UI-01`), and live WebSockets. | **Owner Approved (`CHAT-UI-01` V2; XSS & Multi-User QA Pending)** |
| **Meet Hub** | Standup & instant video rooms (`600s` empty grace), 1-on-1/channel calling (`CALL-CC`), `Ready_State.mp3` ringtone, `M3.7` derived presence, and 31-day governance restrictions. | **Implemented (`GOV-01`–`03` Approved; Multi-User Staging QA Pending; `GOV-04` Deferred)** |
| **Calendar & Events** | Team milestones, task deadlines, sprint cadences, work sessions, formatted agendas, Meet sync (`M3.4`), and signed 72h email RSVP (`EML-01`–`04`). | **Implemented (`M3.4` & `EML-01`–`04` Staging E2E Pending)** |
| **Files & Storage** | Hierarchical folders, versioning, direct shares, Trash + outbox quota accounting, external URL links, and dual-bucket cloud storage. | **Owner Verified (`M3.1` Closed; `M1.5` Runtime Quota Checks Pending)** |
| **Time Tracking** | Real-time live stopwatches, manual time logs against 6-digit tasks and `B-######` defects, and sprint labor accumulation analytics. | **Implemented & 100% E2E Verified** |
| **Notifications** | Real-time in-app alerts, unread badges, and Brevo transactional + Calendar/Meet RSVP email delivery audit logs. | **Implemented (Brevo Staging Delivery Pending)** |
| **Profile & People** | Team member directory, immutable Contributor IDs (`#####C`), `M3.7` derived availability statuses, and universal hover cards. | **Implemented (`M3.7` Single-User Verified; Cross-User Pending)** |
| **Administration** | User registration approvals, audit logs, security alerts, Platform Admin quota & Meet Governance console, `7d` requests, and Excel workspace backups. | **Owner Accepted (Live Staging Checks Pending)** |
| **Settings & Themes** | User preferences, notification preferences, timezone display, Obsidian Dark vs Clean Light themes, and password updates. | **Implemented and Tested** |

<details markdown="1">
<summary>Technical Reference: Authoritative Django App Locations & Evidence Modules</summary>

* `workspaces/`: `models.py`, `views.py`, `permissions.py`, `tests.py`
* `tasks/`: `models.py`, `views.py`, `services.py`, `tests.py`
* `bugs/`: `models.py`, `views.py`, `forms.py`, `services.py`, `tests.py`
* `chat/`: `models.py`, `consumers.py`, `views.py`, `services.py`, `tests.py`
* `meetings/`: `models.py`, `consumers.py`, `views.py`, `services.py`, `governance.py`, `tests.py`
* `calendars/`: `models.py`, `views.py`, `services.py`, `tests.py`
* `files/`: `models.py`, `views.py`, `services.py`, `tests.py`
* `timetracking/`: `models.py`, `views.py`, `tests.py`
* `notifications/`: `models.py`, `services.py`, `email_service.py`, `tests.py`
* `accounts/`: `models.py`, `views.py`, `tests.py`
* `admin_panel/`: `models.py`, `views.py`, `services.py`, `backup_service.py`, `tests.py`
* `user_settings/`: `views.py`, `forms.py`, `tests.py`

</details>

---

## 3. User Roles & Permission Hierarchy

AetherSpace employs a strict two-tier permission model: **Platform Roles** and **Workspace Roles**.

### Platform Roles (Global System Scope)
* **Administrator (`ADMIN`)**: Platform governance, user registration approvals, audit log inspection, system alerts, backups, and feature gate controls (`ModuleStatus`).
* **Contributor (`CONTRIBUTOR`)**: Standard authenticated member capable of joining and collaborating within workspaces to which they are assigned.

### Workspace Roles (Workspace Scope)
* **Workspace Admin**: Can modify workspace settings, invite members, manage quotas, approve access requests, and archive the workspace.
* **Workspace Manager**: Can create sprints, reassign tasks and bugs, schedule team meetings, and coordinate cross-workspace deliverables.
* **Workspace Contributor**: Can view workspace content, work on assigned tasks, log time, report bugs, send chat messages, and join meetings.

---

## 4. Key User Journeys

### Journey 1: Team Member Registration & Onboarding
1. User navigates to `/auth/register/` and submits email, full name, and password.
2. System auto-generates a unique 5-digit Contributor ID (`#####C`, e.g. `26457C`).
3. User account is assigned `approval_status = PENDING`.
4. Platform Administrator reviews pending users in the Admin Panel User Directory (`/admin-panel/users/`) and approves the account.
5. User logs in at `/auth/login/` with their Contributor ID and is admitted to their assigned workspaces.

### Journey 2: Agile Sprint & Task Execution
1. Manager creates a new Sprint (e.g. "Sprint 04 - Auth & Meet Hardening") in the Workspace.
2. Contributor creates Task `619347` assigned to the sprint.
3. Contributor starts live timer from the task card or Time Tracking rail; elapsed seconds accumulate.
4. Contributor opens a GitHub Pull Request and creates a Code Review Request (`CR-619347`).
5. Reviewer approves; Task transitions from `IN_PROGRESS` -> `CODE_REVIEW` -> `TESTING` -> `DONE`.

### Journey 3: Defect Discovery & Triage
1. QA Contributor identifies an issue during testing and clicks "Raise Bug".
2. System allocates a collision-safe ID: `B-882316` and tags severity (`SEV2 - Major`).
3. Contributor links `B-882316` directly to Task `619347`.
4. The defect appears in the linked task's connected bugs panel, keeping backlog context synchronized.

---

## 5. Technology Stack Summary

| Layer | Technology |
|---|---|
| **Frontend** | Django Templates (HTML5), Tailwind CSS (v3), Alpine.js (v3) |
| **Backend** | Python 3.12+ / 3.13, Django 5.2 LTS (`staging/meet-hub-test`) |
| **Real-Time** | Django Channels 4 + Daphne ASGI |
| **Database** | PostgreSQL 15+ hosted on Supabase Cloud (Mumbai) |
| **Storage** | Supabase Storage (`aetherspace-private` private bucket + `'Aether Space 1'` public branding) |
| **Cache & Rate Limits** | Upstash Redis (`rediss://` TLS) |
| **Media Engine** | Jitsi Meet External API (`meet.jit.si` / `8x8.vc` JaaS RS256 JWT) |
| **Production Host** | Render Cloud Web Service (Singapore) |

---

## 6. Known Limitations & Release Status Distinction

1. **All 8 Platform Modules Available in Runtime (`core.ModuleStatus`)**: All 8 platform modules (`meetings`, `chat`, `calendars`, `files`, `tasks`, `bugs`, `notifications`, `timetracking`) currently hold `AVAILABLE` status. Multi-user live verification (`CALL-CC`, `M3.7`, `EML-01`–`04`, `Admin`, and `M1.5` quota runtime scenarios) remains queued for staging QA (`DEP-GATE`), while `GOV-04` (8x8 JaaS webhooks) is deferred.
2. **Public Jitsi Timeout**: Without 8x8 JaaS RS256 credentials configured, fallback embeds on public `meet.jit.si` enforce a 5-minute demo cap and moderator login prompt. Production JaaS (`8x8.vc`) eliminates this restriction.
3. **Storage Quota & Accounting**: Workspace storage quotas default to `50 MB` per workspace (`M1.5` Platform Admin-only modifications) within the Supabase Free `1 GB` bucket cap. Active files, historical versions, Trash items, Chat attachments, and unresolved physical deletions count toward quota; external links (Figma, GitHub, Notion) consume `0` bytes.
