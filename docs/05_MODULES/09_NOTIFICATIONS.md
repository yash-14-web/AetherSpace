# Module 09: Notifications & Email Audit

## 1. Purpose
Provides real-time cross-module event alerts, unread badge counters, actionable navigation links, and outbound email delivery auditing.

## 2. Implementation Status
* **Status**: **Implemented (Brevo Staging Delivery Pending)**
* **Evidence**: `notifications/models.py`, `notifications/services.py`, `notifications/views.py`, `notifications/tests.py`.

## 3. Main User Workflows
1. **Event Trigger**: Actions across AetherSpace automatically generate notifications:
   - Task assigned or status changed.
   - Bug assigned or prioritized.
   - Chat mention (@user) or DM received.
   - Meeting scheduled or call ringing.
   - File shared or workspace invitation sent.
2. **Universal Header Alert**: User sees unread badge count in the universal top header. Clicking the bell opens the notifications drawer.
3. **Actionable Navigation**: User clicks a notification card; system marks it as read and redirects immediately to the relevant resource (`action_url`).
4. **Mark All Read / Filter**: Users can filter by category (Task, Bug, Mention, Meeting, File, System) or click "Mark All as Read".
5. **Email Delivery**: Critical events dispatch background emails, recording full delivery status in `EmailDeliveryLog`.

## 4. User Roles & Permissions
* **All Authenticated Users**: Can view, filter, and mark their own notifications as read.
* **Platform Admin**: Can inspect platform-wide `EmailDeliveryLog` records in the Admin Panel to diagnose failed delivery attempts.

<details markdown="1">
<summary>Technical Reference: Notification Templates, URLs, Views, Email Dispatchers & Models</summary>

## 5. Pages & Templates
* `templates/notifications/notification_list.html`: Full notifications center with category tabs.
* `templates/components/header.html`: Universal top bar notification popover dropdown.
* `templates/admin_panel/email_logs.html`: Admin email delivery audit table.

## 6. URLs, Views, Services & Models
* **URLs**: `notifications/urls.py` (`notification_list`, `mark_as_read`, `mark_all_read`).
* **Views**: `notifications/views.py` (`notification_list_view`, `mark_as_read_api`).
* **Services**: `notifications/services.py` (`create_notification()`, `dispatch_email_notification()`), `notifications/email_service.py` (`send_notification_email()`, `send_task_assigned_email()`, `send_bug_assigned_email()`, `send_password_reset_email()`, `send_email_verification_email()`, `send_workspace_invitation_email()`, `send_calendar_event_email()`, `send_meeting_scheduled_email()`, `send_meeting_status_email()`, `send_account_approved_email()`, `send_account_status_email()`, `send_mention_email()`, `send_meet_restriction_email()`, `send_meet_appeal_email()`, `send_mau_threshold_alert_email()`).
* **Models**: `Notification`, `EmailDeliveryLog`.

## 7. Business Rules & Invariants
* Self-Notification Suppression: Users never receive notifications for actions they perform themselves (e.g. assigning a task to oneself).
* Safe Action URLs: `action_url` values are strictly relative paths (`/tasks/w/<slug>/<task_code>/`, `/bugs/w/<slug>/<bug_code>/`, etc.) or verified `SITE_URL`-prefixed domain routes to prevent open-redirect vulnerabilities.
* Email Delivery Auditing: `EmailDeliveryLog` records timestamps, event types, recipient emails, and delivery status (`SENT`, `FAILED`, `SUPPRESSED`) without logging sensitive passwords or tokens.
* Token Expiration & Security: Password reset and account email verification tokens expire after `PASSWORD_RESET_TIMEOUT` (`86400` seconds = 24 hours). Email verification tokens bind `user.email` in the hash so changing email invalidates prior links. Raw dev preview links (`reset_url`, `verify_url`, `invite_url`) are only exposed in session/flash/logs when `DEBUG=True`.
* Automatic Account & Admin Triggers: `accounts.views.register_view` dispatches initial verification emails on registration, and `admin_panel.views.resend_invitation` rotates the invitation token, extends expiry by 7 days, and dispatches `send_workspace_invitation_email`.

## 8. Database Relationships
* `Notification` belongs to recipient `accounts.User` (CASCADE).
* `Notification` optionally references actor `accounts.User` (SET_NULL) and `workspaces.Workspace` (CASCADE).

