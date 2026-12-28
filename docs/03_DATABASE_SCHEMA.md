# AetherSpace Database Schema & Data Dictionary

This document provides the authoritative data dictionary and relational schema for the AetherSpace platform, as verified against the Django models and migrations in the active repository.

---

## 1. Schema Design Principles

1. **UUID Relational Keys**: All models utilize `UUIDField(primary_key=True, default=uuid.uuid4, editable=False)` for internal relational identity. This prevents ID enumeration attacks and ensures clean distributed creation.
2. **Standardized Human Identifiers**:
   - Tasks: 6-digit numeric codes (`619347`).
   - Bugs: B-prefix with 6-digit numeric codes (`B-882316`).
   - Contributor ID: 5-digit numeric code with `C` suffix (`26457C`).
   - Meeting Code: `meet-xxxx-xxxx`.
3. **Workspace Data Isolation**: Every operational entity holds a foreign key to `workspaces.Workspace` with `on_delete=models.CASCADE`.
4. **Binary Asset Separation**: Binary files are never stored in PostgreSQL. Files reside in Supabase Cloud Object Storage; PostgreSQL holds only metadata records.
5. **Auditability**: Critical business entities include `created_at`, `updated_at`, and corresponding activity/audit logs.

```mermaid
erDiagram
    User ||--o| UserProfile : "profile"
    User ||--o{ WorkspaceMembership : "memberships"
    User ||--o{ Task : "assigned"
    User ||--o{ Bug : "assigned"
    User ||--o{ TimeEntry : "logs"
    User ||--o{ Message : "sends"
    User ||--o{ CallSession : "calls"

    Workspace ||--o{ WorkspaceMembership : "members"
    Workspace ||--o{ WorkspaceModule : "modules"
    Workspace ||--o{ Sprint : "sprints"
    Workspace ||--o{ Task : "tasks"
    Workspace ||--o{ Bug : "bugs"
    Workspace ||--o{ Channel : "channels"
    Workspace ||--o{ DirectMessageConversation : "dms"
    Workspace ||--o{ Meeting : "meetings"
    Workspace ||--o{ CalendarEvent : "events"
    Workspace ||--o{ StoredFile : "files"
    Workspace ||--o{ TimeEntry : "time_entries"

    Sprint ||--o{ Task : "contains"
    Task ||--o{ Subtask : "subtasks"
    Task ||--o{ TaskComment : "comments"
    Task ||--o{ CodeReviewRequest : "reviews"
    Task ||--o{ Bug : "linked_bugs"
    Task ||--o{ TimeEntry : "time_entries"

    Bug ||--o{ BugComment : "comments"
    Bug ||--o{ BugActivity : "activities"

    Channel ||--o{ ChannelMembership : "members"
    Channel ||--o{ Message : "messages"
    DirectMessageConversation ||--o{ Message : "messages"
    Message ||--o{ MessageAttachment : "attachments"
    Message ||--o{ MessageReaction : "reactions"

    Meeting ||--o{ MeetingParticipant : "participants"
    Meeting ||--o{ CallSession : "sessions"

    Folder ||--o{ StoredFile : "contains"
    StoredFile ||--o{ FileVersion : "versions"
    StoredFile ||--o{ FileShare : "shares"
```

---

<details markdown="1">
<summary>Technical Reference: Full Relational Schema & Model Data Dictionary (`accounts` through `admin_panel`)</summary>

## 2. Core & Identity Domain (`accounts`, `core`)

### 2.1 `accounts.User`
* **App**: `accounts`
* **Purpose**: Authoritative Custom User model extending Django `AbstractUser`.
* **Primary Key**: `id` (`UUIDField`)
* **Fields**:
  - `email` (`EmailField`, unique=True, db_index=True) — Primary authentication field.
  - `full_name` (`CharField(max_length=255, blank=True)`)
  - `contributor_id` (`CharField(max_length=10, unique=True, db_index=True)`) — Unique `#####C` ID (e.g. `26457C`).
  - `role` (`CharField(max_length=20, default='CONTRIBUTOR')`) — Choices: `ADMIN`, `MANAGER`, `CONTRIBUTOR`.
  - `approval_status` (`CharField(max_length=20, default='PENDING', db_index=True)`) — Choices: `PENDING`, `APPROVED`, `REJECTED`, `SUSPENDED`.
  - `avatar` (`CharField(max_length=1024, blank=True)`) — Supabase path, URL, or preset.
  - `timezone` (`CharField(max_length=50, default='UTC')`)
  - `is_verified` (`BooleanField(default=False)`)
  - `approved_by` (`ForeignKey('self', null=True, on_delete=SET_NULL)`)
  - `approved_at` (`DateTimeField(null=True)`)
  - `created_at`, `updated_at` (`DateTimeField`)
