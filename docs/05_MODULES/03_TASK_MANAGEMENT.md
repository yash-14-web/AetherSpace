# Module 03: Task Management & Agile Sprints

## 1. Purpose
Provides agile backlog management, sprint execution, 6-digit task tracking (`######`), subtask checklists, and GitHub Pull Request code reviews (`CR-######`) for team initiatives.

## 2. Implementation Status
* **Status**: **Implemented and Tested**
* **Evidence**: `tasks/models.py`, `tasks/views.py`, `tasks/services.py`, `tasks/tests.py`.

## 3. Main User Workflows
1. **Task Creation**: Workspace Admin or Manager (or Contributor with an approved Temporary Access Grant) creates a task using plain horizontal underline form fields. System auto-generates a unique 6-digit numeric ID (`task_code`, e.g. `619347`) with duplicate collision handling.
2. **Backlog to Sprint**: Manager assigns tasks to an active or planned `Sprint` with estimated hours, or selects Backlog (No Sprint).
3. **Task Execution & Kanban**: Tasks transition through the agile lifecycle:
   - `TODO` -> `IN_PROGRESS` -> `CODE_REVIEW` -> `TESTING` -> `DONE`.
4. **Subtasks & Checklist**: Contributors break complex tasks into ordered checklist items (`Subtask`) with completion progress percentages. Form submission requires at least one valid subtask.
5. **Code Review Submission**: Developer submits PR review request (`CR-######`) with GitHub PR URL from the task detail modal or dedicated view. Reviewer inspects and transitions status (`REQUESTED` -> `IN_REVIEW` -> `APPROVED` / `CHANGES_REQUESTED` -> `MERGED`).
6. **Defect Linking**: QA links existing defects (`B-######`) directly to the task or creates new linked bugs.

## 4. User Roles & Permissions
* **Workspace Admin & Manager**: Full control over all tasks, sprint planning, task creation, reassignment, and deletion.
* **Workspace Contributor**: Can edit tasks assigned to or reported by them, update subtasks, transition status, and log work hours. Task creation (`task.create`) and deletion (`task.delete`) require an active `TemporaryAccessGrant` via `GlobalAccessRequest`.

## 5. Pages & Templates
* `templates/tasks/task_list.html`: Sprint board and searchable task backlog.
* `templates/tasks/sprint_planning.html`: Agile Sprint Planning Command Center with split-view layout (Product Backlog on Left, Selected Sprint Committed Work on Right), Option A truthful effort metrics KPI cards, Option B bug backlog integration, sharp-cornered Create Sprint modal workflow, server-side sprint-move authorization, and fixed non-clipping people hover cards.
* `templates/tasks/task_detail.html`: Full task view with subtasks, comments, activity stream, linked bugs, and the **Request Code Review Modal** (plain horizontal underline layout, read-only Task ID/Title, GitHub PR URL input, reviewer people picker with `allow_empty=true`, markdown notes editor, Escape-key dismissal, and error re-rendering with input preservation).
* `templates/tasks/task_form.html`: Create/edit task form. Adheres strictly to the plain horizontal underline fields design system (`border-0 border-b border-slate-200 dark:border-zinc-800 bg-transparent rounded-none px-0 py-2 text-sm`), no card enclosures or boxed panels, thin horizontal dividers (`border-t`), 2-column meta layout, red required asterisks (`*`), inline red error labels, live markdown rich text editor with underline variant and script-isolated component (`window.aetherRichTextEditor`), and dynamic subtask checklist manager.
* `templates/tasks/code_review_list.html`: Workspace-wide dedicated Code Review dashboard with status tabs and reviewer filtering.
* `templates/tasks/code_review_request_form.html`: Dedicated modal and standalone review request creation.
* `templates/tasks/code_review_detail.html`: Full 3-tab Code Review workspace screen (Overview, Comments & Decision, Activity & History).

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
* **Code Review Decision Governance (Phase 3)**:
  - Allowed decisions: `APPROVED`, `CHANGES_REQUESTED`, `REJECTED`.
  - Permissions: Only the assigned reviewer or a workspace Admin/Manager can record a formal decision.
  - Required Message: Non-empty rationale / feedback (minimum 3 characters) must accompany every decision.
  - Linked Task Invariant: A review approval does NOT automatically mark the linked task `DONE`; the author remains responsible for task completion.
  - Activity & History: Records a system audit event on the review, posts a decision comment to the review stream, and appends a `TaskActivity` entry to the parent task containing the review code, status, reviewer name, feedback, and action URL.
  - Notifications: Automatically dispatches in-app notification to the requester with direct deep-link to the review detail page (self-notifications suppressed).
* **Sprint Planning & Agile Iterations (Approved Implementation)**:
  - **Split View Layout**: Two-panel design featuring the Product Backlog on the left and the Selected Sprint committed items on the right (desktop 50/50, responsive stack on mobile).
  - **Square-Corner Visual System**: Consistent sharp rectangular corners (`rounded-none`, `border-radius: 0px`) across all cards, panels, buttons, inputs, dropdown filters, badges, modal dialogs, and task rows, accompanied by subtle 1px borders.
  - **Option A Truthful Effort Summaries**: Transparent KPI cards displaying Committed Hours, Completed Hours, Remaining Hours, Unestimated Item Count, and Total Committed Items without an invented capacity ceiling, denominator, or misleading percentage gauge. Bugs disclose missing estimates (`--`) honestly without fabricating hours.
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
* `POST /tasks/w/<slug>/reviews/<review_code>/start/`: Review start lifecycle transition.
* `POST /tasks/w/<slug>/reviews/<review_code>/decision/`: Formal review decision submission endpoint.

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

## 13. Known Limitations
* Live drag-and-drop Kanban reordering is rendered server-side with Alpine.js optimistic updates.

## 14. Future Work
* Native GitHub webhook synchronization to auto-transition tasks when PRs are merged.

