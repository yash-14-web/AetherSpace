# Module 02: Dashboards (Master, Workspace, Admin)

## 1. Purpose
Provides high-altitude executive visibility and operational focus across three tiers:
1. **Master Dashboard**: Cross-workspace overview for managers and multi-team contributors.
2. **Workspace Dashboard**: Tactical cockpit for a single workspace (active sprint, burndown, assigned tasks, defects, meetings).
3. **Admin Dashboard**: System health, approval queues, storage metrics, and compliance logs.

## 2. Implementation Status
* **Status**: **Owner Accepted (Cross-User Staging QA Pending)**
* **Evidence**: `workspaces/views.py` (`master_dashboard`, `workspace_dashboard`, `dashboard_router`), `admin_panel/views.py`.

## 3. Main User Workflows
1. **Master Dashboard (`/workspaces/master/`, `/workspaces/dashboard/`)**:
   - **Executive Command Header**: Multi-workspace portfolio summary showing active workspaces, distinct colleagues, and quick actions (`New Workspace`, `Meet Hub`, `Global Bug Radar`).
   - **5-Card Global KPI Matrix**: Aggregates Workspaces (Admin/Manager breakdown), Active Tasks (% in active sprints), Open Bugs (Sev 1/Sev 2 breakdown + real resolution % bar), Code Reviews (pending PRs excluding `MERGED`/`CLOSED`/`REJECTED` + real merge % bar), and Meetings (scheduled/live & next call).
   - **Cross-Workspace Telemetry & Charts**:
     - *Cross-Workspace Workload Benchmark*: Grouped bar chart comparing active tasks, open bugs, and pending reviews across top 6 active projects (`Top 6 of N` indicator when >6) with Power BI hover tooltips and right-aligned Y-axis labels.
     - *Portfolio Stream Ratio*: Interactive donut ring and clickable progress bars breaking down active tasks, bugs, and reviews.
     - *Global 7-Week Deliverables Throughput*: Full-width rolling Mon–Sun bar chart aggregating verified completed tasks, resolved bugs, and merged code reviews across all accessible workspaces using local timezone (`Asia/Kolkata`) date bounds.
   - **Interactive Workspace Portfolio Grid**: Role filter chips (`All`, `Admin`, `Manager`, `Contributor`), live name filter with filtered empty state (`Reset Portfolio Filter`), authentic workspace identity badges (`identity_badge.html`), active sprint progress strips, 4-pillar metric breakdown (`Tasks`, `Bugs`, `Reviews`, `Team`), and batched deduplicated storage utilization (`get_workspaces_storage_bytes_map`).
   - **Cross-Workspace Action Radar & Operations Rail**: Tabbed Defect Queue, Pending Code Reviews, and unified **Multi-Project Pulse** (`TaskActivity`, `BugActivity`, `FileActivity` with human-readable labels, `Meeting` sorted by `-created_at` with module + workspace badges) alongside Today's Calls Across Workspaces (uncapped `meetings_today_count`) and Global Storage Portfolio. *(Master Dashboard `MD-01`–`MD-06` + `M3.3` owner-satisfied; cross-user Contributor redirect & single-workspace Manager routing verification retained separately.)*