* **Methods**: `get_full_name()`, `get_short_name()`, `is_approved`, `is_pending_approval`.
* **Associated Migrations**: `accounts/migrations/0001_initial.py`.

### 2.2 `accounts.UserProfile`
* **App**: `accounts`
* **Purpose**: Extended personal profile and presence preferences.
* **Fields**:
  - `user` (`OneToOneField(User, on_delete=CASCADE, related_name='profile')`)
  - `bio` (`TextField(blank=True)`)
  - `phone` (`CharField(max_length=32, blank=True)`)
  - `headline` (`CharField(max_length=255, blank=True)`)
  - `banner` (`CharField(max_length=1024, blank=True)`)
  - `preferences` (`JSONField(default=dict)`) — Holds `status` ('available', 'in_meeting', 'offline'), theme preferences, expiry.
* **Methods**: `availability_status`, `status_message`.

### 2.3 `core.ModuleStatus`
* **App**: `core`
* **Purpose**: Global operational availability toggles for features.
* **Fields**:
  - `module_key` (`CharField(max_length=50, unique=True)`) — e.g. `meetings`, `chat`, `tasks`.
  - `name` (`CharField(max_length=100)`)
  - `status` (`CharField(max_length=30, default='AVAILABLE')`) — `AVAILABLE`, `MAINTENANCE`, `COMING_SOON`.
  - `public_message` (`CharField(max_length=255, blank=True)`)
  - `maintenance_explanation` (`TextField(blank=True)`)
  - `updated_by` (`ForeignKey(User, null=True, on_delete=SET_NULL)`)

### 2.4 `core.SupportRequest` & Related Support Models
* **App**: `core`
* **Purpose**: Native platform-level support system (`/contact/`, `/support/my-requests/`, `/admin-panel/support/`), distinct from project-level `bugs.Bug`.
* **Models**:
  - `SupportRequest`: `id` (`UUIDField`), `ticket_code` (`CharField`, unique, `SUP-####`), `requester` (`ForeignKey(User, null=True)`), `workspace` (`ForeignKey('workspaces.Workspace', null=True)` — optional project routing target), `full_name`, `email`, `contributor_id`, `category`, `status` (`OPEN`/`IN_PROGRESS`/`RESOLVED`/`CLOSED`), `priority` (Admin-only `LOW`/`MEDIUM`/`HIGH`/`CRITICAL`), `subject`, `description`, `resolution_summary`, `github_issue_url`, `submitted_ip`, timestamps.
  - `SupportResponse`: Requester-visible Administrator replies (`support_request`, `author`, `author_label`, `message`, `created_at`).
  - `SupportInternalNote`: Strictly Admin-only internal triage notes (`support_request`, `author`, `note`, `created_at`); never exposed to requesters or emails.
  - `SupportActivity`: Ticket lifecycle activity timeline (`support_request`, `actor`, `action`, `created_at`).

---

## 3. Workspaces & Access Control (`workspaces`)

### 3.1 `workspaces.Workspace`
* **App**: `workspaces`
* **Purpose**: Multi-tenant team and project container.
* **Fields**:
  - `name` (`CharField(max_length=100)`)
  - `slug` (`SlugField(max_length=120, unique=True, db_index=True)`)
  - `description` (`TextField(blank=True)`)
  - `owner` (`ForeignKey(User, on_delete=PROTECT)`)
  - `status` (`CharField(max_length=20, default='ACTIVE')`) — `ACTIVE`, `ARCHIVED`, `SUSPENDED`.
  - `max_seats` (`PositiveIntegerField(default=15)`)
  - `storage_quota_mb` (`PositiveIntegerField(default=50)`)
  - `tech_stack` (`CharField(max_length=500, blank=True)`)
  - `project_scope` (`TextField(blank=True)`)
  - `architecture_notes` (`TextField(blank=True)`)
  - `logo` (`CharField(max_length=1024, blank=True)`)
  - `github_repo_url` (`URLField(max_length=500, blank=True)`) — Primary GitHub repository.
  - `github_code_url` (`URLField(max_length=500, blank=True)`) — Code browse destination.
  - `github_issues_url` (`URLField(max_length=500, blank=True)`) — Issues destination.
  - `github_contributions_url` (`URLField(max_length=500, blank=True)`) — Contribution guide destination.