## 9. API & WebSocket Interactions
* `POST /notifications/api/<id>/read/`: Asynchronous mark-as-read API.
* `POST /notifications/api/mark-all-read/`: Batch update API.

## 10. Notifications & Integrations
* Listens to model signals and service methods across Tasks, Bugs, Meetings, Chat, and Files.

## 11. Error States & Edge Cases
* Marking someone else's notification as read -> `403 Forbidden`.
* Disconnected SMTP host -> Catches exception, sets `EmailDeliveryLog.status = FAILED`, and records sanitized error message without crashing the user's request.

## 12. Tests & Verification Evidence
* `notifications/tests.py`: Unit tests for notification creation, self-notification suppression, category filtering, and email audit logging.

## 13. Known Limitations
* Push notifications via browser Web Push API (Service Workers) are not currently enabled; notifications rely on in-app alerts and email.

## 14. Future Work
* Native Web Push API integration for desktop and mobile browsers.

---

## Calendar & Meet Hub Email Invitations (`EML-01`–`04`)

* **Calendar & Meet Dispatchers:** `send_calendar_event_email()`, `send_meeting_scheduled_email()`, and `send_meeting_status_email()` in `notifications/email_service.py` render `templates/emails/calendar_event.html`/`.txt` and `templates/emails/meeting_event.html`/`.txt` extending `emails/base_email.html`.
* **Timezone & Schedule Diffs:** `_format_schedule_context()` renders local timezone (`Asia/Kolkata`) alongside `UTC` and displays previous vs. updated times on rescheduled events.
* **Signed RSVP Links & Anti-Duplicate Guards:** `_build_rsvp_context()` attaches signed Yes/Maybe/No links (`/calendar/rsvp/<token>/`) for active invitations/updates/additions (omitted on cancellations/removals). All dispatchers enforce `should_send_email_to_user()` (`meeting_reminders`), 60s `is_duplicate_email()` suppression, `EmailDeliveryLog` logging, `transaction.on_commit()` execution, and `_syncing_from_calendar` deduplication.

</details>

---

## Production Email System Improvements (`27 Dec 2026`, `staging/production-improvements`)

- **Phase 1A (`MAIL-01`, `MAIL-02`, `MAIL-03`, `MAIL-05` — Implemented, Awaiting Owner Verification):**
  - Centralized `normalize_account_status()` & `_get_account_status_spec()` in `notifications/email_service.py` covering all 7 owner-approved lifecycle states (`EMAIL_VERIFICATION`, `PENDING_APPROVAL`, `APPROVED`, `REJECTED`, `SUSPENDED`, `DEACTIVATED`, `REACTIVATED`) plus safe `UNKNOWN` fallback (never renders approval wording for rejected, suspended, deactivated, or unknown states).
  - Created `templates/emails/access_request.html` & `.txt` + `send_access_request_email()` & `notify_access_request_submitted()` for all 5 approved access-request scenarios (`submitted`, `admin_alert`, `approved`, `rejected`, `temp_grant` with expiry). Never exposes internal reviewer notes (`admin_note`).
  - Wired `transaction.on_commit` triggers in `accounts/views.py:verify_email_confirm_view`, `workspaces/views.py:submit_access_request`, and `admin_panel/views.py` (`toggle_user_active`, `decide_workspace_request`).
  - Removed duplicated `{{ site_url }}{{ action_url }}` concatenation and `|default:'http://127.0.0.1:8000'` fallbacks across all 9 affected `.txt` templates (`account_status`, `bug_assigned`, `calendar_event`, `general_notification`, `meeting_event`, `mention_notification`, `support_admin_alert`, `task_assigned`, `workspace_invite`) plus `password_reset.txt` and `verification.txt`.
  - Delivery reliability: validates backend return count (`0` accepted → `FAILED`, never `SENT`), classifies console/local backends as `SUPPRESSED` (`[CONSOLE_ONLY]`), marks SMTP-accepted messages as `[SMTP_ACCEPTED]` (inbox delivery unconfirmed), sanitizes logged exception messages, and replaces blind 60s subject/recipient suppression with hashed event-scoped `idempotency_key`.
  - Mandatory transactional bypass expanded to include account lifecycle decisions and essential access decisions alongside password reset, email verification, and support notifications.
