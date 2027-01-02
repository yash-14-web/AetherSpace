# Module 12: Administration & System Governance

## 1. Purpose
Provides platform-level governance, user registration approval queues, immutable security audit logging (`AuditLog`), actionable system alerts, module feature gating, and database backup exports.

## 2. Implementation Status
* **Status**: **Owner Accepted (`ADM-PHASE-A/B`); `ADM-FIN-01`–`04` Owner Verified (`20 Dec 2026`)**
* **Evidence**: `admin_panel/models.py`, `admin_panel/views.py`, `admin_panel/services.py`, `admin_panel/backup_service.py`, `admin_panel/tests.py`, `design-previews/admin-panel-final-polish/index.html`.
* **Final Pre-Launch Polish (`ADM-FIN-01`–`04`, `20 Dec 2026`)**:
  - **`ADM-FIN-01`**: Exact unsliced Meet Governance pending counts (`open_violations_count`, `pending_appeals_count`) and independent pagination (`hpage`, `vpage`, `apage`, `mpage`, `gpage`, 25/page) across Violations, Appeals, MAU Alerts, Restriction History, and Governance Audit Logs.
  - **`ADM-FIN-02`**: Deduplicated `(bucket, path)` storage breakdown in `StorageSyncService.get_storage_metrics()` matching `files/services.py:get_workspace_storage_metrics()` — surfacing Active Files, Historical Versions (net), Chat Attachments, Trash, Pending Cleanup, and `0 B` external links in `storage_files.html`.
  - **`ADM-FIN-03`**: `StorageSyncService.audit_storage_sync(limit=100)` now probes non-deleted `chat.MessageAttachment` objects (deduplicated, private-bucket fail-closed) and surfaces `chat_audited_count`, `unresolved_outbox_count`, and `unresolved_outbox_bytes`.
  - **`ADM-FIN-04`**: `SystemHealthService.sync_dynamic_alerts()` manages a single workspace-scoped `WARNING` `AdminAlert` (`category=STORAGE`, `title__startswith='Pending storage deletions stuck'`) for unresolved `PendingStorageDeletion` rows with `attempts >= 2`, auto-resolving when cleared without colliding with quota alerts.
  - **Deferred**: `ADM-FIN-05` and `ADM-FUT-01`–`03`.
  - **User Account Deletion Audit (`20 Dec 2026`, Read-Only)**: No permanent account deletion endpoint exists in Admin Panel, Django Admin (`accounts/admin.py` empty), or Account Settings; deactivation (`is_active=False`) is used instead. Of `64` FK relations to `User`, `1` is `PROTECT` (`workspaces.Workspace.owner`), `30` are `SET_NULL`, and `33` are `CASCADE`.

## 3. Main User Workflows
1. **User Management & Approval Queue (`/admin-panel/users/` & `/admin-panel/users/<uuid:user_id>/`)**:
   - Lists registered users with search/approval/role/status filters and live people search (`/admin-panel/api/people-search/`).
   - Admin inspects Contributor ID (`#####C`), active/inactive workspace memberships, role, and registration status.
   - Admin approves (`POST /admin-panel/users/<user_id>/approve/`), re-reviews `REJECTED` accounts, rejects pending registrations (`POST /admin-panel/users/<user_id>/reject/`), updates Platform Role (`POST /admin-panel/users/<user_id>/role/`), toggles account status, or grants Internal Docs access (`POST /admin-panel/users/<user_id>/internal-docs/`).
2. **Audit Log Inspection (`/admin-panel/audit-logs/`)**:
   - Filterable stream (`action`, `status`, `workspace`, `q`) of administrative actions, logins, permission grants, workspace modifications, and membership revocations.