* **Properties**: `seats_assigned`, `seats_remaining`, `storage_quota_bytes`, `logo_url`, `github_links`.

### 3.2 `workspaces.WorkspaceMembership`
* **App**: `workspaces`
* **Purpose**: Relates a User to a Workspace with a role.
* **Fields**:
  - `workspace` (`ForeignKey(Workspace, on_delete=CASCADE)`)
  - `user` (`ForeignKey(User, on_delete=CASCADE)`)
  - `role` (`CharField(max_length=20, default='CONTRIBUTOR')`) — `ADMIN`, `MANAGER`, `CONTRIBUTOR`.
  - `status` (`CharField(max_length=20, default='ACTIVE')`) — `ACTIVE`, `SUSPENDED`.
  - `functional_role` (`CharField(max_length=100, blank=True)`) — e.g. "Backend Engineer".
  - `role_tag` (`CharField(max_length=50, blank=True)`) — e.g. "Backend".
  - `reporting_to` (`ForeignKey('self', null=True, on_delete=SET_NULL)`)
  - `joined_at` (`DateTimeField(auto_now_add=True)`)
* **Constraints**: `unique_together = ('workspace', 'user')`.

### 3.3 `workspaces.WorkspaceModule`
* **App**: `workspaces`
* **Purpose**: Workspace-scoped subsystem tags for bug triage.
* **Fields**:
  - `workspace` (`ForeignKey(Workspace, on_delete=CASCADE)`)
  - `name` (`CharField(max_length=100)`)
  - `is_active` (`BooleanField(default=True)`)

### 3.4 `workspaces.GlobalAccessRequest` & `TemporaryAccessGrant`
* **App**: `workspaces`
* **Purpose**: Auditable time-bounded privilege requests without permanent role elevation.
* **Fields**:
  - `action`: `task.create`, `task.edit`, `bug.create`, `file.upload`, `workspace.access`, etc.
  - `urgency`: `NORMAL`, `URGENT`, `EMERGENCY`.
  - `requested_duration`: `ONE_TIME`, `1_HOUR`, `4_HOURS`, `TODAY`, `CUSTOM`.
  - `status`: `PENDING`, `APPROVED`, `REJECTED`, `EXPIRED`.

---

## 4. Agile Tasks & Sprints (`tasks`)

### 4.1 `tasks.Sprint`
* **App**: `tasks`
* **Purpose**: Timeboxed agile iteration.
* **Fields**:
  - `workspace` (`ForeignKey(Workspace, on_delete=CASCADE)`)
  - `name` (`CharField(max_length=100)`) — e.g. "Sprint 04".
  - `goal` (`TextField(blank=True)`)
  - `status` (`CharField(max_length=20, default='PLANNING')`) — `PLANNING`, `ACTIVE`, `COMPLETED`, `CANCELLED`.
  - `start_date`, `end_date` (`DateField(null=True)`)
  - `created_by` (`ForeignKey(User, null=True, on_delete=SET_NULL)`)

### 4.2 `tasks.Task`
* **App**: `tasks`
* **Purpose**: 6-digit sprint backlog task.
* **Fields**:
  - `task_code` (`CharField(max_length=10, unique=True, db_index=True)`) — 6 digits (e.g. `619347`).
  - `workspace` (`ForeignKey(Workspace, on_delete=CASCADE)`)
  - `title` (`CharField(max_length=255)`)
  - `description` (`TextField(blank=True)`)
  - `status` (`CharField(max_length=20, default='TODO')`) — `TODO`, `IN_PROGRESS`, `CODE_REVIEW`, `TESTING`, `DONE`.
  - `priority` (`CharField(max_length=20, default='MEDIUM')`) — `LOW`, `MEDIUM`, `HIGH`, `URGENT`.
  - `assignee`, `reporter` (`ForeignKey(User, null=True, on_delete=SET_NULL)`)
  - `sprint_ref` (`ForeignKey(Sprint, null=True, on_delete=SET_NULL)`)
  - `due_date` (`DateField(null=True)`)
  - `estimated_hours` (`DecimalField(max_digits=5, decimal_places=2, null=True)`)
  - `tags` (`CharField(max_length=255, blank=True)`)