- **Phase 1B (`MAIL-DIG-01`–`05` — Implemented Locally & `notifications.0004` Applied to Supabase `27 Dec 2026`, `EMAIL_DIGEST_ENABLED=False`, Cron Disabled):**
  - Additive models `EmailDigestItem`, `EmailDigestRun`, and `EmailDeliveryLog.idempotency_key` (`DEFAULT ''::character varying`, `64` rows intact) with PostgreSQL RLS (`True`) + `0` grants to `PUBLIC`/`anon`/`authenticated` (`notifications.0004` `[X]`, applied with `lock_timeout='5s'`).
  - **Isolated PostgreSQL 17 full suite PASSED (`127.0.0.1:55433/aetherspace_pg_verify`, cleaned up):** migrate apply/reverse/re-apply, RLS + `0` grants + compat insert, 5 distinct mentions + dedup, 2-thread `SKIP LOCKED` (`[(0,0,0), (1,5,1)]`), producer routing, membership revocation (`MembershipStatus.SUSPENDED`), feature-flag rollback, stale-claim recovery, quota protection (`272/270` cap, mandatory bypass), and all frequency preferences.
  - Durable service `notifications/digest_service.py`: preserves `weekly`/`immediate`/`disabled`, supports `15m`/`hourly`/`daily` (user timezone) + `never`, distinct-mention SHA-256 `dedup_key`, atomic per-recipient `select_for_update(skip_locked=True)` batch claiming, bounded retries (`5` attempts w/ exponential backoff), stale-claim crash recovery (`>15m` via `EmailDeliveryLog.idempotency_key`, documented as bounded at-least-once across hard SMTP crash), shared Brevo soft quota (`270/300`), DM snippet redaction, and `30/60/90`-day cleanup.
  - Management command `send_email_digests` (`--dry-run`, `--limit`, `--cleanup-days`).
  - Approved templates `templates/emails/digest_email.html`/`.txt`, updated `settings/notifications.html`, and Platform Admin telemetry inside `admin_panel/integrations/integrations.html`.
  - Feature flag `EMAIL_DIGEST_ENABLED` (default `False` in `aetherspace/settings.py`, documented in `.env.example`) gates all optional email routing via `_route_optional_email()`. When `False`, legacy preferences (`immediate`/`daily`/`weekly`) preserve pre-release immediate delivery, `never`/`disabled` remain suppressed, and already-saved `15m`/`hourly` choices are paused safely (`[DIGEST_PAUSED_ROLLBACK]`, never discarding pending rows or blasting instant emails). `NotificationPreferencesForm` hides unavailable `15m`/`hourly` options while disabled (preserving any existing saved value during rollback).
  - Wired producers: `send_task_assigned_email`, `send_bug_assigned_email`, `send_mention_email` (with `event_id` preserving distinct mentions on the same entity), `send_code_review_email` (`tasks/services.py` request & decision), and `send_comment_email` (`tasks/views.py` reply notifications excluding actor & `@mentioned` users). Helper `send_workspace_activity_email` is ready (no existing workspace-activity email producer yet). Meetings, calendar events, workspace invitations, and mandatory security/account/access/support emails remain immediate.
  - **Isolated PostgreSQL 17 verification (`27 Dec 2026`, `127.0.0.1:55433/aetherspace_pg_verify`, cleaned up):** Passed `migrate` apply/reverse/re-apply (`0004→0003→0004`), RLS `True` on both tables, `0` grants to `PUBLIC`/`anon`/`authenticated`, `EmailDeliveryLog` backward-compat `INSERT` (`default=''::character varying`), 5 distinct mentions + dedup, **real 2-thread `SKIP LOCKED` concurrency (`results=[(0,0,0), (1,5,1)]`)**, and producer routing + self-notification exclusion. *(Revocation/rollback/recovery/quota/frequency passed on isolated SQLite `notifications.test_digest`; PG script exited on test typo `MembershipStatus.REMOVED` before reaching those lines.)*
