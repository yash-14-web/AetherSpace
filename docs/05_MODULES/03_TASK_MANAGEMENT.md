# Module 03: Task Management & Agile Sprints

## 1. Purpose
Provides agile backlog management, sprint execution, 6-digit task tracking (`######`), subtask checklists, and GitHub Pull Request code reviews (`CR-######`) for team initiatives.

## 2. Implementation Status
* **Status**: **Implemented (`M1.9`, `M2.1`, `M2.2` Fixes & Optional Subtasks — Staging QA Pending; `M3.1` Private Attachments Owner Approved)**
* **Evidence**: `tasks/models.py`, `tasks/views.py`, `tasks/services.py`, `files/services.py`, `tasks/tests.py`.
* **Private Storage Cutover (`M3.1` Step C, 2026-12-13)**: `task_attachment_upload_view` routes binary uploads through `store_private_workspace_file()` (fail-closed to `aetherspace-private`, centralized `validate_uploaded_file` `20 MB` limit, `lock_workspace_for_quota()`), `templates/tasks/task_detail.html` renders `Max {{ max_file_size_mb }}MB` (`20MB`) dynamically, and `task_attachment_delete_view` cleans up unreferenced `StoredFile` objects via `cleanup_unreferenced_attachment_file()` and the transactional `PendingStorageDeletion` outbox. *(Open polish item logged in `M5.3`: Task Activity & History `All Events` count discrepancy.)*

## 3. Main User Workflows
1. **Task Creation**: Workspace Admin or Manager (or Contributor with an approved Temporary Access Grant) creates a task using plain horizontal underline form fields. System auto-generates a unique 6-digit numeric ID (`task_code`, e.g. `619347`) with duplicate collision handling.
2. **Backlog to Sprint**: Manager assigns tasks to an active or planned `Sprint` with estimated hours, or selects Backlog (No Sprint).
3. **Task Execution & Kanban**: Tasks transition through the agile lifecycle:
   - `TODO` -> `IN_PROGRESS` -> `CODE_REVIEW` -> `TESTING` -> `DONE`.
4. **Subtasks & Checklist**: Teams can break complex tasks into ordered optional checklist items (`Subtask`) with automatic completion progress percentages. Tasks can be created with zero subtasks, while any supplied subtasks still enforce same-workspace validation.
5. **Code Review Submission (`M1.9` / `M2.2` Hardened)**: Developers submit PR review requests (`CR-######`) with a GitHub PR URL via the scrollable responsive Code Review modal (`task_detail.html`) or dedicated view. Server-side self-approval prevention blocks requesters and parent-task assignees from approving their own review regardless of Admin/Manager role, and approvals transition the task to `TESTING` only when valid.
6. **Defect Linking**: QA links existing defects (`B-######`) directly to the task or creates new linked bugs.

## 4. User Roles & Permissions
* **Workspace Admin & Manager**: Full control over all tasks, sprint planning, task creation, reassignment, and deletion.
* **Workspace Contributor**: Can edit tasks assigned to or reported by them, update subtasks, transition status, and log work hours. Task creation (`task.create`), deletion (`task.delete`), and sprint/backlog allocation (`sprint.manage`, enforced under `REL-08` across `sprint_move_task_view`, `task_status_update_view`, `task_edit_view`, and `bugs/views.py:bug_edit_view` `20 Dec 2026`) require an active `ADMIN`/`MANAGER` role or an active `TemporaryAccessGrant` via `GlobalAccessRequest`.

<details markdown="1">
<summary>Technical Reference: Task Templates, URLs, Services, Business Rules & Hardening (`M2.1`/`M2.2`/`M2.5`)</summary>

## 5. Pages & Templates
* `templates/tasks/task_list.html`: Sprint board and searchable task backlog.
* `templates/tasks/sprint_planning.html`: Agile Sprint Planning Command Center with split-view layout (Product Backlog on Left, Selected Sprint Committed Work on Right), Option A truthful effort metrics KPI cards, Option B bug backlog integration, sharp-cornered Create Sprint modal workflow, server-side sprint-move authorization, and fixed non-clipping people hover cards.
* `templates/tasks/task_detail.html`: Full task view with subtasks, comments, activity stream, linked bugs, and the **Request Code Review Modal** (plain horizontal underline layout, read-only Task ID/Title, GitHub PR URL input, reviewer people picker with `allow_empty=true`, markdown notes editor, Escape-key dismissal, and error re-rendering with input preservation).
* `templates/tasks/task_form.html`: Create/edit task form. Adheres strictly to the plain horizontal underline fields design system (`border-0 border-b border-slate-200 dark:border-zinc-800 bg-transparent rounded-none px-0 py-2 text-sm`), no card enclosures or boxed panels, thin horizontal dividers (`border-t`), 2-column meta layout, red required asterisks (`*`), inline red error labels, live markdown rich text editor with underline variant and script-isolated component (`window.aetherRichTextEditor`), and dynamic subtask checklist manager.
* `templates/tasks/code_review_list.html`: Workspace-wide dedicated Code Review dashboard with status tabs and reviewer filtering.
* `templates/tasks/code_review_request_form.html`: Dedicated modal and standalone review request creation.
* `templates/tasks/code_review_detail.html`: Full 3-tab Code Review workspace screen (Overview, Comments & Decision, Activity & History). The Overview Tab features a developer-first Header (branch chip, PR number, safe GitHub PR link, overdue status indicator, and interactive people hover cards on Requester & Reviewer), spacious expandable Markdown instructions, truthful Review Quality Verification gates with interactive checklist toggles and progress indicator (eliminating fake pre-checked icons), de-congested Linked Task details with semantic status styling, assignee avatar, clean text preview, review properties sheet with copy utilities, and an Edit Review modal adhering to the horizontal underline fields design system. Supported by zero N+1 queries (`task__assignee` in `select_related`).