3. **Module Operational Status (`/admin-panel/modules/`)**:
   - Admin controls `ModuleStatus` feature flags (`AVAILABLE`, `MAINTENANCE`, `COMING_SOON`) across all 8 platform modules (`meetings`, `chat`, `calendars`, `files`, `tasks`, `bugs`, `notifications`, `timetracking`).
   - Enforces server-side HTTP 503 blocking via `core.middleware.ModuleMaintenanceMiddleware` and WebSocket consumer maintenance checks (`chat.consumers.ChatConsumer`, `meetings.consumers.MeetingSignalingConsumer`) while preserving essential auth (`/auth/`, `/accounts/`) and admin recovery (`/admin/`, `/admin-panel/`) plus Meet Hub overview banner display.
4. **Database & Workspace Backup / Export (`/admin-panel/backup/`)**:
   - Triggers JSON metadata snapshots (`POST /admin-panel/backup/export/`, transparent `record_counts` & `truncated` indicators) and multi-sheet Excel workspace backups (`admin_panel/backup_service.py` using `openpyxl`, validating `integrity_checksum_sha256`, `storage_bucket`, disabled/enabled `WorkspaceModule` state, `max_seats`, `storage_quota_mb`, and a 2 MB `.xlsx` limit with server-side cache `payload_token`).
5. **System Alerts (`/admin-panel/alerts/`) & Meet Service Governance (`/admin-panel/meet-governance/`)**:
   - Tracks operational alerts (`STORAGE`, `SECURITY`, `BUGS`, `ACCESS`, `SYSTEM`) with debounced evaluation on GET and manual `POST /admin-panel/alerts/sync/`.
   - Manages manual 31-day Meet & Chat Call restrictions, violations, appeals, 10/15/20/23/25 MAU alerts, and Meet Analytics (`/admin-panel/meet-governance/`).
6. **Workspace Membership & Access Request Triage (`/admin-panel/requests/`, `/admin-panel/members/`)**:
   - Lists both `GlobalAccessRequest` and `WorkspaceAccessRequest`, enforces 7-day pending access request expiry and 1–720h custom durations, and revokes workspace memberships (`POST /admin-panel/members/<membership_id>/revoke/`) while preserving historical contributions.
7. **Email Design Previews (`/admin-panel/emails/preview/`)**:
   - Catalog and interactive iframe previewer for transactional, Calendar/Meet RSVP (`EML-01`–`04`), Support, and Meet Governance templates.

## 4. User Roles & Permissions
* **Platform Admin (`User.role == 'ADMIN'` or `is_superuser`)**: Sole authorized audience for `/admin-panel/*`.
* **Non-Admin Users**: Accessing `/admin-panel/*` strictly returns `403 Forbidden` via `@platform_admin_required` (`admin_panel/permissions.py`).

<details markdown="1">
<summary>Technical Reference: Admin Templates, URLs, Services, Models & Phase B Details</summary>

## 5. Pages & Templates
* `templates/admin_panel/dashboard.html`: Executive admin cockpit with key metrics, module gates, shortcuts, and alerts.
* `templates/admin_panel/users/user_list.html` & `user_detail.html`: User management, role/status controls, approval/rejection, and active/inactive memberships.
* `templates/admin_panel/workspaces/workspace_list.html` & `workspace_detail.html`: Deduplicated workspace quota governance, seat allocation, status toggle, and membership revocation.
* `templates/admin_panel/requests/workspace_requests.html` & `members/member_management.html`: Access Request Center and cross-workspace membership management.
* `templates/admin_panel/audit/audit_logs.html`, `alerts/alerts.html`, `activity/activity_monitor.html`, `security/security.html`, `performance/performance.html`, `integrations/integrations.html`.
* `templates/admin_panel/modules/module_list.html`: Module maintenance flags and custom status banners.
* `templates/admin_panel/backup/backup_restore.html`: Workspace Excel export, dry-run preview, transactional restore, and JSON export.
* `templates/admin_panel/meet_governance.html` & `support_requests.html` & `emails/preview_index.html` / `preview_detail.html`.