- **Phase 1B Final UI & Functional Improvements (`27 Dec 2026`, `staging/production-improvements`):**
  - **Conditional Delivery Fields (`templates/settings/notifications.html`):** Alpine.js `x-show` hides delivery time & weekday for `Immediate`, `Every 15 minutes`, `Hourly`, and `Never`; shows preferred time for `Daily Digest`; shows both preferred weekday (`Monday`–`Sunday`, default `Monday`) and time for `Weekly Digest`. Hidden inputs stay in DOM and view preserves saved `daily_digest_time`/`weekly_digest_day` across switches.
  - **Weekly Delivery Day Scheduling (`user_settings/forms.py`, `user_settings/views.py`, `notifications/digest_service.py`):** Stored in `UserProfile.preferences['notifications']['weekly_digest_day']` (zero migrations). `normalize_weekly_digest_day()` defaults to `'monday'`; `compute_next_scheduled_for()` schedules in the user's configured timezone (`_get_user_tz`).
  - **Workspace Activity Toggle:** Disabled in UI with subtle `Coming soon` badge until workspace-activity email producers are implemented; existing saved preference is preserved on POST.
  - **Simplified Dropdown & Copy:** Dropdown labels simplified to `Immediate`, `Every 15 minutes`, `Hourly`, `Daily Digest`, `Weekly Digest`, `Never` with dynamic explanatory text below reflecting `EMAIL_DIGEST_ENABLED` state, simplified amber scheduling notice, accurate subscription descriptions, and explicit separation of optional emails, mandatory emails, and in-app notifications.
  - **Owner Preview:** Standalone interactive preview created at `design-previews/email-digest/settings-enabled-preview.html` (no DB writes, no real emails, Light/Dark & Flag toggle).