### 4.3 `tasks.Subtask` & `tasks.TaskActivity` & `tasks.TaskComment`
* **Subtask**: `task`, `title`, `is_completed`, `order`.
* **TaskActivity**: `task`, `actor`, `action`, `old_value`, `new_value`, `message`. Action choices: `CREATED`, `STATUS_CHANGED`, `ASSIGNED`, `PRIORITY_CHANGED`, `UPDATED`, `COMMENTED`, `BUG_LINKED`, `BUG_UNLINKED`. Used to record granular audit entries across task attributes (title, description, status, priority, assignee, due date, sprint, estimated hours, tags) and subtask lifecycle events.
* **TaskComment**: `task`, `author`, `comment_type` (`USER`/`SYSTEM`), `system_event_type` (`TASK_CREATED`, `TASK_ASSIGNED`, `BUG_ATTACHED`, `BUG_DETACHED`, `CODE_REVIEW_REQUESTED`, `CODE_REVIEW_STATUS_CHANGED`, `REVIEWER_ASSIGNED`), `content`, `metadata`. *(Synchronized: `tasks/migrations/0011_alter_taskcomment_system_event_type.py` generated and applied to Supabase PostgreSQL on 2026-12-11 via `python manage.py migrate tasks 0011` as a `choices`-only `AlterField` producing 0 physical DDL changes).*

### 4.4 `tasks.CodeReviewRequest`
* **App**: `tasks`
* **Purpose**: Pull Request review linked to a Task.
* **Fields**:
  - `review_code` (`CharField(max_length=20, unique=True)`) — e.g. `CR-619347`.
  - `task` (`ForeignKey(Task, on_delete=CASCADE)`)
  - `requester`, `reviewer` (`ForeignKey(User)`)
  - `github_pr_url` (`URLField(max_length=500)`)
  - `status` (`CharField(max_length=30)`) — `REQUESTED`, `IN_REVIEW`, `CHANGES_REQUESTED`, `APPROVED`, `MERGED`, `CLOSED`.

---

## 5. Defect Management (`bugs`)

### 5.1 `bugs.Bug`
* **App**: `bugs`
* **Purpose**: B-prefix defect triage record.
* **Fields**:
  - `bug_code` (`CharField(max_length=12, unique=True, db_index=True)`) — e.g. `B-882316`.
  - `workspace` (`ForeignKey(Workspace, on_delete=CASCADE)`)
  - `title` (`CharField(max_length=255)`)
  - `steps_to_reproduce`, `expected_result`, `actual_result` (`TextField`)
  - `status` (`CharField(max_length=20, default='OPEN')`) — `OPEN`, `IN_PROGRESS`, `RESOLVED`, `CLOSED`.
  - `priority` (`CharField(max_length=20, default='MEDIUM')`) — `LOW`, `MEDIUM`, `HIGH`, `CRITICAL`.
  - `severity` (`CharField(max_length=20, default='SEV3')`) — `SEV1`, `SEV2`, `SEV3`, `SEV4`.
  - `environment` (`CharField(max_length=20)`) — `PRODUCTION`, `STAGING`, `DEVELOPMENT`, `QA`.
  - `module` (`ForeignKey('workspaces.WorkspaceModule', null=True, on_delete=SET_NULL)`)
  - `linked_task` (`ForeignKey('tasks.Task', null=True, on_delete=SET_NULL)`)
  - `reporter`, `assignee` (`ForeignKey(User, null=True, on_delete=SET_NULL)`)
  - `browser_device` (`CharField(max_length=255, blank=True)`)
  - `sprint` (`CharField(max_length=50, blank=True, default='Sprint 01')`)
  - `due_date` (`DateField(null=True)`)
  - `estimated_hours` (`DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)`) — Optional planned effort matching Task precision (`bugs.0005_bug_estimated_hours`); historical records remain `NULL` (unestimated).