## 6. URLs, Views, Services & Models
* **URLs**: `tasks/urls.py`:
  - `task_list`, `task_detail`, `task_create`, `task_edit`, `task_status_update`.
  - `code_review_list`, `code_review_request_workspace`, `code_review_detail`, `code_review_start`, `code_review_comment_add`, `code_review_decision`.
* **Views**: `tasks/views.py`:
  - `task_list_view`, `task_detail_view`, `task_create_view`, `task_edit_view`.
  - `code_review_list_view`, `code_review_request_workspace_view`, `code_review_detail_view`, `code_review_start_view`, `code_review_comment_add_view`, `code_review_decision_view`.
* **Services**: `tasks/services.py`:
  - `create_code_review_request`, `update_code_review_status`, `submit_code_review_decision`.
* **Models**: `Sprint`, `Task`, `Subtask`, `TaskActivity`, `TaskComment`, `TaskAttachment`, `CodeReviewRequest`.

## 7. Business Rules & Invariants
* **Blueprint ID Rule**: Task IDs must be exactly 6 numeric digits (e.g. `619347`). Naive random generation without collision handling is prohibited; `tasks.services.generate_unique_task_code()` checks database existence in a retry loop.
* **Code Review IDs**: Generated using safe prefix `CR-######` (`generate_unique_review_code`).
* **Overdue Tasks**: Dynamically computed if `due_date < timezone.now().date()` and `status != DONE`.
* **Task Comments**: Support both `USER` comments and `SYSTEM` event entries (`TASK_CREATED`, `BUG_ATTACHED`, `CODE_REVIEW_REQUESTED`, `CODE_REVIEW_STATUS_CHANGED`).
* **Task Comments & Activity Consistency (Phase 1 Reliability)**:
  - **Atomic Comment-Activity Persistence**: Human comment creation (`TaskComment(USER)`) and its corresponding audit log (`TaskActivity(COMMENTED)`) execute within a single atomic database transaction (`transaction.atomic()`). If activity logging fails, the comment is safely rolled back to prevent partial or un-audited state.
  - **Notification Isolation**: Out-of-band notifications and emails are dispatched outside the database transaction; notification delivery failures are logged via `logger.warning` and do not roll back the successfully committed comment and activity.
  - **Strict Parent Validation**: Cross-task or non-existent parent IDs for replies are strictly rejected with an error message and redirect without creating orphan comments.
  - **Neutral Reviewer Fallback**: System comments render `"Unassigned"` when review reviewer attributes are unassigned or unavailable.
  - **Single Backlog Status Activity**: Moving a task to Backlog triggers a single canonical `TaskActivity(STATUS_CHANGED)` event (avoiding redundant duplicate activity writes).
* **Task & Subtask Audit Logging (Phase 2 Auditing Completeness)**:
  - **Task Field-Level Deltas**: When an existing task is updated via `tasks.services.update_task`, meaningful changes to `title`, `description`, `estimated_hours`, and `tags` are individually audited in `TaskActivity(action=TaskActivity.Action.UPDATED)`:
    - `title`: Logs `old_value=current_title`, `new_value=target_title`, `message="Updated task title to '...'"`
    - `description`: Captures bounded 100-character snippets for `old_value` and `new_value`, logging `message="Updated task description"` (handling empty/whitespace descriptions cleanly).
    - `estimated_hours`: Correctly compares numeric/nullable hours and logs `old_value="Xh"`, `new_value="Yh"`.
    - `tags`: Logs `old_value` and `new_value` tags strings, logging `message="Updated tags to '...'"`
    - **No Duplicates / Unchanged Values**: Fields with identical before/after values produce zero audit log entries.
  - **Batch Subtask Synchronization Auditing**: In `tasks.services.sync_subtasks`, all batch changes triggered by the Task Edit form are audited under `TaskActivity(action=TaskActivity.Action.UPDATED)` when `actor` is present:
    - **Added**: Logs `old_value=""`, `new_value=title`, `message="Added subtask: '{title}'"`
    - **Renamed**: Logs `old_value=old_title`, `new_value=title`, `message="Updated subtask: '{title}'"`
    - **Status Toggled**: Logs `old_value=str(old_completed)`, `new_value=str(is_completed)`, `message="Marked subtask '{title}' as completed/reopened."`
    - **Deleted**: Logs `old_value=deleted_title`, `new_value=""`, `message="Deleted subtask: '{deleted_title}'"`
    - Subtasks with unchanged titles and status produce zero audit entries.
  - **Inline Subtask Title Auditing**: In `tasks.views.subtask_update_view`, inline title modifications record both the previous title in `old_value` and the new title in `new_value`. If the submitted title is identical to the existing title, no database update or activity record is produced.
