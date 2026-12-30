# Module 04: Bug Management & Defect Triage

## 1. Purpose
Provides defect tracking, severity triage, reproduction steps documentation, environment logging, and bi-directional linkage with agile tasks.

## 2. Implementation Status
* **Status**: **Implemented, Tested & Owner Approved (`BUG-EST-01` Optional Estimation + Phase 2 Refinements + `M3.1` Step C Private Attachment Cutover — `19 Dec 2026`)**
* **Evidence**: `bugs/models.py` (`bugs.0005_bug_estimated_hours`), `bugs/views.py`, `bugs/forms.py`, `bugs/services.py`, `files/services.py`, `bugs/tests.py`, `templates/bugs/bug_form.html`, `templates/bugs/bug_detail.html`.
* **Private Storage Cutover (`M3.1` Step C, 2026-12-13)**: `attach_file_to_bug()` routes binary evidence through `store_private_workspace_file()` (fail-closed to `aetherspace-private`, centralized `validate_uploaded_file` `20 MB` limit, `lock_workspace_for_quota()`), `templates/bugs/bug_detail.html` renders `Max {{ max_file_size_mb }}MB` (`20MB`) dynamically, and `bug_attachment_delete_view` cleans up unreferenced `StoredFile` objects via `cleanup_unreferenced_attachment_file()` and the transactional `PendingStorageDeletion` outbox.

## 3. Main User Workflows
1. **Defect Raising**: Contributor or QA engineer clicks "Raise Bug".
2. **Identification & Severity**: System assigns collision-safe ID with `B-` prefix and 6 digits (e.g. `B-882316`). Reporter specifies:
   - Title: Required non-whitespace string (minimum 3 characters).
   - Severity: Required valid choice (`SEV1 - Blocker`, `SEV2 - Major`, `SEV3 - Moderate`, `SEV4 - Minor`).
   - Environment: Required valid choice (`PRODUCTION`, `STAGING`, `DEVELOPMENT`, `QA`).
   - Priority: Required valid choice (`LOW`, `MEDIUM`, `HIGH`, `CRITICAL`).
   - Status: Required valid choice (`OPEN`, `IN_PROGRESS`, `RESOLVED`, `CLOSED`).
   - Subsystem Module: Optional choice from active `workspaces.WorkspaceModule`.
   - Assignee: Optional member selection via Search-First People Picker component (`people_search_select.html`).
   - Reporter: Searchable member selection via the exact same Search-First People Picker component (`people_search_select.html with field_name='reporter'`), defaulting to `request.user` on initial creation and preserving current reporter on edit.
   - Repro Steps: Optional rich text, rejects whitespace-only submissions (minimum 5 characters if provided).
   - Expected Result, Actual Result, Browser/Device, Sprint, Estimated Hours (optional decimal hours in `0.25h` increments, `0.00–999.99`), Labels: Optional technical diagnostics & effort planning. Historical bugs remain unestimated (`NULL` / `--`) until explicitly updated, and `Actual Time Logged` from `[Bug: B-######]` `TimeEntry` logs stays strictly separate from `estimated_hours`.
3. **Task Linkage**: Reporter optionally binds the bug to a parent story/task (`tasks.Task`). Bi-directional defect attachment/detachment is supported via Task Hub.
4. **Triage & Resolution**: Engineers triage defect:
   - `OPEN` -> `IN_PROGRESS` -> `RESOLVED` -> `CLOSED`.
   - Status updates can be executed via the cockpit or inline dropdown.
5. **Activity & Comments**: Every status change, assignment update, and comment is logged to `BugActivity` and `BugComment`.

## 4. User Roles & Permissions
* **Workspace Admin & Manager**: Can reassign, reprioritize, edit, close, or delete any bug in the workspace.
* **Workspace Contributor**: Can raise bugs, comment, attach diagnostic files, and resolve bugs. Editing is strictly enforced server-side (`BUG-01`): Contributors may edit only defects they reported or are assigned to. Deletion requires an access grant (`can_manage_content`).

<details markdown="1">
<summary>Technical Reference: Bug Templates, URLs, Forms, Models, DB Relations & Test Evidence</summary>

## 5. Pages & Templates
* `templates/bugs/bug_list.html`: Searchable and filterable defect register with Sev 1/2 highlight banners.
* `templates/bugs/bug_detail.html`: Defect cockpit with repro steps, linked task card, comments, and attachments.
* `templates/bugs/bug_form.html`: Defect intake form adhering to the design system:
  - Strict plain horizontal underline fields (`border-0 border-b`, transparent backgrounds, `focus:border-blue-600`, no card enclosures).
  - Vertically stacked sections with subtle dividers (`border-t border-slate-200 dark:border-zinc-800`).
  - Inline red error messages directly beneath invalid fields (`text-rose-500 font-medium`).
  - Shared component underline variants: `people_search_select.html with variant='underline'` for both Assignee and Reporter, and `rich_text_editor.html with variant='underline'` for Description and Reproduction Steps.