* **Constraints**: Model `clean()` enforces same-workspace `module`/`linked_task` and validates `0 <= estimated_hours <= 999.99` when provided.

---

## 6. Team Chat & Channels (`chat`)

### 6.1 `chat.Channel` & `chat.ChannelMembership`
* **Channel**: `workspace`, `name`, `slug`, `is_private`, `who_can_post` (`ALL`/`ADMIN_ONLY`), `created_by`.
* **ChannelMembership**: `channel`, `user`, `role` (`OWNER`, `ADMIN`, `MEMBER`), `last_read_at`.

### 6.2 `chat.DirectMessageConversation`
* **Fields**: `workspace`, `participant1`, `participant2`.
* **Invariant**: Canonical ordering `participant1.id < participant2.id` prevents duplicate reversed conversations.

### 6.3 `chat.Message`, `chat.MessageAttachment`, `chat.MessageReaction`
* **Message**: `workspace`, `channel` (optional), `conversation` (optional), `sender`, `recipient`, `content`, `is_pinned`, `is_deleted`.
* **MessageAttachment**: `message`, `file`, `file_name`, `file_size`, `mime_type`, `is_image`.
* **MessageReaction**: `message`, `user`, `emoji`. Unique constraint on `(message, user, emoji)`.

---

## 7. Real-Time Conferencing (`meetings`)

### 7.1 `meetings.Meeting`
* **Fields**:
  - `meeting_code` (`CharField(max_length=20, unique=True, db_index=True)`) — e.g. `meet-k7xp-2m9q`.
  - `workspace` (`ForeignKey(Workspace, on_delete=CASCADE)`)
  - `title` (`CharField(max_length=255)`)
  - `host` (`ForeignKey(User, null=True, on_delete=SET_NULL)`)
  - `meeting_type` (`CharField(max_length=30)`) — `INSTANT`, `STANDUP`, `SPRINT_PLANNING`, `RETROSPECTIVE`, `CHAT_CALL`, `GENERAL`.
  - `status` (`CharField(max_length=20, default='SCHEDULED')`) — `SCHEDULED`, `LIVE`, `ENDED`, `CANCELLED`.
  - `scheduled_start`, `scheduled_end`, `actual_start`, `actual_end`, `empty_since` (`DateTimeField`, `empty_since` indexed & nullable for lazy 600s empty-room grace tracking)
  - `is_audio_only` (`BooleanField(default=False)`)
  - `channel` (`ForeignKey('chat.Channel', null=True, on_delete=SET_NULL)`)
* **Property**: `jitsi_room_name` — Deterministic hash `AetherSpace_<slug>_<code>_<sha256>`.

### 7.2 `meetings.MeetingParticipant`
* **Fields**: `meeting`, `user`, `role` (`HOST`/`ATTENDEE`), `joined_at`, `left_at`, `is_hand_raised`, `is_removed`, `client_browser`, `client_os`, `client_device_type` (coarse admission labels, lazily purged after 90 days).

### 7.4 `meetings.MeetAccessRestriction` / `MeetViolationLog` / `MeetAccessAppeal` / `MeetUsageAlertLog` *(Applied `meetings.0005` — RLS Enabled, `pg_policies=[]`, `anon`/`authenticated`/`PUBLIC` grants `[]`)*
* **`MeetAccessRestriction`**: `user`, `status` (`RESTRICTED`/`RESTORED`/`EXPIRED`), `reason`, `evidence_reference`, `restricted_by`, `restricted_at`, `restricted_until` (31-day default), `lifted_at`, `lifted_by`, `lift_reason`, `restoration_notified_at`; partial unique constraint on active `RESTRICTED` per user.
* **`MeetViolationLog`**: `user`, `workspace`, `meeting`, `violation_type`, `evidence_summary`, `evidence_metadata`, `status` (`PENDING`/`CONFIRMED`/`DISMISSED`), `reviewed_by`, `reviewed_at`.
* **`MeetAccessAppeal`**: `restriction`, `user`, `message`, `status` (`PENDING`/`APPROVED`/`REJECTED`), `reviewed_by`, `decision_notes`, `reviewed_at`; partial unique constraint on `PENDING` per user.
* **`MeetUsageAlertLog`**: `year_month`, `threshold` (`10/15/20/23/25`), `estimated_mau`, unique `(year_month, threshold)`.

