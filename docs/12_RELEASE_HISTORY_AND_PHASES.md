# AetherSpace Release History & Engineering Milestones

This document records the chronological development phases, engineering deliverables, schema migrations, and verification records for AetherSpace.

---

## 1. Phase 1: Core Foundation & Multi-Tenant Workspace Platform

* **Objective**: Build the foundational Django application matching the AetherSpace product blueprint.
* **Key Deliverables**:
  - Custom `accounts.User` with UUID primary keys and 5-digit Contributor IDs (`#####C`).
  - Account approval workflow (`approval_status`: `PENDING` -> `APPROVED`).
  - Multi-tenant `workspaces` app with `@workspace_member_required` decorator and seat quotas (15 seats).
  - Agile `tasks` app: 6-digit numeric tasks (`######`), sprints, subtasks, task activity logs, and PR code reviews (`CR-######`).
  - Defect triage `bugs` app: B-prefix codes (`B-######`), severities (Sev 1–4), repro steps, and bi-directional task linkages.
  - Team `chat` app: Public/private channels, 1-on-1 direct messages, attachments, and emoji reactions.
  - `files` app: Hierarchical folders, file versioning, direct user shares, external resource links, and Supabase Cloud Storage integration.
  - `calendars` app: Milestones, work sessions, formatted agendas, and cross-entity scheduling.
  - `timetracking` app: Live stopwatches, manual entries, and sprint labor accumulation.
  - `notifications` app: Cross-module alerts, unread badges, and `EmailDeliveryLog`.
  - `admin_panel` app: User approval queues, immutable `AuditLog`, system alerts, and full JSON backups.
  - `user_settings` app: Obsidian Dark (`#09090b`) and Clean Light mode switching.
* **Migrations**: `accounts/migrations/0001_initial.py`, `workspaces/migrations/0001_initial.py`, `tasks/migrations/0001_initial.py`, etc.
* **Verification**: Backend unit test suite established; Django check clean.

---

## 2. Phase 2: Jitsi Meet Integration & Hybrid WebRTC

* **Objective**: Replace pure peer-to-peer WebRTC mesh (which caused severe CPU/bandwidth exhaustion on multi-party calls) with a sustainable hybrid architecture using the Jitsi Meet External API.
* **Key Deliverables**:
  - `meetings` app refactored around `Meeting`, `MeetingParticipant`, and `MeetingInvite` models.
  - Jitsi IFrame API embedded in `templates/meetings/meeting_room.html` with obsidian dark styling (`#09090b`).
  - Deterministic Jitsi room naming: `AetherSpace_<workspace_slug>_<meeting_code>_<sha256>`.
  - Daphne ASGI server and Django Channels 4 configured in `aetherspace/asgi.py`.
  - Real-time in-chat call launching from Channels and DMs.
* **Migrations**: `meetings/migrations/0001_initial.py`, `meetings/migrations/0002_*.py`.
* **Verification**: Signaling tests in `tests/test_meeting_webrtc_signaling.py`.

---

## 3. Phase 3: Meet Hub Hardening & Production Readiness

* **Objective**: Harden the Meet Hub conferencing subsystem for production readiness while establishing strict operational safeguards.
* **Key Deliverables**:
  - Formalized 1-on-1 calling state machine in `meetings.models.CallSession` (`RINGING` -> `ACCEPTED` -> `CONNECTED` -> `ENDED`).
  - Added `GlobalCallConsumer` at `ws/calls/global/` to deliver incoming call alerts across any authenticated page.
  - Implemented synthesized Web Audio API ringtone and ringback in `templates/components/incoming_call_modal.html` (zero external audio file dependencies).
  - Enforced operational gating via `core.models.ModuleStatus`: Meet Hub gated under `STATUS_COMING_SOON` to protect normal contributors prior to manual testing.
  - Strict host-only meeting termination controls (`api_end_meeting`).
* **Migrations**: `meetings/migrations/0003_callsession.py`.
* **Verification**: 57 backend tests passing across `meetings` and WebSockets; zero database errors.

---

## 4. Phase 3.1: Meet Hub Manual Verification Failure Remediation

* **Objective**: Remediate 5 critical defects identified by the owner during live two-user interactive testing.
* **Key Deliverables**:
  1. **Chat-Initiated Call Disappearance**: Replaced form submit button races with `type="button"` and `aetherspace:initiate_call` DOM event; added `reconcile_and_prune_stale_calls()` to prevent stale collision blocks; extended modal error retention to 3.0s.
  2. **Phantom Participant Elimination**: Replaced generic "AetherSpace Contributor" label with "Team Member"; replaced static database count badge with dynamic Jitsi API participant listeners.
  3. **Acoustic Feedback Detection**: Implemented `BroadcastChannel` in browser to detect duplicate tabs open to the same room and display an audio feedback warning banner.
  4. **5-Minute Disconnection Warning**: Added room warning notice explaining 8x8's public domain demo limitation; prepared JaaS migration architecture.
  5. **Moderator Login Prompt Diagnosis**: Clarified root cause (8x8 public anti-abuse policy); documented solution via JaaS RS256 JWTs.