* **Comment Edit/Delete History & Thread Integrity (Phase 3 Discussion Reliability)**:
  - **Human Comment Edit History**:
    - Preserves strict server-side RBAC: only comment authors or workspace managers/admins can edit.
    - System comments strictly reject edit requests (`PermissionDenied` / HTTP 403).
    - Deleted/tombstoned comments strictly reject edit requests (`PermissionDenied` / HTTP 403).
    - Submitting unchanged content performs zero database writes and creates zero audit records.
    - When content is modified, versioned audit history is preserved in `comment.metadata['edit_history']` with `previous_content`, `edited_at`, `edited_by`, and `editor_name` without requiring schema migrations.
    - Logs a corresponding `TaskActivity(action=COMMENTED)` with `old_value=old_snippet`, `new_value=new_snippet`, and `message="Edited comment: '...'"` inside an atomic transaction.
  - **Human Comment Deletion & Thread Preservation**:
    - Preserves strict server-side RBAC: only comment authors or workspace managers/admins can delete.
    - System comments cannot be deleted (`PermissionDenied` / HTTP 403).
    - **Soft-Tombstoning with Hierarchy Preservation**: If a comment has threaded replies (`comment.metadata.get('parent_id') == comment.id`), it is never hard-deleted. Instead, its content is set to `"[This comment has been deleted]"` and `metadata['is_deleted'] = True` with deletion timestamp and actor, preserving child replies nested under `replies_list`.
    - **Leaf Comment Cleanup**: If a comment has zero replies, it is safely hard-deleted row-wise from the database.
    - **Auditable Deletion Logging**: Both soft-tombstoned and hard-deleted comments create an auditable `TaskActivity(action=COMMENTED, old_value=author_name, new_value="[Deleted]", message="Deleted comment: '...'")` entry inside `transaction.atomic()`.
    - **Tombstone Protection**: Tombstoned comments reject new replies (`"Cannot reply to a deleted comment."`), reject reaction toggles (`PermissionDenied`), and reject edit attempts (`PermissionDenied`).
    - **Card-Free UI Rendering**: In `task_detail.html`, tombstoned comments render `[This comment has been deleted]` in muted italic styling, suppress the three-dot overflow Edit/Delete actions, and hide reaction and reply buttons.
* **Task Status System Comments (Phase 4 Event Stream Integration)**:
  - **Paired Status Comments & Activities**: Whenever a task status genuinely changes, a paired `TaskComment(comment_type=SYSTEM, system_event_type='TASK_STATUS_CHANGED')` is created alongside the canonical `TaskActivity(action=STATUS_CHANGED)` audit log inside a single database transaction (`@transaction.atomic`).
  - **User-Visible Message Formats**:
    - Status transitions: `"{Actor Name} changed the task status from {Old Status} to {New Status}."` (e.g. `"Yaswanth changed the task status from In Progress to Done."`).
    - Product Backlog moves: `"{Actor Name} moved the task to Backlog."` (e.g. `"Yaswanth moved the task to Backlog."`).
    - Backlog to Sprint activation: `"{Actor Name} changed the task status from Backlog to To Do."`.
  - **Metadata Schema**: Preserves contextual properties without database schema alterations: `old_status`, `new_status`, `actor`, `changed_by`, `actor_id`, `task_code`, and `title`.
  - **Idempotency & Unchanged Status**: When the target status equals the current status, or when moving a task that is already in Backlog and To Do to Backlog, zero activities and zero comments are generated.
  - **Backlog Handling**: Transitioning to Backlog (`status='BACKLOG'`) sets `sprint_ref=None`, `sprint='Backlog'`, and `status=TaskStatus.TODO` within an atomic transaction, generating exactly one `TaskActivity` and one `TaskComment`.
  - **Immutability**: System comments remain non-editable and non-deletable (`PermissionDenied` 403), with reaction buttons suppressed.
  - **Card-Free Comments Tab Rendering**: In `task_detail.html`, status change events render with a dedicated emerald icon badge, display the human-readable headline, show the actor name, and feature an emerald status pill.
* **Task Creation & Edit Form Rules (`TaskForm`)**:
  - **10 Mandatory Fields**: All 10 fields are strictly mandatory: Title, Description, Assignee, Status, Sprint Iteration, Priority, Due Date, Estimated Hours, Tags, Subtasks (`subtasks_json`).
  - **Sprint Iteration Selection**: Explicit choice required between `backlog` (`sprint='Backlog'`, `sprint_ref=None`) and active workspace sprints. Submitting an unselected/empty value (`""`) raises a validation error.
  - **Estimated Hours**: Must be non-negative (`estimated_hours >= 0.0`).
  - **Subtask Checklist Invariant**: Subtasks JSON payload must contain at least 1 valid item with a non-empty title. Empty arrays or whitespace-only titles fail validation.
  - **Assignee Authorization**: Assignee must have an active `WorkspaceMembership` in the workspace (`status == MembershipStatus.ACTIVE`).
  - **Validation Failure Input Preservation**: On validation error, the view re-renders the form with HTTP 200 without redirecting, preserving user-submitted inputs, assignee selection (`assignee_user`), and dynamic subtask items (`existing_subtasks_json`).