### 7.3 `meetings.CallSession` *(Partial Unique Constraints Added via `meetings.0006`)*
* **Fields**:
  - `workspace`, `caller`, `recipient`, `meeting`, `conversation`, `channel`.
  - `call_mode`: `AUDIO`, `VIDEO`.
  - `status`: `RINGING`, `ACCEPTED`, `CONNECTED`, `DECLINED`, `MISSED`, `CANCELLED`, `ENDED`, `FAILED`.
  - `ended_reason`: `NORMAL`, `DECLINED`, `TIMEOUT`, `CANCELLED`, `BUSY`, `FAILED`.
  - `created_at`, `ringing_at`, `accepted_at`, `connected_at`, `ended_at`, `missed_at`.
* **Constraints (`meetings.0006_callsession_active_constraints`)**:
  - `uniq_active_call_per_caller` (`UNIQUE (caller_id) WHERE status IN ('RINGING', 'ACCEPTED', 'CONNECTED')`)
  - `uniq_active_call_per_recipient` (`UNIQUE (recipient_id) WHERE status IN ('RINGING', 'ACCEPTED', 'CONNECTED')`)
  - Cross-role collisions (`caller` in one session and `recipient` in another) are serialized at admission time via deterministic ordered `User.objects.select_for_update().order_by('id')` row locking inside `initiate_call_session()`.

---

## 8. Files, Calendars, Time Tracking & Admin

| Model | Application | Purpose | Key Relational Pointers |
|---|---|---|---|
| **`Folder`** | `files` | Nested folders | `workspace`, `parent` (self) |
| **`StoredFile`** | `files` | Supabase metadata & external links (`storage_bucket` applied via `files.0002`) | `workspace`, `folder`, `uploaded_by` |
| **`FileVersion`** | `files` | Historical revisions (`storage_bucket` applied via `files.0002`; `files.0005` applied: `UniqueConstraint(file, version_number)`) | `file`, `uploaded_by`, `version_number` |
| **`PendingStorageDeletion`** | `files` | Durable failed-deletion outbox (`files.0002`–`files.0004` applied: `size_bytes`, `relrowsecurity=True`, `anon`/`authenticated` grants `[]`) | `workspace`, `bucket`, `storage_path`, `size_bytes`, `resolved_at` |
| **`FileShare`** | `files` | User-to-user sharing | `file`, `shared_with`, `shared_by`, `access_level` |
| **`CalendarEvent`** | `calendars` | Events & milestones | `workspace`, `linked_task`, `linked_bug`, `linked_meeting` |
| **`CalendarEventAttendee`** | `calendars` | Event invitations | `event`, `user`, `status` (`INVITED`, `ACCEPTED`, etc.) |
| **`TimeEntry`** | `timetracking` | Stopwatches & logs (`timetracking.0004` applied: `description` widened to `TextField`; **`timetracking.0005` applied:** `pause_reason`, `work_date`, `timetrackin_workspa_b05cdb_idx`, `uniq_running_timer_per_user`; **`timetracking.0006` applied to Supabase (`24 Dec 2026`):** persistent DB `DEFAULT ''::character varying` via `db_default=''` on `pause_reason`; `58` rows, `0` null `work_date`, `0` null `pause_reason`, RLS `True`) | `workspace`, `user`, `task`, `work_date`, `pause_reason`, `duration_seconds`, `is_running` |
| **`Notification`** | `notifications` | Cross-module alerts | `workspace`, `recipient`, `actor`, `category`, `is_read` |
| **`EmailDeliveryLog`** | `notifications` | Outbound email audit (`notifications.0004` applied to Supabase `27 Dec 2026`: `idempotency_key` w/ persistent `DEFAULT ''::character varying`, `64` rows intact) | `recipient_email`, `event_type`, `idempotency_key`, `status` (`SENT`, `FAILED`, `SUPPRESSED`) |
| **`EmailDigestItem`** | `notifications` | Durable consolidated digest queue (`notifications.0004` applied; RLS `True`, `0` grants to `PUBLIC`/`anon`/`authenticated`) | `recipient`, `workspace`, `category`, `dedup_key`, `status`, `scheduled_for`, `batch_id` |
| **`EmailDigestRun`** | `notifications` | Digest scheduler execution ledger (`notifications.0004` applied; RLS `True`, `0` grants to `PUBLIC`/`anon`/`authenticated`) | `started_at`, `mode`, `digests_sent`, `items_sent`, `items_skipped`, `items_failed`, `status` |
| **`AuditLog`** | `admin_panel` | Immutable system audit | `actor`, `action`, `target_type`, `workspace`, `metadata` |
| **`AdminAlert`** | `admin_panel` | System alerts | `workspace`, `severity`, `category`, `is_resolved` |