2. **Workspace Dashboard (`/workspaces/w/<slug>/`)**:
   - **4-Card KPI Summary Matrix**: Real database metrics for Active Tasks (distinguishing workspace-wide open tasks from active sprint open/total counts and sprint completion `%`), Defect Triage (`open_bugs_count`, `SEV1`/`SEV2` count, and real defect resolution rate `%`), Code Reviews (`pending_reviews_count`, `merged_reviews_count`, and real merge rate `%`), and Team & Meetings (`total_members_count` with Admin/Manager/Contributor breakdown and today's Meet Hub call count).
   - **Sprint Velocity & Scope Burndown**: Verified historical remaining-scope polyline built exclusively from recorded `TaskActivity` completion timestamps (`STATUS_CHANGED -> Done`, or initial `CREATED` timestamp for tasks created directly in `DONE`). Displays honest empty/unavailable states when no active sprint is running (`burndown_mode='no_sprint'`), when 0 tasks are assigned (`empty_sprint`), or when historical completion timestamps are absent (`snapshot_only`)—never fabricating fallback scopes or synthetic midpoint values.
   - **Weekly Engineering Throughput & Contributor Breakdown**: 7-week rolling (Mon–Sun) deliverable bars (`Tasks` completed, `Bugs` resolved/closed, `Code Reviews` merged) bucketed by verified status-transition events (`TaskActivity`, `BugActivity`, `TaskComment`) and filterable by stable member UUIDs (`selectedMemberId`), paired with the complete active workspace member delivery chart (no fixed 10-seat cap) and dynamically scaled SVG width.
   - **Work Streams & Operations Rail**: Tabbed Active Tasks, Defect Queue, and Pending Code Reviews (matching `pending_reviews_count`) with live client-side filtering across Priority (`priorityFilter`), Sprint Status (`statusFilter`), and Member UUID (`selectedMemberId`) plus filtered empty states; unified multi-module **Team Pulse & Activity** stream (`TaskActivity`, `BugActivity`, `FileActivity` with human-readable action labels, `Meeting`, ordered by `-created_at` with zero cross-recipient `Notification` exposure and natural inline spacing); authorized **Team Channels** activity card (`Channel` messages accessible to `request.user` formatted via `chat_preview:channel_member_lookup` before truncation, resolving structured and legacy `@email` mentions for authorized workspace members while preserving ordinary email addresses and stripping Markdown/call payloads, zero DM exposure); Today & Deadlines; complete scrollable Team Roster (single `people_hover_card.html` per member with O(N) in-memory hierarchy caching); and centralized `get_workspace_storage_metrics` quota display. *(Phase A & B + final UI fixes owner-approved; `M3.3` deferred to Master Dashboard audit.)*
3. **Admin Dashboard (`/admin-panel/`)**:
   - Executive statistics: total users, pending approvals, total workspaces, active call sessions, storage utilized.
   - Real-time audit log stream.

## 4. User Roles & Permissions
* **Platform Admin**: Full access to Admin Dashboard, Master Dashboard, and any workspace they join.
* **Workspace Manager**: Enjoys cross-workspace synthesis on the Master Dashboard and management controls on the Workspace Dashboard.
* **Contributor**: Sees personalized task lists, time logs, and schedule items scoped to their active memberships.

<details markdown="1">
<summary>Technical Reference: Dashboard Templates, URLs, Views, Models & Telemetry Queries</summary>

## 5. Pages & Templates
* `templates/workspaces/master_dashboard.html`: Cross-workspace cockpit.
* `templates/workspaces/workspace_dashboard.html`: Single workspace cockpit.
* `templates/admin_panel/dashboard.html`: Platform administrative console.

## 6. URLs, Views, Services & Models
* **URLs**: `/workspaces/dashboard/` -> `workspaces:dashboard` (router), `/workspaces/master/` -> `workspaces:master_dashboard`, `/workspaces/w/<slug>/` -> `workspaces:workspace_dashboard`, `/admin-panel/` -> `admin_panel:dashboard`.
* **Views**: `dashboard_router`, `master_dashboard`, `workspace_dashboard` in `workspaces/views.py`.
* **Models Utilized**: `Workspace`, `Task`, `Bug`, `Meeting`, `TimeEntry`, `StoredFile`, `AuditLog`.

## 7. Business Rules & Invariants
* Master Dashboard scopes workspaces to `request.user`'s active `WorkspaceMembership` records (or all active workspaces for Platform Admins / Superusers, synchronized with `workspace_context` for sidebar & switcher parity) and enforces unified server-side eligibility (`_user_can_access_master_dashboard`: Platform Admins, Superusers, Global Managers, multi-workspace members, or single-workspace `ADMIN`/`MANAGER` members under `M3.3`, redirecting ineligible single-workspace Contributors to their `workspace_dashboard`).
* Distinct colleague counts deduplicate users belonging to multiple workspaces.
* All metrics, chart telemetry, sprint progress strips, and action queues are aggregated in grouped queries using `Count`, `Max`/`Min`, and `Case/When` without N+1 loops, duplicate hover-card renders, or fabricated fallback metrics.
* **Phase A Query & Presence Consolidation (`workspaces/views.py`, `workspaces/permissions.py`, `workspaces/context_processors.py`):**
  * `workspace_dashboard` and `master_dashboard` share loaded `request._user_memberships`, `request._user_workspaces`, and `request._workspace_storage_metrics` with `workspace_context` and pass active `membership` directly into `can_user_perform_action()` to skip duplicate role/membership queries.
  * Team Roster, Owner, and Project Lead presence lookups run via a single `attach_users_availability()` batch (`1` Redis `MGET` + `<=2` active-meeting SQL queries) alongside `'...__profile'` `select_related` joins, eliminating per-member Redis GETs and `MeetingParticipant`/`CallSession` N+1 loops.
  * `workspace_dashboard` consolidates `Task`, `Bug`, `CodeReviewRequest`, and `Meeting` summary counts, removes unused activity queries, and reduces cold view queries from `73` (`11092.7 ms` baseline) to `46` (`1751.6 ms`; `40` reused / `1350.7 ms`), while `master_dashboard` drops from `39` (`4338.9 ms`) to `32` (`1309.6 ms` cold / `1070.7 ms` reused) alongside lower day-of run network latency (`212.4 ms` vs `577.2 ms` baseline PG connect+select).
* Data passed to frontend charts (`ws-burndown-data`, `ws-throughput-data`, `contributor-breakdown-data`) uses Django's XSS-safe `|json_script` tag rather than raw `|safe` interpolation, and interactive member filters bind via `data-member-id` UUID attributes.
* Team Pulse & Activity strictly excludes cross-recipient `Notification` records to prevent private notification leakage across workspace members, and Team Channels strictly queries authorized `Channel` messages (`conversation__isnull=True`, `is_deleted=False`) without exposing private DMs or unauthorized private channels.
* Blueprint Rule 18: Stacked full-width modular sections preserve clean visual hierarchy in both Obsidian Dark and Clean Slate Light modes.

## 8. Database Relationships
* Combines queries across `workspaces.Workspace`, `tasks.Task`, `bugs.Bug`, and `meetings.Meeting`.

## 9. API & WebSocket Interactions
* Real-time clock and live time tracking updates via Alpine.js timers.
* Incoming call modals operate universally across all dashboard pages via `GlobalCallConsumer`.

## 10. Notifications & Integrations
* Displays active unread notification badges in the universal header.

## 11. Error States & Edge Cases
* User with 0 workspaces -> Master Dashboard presents friendly empty state with "Create Workspace" or "Waiting for Invitation" prompt.
* Workspace with 0 active sprints -> Displays "No Active Sprint — Plan Sprint" card for managers.

## 12. Tests & Verification Evidence
* `workspaces/tests.py`: Master dashboard and workspace dashboard unit tests.
* `tests/e2e/test_workspace_dashboard_and_calendar.spec.ts`: E2E test suite.

## 13. Known Limitations

</details>
* Sprint burndown chart is currently rendered via clean SVG/CSS progress indicators rather than external JavaScript charting libraries.

## 14. Future Work
* Exportable sprint velocity and burndown reports in PDF/CSV format.
* **`PROD-PERF-01` Baseline Check (30 Dec 2026, `perf/prod-perf-01`):** `workspace_dashboard` (`42` queries, `1` dup) and `master_dashboard` (`34` queries, `0` dups) verified already O(1) across 5, 25, and 50 synthetic users and kept as **separate follow-up items** outside F4–F7. Admin Dashboard optimized separately (`52→26` queries, `0` dups — see `12_ADMINISTRATION.md`).