* **Request Code Review Modal Invariants (`CodeReviewRequestForm`)**:
  - **Contextual Read-Only Metadata**: Task ID and Task Title are presented as read-only contextual underline displays.
  - **Mandatory Fields**: Title, GitHub PR URL, Assigned Reviewer, and Notes / Instructions for Reviewers are strictly required.
  - **GitHub PR URL Validation**: Validates against regex `^https?://(www\.)?github\.com/[\w.-]+/[\w.-]+/pull/\d+/?$`.
  - **Duplicate Active Review Prevention**: Rejects submissions if an active review (status not `CLOSED`, `MERGED`, `REJECTED`) for the same PR URL already exists on the task.
  - **Reviewer Authorization**: Reviewer must have an active workspace membership in the current workspace.
  - **Keyboard Dismissal**: Dismisses cleanly on Escape key press (`@keydown.escape.window="showCodeReviewModal = false"`) or clicking Cancel/Close.
  - **Validation Failure Input Preservation**: On validation error, `code_review_create_view` re-renders `task_detail_view` with `extra_context={'code_review_form': form, 'cr_reviewer_user': reviewer_user, 'show_cr_modal_initial': True}`, displaying inline errors and preserving entered data without redirecting.
* **Code Review Decision Governance & Discussion (Phase 3 & Approved Comments Redesign)**:
  - **Reviewer Decision Options**: `APPROVED`, `CHANGES_REQUESTED`, `REJECTED`.
  - **Permissions & RBAC**: Only the assigned reviewer (`cr.reviewer`) or a workspace Admin/Manager can record a formal decision. Contributors receive informative read-only guidance.
  - **Mandatory Decision Rationale**: Minimum 5 characters required with live counter (`X/5 min`) and validation warnings before submission is enabled.
  - **Prominent Decision Records**: Decisions are recorded in `TaskComment` with `metadata={'is_decision': True, ...}` and rendered as prominent, distinctly styled cards in the discussion feed with semantic borders (Emerald for `APPROVED`, Rose for `CHANGES_REQUESTED`, Slate for `REJECTED`), reviewer attribution, and blockquoted rationale.
  - **Architectural Separation of Review Lifecycle**:
    - Reviewer decisions evaluate code quality. The lifecycle tracks branch deployment and merge status (`In Review` → `Code Review Accepted` → `Merged` → `Closed`).
    - Approving a review moves the lifecycle to `Code Review Accepted`; it does **NOT** auto-merge the pull request or claim fake GitHub synchronization.
    - Explicit lifecycle actions (`Mark as Merged`, `Close Review`, `Reopen Review`) are available to authors and managers with confirmation modals.
  - **Centralized Rich Text Markdown Composer**:
    - Write and Preview mode switching with server-side sanitized preview rendering (`tasks:markdown_preview`).
    - Reusable Markdown formatting toolbar (`H1`-`H3`, `Bold`, `Italic`, `Strikethrough`, `Inline Code`, `Code Block`, `Quote`, `Bullet List`, `Numbered List`, `Link`, `Table`, `@ Mention`).
  - **Interactive `@mentions` Autocomplete**:
    - Triggered by typing `@` or clicking toolbar action.
    - Live search against active workspace members displaying avatar, full name, handle, role, and Contributor ID.
    - Automatically dispatches in-app notifications and email alerts with direct deep-links to the code review discussion tab.
  - **Threaded Discussions & Comment Lifecycle**:
    - Threaded replies connected by vertical divider lines, with dedicated nested reply composers and parent author notifications.
    - In-place comment editing for authors and admins with `(edited)` indicators and metadata history.
    - Safe deletion with confirmation modal and soft-tombstone protection when replies exist.
    - Thumbs-up (`👍`) reaction toggle endpoint with zero-migration JSON storage in `comment.metadata['reactions']`.
  - **Linked Task Invariant**: A review approval does NOT automatically mark the linked task `DONE`; the author remains responsible for task completion.
  - **Activity & History**: Records system audit events, logs `TaskActivity` on the parent task, and notifies relevant stakeholders.