## 6. URLs, Views, Services & Models
* **URLs (`admin_panel/urls.py`)**: `dashboard`, `user_list`, `user_details`, `approve_user`, `reject_user`, `toggle_user_status`, `update_user_role`, `toggle_internal_docs_access`, `roles_permissions`, `invitations_list`, `resend_invitation`, `revoke_invitation`, `workspace_list`, `workspace_details`, `update_workspace_quota`, `toggle_workspace_status`, `workspace_requests`, `decide_workspace_request`, `member_management`, `revoke_workspace_membership`, `audit_logs`, `system_overview`, `activity_monitor`, `storage_files`, `storage_sync_audit`, `purge_file`, `integrations`, `test_integration`, `security_overview`, `backup_restore`, `export_data`, `export_workspace_backup`, `preview_backup_restore`, `confirm_backup_restore`, `performance_overview`, `alerts_list`, `resolve_alert`, `sync_alerts`, `module_status_list`, `update_module_status`, `email_preview_index`, `email_preview_detail`, `email_preview_render`, `support_requests`, `support_request_detail`, `meet_governance`, `meet_governance_restrict`, `meet_governance_restore`, `meet_governance_violation_decide`, `meet_governance_appeal_decide`.
* **Views (`admin_panel/views.py`)**: `admin_dashboard`, `user_list`, `user_details`, `approve_user`, `reject_user`, `toggle_user_status`, `update_user_role`, `workspace_list`, `workspace_details`, `workspace_requests`, `decide_workspace_request`, `revoke_workspace_membership`, `audit_logs`, `module_status_list`, `update_module_status`, `backup_restore`, `preview_backup_restore`, `confirm_backup_restore`, `meet_governance_dashboard`, `support_requests_list`.
* **Services**: `admin_panel/services.py` (`AuditLogService`, `StorageSyncService`, `SystemHealthService`, `DataExportService`), `admin_panel/backup_service.py` (`WorkspaceBackupService`, `WorkspaceRestoreService`), `admin_panel/email_preview.py`.
* **Models**: `AuditLog`, `AdminAlert`, `core.ModuleStatus`, `workspaces.GlobalAccessRequest`, `workspaces.WorkspaceAccessRequest`, `workspaces.TemporaryAccessGrant`.

## 7. Business Rules & Owner-Approved Governance Policies
* **Pending Access Request Expiry (Owner Approved)**: Unresolved `PENDING` `GlobalAccessRequest` and `WorkspaceAccessRequest` entries expire lazily after **7 days** (while approved `TemporaryAccessGrant` windows expire strictly at `expires_at`).
* **Custom Temporary Access Duration (Owner Approved)**: `CUSTOM` duration approvals validate and bound `custom_hours` to **1–720 hours** (max 30 days) on both backend and UI.
* **Platform Admin Self-Lockout Protection (Owner Approved)**: Platform Admins cannot deactivate, demote, reject, or self-approve their own accounts, nor self-restrict or restrict other active Platform Admins in Meet Governance; the sole active Platform Admin (`role=ADMIN` or `is_superuser=True`) cannot be deactivated or demoted.
* **Authorized Workspace Membership Removal Preserving History (Owner Approved)**: Both Platform Admins (`POST /admin-panel/members/<membership_id>/revoke/`) and Workspace Admins (`workspaces/views.py:remove_member`) may revoke a workspace membership atomically while guarding against removing the sole active workspace admin, revoking active `TemporaryAccessGrant`s for that workspace, recording `WORKSPACE_MEMBERSHIP_REVOKED` audit logs, and preserving all historical tasks, bugs, comments, files, time entries, and messages.
* **Approval History Preservation**: Re-approving an already-`APPROVED` user returns a safe redirect warning without modifying `approved_at`, `approved_by`, or `can_access_internal_docs`; rejected already-`APPROVED` users are blocked cleanly in favor of account deactivation.
* **Strict Audit Immutability & Zero Secret Logging**: `AuditLog` records cannot be updated or deleted through the UI, and `AuditLogService.sanitize_metadata` redacts sensitive keys (`password`, `token`, `secret`, `key`, `auth`, etc.). Superusers bypass approval queues automatically; demoting an Admin revokes `is_staff` and `is_superuser` consistently while keeping username `<= 150` chars.