---

## 9. Additional Relational & Attachment Models (`M6.1` Sync)

| Model | Application | Purpose | Key Relational Pointers |
|---|---|---|---|
| **`WorkspaceInvitation`** | `workspaces` | Email/role workspace invitations | `workspace`, `email`, `role`, `invited_by`, `status` |
| **`WorkspaceAccessRequest`** | `workspaces` | Pending access requests from non-members (e.g. 403 flow) | `workspace`, `user`, `message`, `status` |
| **`TaskAttachment`** | `tasks` | Links `StoredFile` assets to 6-digit tasks | `task`, `file`, `created_at` |
| **`BugAttachment`** | `bugs` | Links `StoredFile` assets to `B-######` defects | `bug`, `file`, `created_at` |
| **`MeetingInvite`** | `meetings` | Invitee records for scheduled workspace meetings | `meeting`, `user`, `status`, `created_at` |
| **`CalendarEventAttachment`** | `calendars` | Links `StoredFile` assets to calendar events/agendas | `event`, `file`, `created_at` |
| **`FileComment`** | `files` | Threaded discussion comments on `StoredFile` | `file`, `author`, `comment`, `created_at` |
| **`FileActivity`** | `files` | Audit trail of file uploads, downloads, versions, and shares | `file`, `actor`, `action`, `details`, `created_at` |

</details>


---

### Phase 1D Least-Privilege Worker Role (`27 Dec 2026`)

* **Role:** `aetherspace_digest_worker` (created on Supabase via `docs/sql/aetherspace_digest_worker_role.sql`; rollback at `docs/sql/aetherspace_digest_worker_rollback.sql`).
* **Attributes:** `NOLOGIN`, `NOSUPERUSER`, `NOBYPASSRLS`, `NOCREATEDB`, `NOCREATEROLE`, `NOREPLICATION`, `NOINHERIT`, `CONNECTION LIMIT 5`, `statement_timeout = '30s'`, `idle_in_transaction_session_timeout = '30s'`. No password set yet.
* **Grants & RLS:** `USAGE` only on `public` (`CREATE=False`); `0` role memberships; `14` targeted RLS policies; CRUD on `notifications_emaildigestitem` & `notifications_emaildigestrun`; minimized append-only on `notifications_emaildeliverylog` (`5` SELECT cols hiding `recipient_email`/`subject`/`error_message`, `8` INSERT cols w/ `WITH CHECK (event_type = 'EMAIL_DIGEST')`); strictly read-only minimal column `SELECT` on `accounts_user` (`8` cols, zero writes — uses `pg_try_advisory_xact_lock`) and 8 lookup tables.
* **Status:** Verified intact (`deliverylog=64`, `digestitem=0`, `digestrun=0`, `relrowsecurity=True` on all 3 tables, `postgres` role unaffected).
* **PR #7 Codex #8 Additive Upgrade (Review Only — NOT Yet Executed on Supabase):**
  * Upgrade script: `docs/sql/aetherspace_digest_worker_upgrade_admin_cols.sql` — grants strictly read-only `SELECT (role, is_superuser)` on `public.accounts_user` to the existing `aetherspace_digest_worker` role (does not recreate role or alter policies/passwords; bounded `lock_timeout='5s'`).
  * Rollback script: `docs/sql/aetherspace_digest_worker_rollback_admin_cols.sql` — revokes ONLY `SELECT (role, is_superuser)` from `aetherspace_digest_worker`.
  * Fresh-install base script `docs/sql/aetherspace_digest_worker_role.sql` updated to include `role, is_superuser` (`10` read-only columns on `accounts_user`).