* **Sprint Planning & Agile Iterations (Approved Implementation)**:
  - **Split View Layout**: Two-panel design featuring the Product Backlog on the left and the Selected Sprint committed items on the right (desktop 50/50, responsive stack on mobile).
  - **Square-Corner Visual System**: Consistent sharp rectangular corners (`rounded-none`, `border-radius: 0px`) across all cards, panels, buttons, inputs, dropdown filters, badges, modal dialogs, and task rows, accompanied by subtle 1px borders.
  - **Combined Task + Bug Effort Summaries (`BUG-EST-01`)**: Summary cards compute Committed Effort, Completed Effort (`Task DONE` + `Bug RESOLVED/CLOSED`), Remaining Effort, Unestimated Item Count (`tasks` + `bugs` where `estimated_hours is None`, explicitly supporting `0.0h` estimates), Total Committed Items, and Backlog estimated hours without an invented capacity ceiling. Estimated bugs display numeric hours (`Xh`) while unestimated historical bugs render `--`.
  - **Option B Bug Backlog Integration**: Bugs with `sprint = 'Backlog'`, blank, or `null` are eligible for backlog display. Allocating a bug updates its `sprint` CharField to the destination sprint name. Existing bugs with default `'Sprint 01'` are strictly excluded from the backlog.
  - **Task Backlog & Spillover Invariants**: Completed (`DONE`) tasks are strictly excluded from the eligible backlog. When a sprint is completed or cancelled, all unfinished tasks and bugs automatically return to the Product Backlog (`sprint_ref=None`, `sprint='Backlog'`).
  - **Server-Side Sprint Move Authorization**: `sprint_move_task_view` enforces workspace Admin/Manager permissions (`is_admin`, `is_manager`, `is_superuser`, `is_admin_role`). Unauthorized Contributors directly calling the endpoint receive an HTTP 403 Forbidden. Cross-workspace assignments are strictly rejected.
  - **Sprint Move Activity Logging**: All sprint allocations and returns to backlog execute inside `transaction.atomic()` and produce auditable `TaskActivity(action=UPDATED)` and `BugActivity(action=UPDATED)` entries capturing old and new sprint values and actor.
  - **Create Sprint Workflow**: Prominent `Create Sprint` action near the sprint selector opening a sharp-cornered modal. Validates required fields (`name`, `start_date`, `end_date`), enforces `end_date >= start_date`, and returns to the newly created planned sprint view.
  - **Non-Clipping People Hover Card**: Dedicated fixed viewport overlay (`position: fixed; z-index: 99999`) using `getBoundingClientRect()` with viewport boundary detection, rendering user initials, name, email, designation, System Role (`ADMIN`/`MANAGER`/`CONTRIBUTOR`), Tagging Role, and availability status without panel clipping.

## 8. Database Relationships
* `Task` belongs to `Workspace` (CASCADE).
* `Task` optionally belongs to `Sprint` (SET_NULL).
* `Task` has many `Subtask` (CASCADE).
* `Task` has many `TaskComment`, `TaskActivity`, `CodeReviewRequest` (CASCADE).
* `Task` has many linked `Bug` (SET_NULL).
* `CodeReviewRequest` links to `Task` (CASCADE), `requester` User (CASCADE), optional `reviewer` User (SET_NULL).

## 9. API & WebSocket Interactions
* `POST /tasks/w/<slug>/<task_code>/status/`: Asynchronous status transition API.
* `POST /tasks/w/<slug>/<task_code>/subtask/toggle/`: Checkbox toggle API for subtasks.
* `POST /tasks/w/<slug>/reviews/<review_code>/comment/`: Discussion comment and threaded reply submission.
* `POST /tasks/w/<slug>/reviews/<review_code>/comment/<comment_id>/edit/`: In-place comment editing for authors and admins.
* `POST /tasks/w/<slug>/reviews/<review_code>/comment/<comment_id>/delete/`: Comment deletion (soft-tombstone if replies exist, hard-delete if leaf).
* `POST /tasks/w/<slug>/reviews/<review_code>/comment/<comment_id>/react/`: Thumbs-up reaction toggle endpoint.
* `POST /tasks/w/<slug>/reviews/<review_code>/start/`: Review start lifecycle transition.
* `POST /tasks/w/<slug>/reviews/<review_code>/decision/`: Formal review decision submission endpoint.
* `POST /tasks/w/<slug>/reviews/<review_code>/lifecycle/`: Review lifecycle state transitions (`mark_merged`, `close_review`, `reopen_review`).

## 10. Notifications & Integrations
* Dispatches `TASK_ASSIGNED`, `TASK_STATUS_CHANGED`, and `TASK_DUE_SOON` notifications.
* Dispatches `CODE_REVIEW_DECISION` notifications (`NotificationCategory.SYSTEM`, `NotificationType.INFO`) to review requester with deep link to review details.
* Integrated with `timetracking.TimeEntry` to record labor directly against `task_code`.

## 11. Error States & Edge Cases
* Submitting duplicate task code -> System regenerates until unique.
* Modifying task without membership -> `403 Forbidden`.
* Attempting to create task without Admin/Manager role or active grant -> `403 Forbidden` (`PermissionDenied`).
* Attempting to delete task without Admin role -> `403 Forbidden` with access request prompt.
* Submitting review decision without permission -> `PermissionDenied` (403 Forbidden).
* Submitting empty or short review message -> `ValidationError` (400 Bad Request with flash error).
* Submitting review decision on already finalized review -> `ValidationError` (status remains unchanged).
* Task form validation error -> Re-renders `task_form.html` with field error labels and preserved inputs.
* Code review modal validation error -> Re-renders `task_detail.html` with modal open and preserved inputs.