## 8. Database Relationships
* `AuditLog` optionally references actor `accounts.User` and `workspaces.Workspace` (`SET_NULL`).
* `AdminAlert` optionally references resolved_by `accounts.User` and `workspaces.Workspace` (`SET_NULL`).

## 9. API & WebSocket Interactions
* `GET /admin-panel/api/people-search/`: Platform-wide active user picker endpoint reused by Meet Governance Access & Analytics tabs.
* `POST /admin-panel/modules/<module_key>/update/`: Feature gate toggle endpoint (`AVAILABLE`, `MAINTENANCE`, `COMING_SOON`), enforced across HTTP routes (`ModuleMaintenanceMiddleware`) and Channels WebSockets (`ChatConsumer`, `MeetingSignalingConsumer`).
* `POST /admin-panel/requests/<uuid:request_id>/decision/`, `POST /admin-panel/members/<uuid:membership_id>/revoke/`, `POST /admin-panel/alerts/sync/`, `POST /admin-panel/integrations/<key>/test/`.

## 10. Notifications & Integrations
* Dispatches account status, temporary grant decision, Internal Docs grant, and Support triage notifications/emails; reports honest runtime integration status for Supabase PostgreSQL, dual-bucket Supabase Storage, JaaS / `meet.jit.si`, Upstash Redis / Channels, Email, and WhiteNoise.

## 11. Error States & Edge Cases
* Non-admin user visiting `/admin-panel/*` -> `403 Forbidden`.
* Approving an already-`APPROVED` user -> safe redirect warning leaving approval metadata untouched (`RE-APPROVAL` supported only for `PENDING`/`REJECTED`).
* Oversized (`> 2 MB` or `RequestDataTooBig`) backup upload/confirm, tampered checksum, seat-limit exhaustion, or storage-quota exhaustion -> clean validation failure / full transaction rollback with zero partial DB writes.

## 12. Tests & Verification Evidence
* `admin_panel/tests.py` + `core/tests.py` (`ModuleMaintenanceTests`): **76/76 isolated tests passing** (`AdminPhaseARemediationTests`, `AdminPhaseBRemediationTests`, `AdminPanelRBACAndSecurityTests`, `AdminStorageAndAlertsTests`, `AdminBackupAndRestoreComprehensiveTests`, `AdminAlertsIntegrationsAndAccessRequestTests`, `ModuleMaintenanceTests`) and `python -B manage.py check` (`0` issues).

## 13. Known Limitations
* Excel workspace backup/restore handles relational metadata only; binary objects remain in Supabase Storage (`aetherspace-private` / public branding bucket) and Team Chat is excluded by design. Raw SQLite `manage.py test` hits Postgres-only `RunSQL` RLS statements in `files.0003` / `meetings.0005` unless vendor-guarded during local SQLite test runs.

## 14. Future Work
* `GOV-04` (8x8 JaaS webhooks) and scheduled `process_pending_deletions` / automated off-platform `pg_dump` jobs remain deferred for post-free-tier infrastructure.

## 15. Internal Engineering Documentation
* Internal documentation is served from `/internal-docs/` after the per-user access check in `core.views`.
* Mermaid fenced code blocks are rendered as interactive diagrams. The Markdown renderer recognizes Mermaid language classes case-insensitively, and the detail page upgrades any remaining Mermaid code fences before rendering.