* **Migrations**: **0 migrations created** (schema preserved intact per instructions).
* **Verification**: 57/57 tests passing in `meetings` & `tests.test_meeting_webrtc_signaling`; `python manage.py check` reports 0 issues.

---

## 5. Phase 4: Comprehensive System Documentation (Current Phase)

* **Objective**: Author a complete, deeply technical, verified documentation suite covering the entire AetherSpace platform.
* **Key Deliverables**:
  - 16 core documentation chapters (`docs/00_` through `docs/15_`).
  - 14 module technical specifications (`docs/05_MODULES/00_` through `13_`).
  - 9 Mermaid architecture and sequence source files (`docs/diagrams/`).
  - Architecture Decision Records (`docs/decisions/ARCHITECTURE_DECISIONS.md`).
  - Release & Verification Policy (`docs/decisions/RELEASE_AND_VERIFICATION_POLICY.md`).
  - Updated `README.md` and `AGENTS.md` with clear maintenance instructions.
* **Status**: Complete, verified against active codebase.

---

## 6. Phase 5: Analytics Dashboards, Time Tracking Redesign & Email Hardening (Nov 2026)

* **Key Deliverables**:
  - **Workspace & Master Dashboards**: Added 7-week Deliverables Throughput charts, Sprint Velocity, and Active Workload metrics (`workspaces/views.py`).
  - **Time Tracking Redesign**: Rebuilt stopwatch cockpit with live circular SVG timer, manual entry modal, 9 effort categories, task/defect linking, and CSV export (`timetracking/tests.py`, `tests/e2e/timetracking_redesign.spec.ts`).
  - **Email & Token Security**: Configured Brevo SMTP relay with safe `CleanConsoleEmailBackend` development fallback, `SITE_URL` absolute links, and `PASSWORD_RESET_TIMEOUT = 86400` (24-hour cryptographic token expiration).
  - **Calendar & Files RBAC Guard (`M1.8`)**: Hardened `calendar_router` and `files_router` to fail closed (`403 Forbidden`) when users lack active workspace access.

---

## 7. Phase 6: Meet Hub JaaS, Multi-Tab Call Hardening, 3D Landing & Hybrid Docs (Dec 2026)

* **Key Deliverables**:
  - **8x8 JaaS Integration & Multi-Tab Call Ownership Guard**: Implemented RS256 JWT generation (`meetings/test_jaas.py`), multi-tab call ownership locking in `templates/components/incoming_call_modal.html`, and Jitsi `pollTimer` cleanup in `templates/meetings/meeting_room.html` (`91` passing tests across `meetings.test_calls`, `meetings.tests`, `meetings.test_jaas`).
  - **3D WebGL Landing Page Redesign (`M0.6`)**: Replaced static marketing landing page with a Three.js interactive spatial world (`static/js/landing.js`), 3D product showcase tabs, live Time Tracking cockpit visual, and editorial feature storytelling (`25` passing tests in `core.tests`).
  - **Hybrid Documentation Architecture**: Separated public user guides (`docs_public/*.md` rendered automatically at `/docs/`) from internal engineering documentation (`docs/**/*.md` rendered cleanly inside `/internal-docs/` with per-user `can_access_internal_docs` gating), and synced schema/env/release docs (`M6`).

---

## 8. Phase 7: Public Legal & Support System, Workspace Routing & Phase 0 Baseline (Dec 2026)

* **Key Deliverables**:
  - **Public Editorial Pages (`/privacy/`, `/terms/`, `/contact/`)**: Added Privacy Policy, Terms of Service (MIT License attribution, effective date updated to **December 31, 2026**), and Contact & Support pages; wired footer, registration legal consent, login assistance, and error-page support links.
  - **Native Support System (`SUP-####`)**: Implemented `SupportRequest`, `SupportResponse`, `SupportInternalNote`, and `SupportActivity` (`core.0004`, `0005` Supabase RLS lockdown, `0006` optional `workspace` FK), `/support/my-requests/` with in-app follow-up replies, `/admin-panel/support/`, shared transactional helper (`core/support_service.py`), `/workspaces/w/<slug>/support/` workspace-admin triage isolation, and dedicated Workspace-Admin-only email alerts via Brevo (`notifications/email_service.py`).
  - **Phase 0 Sanitization & Tracker Reconciliation (10 Dec 2026)**: Anonymized landing demo identities/screenshot, cleaned personal `DEFAULT_FROM_EMAIL` fallbacks and hardcoded webhook token fallback, reconciled unified **52-item tracker** (`13` Implemented / `25.0%`, `3` In Progress, `36` Not Started, `0` Blocked; `5` unresolved P0 blockers + `M6.3` QA gate), and documented pending `tasks.0011` migration (`choices`-only).