## 12. Tests & Verification Evidence
* `tasks/tests.py`:
  - `SprintPlanningUnitTests` (12 tests): Validates sprint planning dashboard loads, admin sprint creation, sprint start and completion lifecycle, task allocation to sprint and return to backlog, quick task creation, and admin sprint editing.
  - `SprintPlanningImplementationVerificationTests` (8 tests): Validates Option B bug backlog inclusion and `'Sprint 01'` exclusion, Option A truthful effort summaries without fabricated capacity, server-side sprint-move authorization rejecting unauthorized contributors (HTTP 403), transactional task and bug activity logging, rejection of completed (`DONE`) task backlog returns, accurate assignee initials calculation without `??` fallbacks, neutral unassigned rendering, date range validation (`end_date >= start_date`), and state preservation across sprint redirects.
  - `TaskFormsAndCodeReviewRefinementTests` (13 tests): Rigorously validates all 10 required fields, backlog vs active sprint selection, negative hours rejection, subtask validation (minimum 1 item), assignee workspace authorization, form input and subtask persistence on failure, code review required fields, PR URL regex validation, duplicate active review rejection, reviewer workspace isolation, and modal data preservation.
  - `TaskThreadedCommentsAndReactionsTests` (16 tests): Validates metadata threaded comments, atomic comment-activity rollback, neutral reviewer fallback, single backlog activity, Phase 2 field-level change auditing, batch subtask sync auditing, inline subtask title edits, Phase 3 comment edit auditing with versioned history in metadata, leaf comment hard-deletion auditing, parent comment soft-tombstoning preserving child replies, and Phase 4 status-change system comments, unchanged-status skips, and Backlog transition pairing.
  - `TaskHubDefectsAndActivityTests`: Tests activity timeline event classification, headlines, snippets, and bug attachment isolation.
  - `TaskManagementTests` (32 tests): Task code generation, status transitions, subtask checklists, and threaded comments / reactions.
* `tasks/test_code_reviews_phase1.py` (7 tests): Code Review models, workspace listings, and request form validation.
* `tests/test_markdown_pipeline.py` (4 tests): Central markdown pipeline sanitization, code blocks, lists, and tables.
* `tasks/test_code_reviews_phase2.py` (14 tests): Code Review 3-tab detail view, review start lifecycle, and tabs.
* `tasks/test_code_reviews_phase3.py` (9 tests): Formal review decision engine, permissions, validations, activity logging, and notifications.
* **Cumulative Test Coverage**: 79 / 79 unit and integration tests passing (`Ran 79 tests in 101.710s / 109.292s, OK`).
* **Comments & Threaded Discussions (T24 Refinement)**:
  - Live `@mention` autocomplete powered by Alpine.js and workspace membership directory with keyboard navigation (`ArrowUp`/`ArrowDown`/`Enter`/`Tab`/`Escape`), avatars, roles, and Contributor ID badges (`#####C`).
  - Canonical mention interpolation `@[Name](CID)` matching `render_rich_text` parser and notification dispatcher.
  - Interactive three-dot overflow menus on both system event banners and user comments with clipboard link copy, contextual event filtering, and permission-gated Edit/Delete.
  - Zero-overlap timeline layout utilizing flexbox `gap-3.5` preventing CSS margin inversion across sorting and filtering toggles.

## 13. Sprint Planning & Dashboard Telemetry Defect Remediation (T25 Handover)
* **Weekly Throughput Root Cause & Resolution**:
  - *Root Cause*: `workspaces/views.py` previously lacked completed deliverable querysets and weekly time-bucket aggregation, relying on static sample bar placeholders. When unpopulated or with zero data, hardcoded SVG scaling (`height = count * 13`) caused bars to collapse into 0px invisibly with no empty state.
  - *Resolution*: Implemented true server-side 7-week bucketing (`throughput_weeks`) across `Task` (status=DONE), `Bug` (status in RESOLVED, CLOSED), and `CodeReviewRequest` (status in MERGED, CLOSED) with `select_related` optimization to prevent N+1 queries. Added dynamic SVG bar scaling (`barHeight(count)` / `barY(count)`), member-level client filtering, and a meaningful empty state when total throughput is zero.
* **Dashboard UI Defect Corrections**:
  - *Current Sprint Banner*: Added `min-w-0 flex-1`, `truncate`, and `whitespace-nowrap` on remaining-days badge to prevent overlap, clipping, and text collision across responsive viewports.
  - *Chart View Selector*: Enhanced active/inactive state contrast (`shadow-xs font-bold border border-slate-200/90 dark:border-obsidian-border`) while preserving button dimensions and seamless tab switching (`burndown`, `throughput`, `capacity`).
  - *Team Roster*: Resolved role badge overflow by adding `shrink-0 ml-2 whitespace-nowrap`, while preserving `people_hover_card.html`, Contributor IDs, functional roles, and owner attribution.
* **Sprint Planning UI Defect Corrections**:
  - *Empty State Heights & Contextual Guidance*: Reduced excessive padding on both Backlog (`py-4 px-3`) and Sprint Committed Work (`py-4 px-3`) empty states, adding contextual guidance and direct creation shortcuts (`+ New Task`, `+ Report Bug`, `+ Add from Backlog`).
  - *Task Metadata Spacing*: Balanced spacing between task IDs, priority badges, tags (`task.tags`), assignee avatars, and estimate hours (`space-x-3`) to prevent cramped card layouts.