## 16. Platform Support Requests Triage (`/admin-panel/support/`)
* **URLs**: `/admin-panel/support/` (`admin_panel:support_requests`) and `/admin-panel/support/<ticket_code>/` (`admin_panel:support_request_detail`).
* **Views**: `admin_panel/views.py` (`support_requests_list`, `support_request_detail`), gated strictly by `@platform_admin_required`.
* **Capabilities**: Search, Category/Status/Priority filters, public Administrator Responses, strictly isolated Private Administrator Notes (`SupportInternalNote`, never emailed or displayed to requesters), Resolution Summary, manual GitHub Issue URL escalation (`github.com` HTTPS validated), and `AuditLog` + `SupportActivity` tracking.

---

## 17. Phase B Hardening & Phase A Gap Resolution (`ADM-SEC-04`, `ADM-DATA-01`–`04`, `ADM-NAV-01`, `ADM-MOD-01`, `ADM-PERF-01`–`02`, `ADM-UI-01`, `ADM-POL-01`, 16 December 2026)

* **Phase A Verification Gaps Resolved**:
  * *Private-Bucket Auditing*: `StorageSyncService.audit_storage_sync` percent-encodes `storage_path`, queries Supabase `/storage/v1/object/info/authenticated/<bucket>/<path>` across both active `StoredFile` and `FileVersion` objects within budget, tracks private/public/version audit counts and HTTP error reasons, and enforces fail-closed behavior (`allow_local_fallback=False`) for private objects.
  * *Disabled Module Backup State*: `WorkspaceBackupService._export_modules_sheet` exports all `WorkspaceModule` entries with `is_enabled="TRUE"/"FALSE"` (`module_key="workspace_module"`), and `execute_transactional_restore` restores `WorkspaceModule` rows preserving `is_active=False` state.
  * *Backup Payload Limits*: `preview_backup_restore` & `confirm_backup_restore` enforce a strict 2 MB workbook limit, cache validated bytes under a user-scoped `payload_token` to avoid exceeding Django's `DATA_UPLOAD_MAX_MEMORY_SIZE` during form POST, and catch `RequestDataTooBig` cleanly without HTTP 500 errors.
  * *Workspace Membership Revocation*: Added `POST /admin-panel/members/<membership_id>/revoke/` (`revoke_workspace_membership`) and hardened `workspaces/views.py:remove_member` with atomic workspace locking, sole active workspace admin protection, `TemporaryAccessGrant` revocation, `WORKSPACE_MEMBERSHIP_REVOKED` auditing, and historical contribution preservation.
* **Phase B Remediation**:
  * **`ADM-SEC-04`**: Meet Analytics filter now reuses `components/people_search_select.html` (`admin_panel:api_people_search?active_only=1`) and preserves `tab=analytics` instead of dumping 100 emails in `<select>`.
  * **`ADM-DATA-01`–`04`**: `workspace_list` displays deduplicated storage metrics (`get_workspaces_storage_bytes_map`); `user_details` & `workspace_details` distinguish active vs. inactive memberships and compute capped active-seat capacity; `get_integrations_status` & `get_platform_health_diagnostics` inspect dual-bucket Storage, 8x8 JaaS vs. `meet.jit.si` fallback, Upstash Redis cache, and active Django Channels WebSockets; `roles_permissions` & `security.html` reflect real Platform vs. Workspace RBAC and cookie/secret posture; `audit_logs`, `activity_monitor`, and `security.html` display `"—"` instead of fabricated `127.0.0.1`, match `FAILURE` badges cleanly, and serialize Audit JSON metadata via `|json_script:"audit-meta-data"`.
  * **`ADM-NAV-01` & `ADM-UI-01`**: Added missing sidebar links (`Meet Governance`, `Email Previews`), fixed dashboard 5-card grid + `overview.unresolved_alerts` badge count, preserved query filters (`|urlencode`) across pagination/status tabs, added `invitations_list` pagination, `audit_logs` workspace filter, `alerts_list` `"Sync Alerts Now"` button, `?tab=` persistence & fixed empty-state check on `meet_governance.html`, accessible `aria-label` close buttons, re-review UI for `REJECTED` accounts, and expanded `admin_panel/email_preview.py` with Calendar/Meet RSVP (`EML-01`–`03`) & Meet Governance templates.
  * **`ADM-MOD-01`**: Expanded `ModuleMaintenanceMiddleware` across all 8 module prefixes while preserving `/auth/`, `/accounts/`, `/admin/`, `/admin-panel/`, `/django-admin/`, and the Meet Hub overview maintenance banner (`core.tests.ModuleMaintenanceTests`), plus added maintenance guards in `chat.consumers.ChatConsumer` and `meetings.consumers.MeetingSignalingConsumer` without altering concurrent call handling.
  * **`ADM-PERF-01`–`02`**: Batched storage quota checks in `sync_dynamic_alerts()`, debounced GET alert sync (`_sync_dynamic_alerts_if_stale`), removed unused dead queries (`user_audits`, `recent_tasks`, `recent_bugs`), removed redundant union logic, added `.select_related('workspace')` in `DataExportService.generate_export_json()`, and exposed explicit `record_counts` & `truncated` indicators.
  * **`ADM-POL-01`**: Rewrote outdated `12_ADMINISTRATION.md` sections (`3–14`) to match actual routes, templates, decorators, governance policies, and test verification.