* `templates/bugs/bug_dashboard.html`: Visual defect health dashboard with status donut segments and module distributions.
* `templates/bugs/my_bugs.html`: Cross-workspace personal bug tracker.

## 6. URLs, Views, Services & Models
* **URLs**: `bugs/urls.py` (`bug_list`, `bug_dashboard`, `bug_detail`, `bug_create`, `bug_edit`, `bug_status_update`, `bug_activity`, `bug_delete`, `bug_comment_add`, `bug_comment_edit`, `bug_comment_delete`, `bug_attachment_upload`, `bug_attachment_delete`, `my_bugs`).
* **Views**: `bugs/views.py` (`bug_create_view`, `bug_edit_view` with selected assignee and reporter preservation on validation failure and server-side active membership validation).
* **Forms**: `bugs/forms.py` (`BugForm` with underline widget classes and strict clean methods).
* **Models**: `Bug`, `BugActivity`, `BugComment`, `BugAttachment`.

## 7. Business Rules & Invariants
* Blueprint ID Rule: Bug IDs must start with `B-` followed by 6 numeric digits (e.g. `B-882316`). Implemented in `bugs.services.generate_unique_bug_code()`.
* Workspace Integrity: Model `clean()` and `BugForm` clean methods strictly validate that `module`, `linked_task`, `assignee`, and `reporter` belong to the exact same workspace as the bug.
* Severity Badging: Sev 1 (Blocker) bugs trigger red attention styling across dashboard cards.

## 8. Database Relationships
* `Bug` belongs to `Workspace` (CASCADE).
* `Bug` optionally references `tasks.Task` (SET_NULL, related_name='bugs').
* `Bug` optionally references `workspaces.WorkspaceModule` (SET_NULL, related_name='bugs').
* `Bug` has many `BugComment`, `BugActivity`, `BugAttachment` (CASCADE).

## 9. API & WebSocket Interactions
* `POST /bugs/w/<slug>/<bug_code>/status/`: Quick status transition API.
* File upload integration streams screenshots and attachments directly to Supabase Cloud Storage.

## 10. Notifications & Integrations
* Dispatches `BUG_REPORTED`, `BUG_ASSIGNED`, and `BUG_STATUS_CHANGED` notifications and transactional emails.
* Defect attachment and detachment post automatic system comments back to linked `tasks.Task`.

## 11. Error States & Edge Cases
* Submitting bug with module or task from another workspace -> `ValidationError: "Selected module does not belong to this workspace."`
* Assigning or reporting user outside active workspace membership -> Server-side validation failure; input is sanitized and rejected.
* Whitespace-only bug title -> `ValidationError: "Bug title is required and cannot be whitespace only."`
* Whitespace-only reproduction steps -> `ValidationError: "Reproduction steps cannot be whitespace only."`
* Accessing non-existent bug code -> `404 Not Found`.

## 12. Tests & Verification Evidence
* `bugs/tests.py`: 54+ automated unit and integration tests passing (`BugTrackingTests`, `BugMentionReDoSSecurityTests`, `BugDashboardAndUIRemediationPhase3Tests`, `BugFormAndUIRefinementTests`, `BUGEST01BugEstimationTests`), plus `PreReleaseBlockersRegressionTests.test_blk02_bug_create_view_rbac_for_contributor_manager_and_admin` verifying `BLK-02` (`bug_create_view` `final_sprint` fix + centralized `sprint.manage` RBAC for Contributor, Manager, and Admin).

</details>

## 13. Known Limitations
* Automated stack-trace parsing from external error trackers is not currently connected.

## 14. Future Work
* Sentry / crash-report webhook ingestion to automatically generate draft defect records.
* **`PROD-PERF-01` Bug List Optimization (`bugs/views.py` — 30 Dec 2026):** `bug_list_view` consolidates all 6 status tab `.count()` queries into 1 conditional `.aggregate()`, reuses `paginator.count` for `total_filtered`, eagerly selects `assignee__profile`/`reporter__profile`/`user__profile`, materializes `active_members` & `page_bugs`, and batches presence via `attach_users_availability()`. Verified O(1) query scaling across 5/25/50 users: **`35→17` (`-51.4%`)**, **`33→17` (`-48.5%`)**, **`33→17` (`-48.5%`, `15→0` dups)**.