## 14. Zero-Toggle Understandable Telemetry & UI Theme Optimization (T26 Refinement)
* **Zero-Toggle Layout Architecture**:
  - Removed graph tab switching buttons (`chartTab = 'burndown' | 'throughput' | 'capacity'`) that previously hid graphs behind toggles.
  - All three essential, understandable engineering graphs are now displayed simultaneously on one page in a balanced, medium-height 3-column responsive grid (`grid grid-cols-1 lg:grid-cols-3 gap-4.5 items-stretch`):
    1. **Sprint Velocity Burndown (Line Graph)**: Real-time burndown curve with ideal dashed guideline, actual area fill gradient (`#2563eb`), target pacing line, 7 milestone nodes, dynamic vertical crosshair tracking following mouse movement, and rich interactive tooltip (`Date`, `Status`, `Remaining pts`, `Burned pts`).
    2. **Weekly Output Throughput (Bar Graph)**: 7-week rolling buckets displaying side-by-side grouped bars for completed Tasks (Blue `#2563eb`), Defects (Rose `#e11d48`), and Code Reviews (Purple `#9333ea`) with dynamic SVG height scaling, hover column illumination, rolling deliverable totals, and interactive tooltip.
    3. **Work Streams Distribution (Pie / Donut Chart)**: 88px SVG Donut ring showing active task/bug/review proportions, central item count and sprint progress percentage, and 3 interactive breakdown stream rows with click-to-filter triggers that directly switch the Work Command Center.
* **Proportional Medium Height & Zero Dead Space**:
  - All 3 cards share an identical, medium-height canvas (`h-[160px]`, ~255px total card height) with clean viewBox coordinates (`viewBox="0 0 380 145"`), eliminating vertical stretching, large empty voids, or cramped layouts.
* **UI Theme & Contrast Resolution**:
  - Registered missing `obsidian-850` (`#141c2e`) and `obsidian-750` (`#20293a`) color tokens in `tailwind.config.js` and recompiled CSS via standalone Tailwind CLI, resolving missing background classes across dark mode cards, badges, hover tints, and progress tracks.
  - Reinforced high contrast for labels (`text-slate-500 dark:text-zinc-400`, `fill-slate-500 dark:fill-zinc-400`), headings (`text-slate-900 dark:text-zinc-100`), and dark tooltips (`bg-slate-900/95 dark:bg-obsidian-900/95 text-white border-slate-700/80 dark:border-obsidian-border`).
* **100% Element Parity**:
  - Preserved Top Workspace Command Header, 4 KPI Summary Cards, Current Sprint executive strip with pulsating indicator and countdown badge, 5-Stage Mini Sprint Pipeline Bar, Work Command Center with tabbed streams and real-time pulse, Team Roster with IDs and non-clipping hover cards, and Workspace Specifications.


## 15. Power BI Interactive Cursor Visualization, Spacious Multi-Row Layout & Real Sprint Scope Burndown (T27 Refinement)
* **Root Causes of User Friction**:
  - *Graph Dimensions*: Squeezing 3 charts side-by-side into 1 row (`grid-cols-3`) with `h-[160px]` made all cards cramped (~360px width each), bars microscopic (~5px wide), and labels squished.
  - *Sprint Velocity Dissonance*: In the 1st graph (Sprint Velocity), the header indicated a sprint scope of 2 pts / 5 items, yet the Y-axis displayed hardcoded scale `32p, 24p, 16p, 8p, 0p` with a static line dropping from 32p to 14p, completely disconnecting from real sprint data.
  - *Power BI Interactivity*: User requested rich cursor hover tracking, column illumination bands, expanded slices, and comprehensive multi-attribute floating tooltip cards.
* **Spacious Multi-Row Telemetry Architecture**:
  - **Row 1 (`grid grid-cols-1 lg:grid-cols-12 gap-5`)**:
    - **Col 1 (lg:col-span-8 — ~780px wide, `h-[260px]` canvas)**:
      **Whole Project & Sprint Velocity Burndown (Whole Graph — Line)**:
      - Dynamic Y-axis dynamically scaled to real active sprint scope (e.g. 5 items / points, 4, 3, 1, 0) calculated server-side in `workspaces/views.py`.
      - Proportional SVG coordinates (`viewBox="0 0 760 180"`) with cubic bezier spline curve, ideal burndown guideline, target projection horizon, and gradient area fill.
      - Power BI Cursor Tracking: Vertical dashed tracking line (`stroke="#3b82f6" stroke-dasharray="3,3"`), illuminated halo ring on hovered milestone nodes (`r="7"` with glowing stroke), and rich dark Power BI glass tooltip (`Sprint Milestone`, `Date`, `Status`, `Remaining Scope`, `Burned Scope`, `Sprint Velocity`).
      - Proper Legend: Solid Blue (`Actual Remaining Scope`), Dashed Slate (`Ideal Burndown Pace`), Dotted Blue (`Target Projection Horizon`), and cadence indicator (`1.4 items/day`).
    - **Col 2 (lg:col-span-4 — ~400px wide, `h-[260px]` canvas)**:
      **Work Streams & Quality Distribution (Pie / Donut Chart)**:
      - Generous 110px Donut ring (`r=42`, circumference `263.9`) with segment expansion on hover (`stroke-width="14"`).
      - Live central readout: Total Active Deliverables count and sprint `% DONE`.
      - 3 interactive category progress rows (Sprint Tasks in Blue, Defect Triage in Rose, Code Reviews in Purple) with hover scaling, percentage calculations, and direct click-to-filter triggers to the Work Command Center.
      - Proper Legend: Quality Index badge (`94%`), gate status (`5/5 Gates • 0 Blockers`).
  - **Row 2 (lg:col-span-12 — full width ~1200px wide, `h-[260px]` canvas)**:
    **Weekly Engineering Throughput & Output (Weekly Graph — Bar)**:
    - Full width layout provides each of the 7 rolling weekly buckets ~150px of breathing room (`viewBox="0 0 1030 180"`, `x = [80, 225, 370, 515, 660, 805, 950]`).
    - Grouped vertical rounded bars: Tasks (Blue, 14px wide), Defects (Rose, 14px wide), Reviews (Purple, 14px wide).
    - Clear week date ranges on X-axis (`Sep 28–Oct 04`, `Oct 05–Oct 11`, ..., `Current Week`).
    - Integer Y-axis scale (`throughputMaxVal`, 75%, 50%, 25%, 0).
    - Power BI Hover Tracking: 120px wide translucent highlight band illuminating hovered week column, elevated bar styling, and floating dark glass card with week range, total deliverable count, and itemized task/bug/review breakdown.
    - Proper Legend: Color swatches for Tasks, Defects, and Reviews with total output count and 7-week rolling cadence summary.