- **Phase 1C & Phase 1C.1 (`27 Dec 2026`, `staging/production-improvements`):**
  - **Phase 1C Batch A (`4/4`) & Batch B (`7/7`):** Owner-verified delivered to Gmail Primary inbox (`11/11` total, desktop appearance approved). Added centralized hidden preheader text (`base_email.html`, `email_service.py`), workspace→entity digest grouping (`digest_service.py`, `digest_email.html`/`.txt`), `14px`–`15px` readability & long-text wrapping, and fixed `CodeReviewRequest` `task__workspace_id` lookup.
  - **Phase 1C.1 Brevo Provider Monitoring (`notifications/brevo_client.py`, `admin_panel/views.py`, `admin_panel/urls.py`, `templates/admin_panel/integrations/integrations.html`):** 🟢 **OWNER APPROVED & MANUALLY VERIFIED.** Server-side read-only HTTPS GET client (`3s` timeout, TLS verified, `BREVO_API_KEY` from env only, `Account: Read` + `Transactional Email: Read`), stripping all personal fields. **Both account and date-keyed stats cached for `15m`** in Redis (synchronized on manual refresh) with `7d` stale outage snapshot, atomic refresh lock, and CSRF-protected `POST /admin-panel/integrations/brevo/refresh/` (`60s` cooldown, Platform Admin only). Integrated owner-approved **Overview / Brevo / AetherSpace** tabs inside `/admin-panel/integrations/`, keeping provider counts strictly separate from local `EmailDeliveryLog` counts and displaying unavailable metrics as `—`. Added `BREVO_API_KEY=` and `BREVO_DAILY_LIMIT=300` placeholders to `.env.example`.
  - **Phase 1D Scheduler Prep & Least-Privilege Role (`aetherspace_digest_worker`):** 🟢 **Created on Supabase (`LOGIN` enabled & verified over TLS 1.3, `NOBYPASSRLS`, 14 targeted RLS policies, `64` `EmailDeliveryLog` rows intact, app role `postgres` unaffected).** GitHub Environment `email-digest` (`main`-only) configured with all **12 variables + 4 secrets** (`EMAIL_DIGEST_ENABLED=False`). Actions pinned to verified 40-char commit SHAs (`actions/checkout`, `actions/setup-python`). Workflow `.github/workflows/email-digest.yml` remains 🟠 **DISABLED pending consolidated PR merge & owner activation approval**.
  - **PR #7 Final Review Hardening (`28 Dec 2026`):** Bug & code-review comment mentions now pass `workspace`, `target_type`, `target_id`, and unique `event_id` for pre-dispatch access revalidation; `create_code_review_request` uses `reverse('tasks:code_review_detail', ...)`; shared atomic `optional_email_quota_slot()` serializes immediate + digest optional sends (`pg_advisory_xact_lock` on PostgreSQL, `threading.Lock` on SQLite, releasing failed sends without burning quota, mandatory emails bypass, post-claim `quota_deferred` preserves retry `attempts`); GitHub Actions workflow passes `inputs.limit`/`inputs.dry_run`/`github.event_name` solely via `env:`; and `_safe_event_log_label()` resolves CodeQL alerts `#114` & `#115` with zero sensitive event/token/email logging.
  - **PR #7 P1 Codex Reply Access Fix (`28 Dec 2026`):** 🔵 **IMPLEMENTED** — Added `_has_active_workspace_access()` reusing centralized `workspaces.permissions.get_workspace_and_membership()` (plus `is_active`, `approval_status == 'APPROVED'`, and `membership.status == ACTIVE`) before creating in-app notifications, sending immediate emails, or enqueueing digest items for `parent_comment.author` in both `tasks/views.py` task and code-review comment reply handlers (bug comments have no `parent_comment` reply notification path). Historical comments & replies remain preserved.
  - **PR #7 P1/P2 Codex Preventive Hardening (`28 Dec 2026`):** 🔵 **IMPLEMENTED** — Promoted `has_active_workspace_access(user, workspace)` to `workspaces/permissions.py` as the single centralized authorization predicate and enforced it across `tasks/views.py` replies, `tasks/services.py` (`submit_code_review_decision` pre-notify + `on_commit`, `create_code_review_request` `on_commit`, `create_task`/`update_task` assignment), `bugs/services.py` (`create_bug`/`update_bug` assignment), and `meetings/services.py` (`schedule_meeting`/`cancel_meeting` `on_commit`). Replaced broken `/admin-panel/workspace-requests/` in `notifications/email_service.py` with `reverse('admin_panel:workspace_requests')` (`/admin-panel/requests/`); audited all other email action URLs cleanly against registered Django routes.
  - **PR #7 Final Consolidated Codex Corrections (`28 Dec 2026`):** 🟢 **IMPLEMENTED & VERIFIED** — (1) `reschedule_pending_digests()` in `notifications/digest_service.py` (under per-recipient `pg_advisory_xact_lock`) recalculates `PENDING` items on frequency, daily time, weekly day (`user_settings/views.py`), and timezone (`accounts/views.py`) changes; `instant` sets `scheduled_for=now` for one consolidated digest; `never` preserves rows safely un-emailed (`[OPTED_OUT]`). (2) `_revalidate_item_access()` now reuses `has_active_workspace_access()` preserving legitimate Platform Admin/superuser access (strictly blocking private DMs & suspended/removed/inactive users), adds `role`/`is_superuser` to `user_cols`, and catches malformed target IDs (`[TARGET_INVALID]`). Additive review-only SQL scripts added at `docs/sql/aetherspace_digest_worker_upgrade_admin_cols.sql` and `docs/sql/aetherspace_digest_worker_rollback_admin_cols.sql`. (3) `submit_code_review_decision()` uses unique `decision_event.id` (`cr_dec:<review_id>:<decision_event_id>`) so repeated `CHANGES_REQUESTED` submissions are never dropped.
  - **PR #7 Root-Cause Abuse Prevention, Timezone Lock & Subject Clamping (`28 Dec 2026`):** 🟢 **IMPLEMENTED & VERIFIED** — (1) `workspaces/views.py:submit_access_request()` enforces concurrency-safe duplicate pending checks (`409`) and configurable per-user rate limits (`ACCESS_REQUEST_RATE_LIMIT_PER_HOUR=5`, `PER_DAY=10`, `429`) via `pg_advisory_xact_lock`, plus `notify_access_request_submitted()` enforces `ACCESS_REQUEST_ADMIN_ALERT_CAP=5` and atomic cross-user `access_request_email_budget_slot()` (`ACCESS_REQUEST_DAILY_EMAIL_BUDGET=15`, reusing centralized `_daily_quota_slot()` with distinct lock namespace `access_request_email_budget:<date>`, zero nesting with optional quota, zero deadlock risk) protecting password-reset/verification capacity. (2) Centralized `digest_recipient_lock()` wraps ALL timezone/preference save paths (`user_settings/views.py:account_settings()`, `notification_settings()`, `accounts/views.py:profile_edit_view()`, and `reschedule_pending_digests()`). (3) Centralized `_log_email_delivery()` + CRLF-stripping Unicode-safe `_clamp_subject()` (`<=255`) guards all 16 `EmailDeliveryLog.objects.create()` call sites. Verified **`ALL_PG17_LATEST3_CHECKS_PASSED`**, **`ALL_PG17_AR_BUDGET_CONCURRENCY_CHECKS_PASSED`** (`smtp_calls=1, total_sent=2/2, suppressed=3`), and **`88/88`** `notifications` tests.