</details>

- 29 Dec 2026 — Final `PROD-CHAT-SEC-01` (`H4`, [PR #11](https://github.com/yash-14-web/AetherSpace/pull/11) merged `9abbb61`, head `f223a86`): 🟩 **MERGED & DEPLOYED** — Admin Access Request Center dossier (`admin_panel/views.py`, `templates/admin_panel/requests/workspace_requests.html`) renders an authorized link to `workspaces:access_request_evidence` (and sanitized basename + `Legacy` badge for pre-H4 records) instead of raw internal `evidence_file` storage paths. Production evidence upload/download and duplicate rejection verified.
- 30 Dec 2026 — `PROD-PERF-01` (`F7`, branch `perf/prod-perf-01` from `b49c969`): 🔵 **IMPLEMENTED (Awaiting Owner Review)** — `SystemHealthService.get_system_overview()` (`admin_panel/services.py`) consolidates `User` (`6→1`), `Workspace` (`4→1`), `Task` (`3→1`), and `Bug` (`4→1`) counts into conditional `aggregate()` calls and calls `StorageSyncService.get_storage_metrics(include_details=False)` (reusing `get_workspaces_storage_bytes_map()` directly and skipping detail tables unnecessary on overview). Full `get_storage_metrics(include_details=True)` also collapses `StoredFile` counts (`4→1`) while preserving all return keys. Verified O(1) query scaling across 5/25/50 users: **`52→26` queries (`-50.0%`, `4→0` dups)**.
- 2 Jan 2027 — `PROD-ACCESS-01` (hotfix branch `hotfix/prod-access-01` from `204cb1c`, [PR #15](https://github.com/yash-14-web/AetherSpace/pull/15)): 🟢 **OWNER MANUAL QA PASSED (Merging to `main`)** — Fixed PostgreSQL `NotSupportedError: FOR UPDATE cannot be applied to the nullable side of an outer join` in `decide_workspace_request()` (`admin_panel/views.py:1077`) by changing `select_for_update()` to `select_for_update(of=('self',))` on `GlobalAccessRequest` (nullable `workspace` FK) and `WorkspaceAccessRequest`. Preserves transaction atomicity, `activate_workspace_membership()` seat-limit lock, self-approval/rejection prevention, replay guards, audit logs, and mocked SMTP delivery. Verified on isolated **PostgreSQL 17.12** (reproduced failure, verified `FOR UPDATE OF "workspaces_globalaccessrequest"`, passed 9 scenarios + `Barrier(2)` double-approval race), permanent `ProdAccess01RowLockRegressionTests` (`2/2` SQLite & `2/2` PG17), **`85/85` `admin_panel.tests` PASS**, `check --deploy` & `makemigrations` clean, and **owner manual QA: PASS**. Zero migrations.