* **100% Element Parity & Absolute Testing Compliance**:
  - Full element parity preserved across Workspace Command Center Header, 4 KPI Summary Cards, Current Sprint Executive Banner, 5-Stage Mini Pipeline, Work Command Center with tabbed streams and pulse, Team Roster, and Workspace Specifications.
  - Zero automated tests executed per explicit instructions.
  - Zero database migrations created.

## 16. Known Limitations

* Live drag-and-drop Kanban reordering is rendered server-side with Alpine.js optimistic updates.

## 17. Future Work
* Native GitHub webhook synchronization to auto-transition tasks when PRs are merged.

## 18. Security & Integrity Hardening (`M2.1`, `M2.2`, `M2.5`)
* **Centralized Assignee & Sprint Validation (`M2.1`):** `tasks/services.py:create_task()` and `tasks/views.py:sprint_quick_create_task_view()` validate that any assigned user holds an active `WorkspaceMembership` in the task's workspace and that `sprint_ref` belongs to the same workspace.
* **Code Review Self-Approval Block & Task Testing Transition (`M2.2`):** Both `update_code_review_status()` and `submit_code_review_decision()` lock the `CodeReviewRequest` row (`select_for_update()`), block the review requester and task assignee from approving/deciding their own review regardless of Admin/Manager role, and automatically transition the linked `Task` to `TESTING` (with `TaskActivity`) on `APPROVED` when the task is in `TODO`, `IN_PROGRESS`, or `CODE_REVIEW`. `code_review_status_update_view()` returns HTTP `403` on `PermissionDenied` and surfaces `ValidationError` cleanly.
* **Collision-Safe ID Retry & Partial-Save Sprint Sync (`M2.5`):** `create_task()` retries `task_code` generation (up to 5 savepoints) exclusively on `IntegrityError` referencing `task_code` (and `generate_unique_task_code()` validates existence on fallback); `Task.save()` keeps `Task.sprint` synchronized with `Task.sprint_ref.name` even on partial `update_fields=['sprint_ref']` saves.
* **Request Code Review Modal Viewport Layout:** Both `templates/tasks/task_detail.html` and `templates/tasks/code_review_list.html` constrain the Request Code Review dialog to `max-h-[90vh] flex flex-col overflow-hidden`, pin the header and footer (`shrink-0`), scroll the form body independently (`flex-1 min-h-0 overflow-y-auto`), and lock `document.body` (`overflow-hidden`) while open.
* **Optional Subtasks on Task Creation:** `tasks/forms.py:TaskForm` and `templates/tasks/task_form.html` allow creating/editing tasks without subtasks (no mandatory asterisk or required-subtask validation), while preserving JSON format validation and `sync_subtasks()` when subtasks are provided.
* **Phase A List Query & Presence Optimization (`tasks/views.py`):** `task_list_view` eagerly selects `assignee__profile`, `reporter__profile`, and `user__profile` for active workspace members, consolidates `status_counts` into a single conditional `.aggregate()` query (replacing six separate `.count()` queries), and resolves member/assignee availability in one batch via `attach_users_availability()`, reducing `task_list_view` from `34` SQL queries (`4845.3 ms` baseline) to `14` SQL queries (`1871.0 ms` in live benchmark; `9` SQL queries in isolated regression test).
* **`PROD-PERF-01` Kanban Board Optimization (`tasks/views.py`, `templates/tasks/kanban_board.html` — 30 Dec 2026):** `task_board_view` annotates `board_subtask_count` and `board_completed_subtask_count` via `Count('subtasks', distinct=True)` (keeping protected `tasks/models.py` untouched), adds `assignee__profile`/`reporter__profile`/`user__profile` `select_related`, materializes `active_members`, and batches presence via `attach_users_availability()`. Verified O(1) query scaling (30-run contention-free benchmark with real subtasks): **`43→15` (`-65.1%`)** at 5u, **`133→15` (`-88.7%`)** at 25u, **`251→15` (`-94.0%`, `234→0` dups; local SQLite Med `268.8→157.5 ms`, p95 `454.8→265.6 ms`)** at 50u; identical `15` queries on isolated PG17.12 (3u & 20u). Also added `select_related('user', 'user__profile')` + `list(...)` on `sprint_planning_view`.

</details>