- 28 Dec 2026 — PR #7 (`452c849`): 🟢 **COMPLETED / VERIFIED — TARGET SCOPE & REJECTED UPLOAD FIX**. Target-scoped access-request deduplication now includes the exact trimmed `target_resource_id` alongside requester, workspace/global scope, action and pending status. Different targets are allowed within the unchanged per-user limits; repeated targets return 409, overlong targets return 400, and evidence storage is deferred until duplicate/rate checks pass. No schema migration or authorization expansion. Verified on head `639382c` by the complete `notifications` regression suite (`95/95` passing in `112.484s`, `0` system check issues), isolated Django 5.2/SQLite handler verification (`200/409/400/200/429`), `check --deploy` (`0` issues), and `makemigrations --check --dry-run` (`No changes detected`).

- 28 Dec 2026 — PR #7 (`639382c`): 🟢 **COMPLETED / VERIFIED — POSTGRESQL MIGRATION PORTABILITY (P2)**. `notifications.0004` now discovers optional Supabase API roles before revoking privileges from each, while enabling RLS and revoking `PUBLIC` unconditionally for both digest tables. Existing Supabase installations retain the same protections; standalone PostgreSQL no longer attempts revocations from missing roles. Verified with six isolated mocked-cursor unit tests **and** real isolated PostgreSQL 17.12 matrix (`ALL_PG17_NOTIF0004_ROLE_MATRIX_CHECKS_PASSED` across `none`, `anon_only`, `auth_only`, and `both`: `RLS=true`, `PUBLIC=0`, present roles=`0`, `idempotency_key` default `''::character varying`, rollback to `0003` -> `tables=0`, reapply to `0004`). Complete `notifications` suite passed `95/95`. *(Pre-existing unrelated note: `chat.0005` assumes Supabase roles `anon`/`authenticated` on brand-new standalone PostgreSQL clusters; out of scope for PR #7.)* No production SQL or scheduler activation; existing applied Supabase migration requires no re-run.

- 28 Dec 2026 — PR #7 (Final 3 Codex Root-Cause Fixes): 🟢 **COMPLETED / VERIFIED**. (1) **P1 (`notifications/digest_service.py`):** Added `_build_batch_access_context()` using `.values_list()` strictly within least-privilege worker grants (safe UUID parsing, `has_active_workspace_access` / Platform Admin / private channel / strict DM isolation preserved) and batched skipped & retry `UPDATE`s by reason/attempt count. Verified **2 SELECT queries** for 500 same-target items and **51 total SQL queries** across 509 items / 2 recipients on isolated PG 17 as `aetherspace_digest_worker`. (2) **P2 (`notifications/brevo_client.py`, `admin_panel/views.py`):** Added `CACHE_KEY_LAST_FAILURE` + `CACHE_KEY_ACCOUNT_BACKOFF` (`60s`), `from_cooldown` flag, and unconditional lock return so cooldown and concurrent-refresh locks hold even with zero cached snapshot, and `POST /refresh/` → `302` → `GET /integrations/` triggers **0** extra upstream calls while never rendering unavailable metrics as zero. (3) **P2 (`notifications/email_service.py`, `digest_service.py`, `send_email_digests.py`, `.github/workflows/email-digest.yml`):** Added `_get_real_smtp_block_reason()` across all 4 layers (workflow pre-flight, command `CommandError`, early `process_due_digests()` abort with `ABORTED` run leaving queued items `PENDING` / `attempts=0`, and `_send_notification_email_with_status()` defense-in-depth returning `(False, 'backend_unavailable')`), preserving dev previews and mandatory transactional behavior. Verified **`100/100` `notifications` tests** (`129.541s`, `0` issues), **`ALL_PG17_CODEX_FINAL3_CHECKS_PASSED`**, `check --deploy` (`0` issues), and `makemigrations --check --dry-run` (`No changes detected`).
