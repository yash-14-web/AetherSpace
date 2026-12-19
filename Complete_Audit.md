AETHERSPACE — COMPREHENSIVE APPLICATION-WIDE TECHNICAL & FUNCTIONAL AUDIT REPORT
Document ID: AUDIT-MASTER-2026-11-21
Project: AetherSpace High-Performance Team Collaboration Platform
Repository: https://github.com/yash-14-web/AetherSpace.git
Branch: staging/meet-hub-test
Audit Mode: READ-ONLY STATIC INSPECTION (Zero Database/Code Mutations)
Auditors: Senior Full-Stack Django Developer, Security Engineer, Performance Architect, QA Auditor, UI/UX Auditor
Consolidated Delivery Date: November 21, 2026

CONTINUATION CHECKPOINT & HANDOVER STATUS
This audit represents the combined, verified work initiated under Claude and completed under Gemini. All prior findings, static analysis scripts, and subagent outputs were fully recovered, deduplicated, verified against live source code, and synthesized into this unified document.
1. Progress Recovery Matrix

Audit Phase / Domain
Status
Recovery Source & Evidence
Handover Outcome
Git & Working Tree State
COMPLETED
git status -s, git branch (34 modified, 10 untracked)
Verified clean baseline; zero file regressions
Repository Inventory
COMPLETED
File tree scan across 13 apps, 354 routes, 170 templates, 50 models
Complete system mapped
Area 1: Accounts, Auth, RBAC & Admin
COMPLETED
scratch/audit_reports/01_accounts_auth_admin.md (39.6 KB)
63 structured findings integrated
Area 2: Workspaces & Dashboards
COMPLETED
scratch/audit_reports/02_workspaces_dashboards.md (33.4 KB)
43 structured findings integrated
Area 3: Tasks, Sprint Planning & Code Review
COMPLETED
scratch/audit_reports/03_tasks_sprint_codereview.md (37.8 KB)
106 structured findings integrated
Area 4: Bugs & Files Storage
COMPLETED
scratch/audit_reports/04_bugs_files_storage.md (28.7 KB)
55 structured findings integrated
Area 5: Chat, Meetings & WebRTC Channels
COMPLETED
scratch/audit_reports/05_chat_meetings_webrtc.md (29.9 KB)
24 structured findings integrated
Area 6: Calendar, Notifications, Time Tracking & Settings
COMPLETED
scratch/audit_reports/06_calendar_notif_time_settings.md (18.1 KB)
39 structured findings integrated
Area 7: Templates, Navigation, UI/UX & A11y
COMPLETED
scratch/audit_reports/07_templates_ui_a11y_nav.md (24.4 KB)
57 structured findings integrated
Area 8: Cross-Module Routing, Docs & Dependencies
COMPLETED
scratch/audit_reports/08_cross_module_routing_docs.md (20.6 KB)
26 structured findings integrated
Consolidated Synthesis & 18-Section Master Report
COMPLETED (Newly Delivered)
Unified cross-verification & artifact generation
Fully synthesized master deliverable


SECTION 1: EXECUTIVE SUMMARY
A rigorous, multi-dimensional read-only audit of the entire AetherSpace platform was conducted across all 13 Django applications, core architectural middleware, database models, asynchronous Channels/WebRTC routing, Tailwind/Alpine.js frontend components, and the authoritative technical documentation suite (docs/).
Key Metrics & Telemetry Overview:
Total Verified Findings: 413
Critical Severity: 24 (Immediate production vulnerabilities, route 500 crashes, data corruption hazards)
High Severity: 111 (Privilege de-escalation failures, N+1 query storms, XSS risks, broken core workflows)
Medium Severity: 173 (Inconsistent validation, schema discrepancies, unindexed queries, accessibility gaps)
Low Severity: 105 (Cosmetic UI inconsistencies, missing badge styling, minor code cleanliness items)
Top Critical Insights:
Account Takeover Vulnerability (Critical): accounts/views.py:221 and templates/accounts/forgot_password.html:51 unconditionally expose the live password reset cryptographic token URL in the HTTP response and template without checking settings.DEBUG. Any unauthenticated actor can enter an email address and immediately reset the password.
Unhandled 500 Server Crashes in Global Routing (Critical): calendars/views.py:48 and files/views.py:83 invoke redirect('workspaces:workspace_list') when an unassigned user enters /calendar/ or /files/. Because workspace_list does not exist in workspaces/urls.py, Django throws an unhandled NoReverseMatch 500 error.
Vertical Privilege Escalation in Workspace Membership (Critical): workspaces/views.py:960 (direct_add_member) allows Workspace Managers to add users and assign them the ADMIN role, completely bypassing Admin-only authority.
Orphaned WebSocket Architecture in Meetings (Critical): templates/meetings/meeting_room.html completely fails to establish a WebSocket connection to ws/meetings/room/<code/>. It relies exclusively on 25-second HTTP polling and machine-local BroadcastChannel, breaking cross-network WebRTC signaling and real-time host evictions.
Global N+1 Performance Overhead (Critical/High): workspaces/context_processors.py:35 and notifications/context_processors.py:15 execute un-cached database queries on every single HTTP request across the entire application, creating an unnecessary query storm.
Chat Storage Protocol Violation (High): chat.MessageAttachment stores file uploads directly on local disk storage (upload_to='chat/%Y/%m/') instead of Supabase Cloud Storage (StoredFile), risking data loss upon ephemeral container restarts in production.

SECTION 2: VERIFIED GIT AND REPOSITORY STATE
1. Active Branch & Baseline Verification
Active Git Branch: staging/meet-hub-test (Verified via git branch --show-current)
Remote URL: origin https://github.com/yash-14-web/AetherSpace.git
Latest Commit: f6084c0 feat: improve workspace settings and GitHub repository integration
Working Tree Status: 34 modified files (unstaged), 10 untracked directories/files, 0 staged changes.
2. Pre-Existing User Modifications (Preserved Intact)
The audit confirmed that all 34 modified files from prior workspace dashboard, sprint planning, and task form refinements remain completely intact. No git commands (stage, commit, push, reset, checkout, stash, clean) were executed.
Protected Files Preserved:
static/css/dist/styles.css
static/css/src/input.css
static/js/aether_markdown.js
tasks/models.py
templates/base.html
templates/components/universal_hover_card.html

SECTION 3: COMPLETE MODULE INVENTORY
The application consists of 13 custom modular Django applications, 354 URL routes, 170 templates, and 50 database models:

App Name
Primary Responsibilities
Models Count
Views / Endpoints
Templates Directory
core
Landing page, global middleware, error handlers, search
1
6 views
templates/core/, templates/errors/
accounts
User identity, registration, auth, sessions, audit logging
4
14 views
templates/accounts/, templates/profile/
admin_panel
Platform admin, backups, tenant audit, system config
3
28 views
templates/admin_panel/
workspaces
Workspace tenant isolation, memberships, dashboards, hierarchy
7
32 views
templates/workspaces/
tasks
Task tracking, sprint planning, kanban, code review pipeline
7
38 views
templates/tasks/
bugs
Defect tracking, triage, severity scoring, defect kanban
4
22 views
templates/bugs/
chat
Direct messaging, channel discussions, attachments, reactions
6
18 views
templates/chat/
meetings
Meet Hub, JaaS/Jitsi bridge, WebRTC signaling, recordings
5
16 views
templates/meetings/
calendars
Unified calendar, event scheduling, attendee RSVP, filters
3
12 views
templates/calendars/
files
Supabase storage metadata, folder hierarchy, sharing, versions
4
20 views
templates/files/
notifications
In-app alerts, email notifications, activity triggers
2
8 views
templates/notifications/
timetracking
Stopwatch timer, timesheets, manual time logs, reports
2
10 views
templates/timetracking/
user_settings
Profile preferences, theme, notification settings, security
2
12 views
templates/settings/


SECTION 4: FUNCTIONAL COMPLETENESS FINDINGS
The functional audit evaluated every user workflow, CRUD operation, form submission, and state machine transition:
1. Incomplete Agile Lifecycle Workflows
Broken Code Review Advancement: In tasks/services.py:480 and tasks/views.py:1020, submitting an APPROVED decision updates the CodeReviewRequest status to APPROVED, but fails to advance the underlying Task status from CODE_REVIEW to TESTING. The task remains stuck in code review.
Missing Subtask Enforcement in Quick-Create: While the primary TaskForm strictly enforces at least 1 subtask, sprint_quick_create_task_view allows creating tasks with zero subtasks, creating data asymmetry.
Code Review Quality Gates Client-Only Storage: In templates/tasks/code_review_detail.html:291-310, the quality gate checklist (Linting, Tests, Security, Performance) is stored entirely in the browser's localStorage. Decisions made by one reviewer do not synchronize to other team members or the server.
2. Missing Empty, Error, and Loading States
Defect Dashboard False Alert State: templates/bugs/bug_dashboard.html:120 applies urgent red alert CSS styles even when active defect counts are zero.
Timesheet Empty State Missing: When a user has logged zero hours in a week, templates/timetracking/timesheet.html renders an unconstrained empty table instead of an informative empty state with a 'Start Timer' CTA.
Master Dashboard Single-Workspace Redirection Trap: In workspaces/views.py:89, dashboard_router requires count > 1 to access the Master Dashboard. A Manager of a single workspace is locked out of the Master Dashboard view.

SECTION 5: MISSING FEATURES AND WORKFLOWS

Module
Feature Name
Documented Blueprint Reference
Actual Implementation Status
Gap Description
calendars
Attendee RSVP API
docs/05_MODULES/07_CALENDAR_AND_EVENTS.md
MISSING
Documented endpoint POST /calendar/w/<slug>/events/<id>/rsvp/ does not exist in views or URLs.
meetings
Meeting Cancellation Screen
meetings/views.py:787
BROKEN
View renders meetings/meeting_cancel.html which does not exist (disk has meeting_confirm_cancel.html).
meetings
Live Signaling WebSocket
templates/meetings/meeting_room.html
DISCONNECTED
Frontend never connects to ws/meetings/room/; uses 25s HTTP polling instead.
chat
Message Editing & Soft Deletion
docs/05_MODULES/05_CHAT_AND_COLLABORATION.md
SCHEMA GAP
Message model lacks is_edited, edited_at, and deleted_at fields.
admin_panel
Automated Backup Export
admin_panel/backup_service.py
MISSING DEPENDENCY
Uses openpyxl which is missing from requirements.txt.
user_settings
Webhook Event Dispatcher
templates/settings/integrations.html
UI STUB
Webhook configuration inputs render but are not wired to backend dispatchers.


SECTION 6: NAVIGATION AND BROKEN-LINK FINDINGS
1. Critical 500 Route Crashes (NoReverseMatch)
calendars/views.py:48: When a user with no workspaces visits /calendar/, calendar_router executes return redirect('workspaces:workspace_list'). Since workspace_list is not a registered route in workspaces/urls.py, Django crashes with an unhandled 500 error.
files/views.py:83: When an unassigned user visits /files/, files_router also executes return redirect('workspaces:workspace_list'), crashing with NoReverseMatch.
2. Severe 404 Links in User Profiles
templates/profile/my_tasks.html:123 & my_bugs.html:115: Detail links are constructed using slug=task.workspace.slug task_code=task.id. Because task_detail_view expects a 6-digit numeric task_code and bug_detail_view expects bug_code (B-XXXXXX), passing the model UUID causes an immediate 404 Not Found.
3. Missing Sidebar Navigation Destinations
templates/components/sidebar.html:70-85: The collapsed global narrow rail jumps directly from Time Tracking to Files, omitting Calendar entirely.

SECTION 7: SECURITY AUDIT FINDINGS
1. Authentication & Token Exposure
CRITICAL (SEC-ACC-01): accounts/views.py:221 renders dev_reset_url with live cryptographic password reset tokens in HTTP responses.
CRITICAL (SEC-ACC-02): accounts/views.py:291 renders live email verification links in HTTP context without DEBUG gating.
CRITICAL (SEC-SET-01): aetherspace/settings.py:19-22 contains a hardcoded fallback SECRET_KEY string.
2. Authorization & RBAC Boundaries
CRITICAL (WS-SEC-004): workspaces/views.py:960 allows Workspace Managers to add users and assign them the ADMIN role.
HIGH (SEC-MOD-01): accounts/models.py:191-196 sets is_staff = True and is_superuser = True when role is ADMIN, but never revokes them upon role demotion to MANAGER or CONTRIBUTOR.
HIGH (TSK-VIEW-SEC-001): tasks/views.py:643 allows assigning cross-workspace users by raw assignee_id.
HIGH (TSK-VIEW-SEC-003): tasks/views.py:909 accepts arbitrary status updates in code review endpoints without reviewer role checks.
3. Cross-Site Scripting (XSS) & Input Validation
HIGH (SEC-TPL-01): templates/accounts/pending_approval.html:80 interpolates unvalidated request.GET['cid'] inside an Alpine @click handler, permitting Reflected XSS.
CRITICAL (WS-SEC-008): workspaces/services.py:96 checks SVG uploads only for <script tags, allowing Stored XSS via inline event handlers (onload, onerror).
HIGH (FILE-VIEW-01): files/views.py:903 version upload endpoint completely bypasses dangerous file extension validation.

SECTION 8: PERFORMANCE AUDIT FINDINGS
1. Global Context Processor Overhead
workspaces/context_processors.py:35: Executes 1-2 un-cached SQL queries on EVERY HTTP request across the entire site to compute can_user_perform_action.
notifications/context_processors.py:15: Executes 2 database queries on EVERY HTTP request to calculate unread notification counts.
2. N+1 Query Storms in Core Lists
tasks/models.py:116 (Sprint.task_status_breakdown): Executes 6 separate COUNT(*) queries every time the property is accessed.
templates/tasks/kanban_board.html: Calling subtask_count and completed_subtask_count executes 2 SQL queries per card.
chat/views.py:210 (chat_home_view): Unread channel message counts are evaluated using a Python loop firing individual SQL queries per channel.
timetracking/views.py:145: Timesheet calculations execute nested daily queries for each team member.

SECTION 9: DATABASE AND DATA INTEGRITY FINDINGS
1. ID Generation Race Conditions
tasks/services.py:45 & accounts/models.py:21-31: generate_unique_task_code and generate_unique_contributor_id use in-Python existence checks without atomic database locks or IntegrityError retry handling, creating race conditions under high concurrency.
2. Dual Sprint Tracking Discrepancy
tasks/models.py:277: Task maintains both a legacy sprint CharField (default="Sprint 01") and a relational sprint_ref ForeignKey. When moving tasks to Backlog or different sprints, these fields desynchronize.
3. Orphaned Storage Blobs
bugs/views.py:1120: Deleting a defect attachment deletes only the join table record; the underlying StoredFile and Supabase Storage binary blob remain orphaned.

SECTION 10: UI/UX CONSISTENCY FINDINGS
1. Design Token Drift
Inconsistent border-radius tokens: Legacy cards use rounded-2xl while new plain underline forms use rounded-none.
Hardcoded color tokens: Some templates use arbitrary dark hex codes (dark:bg-[#0c1322], dark:bg-[#0c101d]) instead of standardized Tailwind tokens (#09090b / #18181b).
2. Layout Clipping & Overlaps
Timesheet Table (templates/timetracking/timesheet.html:897): 9-column unconstrained table causes severe horizontal clipping on tablet viewports.
Base Layout Missing Skip Link: templates/base.html:36 lacks a <a href="#main-content">Skip to content</a> link, degrading keyboard accessibility.

SECTION 11: CROSS-MODULE INTEGRATION FINDINGS
Tasks -> Sprint Planning: Task creation via sprint quick-add bypasses the mandatory subtask validation rule.
Tasks -> Code Review -> Testing: Code review approval does not transition task to TESTING.
Chat -> Storage: Chat attachments bypass Supabase Cloud Object storage and write to ephemeral local disk.
Meetings -> Calendar: Editing linked calendar events does not update the corresponding Meeting schedule.
Profiles -> Tasks & Bugs: Profile activity tables link to tasks and defects by UUID instead of human codes, resulting in 404s.

SECTION 12: DOCUMENTATION GAPS
Undocumented Production Models: 8 active database models (WorkspaceInvitation, WorkspaceAccessRequest, TaskAttachment, BugAttachment, MeetingInvite, CalendarEventAttachment, FileComment, FileActivity) are completely missing from docs/03_DATABASE_SCHEMA.md.
Phantom Middleware: docs/02_SYSTEM_ARCHITECTURE.md documents WorkspaceMiddleware, which does not exist in code or settings.py.
Mismatched Template Names in Docs: docs/05_MODULES/07_CALENDAR_AND_EVENTS.md cites calendar_month.html (code uses calendar_view.html).
Environment Variables Drift: .env.example is missing 22 variables actually used in settings.py (REDIS_URL, CSRF_TRUSTED_ORIGINS, SITE_URL, JAAS_*).

SECTION 13: MASTER INDEX OF ALL AFFECTED FILES AND FINDINGS
Finding ID
Severity
File:Line
Category
Summary Description
FINDING-ACC-MOD-01
HIGH
accounts/models.py:191-196
SECURITY
Superuser and staff flags are not revoked upon admin role demotion
FINDING-ACC-MOD-02
HIGH
accounts/models.py:41,199
DATA INTEGRITY
User.username overflow on emails longer than 150 characters
FINDING-ACC-MOD-03
MEDIUM
accounts/models.py:21-31
DATA INTEGRITY
Race condition in generate_unique_contributor_id without database-level concurrency handling
FINDING-ACC-MOD-04
MEDIUM
accounts/models.py:252-283
PERFORMANCE
Missing database indexes on AuditLog created_at and filtering fields
FINDING-ACC-MOD-05
LOW
accounts/models.py:204-249
PERFORMANCE
Missing indexes on UserSession active status and expiration
FINDING-ACC-VIEW-01
CRITICAL
accounts/views.py:221
SECURITY
Password reset token URL rendered in response/session without DEBUG check
FINDING-ACC-VIEW-02
CRITICAL
accounts/views.py:291
SECURITY
Email verification link exposed in context/session without DEBUG check
FINDING-ACC-VIEW-03
HIGH
accounts/views.py:142-156
DATA INTEGRITY
User and UserProfile created without transaction.atomic()
FINDING-ACC-VIEW-04
HIGH
accounts/views.py:140-163
FUNCTIONAL
Registration does not trigger verification email or set verification session
FINDING-ACC-VIEW-05
HIGH
accounts/views.py:52-96
SECURITY
Missing rate limiting / brute-force lockout on login endpoint
FINDING-ACC-VIEW-06
MEDIUM
accounts/views.py:99-106
SECURITY
Logout view accepts GET requests without CSRF protection
FINDING-ACC-VIEW-07
MEDIUM
accounts/views.py:108-163
SECURITY
Missing rate limiting / bot protection on registration endpoint
FINDING-ACC-VIEW-08
HIGH
accounts/views.py:656-661
PERFORMANCE
Profile activity category counts perform four full queries capped at 100 in Python
FINDING-ACC-VIEW-09
MEDIUM
accounts/views.py:756-785
SECURITY
Changing password does not invalidate other active UserSession records
FINDING-ACC-VIEW-10
LOW
accounts/views.py:641-654
PERFORMANCE
Profile activity log query is not paginated
FINDING-ACC-URL-01
MEDIUM
accounts/urls.py:27
SECURITY
Logout URL route mapped to GET-accessible view
FINDING-ACC-URL-02
LOW
accounts/urls.py:19-21
FUNCTIONAL
Duplicate and overlapping password change URL routes
FINDING-ACC-FRM-01
HIGH
accounts/forms.py:80-108
SECURITY
RegistrationForm bypasses standard Django password validators
FINDING-ACC-FRM-02
HIGH
accounts/forms.py:298-348
SECURITY
AvatarUploadForm relies on client-provided Content-Type without magic byte validation
FINDING-ACC-FRM-03
MEDIUM
accounts/forms.py:170-187
SECURITY
PasswordResetConfirmForm omits Django password validators
FINDING-ACC-FRM-04
MEDIUM
accounts/forms.py:226-244
SECURITY
PasswordChangeCustomForm omits Django password validators
FINDING-ACC-FRM-05
LOW
accounts/forms.py:270-295
FUNCTIONAL
UserProfileForm bio length validation mismatch with model
FINDING-ACC-SRV-01
HIGH
accounts/services.py:271
PERFORMANCE
N+1 queries when calculating direct_reports_count across user workspace roles
FINDING-ACC-SRV-02
MEDIUM
accounts/services.py:192-230
FUNCTIONAL
authenticate_user does not track failed attempts in cache or DB
FINDING-ACC-SRV-03
MEDIUM
accounts/services.py:48-95
FUNCTIONAL
create_user_with_profile service method is bypassed by register_view
FINDING-ACC-BCK-01
MEDIUM
accounts/backends.py:19-31
SECURITY
EmailBackend does not mitigate timing attacks when user does not exist
FINDING-ACC-BCK-02
LOW
accounts/backends.py:19
DATA INTEGRITY
EmailBackend uses .first() on case-insensitive filter without unique constraint assertion
FINDING-ACC-TOK-01
HIGH
accounts/tokens.py:10-14
SECURITY
EmailVerificationTokenGenerator does not invalidate token on email address change
FINDING-ADM-MOD-01
MEDIUM
admin_panel/models.py:66-119
PERFORMANCE
Missing composite database indexes on AdminAuditLog
FINDING-ADM-MOD-02
LOW
admin_panel/models.py:14-63
DATA INTEGRITY
SystemSetting JSON value parser does not validate deserialized structure
FINDING-ADM-VIEW-01
HIGH
admin_panel/views.py:1198-1216
SECURITY
Backup restore confirmation accepts unauthenticated raw base64 payload from POST body
FINDING-ADM-VIEW-02
HIGH
admin_panel/views.py:270-305
SECURITY
Deactivating a user via user_toggle_status does not revoke active UserSession records
FINDING-ADM-VIEW-03
HIGH
admin_panel/views.py:308-348
SECURITY
Changing user role from Admin to Contributor does not revoke Django staff/superuser flags
FINDING-ADM-VIEW-04
MEDIUM
admin_panel/views.py:539-586
DATA INTEGRITY
Deleting a workspace cascades DB records but leaves orphaned Supabase storage files
FINDING-ADM-VIEW-05
MEDIUM
admin_panel/views.py:55-115
PERFORMANCE
Unoptimized workspace membership count annotations across user list
FINDING-ADM-URL-01
LOW
admin_panel/urls.py:1-85
FUNCTIONAL
Admin panel endpoints lack standardized namespacing for API vs UI routes
FINDING-ADM-FRM-01
MEDIUM
admin_panel/forms.py:51-85
FUNCTIONAL
UserEditForm omits phone number and bio length validation
FINDING-ADM-FRM-02
LOW
admin_panel/forms.py:14-48
DATA INTEGRITY
SystemSettingForm allows invalid JSON schemas for complex system settings
FINDING-ADM-PERM-01
MEDIUM
admin_panel/permissions.py:15-35
SECURITY
Unprivileged authenticated users are redirected to login instead of receiving 403 Forbidden
FINDING-ADM-PERM-02
MEDIUM
admin_panel/permissions.py:20-25
SECURITY
Inactive admin users pass decorator check if session remains authenticated
FINDING-ADM-SRV-01
HIGH
admin_panel/services.py:101-118
PERFORMANCE
N+1 queries in get_storage_metrics iterating over all workspaces
FINDING-ADM-SRV-02
MEDIUM
admin_panel/services.py:45-98
PERFORMANCE
get_system_stats executes six separate full table count queries without caching
FINDING-ADM-SRV-03
LOW
admin_panel/services.py:650-685
DATA INTEGRITY
log_admin_action runs outside caller's atomic transaction
FINDING-ADM-BCK-01
HIGH
admin_panel/backup_service.py:1200-1450
DATA INTEGRITY
Backup restore execution does not run inside a single atomic transaction
FINDING-ADM-BCK-02
MEDIUM
admin_panel/backup_service.py:1100-1200
SECURITY
Unencrypted backup exports expose full user PII in plain text
FINDING-WSP-PERM-01
HIGH
workspaces/permissions.py:20-45
SECURITY
has_workspace_role ignores suspended or archived workspace status
FINDING-WSP-PERM-02
MEDIUM
workspaces/permissions.py:24-27
SECURITY
Superuser bypasses workspace status checks unconditionally
FINDING-WSP-PERM-03
LOW
workspaces/permissions.py:48-95
FUNCTIONAL
Workspace ID parameter resolution fails if named other than workspace_id or slug
FINDING-SET-01
CRITICAL
aetherspace/settings.py:19-22
SECURITY
Hardcoded fallback SECRET_KEY used when environment variable is omitted
FINDING-SET-02
HIGH
aetherspace/settings.py:25
SECURITY
DEBUG defaults to True when DJANGO_DEBUG environment variable is unset
FINDING-SET-03
HIGH
aetherspace/settings.py:28
SECURITY
ALLOWED_HOSTS defaults to wildcard '*' when unset
FINDING-SET-04
MEDIUM
aetherspace/settings.py:55-66
SECURITY
Content Security Policy (CSP) middleware is completely missing
FINDING-SET-05
MEDIUM
aetherspace/settings.py:120-135
SECURITY
HSTS and secure cookies only enabled if not DEBUG
FINDING-MID-01
MEDIUM
core/middleware.py:45-52
SECURITY
RequestLoggingMiddleware trusts unvalidated X-Forwarded-For header
FINDING-MID-02
HIGH
core/middleware.py:188-290
PERFORMANCE
MaintenanceModeMiddleware executes database query on every HTTP request
FINDING-MID-03
MEDIUM
core/middleware.py:120-135
PERFORMANCE
ActiveWorkspaceMiddleware executes membership SQL query on every request
FINDING-MID-04
LOW
core/middleware.py:230-245
FUNCTIONAL
Maintenance mode returns HTML response for AJAX/API requests
FINDING-TPL-FORGOT-01
CRITICAL
templates/accounts/forgot_password.html:47-55
SECURITY
Reset URL with active cryptographic token rendered in HTML UI
FINDING-TPL-VERIFY-01
CRITICAL
templates/accounts/verification.html:70-79
SECURITY
Email verification link with token rendered in HTML UI
FINDING-TPL-PENDING-01
HIGH
templates/accounts/pending_approval.html:80
SECURITY
Reflected XSS in Alpine.js @click handler via contributor_id
FINDING-TPL-LOGIN-01
LOW
templates/accounts/login.html:35-85
FUNCTIONAL
Missing lockout feedback / rate limit notification in UI
FINDING-TPL-REG-01
MEDIUM
templates/accounts/register.html:45-120
FUNCTIONAL
Registration form lacks client-side password strength meter
FINDING-TPL-RESET-01
LOW
templates/accounts/reset_password.html:40-90
FUNCTIONAL
Password mismatch errors not associated with specific confirmation field
WS-SEC-001
HIGH
workspaces/models.py:404
SECURITY
WorkspaceMembership.reporting_to lacks cross-workspace isolation validation in model clean().
WS-SEC-002
HIGH
workspaces/models.py:534
SECURITY
WorkspaceInvitation.accept() does not verify that accepting user's email matches invitation email.
WS-SEC-003
HIGH
workspaces/models.py:536
SECURITY
WorkspaceInvitation.accept() does not verify workspace seat capacity before accepting.
WS-SEC-004
CRITICAL
workspaces/views.py:960
SECURITY
direct_add_member allows Managers to add members and assign ADMIN role (Privilege Escalation).
WS-SEC-005
HIGH
workspaces/views.py:1543
SECURITY
workspace_project_details allows Managers to modify workspace name, security mode, and storage provider.
WS-SEC-006
MEDIUM
workspaces/views.py:1765
SECURITY
workspace_module_delete allows Managers to delete modules without Admin authorization or audit logging.
WS-SEC-007
HIGH
workspaces/views.py:1054
SECURITY
accept_invitation view allows authenticated user to accept invite sent to different email address.
WS-SEC-008
CRITICAL
workspaces/services.py:96
SECURITY
Stored XSS vulnerability in SVG logo processing: only checks <script tag, ignoring event handlers.
WS-SEC-009
MEDIUM
workspaces/forms.py:145
SECURITY
WorkspaceUpdateForm.logo_file lacks Python-level file size and MIME type validation in clean_logo_file.
WS-SEC-010
HIGH
workspaces/context_processors.py:16
SECURITY
Context processor filters memberships strictly by user=request.user, omitting Superusers from workspace navigation.
WS-SEC-011
CRITICAL
templates/workspaces/team.html:1061
SECURITY
Team template renders Direct Add Member modal to Managers with ADMIN role assignment option.
WS-SEC-012
HIGH
templates/workspaces/accept_invite.html:43
SECURITY
Invitation accept template renders accept button for logged-in user without email match warning.
WS-FUNC-001
MEDIUM
workspaces/models.py:404
FUNCTIONAL
WorkspaceMembership has no validation preventing circular reporting chains (A -> B -> A).
WS-FUNC-002
MEDIUM
workspaces/views.py:89
FUNCTIONAL
dashboard_router locks Managers with exactly 1 workspace out of Master Dashboard.
WS-FUNC-003
LOW
workspaces/views.py:1208
FUNCTIONAL
delete_workspace checks request.user.is_superuser but ignores request.user.is_admin_role.
WS-FUNC-004
MEDIUM
workspaces/urls.py:14
FUNCTIONAL
Missing route and view to cancel or revoke pending workspace invitations.
WS-FUNC-005
LOW
workspaces/urls.py:7
FUNCTIONAL
Missing route for a user to voluntarily leave a workspace (/w/<slug>/leave/).
WS-FUNC-006
HIGH
templates/workspaces/workspace_dashboard.html:1275
FUNCTIONAL
`burndownPoints: {{ burndown_points_json
WS-FUNC-007
HIGH
templates/workspaces/workspace_dashboard.html:848
FUNCTIONAL
Priority filter dropdown x-model="priorityFilter" does not filter task stream items.
WS-FUNC-008
HIGH
templates/workspaces/workspace_dashboard.html:1138
FUNCTIONAL
Member filter buttons set selectedMemberFilter but task stream rows do not bind it.
WS-FUNC-009
MEDIUM
templates/workspaces/master_dashboard.html:167
FUNCTIONAL
Master dashboard workspace cards omit task, defect, and sprint health metrics.
WS-FUNC-010
MEDIUM
templates/workspaces/settings.html:473
FUNCTIONAL
Archive button submits entire WorkspaceUpdateForm via inline JS instead of dedicated action.
WS-FUNC-011
HIGH
templates/workspaces/create.html:32
FUNCTIONAL
Alpine x-data="{ name: '', slug: '' }" blanks out user input when form re-renders with validation errors.
WS-FUNC-012
MEDIUM
templates/workspaces/no_workspaces.html:16
FUNCTIONAL
"No Workspaces" template tells Admins/Managers to wait for invite instead of showing "Create Workspace".
WS-PERF-001
CRITICAL
workspaces/context_processors.py:35
PERFORMANCE
can_user_perform_action executes 1-2 redundant DB queries on EVERY HTTP request across the entire site.
WS-PERF-002
HIGH
workspaces/models.py:448
PERFORMANCE
effective_reporting_to property executes 1 to 3 queries per member without explicit manager (N+1).
WS-PERF-003
HIGH
workspaces/models.py:628
PERFORMANCE
WorkspaceModule.bug_count and active_bug_count properties fire 2 queries per row in module lists (N+1).
WS-PERF-004
HIGH
workspaces/views.py:291
PERFORMANCE
Throughput calculation in workspace_dashboard executes in-memory nested loops for 7 weeks.
WS-PERF-005
HIGH
workspaces/views.py:609
PERFORMANCE
workspace_team calls m.effective_reporting_to in a loop, triggering dozens of N+1 queries.
WS-PERF-006
MEDIUM
workspaces/services.py:141
PERFORMANCE
process_and_save_workspace_logo synchronously writes to Supabase Storage AND local storage.
WS-PERF-007
MEDIUM
templates/workspaces/workspace_dashboard.html:1118
PERFORMANCE
Team roster renders all members in right column without pagination or virtualization.
WS-PERF-008
MEDIUM
templates/workspaces/team.html:250
PERFORMANCE
Team directory renders all active members in table and org chart without pagination.
WS-PERF-009
MEDIUM
templates/workspaces/modules.html:86
PERFORMANCE
Modules table renders all architectural modules without pagination.
WS-PERF-010
HIGH
templates/workspaces/includes/org_chart_branch.html:33
PERFORMANCE
Recursive template inclusion org_chart_branch.html creates deep template context overhead.
WS-UI-001
MEDIUM
templates/workspaces/workspace_dashboard.html:815
UI/UX
Workspace dashboard uses rounded-2xl and rounded-xl, conflicting with sharp rounded-none design.
WS-UI-002
LOW
workspaces/forms.py:7
UI/UX
INPUT_CLASSES hardcodes dark:bg-[#0c1322], diverging from standard dark:bg-obsidian-800.
WS-UI-003
LOW
templates/workspaces/settings.html:137
UI/UX
Mixed arbitrary dark-mode backgrounds (#0c101d, #090d16, #0c1322, #0b0f1a) cause patchy surface contrast.
WS-UI-004
LOW
templates/workspaces/project_details.html:917
UI/UX
`scopeContent: '{{ workspace.project_scope
WS-UI-005
MEDIUM
templates/workspaces/project_details.html:1069
UI/UX
Fallback client-side markdown preview lacks table, code syntax, and blockquote rendering.
WS-UI-006
LOW
templates/workspaces/no_workspaces.html:7
UI/UX
Card container uses rounded-2xl instead of standard rounded-none.
WS-UI-007
LOW
templates/workspaces/team.html:1073
UI/UX
Direct add modal uses rounded-2xl while child elements use rounded-none.
WS-UI-008
LOW
templates/workspaces/includes/org_chart_card.html:14
UI/UX
Org chart card uses dark:bg-[#18181b], clashing with dark:bg-obsidian-800 card background.
WS-UI-009
LOW
templates/workspaces/includes/org_chart_branch.html:14
UI/UX
Hierarchy tree connector crossbars break alignment when cards wrap horizontally on mobile viewports.
TSK-MOD-SEC-001
HIGH
tasks/models.py:461
SECURITY
CodeReviewRequest.is_reviewer method compares user against reviewer without verifying active workspace membership
TSK-MOD-SEC-002
MEDIUM
tasks/models.py:657
SECURITY
TaskAttachment file storage lacks tenant directory segregation
TSK-MOD-FUNC-001
HIGH
tasks/models.py:277
FUNCTIONAL
Dual sprint tracking on Task model (sprint CharField vs sprint_ref ForeignKey) lacks model-level synchronization
TSK-MOD-FUNC-002
MEDIUM
tasks/models.py:75
FUNCTIONAL
Sprint model allows direct transitions between arbitrary statuses with no state machine validation
TSK-MOD-FUNC-003
MEDIUM
tasks/models.py:488
FUNCTIONAL
CodeReviewRequest.mark_in_review allows moving from terminal states like MERGED or CLOSED back to IN_REVIEW
TSK-MOD-PERF-001
HIGH
tasks/models.py:116
PERFORMANCE
Sprint.task_status_breakdown executes 6 separate COUNT queries on tasks relationship on every access
TSK-MOD-PERF-002
MEDIUM
tasks/models.py:107
PERFORMANCE
Sprint.completed_points and total_points execute independent Sum aggregates on tasks relationship
TSK-MOD-PERF-003
HIGH
tasks/models.py:313
PERFORMANCE
Task.subtask_count and Task.completed_subtask_count execute independent COUNT queries on subtasks relation
TSK-MOD-DATA-001
HIGH
tasks/models.py:183
DATA INTEGRITY
Task.task_code is globally unique without workspace compound scoping, exhausting 6-digit numeric space
TSK-MOD-DATA-002
MEDIUM
tasks/models.py:284
DATA INTEGRITY
Task.estimated_hours lacks MinValueValidator allowing negative estimates
TSK-MOD-DATA-003
MEDIUM
tasks/models.py:440
DATA INTEGRITY
CodeReviewRequest.review_code CR-###### lacks database check constraint or workspace-scoped sequencing
TSK-VIEW-SEC-001
CRITICAL
tasks/views.py:643
SECURITY
sprint_quick_create_task_view assigns user by assignee_id without checking active workspace membership
TSK-VIEW-SEC-002
HIGH
tasks/views.py:832
SECURITY
task_status_update_view allows any workspace member to change any task status without RBAC role or assignment check
TSK-VIEW-SEC-003
CRITICAL
tasks/views.py:909
SECURITY
code_review_status_update_view accepts arbitrary status POST parameter allowing unauthorized approval or merge
TSK-VIEW-SEC-004
MEDIUM
tasks/views.py:1235
SECURITY
code_review_detail_view edit_review action permits clearing reviewer on active or approved reviews without audit log
TSK-VIEW-SEC-005
MEDIUM
tasks/views.py:1700
SECURITY
subtask_toggle_view allows toggling subtasks without verifying user has edit permissions on the parent task
TSK-VIEW-FUNC-001
HIGH
tasks/views.py:643
FUNCTIONAL
sprint_quick_create_task_view bypasses mandatory subtask creation rule (minimum 1 subtask required by blueprint)
TSK-VIEW-FUNC-002
MEDIUM
tasks/views.py:734
FUNCTIONAL
task_delete_view deletes Task without detaching related bugs or cleaning up Supabase storage files
TSK-VIEW-FUNC-003
HIGH
tasks/views.py:1082
FUNCTIONAL
code_review_decision_view approves review but fails to advance linked task status from CODE_REVIEW to TESTING
TSK-VIEW-FUNC-004
MEDIUM
tasks/views.py:1450
FUNCTIONAL
sprint_complete_view closes sprint without offering rollover options for incomplete tasks
TSK-VIEW-PERF-001
HIGH
tasks/views.py:270
PERFORMANCE
task_board_view evaluates queryset without annotating subtask counts, causing N+1 queries during card rendering
TSK-VIEW-PERF-002
MEDIUM
tasks/views.py:150
PERFORMANCE
task_list_view calculates status KPIs via 5 separate count queries before list pagination
TSK-VIEW-PERF-003
HIGH
tasks/views.py:1300
PERFORMANCE
sprint_planning_view iterates through all tasks and bugs calculating initials and profiles in unoptimized loops
TSK-VIEW-DATA-001
HIGH
tasks/views.py:1520
DATA INTEGRITY
sprint_move_task_view executes batch task and bug moves outside of a transaction.atomic() block
TSK-VIEW-DATA-002
MEDIUM
tasks/views.py:1545
DATA INTEGRITY
sprint_move_task_view moves tasks to Backlog setting sprint_ref=None but leaves stale task.sprint CharField
TSK-URL-SEC-001
LOW
tasks/urls.py:25
SECURITY
task_code and review_code URL parameters use unconstrained string converters str:task_code instead of exact formats
TSK-URL-FUNC-001
MEDIUM
tasks/urls.py:40
FUNCTIONAL
Missing RESTful endpoint for batch status updates or reordering on the Kanban board
TSK-URL-FUNC-002
LOW
tasks/urls.py:55
FUNCTIONAL
Missing sprint deletion or cancellation route for discarding mistakenly created sprints
TSK-URL-PERF-001
LOW
tasks/urls.py:1
PERFORMANCE
Task URL patterns duplicate workspace slug prefix individually rather than including an organized sub-router
TSK-URL-DATA-001
MEDIUM
tasks/urls.py:32
DATA INTEGRITY
task_status_update URL accepts task_code without workspace scoping at the routing level
TSK-FRM-SEC-001
MEDIUM
tasks/forms.py:65
SECURITY
TaskForm assignee clean method does not re-verify that selected user maintains an active workspace membership at validation time
TSK-FRM-SEC-002
MEDIUM
tasks/forms.py:380
SECURITY
WorkspaceCodeReviewRequestForm does not verify requester has permission to request review on the selected task
TSK-FRM-FUNC-001
HIGH
tasks/forms.py:180
FUNCTIONAL
TaskForm.clean_subtasks_json allows subtasks with whitespace-only titles to satisfy the minimum subtask requirement
TSK-FRM-FUNC-002
MEDIUM
tasks/forms.py:490
FUNCTIONAL
SprintForm clean method does not check for overlapping date ranges with other ACTIVE sprints in the workspace
TSK-FRM-PERF-001
MEDIUM
tasks/forms.py:90
PERFORMANCE
TaskForm.init executes duplicate Sprint queryset evaluations for sprint_ref choices and sprint string field
TSK-FRM-DATA-001
HIGH
tasks/forms.py:220
DATA INTEGRITY
TaskForm.save does not update instance.sprint CharField when sprint_ref ForeignKey is modified
TSK-FRM-DATA-002
LOW
tasks/forms.py:130
DATA INTEGRITY
estimated_hours field lacks MaxValueValidator allowing unrealistically massive hours that break UI layouts and charts
TSK-SRV-SEC-001
HIGH
tasks/services.py:210
SECURITY
change_task_status service function contains zero authorization or permission checks
TSK-SRV-SEC-002
CRITICAL
tasks/services.py:480
SECURITY
update_code_review_status permits review requester or task assignee to set status directly to APPROVED
TSK-SRV-FUNC-001
HIGH
tasks/services.py:540
FUNCTIONAL
submit_code_review_decision sets review to APPROVED but does not transition the underlying task to TESTING
TSK-SRV-FUNC-002
MEDIUM
tasks/services.py:650
FUNCTIONAL
attach_bug_to_task and detach_bug_from_task fail to log TaskActivity audit events
TSK-SRV-FUNC-003
MEDIUM
tasks/services.py:95
FUNCTIONAL
create_task defaults sprint CharField to 'Sprint 01' when sprint is omitted and sprint_ref is None
TSK-SRV-PERF-001
MEDIUM
tasks/services.py:320
PERFORMANCE
sync_subtasks deletes all existing subtasks and recreates them individually in a loop
TSK-SRV-DATA-001
CRITICAL
tasks/services.py:45
DATA INTEGRITY
generate_unique_task_code has race condition between check and save; create_task lacks IntegrityError retry
TSK-SRV-DATA-002
HIGH
tasks/services.py:430
DATA INTEGRITY
create_code_review_request does not validate that task.workspace matches the workspace parameter
TSK-TMP-TFM-SEC-001
MEDIUM
templates/tasks/task_form.html:268
SECURITY
Delete task action is rendered as an unverified GET anchor link in edit mode
TSK-TMP-TFM-FUNC-001
MEDIUM
templates/tasks/task_form.html:173
FUNCTIONAL
Subtasks checklist in Alpine.js allows removing all subtasks client-side without preventing submit
TSK-TMP-TFM-PERF-001
LOW
templates/tasks/task_form.html:81
PERFORMANCE
People search select component dumps full workspace user roster into DOM attributes
TSK-TMP-TFM-DATA-001
MEDIUM
templates/tasks/task_form.html:176
DATA INTEGRITY
existing_subtasks_json is inserted into x-data using raw
TSK-TMP-TDT-SEC-001
LOW
templates/tasks/task_detail.html:184
SECURITY
Share button copies raw window.location.href to clipboard which may contain transient tokens or query strings
TSK-TMP-TDT-SEC-002
MEDIUM
templates/tasks/task_detail.html:362
SECURITY
Description card Edit button is rendered without checking if current user has edit permissions on the task
TSK-TMP-TDT-FUNC-001
MEDIUM
templates/tasks/task_detail.html:52
FUNCTIONAL
Subtask completed count in top summary is static and fails to update when subtasks are toggled via AJAX in tab 2
TSK-TMP-TDT-FUNC-002
LOW
templates/tasks/task_detail.html:318
FUNCTIONAL
Defects & Bugs tab has no quick-action button or modal to link an existing bug to this task directly
TSK-TMP-TDT-PERF-001
HIGH
templates/tasks/task_detail.html:258
PERFORMANCE
All 7 tabs (Overview, Subtasks, Attachments, Reviews, Comments, Bugs, Activity) are rendered in full DOM simultaneously
TSK-TMP-TDT-PERF-002
MEDIUM
templates/tasks/task_detail.html:54
PERFORMANCE
Template accesses task.completed_subtask_count executing an extra SQL query despite subtasks already in context
TSK-TMP-TDT-DATA-001
LOW
templates/tasks/task_detail.html:109
DATA INTEGRITY
3-dots dropdown menu does not show task block status or indicate if task is blocked by active code reviews
TSK-TMP-TLS-SEC-001
LOW
templates/tasks/task_list.html:24
SECURITY
Filter GET parameters are rendered directly into hidden form input value attributes without explicit sanitization
TSK-TMP-TLS-FUNC-001
MEDIUM
templates/tasks/task_list.html:147
FUNCTIONAL
Filter dropdowns form and top search form are separate forms, causing search query to be dropped when filter submits
TSK-TMP-TLS-FUNC-002
LOW
templates/tasks/task_list.html:520
FUNCTIONAL
Pagination controls do not preserve sorting parameters across pages
TSK-TMP-TLS-PERF-001
HIGH
templates/tasks/task_list.html:346
PERFORMANCE
People hover card component accessed for task.assignee on every row without profile prefetching
TSK-TMP-TLS-PERF-002
MEDIUM
templates/tasks/task_list.html:63
PERFORMANCE
Top KPI summary cards render counts that execute 5 distinct database count queries on every list view load
TSK-TMP-TLS-DATA-001
MEDIUM
templates/tasks/task_list.html:357
DATA INTEGRITY
Sprint column falls back to task.sprint text when sprint_ref is null, displaying stale sprint name for backlog items
TSK-TMP-KBD-SEC-001
HIGH
templates/tasks/kanban_board.html:268
SECURITY
Card action menu exposes 'Move To' status update forms to all members without verifying task edit permission
TSK-TMP-KBD-FUNC-001
HIGH
templates/tasks/kanban_board.html:528
FUNCTIONAL
Dragging card into BACKLOG column updates status to BACKLOG but fails to clear sprint_ref ForeignKey
TSK-TMP-KBD-PERF-001
HIGH
templates/tasks/kanban_board.html:381
PERFORMANCE
Each task card accesses task.subtask_count and task.completed_subtask_count triggering 2 SQL counts per card
TSK-TMP-KBD-DATA-001
MEDIUM
templates/tasks/kanban_board.html:556
DATA INTEGRITY
Optimistic DOM drag-and-drop increments column counters client-side but does not reconcile with server response counts
TSK-TMP-SPL-SEC-001
HIGH
templates/tasks/sprint_planning.html:191
SECURITY
submitBatchMove dynamically builds form appending task_ids and bug_ids without cross-workspace verification
TSK-TMP-SPL-FUNC-001
MEDIUM
templates/tasks/sprint_planning.html:233
FUNCTIONAL
Sprint creation form modal fails to provide inline form validation errors upon server-side rejection
TSK-TMP-SPL-FUNC-002
MEDIUM
templates/tasks/sprint_planning.html:115
FUNCTIONAL
Add from Backlog allows allocating backlog tasks into a COMPLETED or ARCHIVED sprint
TSK-TMP-SPL-PERF-001
HIGH
templates/tasks/sprint_planning.html:31
PERFORMANCE
Injects complete workspace member profiles JSON blob into DOM on every planning page load
TSK-TMP-SPL-PERF-002
MEDIUM
templates/tasks/sprint_planning.html:435
PERFORMANCE
Sprint selector iterates through all workspace sprints, triggering unoptimized task count and point calculations
TSK-TMP-SPL-DATA-001
HIGH
templates/tasks/sprint_planning.html:281
DATA INTEGRITY
Edit sprint modal constructs action URL via string concatenation in JavaScript risking routing breakage
TSK-TMP-CRD-SEC-001
CRITICAL
templates/tasks/code_review_detail.html:291
SECURITY
Quality gates checklist is stored entirely in client localStorage with zero server-side verification
TSK-TMP-CRD-SEC-002
MEDIUM
templates/tasks/code_review_detail.html:26
SECURITY
Start review button and actions are exposed without checking if review is already assigned to a different user
TSK-TMP-CRD-FUNC-001
CRITICAL
templates/tasks/code_review_detail.html:298
FUNCTIONAL
Quality gates checklist does not synchronize across team members; different users see different gate states
TSK-TMP-CRD-FUNC-002
MEDIUM
templates/tasks/code_review_detail.html:160
FUNCTIONAL
External GitHub PR link falls back to cr.github_pr_url without protocol validation if safe_github_pr_url is absent
TSK-TMP-CRD-PERF-001
MEDIUM
templates/tasks/code_review_detail.html:258
PERFORMANCE
Comments and activity count badges in navigation tabs trigger separate database count queries in view
TSK-TMP-CRD-DATA-001
HIGH
templates/tasks/code_review_detail.html:92
DATA INTEGRITY
UI displays 'Approved' review status but does not display warning when linked task failed to advance to Testing
TSK-TMP-CRL-SEC-001
MEDIUM
templates/tasks/code_review_list.html:508
SECURITY
Request Code Review modal submits selectedTaskId without verifying task belongs to current workspace
TSK-TMP-CRL-FUNC-001
MEDIUM
templates/tasks/code_review_list.html:222
FUNCTIONAL
Filter dropdowns onchange submit does not preserve active filter tab, resetting user from My Queue to All Reviews
TSK-TMP-CRL-FUNC-002
HIGH
templates/tasks/code_review_list.html:27
FUNCTIONAL
Eligible tasks list allows creating duplicate active code review requests for the same task
TSK-TMP-CRL-PERF-001
HIGH
templates/tasks/code_review_list.html:98
PERFORMANCE
KPI metrics ribbon runs 6 distinct database count queries on CodeReviewRequest on every list view load
TSK-TMP-CRL-PERF-002
MEDIUM
templates/tasks/code_review_list.html:28
PERFORMANCE
Eligible tasks array dumps all workspace tasks into inline JavaScript array within the HTML template
TSK-TMP-CRL-DATA-001
LOW
templates/tasks/code_review_list.html:392
DATA INTEGRITY
PR link displays #PR fallback when pr_number is null without extracting number from github_pr_url
TSK-TMP-CRF-SEC-001
MEDIUM
templates/tasks/code_review_request_form.html:1
SECURITY
Code review request form allows submitting review for closed or completed tasks
TSK-TMP-CRF-FUNC-001
MEDIUM
templates/tasks/code_review_request_form.html:120
FUNCTIONAL
GitHub PR URL field accepts arbitrary repository URLs without validating against workspace repo settings
TSK-TMP-CRF-FUNC-002
HIGH
templates/tasks/code_review_request_form.html:50
FUNCTIONAL
Form does not warn user that submitting a review will not automatically transition task status to CODE_REVIEW
TSK-TMP-CRF-PERF-001
LOW
templates/tasks/code_review_request_form.html:150
PERFORMANCE
Reviewer select input renders full workspace member list without pagination or search filter
TSK-TMP-CRF-DATA-001
MEDIUM
templates/tasks/code_review_request_form.html:80
DATA INTEGRITY
Form permits creating multiple concurrent open review requests for the same task code
TSK-TMP-MTK-SEC-001
MEDIUM
templates/tasks/my_tasks.html:31
SECURITY
Workspace filter hidden input in search form reflects unvalidated workspace slug from GET parameter
TSK-TMP-MTK-FUNC-001
HIGH
templates/tasks/my_tasks.html:47
FUNCTIONAL
Status navigation pill tabs omit 'BACKLOG' status, hiding assigned backlog tasks from status views
TSK-TMP-MTK-PERF-001
HIGH
templates/tasks/my_tasks.html:51
PERFORMANCE
Status pill count badges execute 6 separate cross-workspace COUNT queries on every view invocation
TSK-TMP-MTK-PERF-002
HIGH
templates/tasks/my_tasks.html:114
PERFORMANCE
Table rows access task.workspace.name and task.workspace.slug without select_related('workspace')
TSK-TMP-MTK-DATA-001
LOW
templates/tasks/my_tasks.html:185
DATA INTEGRITY
Overdue styling highlights finished tasks in rose red if due date passed prior to completion
TSK-TMP-ACT-SEC-001
LOW
templates/tasks/task_activity.html:70
SECURITY
Activity details message rendered without escaping when activity contains user-generated comment snippets
TSK-TMP-ACT-FUNC-001
MEDIUM
templates/tasks/task_activity.html:30
FUNCTIONAL
Activity feed lacks category filtering (e.g. status changes, comments, attachments, assignments)
TSK-TMP-ACT-PERF-001
HIGH
templates/tasks/task_activity.html:70
PERFORMANCE
Activity list loops over activities accessing activity.user.full_name without select_related('user')
TSK-TMP-ACT-DATA-001
MEDIUM
templates/tasks/task_activity.html:95
DATA INTEGRITY
Activity log diff displays raw database foreign key IDs for assignee and sprint changes instead of names
TSK-TMP-DEL-SEC-001
MEDIUM
templates/tasks/task_confirm_delete.html:20
SECURITY
Delete confirmation page lacks role validation warning that only workspace Admins/Managers can delete
TSK-TMP-DEL-FUNC-001
HIGH
templates/tasks/task_confirm_delete.html:25
FUNCTIONAL
Delete confirmation does not list cascading deletion consequences (subtasks, comments, attachments)
TSK-TMP-DEL-PERF-001
LOW
templates/tasks/task_confirm_delete.html:1
PERFORMANCE
View re-queries task without prefetching relations needed to summarize impact
TSK-TMP-DEL-DATA-001
MEDIUM
templates/tasks/task_confirm_delete.html:38
DATA INTEGRITY
Cancel link directs to task detail without verifying task has not been concurrently modified or locked
TSK-TMP-SPR-SEC-001
LOW
templates/tasks/partials/sprint_task_row.html:10
SECURITY
Row checkbox exposes task ID attribute without verifying user holds sprint management permissions
TSK-TMP-SPR-FUNC-001
MEDIUM
templates/tasks/partials/sprint_task_row.html:35
FUNCTIONAL
Row lacks quick-action button to remove task from sprint or return to backlog directly from table row
TSK-TMP-SPR-PERF-001
HIGH
templates/tasks/partials/sprint_task_row.html:55
PERFORMANCE
Row accesses task.assignee.full_name and avatar partial without prefetching inside large sprint list
TSK-TMP-SPR-DATA-001
LOW
templates/tasks/partials/sprint_task_row.html:75
DATA INTEGRITY
Estimated hours renders '0.00h' for tasks with no estimate, failing to distinguish zero from unestimated
FINDING-BUG-MOD-01
MEDIUM
bugs/models.py:377
DATA INTEGRITY
Lack of tenant workspace isolation validation in BugAttachment model
FINDING-BUG-MOD-02
LOW
bugs/models.py:165
DATA INTEGRITY
Defect resolution metadata is not reset upon backwards workflow transitions
FINDING-BUG-MOD-03
LOW
bugs/models.py:65
FUNCTIONAL
Global database uniqueness constraint on defect code
FINDING-BUG-VIEW-01
HIGH
bugs/views.py:671
SECURITY
Protocol-relative open redirect vulnerability in defect status updates
FINDING-BUG-VIEW-02
HIGH
bugs/views.py:1120
DATA INTEGRITY
Deleting a defect attachment leaves orphaned StoredFile database records and Supabase storage blobs
FINDING-BUG-VIEW-03
MEDIUM
bugs/views.py:58-61
PERFORMANCE
Database query explosion through sequential COUNT queries in defect dashboard
FINDING-BUG-VIEW-04
MEDIUM
bugs/views.py:732
PERFORMANCE
Unbounded defect backlog loaded entirely into memory on Kanban board
FINDING-BUG-VIEW-05
LOW
bugs/views.py:440
FUNCTIONAL
Missing server-side verification of module and assignee workspace membership in defect creation view
FINDING-BUG-URL-01
LOW
bugs/urls.py:13
FUNCTIONAL
Overly permissive URL route converter on bug_code
FINDING-BUG-FORM-01
MEDIUM
bugs/forms.py:204
FUNCTIONAL
Resolution notes are not required when resolving or closing defects
FINDING-BUG-FORM-02
LOW
bugs/forms.py:118
FUNCTIONAL
Step-by-step reproduction fields are optional for non-draft defects
FINDING-BUG-SRV-01
HIGH
bugs/services.py:6-20
DATA INTEGRITY
Concurrency race condition in unique defect code generator
FINDING-BUG-SRV-02
MEDIUM
bugs/services.py:318-339
FUNCTIONAL
Incomplete defect workflow status state machine and missing transition guards
FINDING-BUG-SRV-03
MEDIUM
bugs/services.py:377-385
DATA INTEGRITY
Supabase storage blob orphaned on defect attachment database failure
FINDING-BUG-SRV-04
LOW
bugs/services.py:380
SECURITY
Attachment filename not sanitized before remote storage path construction
FINDING-BUG-TPL-FORM-01
LOW
templates/bugs/bug_form.html:150
FUNCTIONAL
Lack of dynamic client-side conditional validation for defect resolution inputs
FINDING-BUG-TPL-DET-01
MEDIUM
templates/bugs/bug_detail.html:987-992
FUNCTIONAL
Defect file attachment dropzone lacks client-side MIME type and size validation
FINDING-BUG-TPL-DET-02
LOW
templates/bugs/bug_detail.html:1080
SECURITY
Binary attachment download links bypass authenticated download view
FINDING-BUG-TPL-LIST-01
LOW
templates/bugs/bug_list.html:360
FUNCTIONAL
Defect list filter state lost on pagination click
FINDING-BUG-TPL-DASH-01
LOW
templates/bugs/bug_dashboard.html:120
FUNCTIONAL
Defect triage dashboard displays red alert styles for zero defect counts
FINDING-BUG-TPL-BRD-01
MEDIUM
templates/bugs/bug_board.html:95
FUNCTIONAL
Kanban board drag-and-drop status update lacks workflow transition guards
FINDING-BUG-TPL-MY-01
LOW
templates/bugs/my_bugs.html:80
PERFORMANCE
Unpaginated defect list in personal tracker view
FINDING-BUG-TPL-DEL-01
LOW
templates/bugs/bug_confirm_delete.html:30
FUNCTIONAL
Defect deletion confirmation omits cascade impact warnings
FINDING-FILE-MOD-01
MEDIUM
files/models.py:90
DATA INTEGRITY
Star status stored globally on StoredFile and Folder models instead of per-user
FINDING-FILE-MOD-02
LOW
files/models.py:120
DATA INTEGRITY
Folder deletion cascades subfolders but unlinks files without path history
FINDING-FILE-VIEW-01
CRITICAL
files/views.py:903-933
SECURITY
File version upload endpoint completely bypasses dangerous file extension validation
FINDING-FILE-VIEW-02
CRITICAL
files/views.py:875-900
SECURITY
Missing permission checks on file version upload endpoint
FINDING-FILE-VIEW-03
HIGH
files/views.py:784-836
SECURITY
Missing authorization checks on file sharing and share revocation endpoints
FINDING-FILE-VIEW-04
HIGH
files/views.py:718-735
SECURITY
Missing authorization checks on file move endpoint
FINDING-FILE-VIEW-05
HIGH
files/views.py:614, 635, 770
SECURITY
State-modifying endpoints accessible via GET requests without CSRF protection
FINDING-FILE-VIEW-06
HIGH
files/views.py:830
FUNCTIONAL
Broken notification action URL for shared files causes HTTP 404
FINDING-FILE-VIEW-07
HIGH
files/views.py:755-757
DATA INTEGRITY
Permanent file deletion leaves historical version storage blobs orphaned in Supabase Storage
FINDING-FILE-VIEW-08
MEDIUM
files/views.py:903-915
FUNCTIONAL
Workspace storage quota limit bypassed during file version upload
FINDING-FILE-VIEW-09
MEDIUM
files/views.py:669-686
SECURITY
Folder deletion endpoint permits GET requests without CSRF protection
FINDING-FILE-VIEW-10
MEDIUM
files/views.py:185-187
PERFORMANCE
N+1 database queries on folder creator in folder view
FINDING-FILE-VIEW-11
MEDIUM
files/views.py:189-197
PERFORMANCE
Unpaginated file list in folder view
FINDING-FILE-URL-01
MEDIUM
files/urls.py:27-29
FUNCTIONAL
Inconsistent URL routing structure between file details and file actions
FINDING-FILE-FORM-01
HIGH
files/forms.py:199-217
SECURITY
FileVersionUploadForm lacks clean validation for file size and dangerous extensions
FINDING-FILE-FORM-02
LOW
files/forms.py:25
FUNCTIONAL
Missing filename sanitization in custom title override form
FINDING-FILE-SRV-01
HIGH
files/services.py:310-314
PERFORMANCE
In-memory loop over all workspace files in get_workspace_storage_metrics
FINDING-FILE-SRV-02
MEDIUM
files/services.py:23-24
SECURITY
Incomplete dangerous file extension blacklist
FINDING-FILE-SRV-03
LOW
files/services.py:207-217
SECURITY
Fallback to public storage URL for unauthenticated Supabase downloads
FINDING-FILE-TPL-HOME-01
LOW
templates/files/files_home.html:383
SECURITY
Star toggle rendered as a GET anchor tag in files home table
FINDING-FILE-TPL-HOME-02
LOW
templates/files/files_home.html:480
FUNCTIONAL
Sort order parameter dropped in pagination links
FINDING-FILE-TPL-DET-01
MEDIUM
templates/files/file_detail.html:281-294
SECURITY
PDF preview rendered in iframe without sandbox attribute
FINDING-FILE-TPL-DET-02
LOW
templates/files/file_detail.html:69
SECURITY
Star toggle in file header rendered as a GET link
FINDING-FILE-TPL-UPL-01
MEDIUM
templates/files/file_upload.html:120
FUNCTIONAL
File upload dropzone UI claims multi-file support but backend only processes one file
FINDING-FILE-TPL-FLD-01
LOW
templates/files/folder_view.html:67
SECURITY
Folder and file star toggles rendered as GET links
FINDING-FILE-TPL-FLD-02
MEDIUM
templates/files/folder_view.html:220
PERFORMANCE
Folder contents rendered without pagination
FINDING-FILE-TPL-REC-01
MEDIUM
templates/files/recent_files.html:70
FUNCTIONAL
Pagination controls missing in recent files template
FINDING-FILE-TPL-SHR-01
MEDIUM
templates/files/shared_files.html:70
FUNCTIONAL
Pagination controls missing in shared files template
FINDING-FILE-PRT-MOV-01
LOW
templates/files/partials/move_modal.html:54
FUNCTIONAL
Move modal destination list includes current parent folder
FINDING-FILE-PRT-NEW-01
LOW
templates/files/partials/new_folder_modal.html:56
FUNCTIONAL
Folder name input lacks character restrictions and length validation
FINDING-FILE-PRT-REN-01
LOW
templates/files/partials/rename_modal.html:51
FUNCTIONAL
Renaming file title can strip or desynchronize file extension
FINDING-FILE-PRT-SHR-01
LOW
templates/files/partials/share_modal.html:88
FUNCTIONAL
Share modal form action depends on file context variable
FINDING-01
HIGH
aetherspace/asgi.py:25
SECURITY
Missing AllowedHostsOriginValidator on WebSocket Protocol Router exposing application to Cross-Site WebSocket Hijacking (CSWSH)
FINDING-02
HIGH
meetings/consumers.py:210
SECURITY
In-room chat messages broadcast raw unsanitized user content over WebSocket
FINDING-03
MEDIUM
chat/consumers.py:120
SECURITY
Absence of WebSocket message and reaction rate limiting allows DoS channel layer flooding
FINDING-04
MEDIUM
chat/views.py:284
SECURITY
Direct message initiation endpoint allows querying and creating conversation with users outside the workspace without workspace isolation check
FINDING-05
MEDIUM
meetings/consumers.py:38
SECURITY
Room lock check missing on WebSocket connection handshake
FINDING-06
CRITICAL
meetings/views.py:787
FUNCTIONAL
TemplateDoesNotExist crash in meeting_cancel_view due to wrong template filename
FINDING-07
CRITICAL
templates/meetings/meeting_room.html:325
FUNCTIONAL
MeetingConsumer WebSocket endpoint is completely orphaned; meeting_room.html never establishes WebSocket connection
FINDING-08
HIGH
chat/views.py:745
FUNCTIONAL
Race condition in file attachment handling during HTTP POST fallback causes WebSocket broadcast without attachments
FINDING-09
MEDIUM
chat/consumers.py:75
FUNCTIONAL
Reaction update broadcast event omits reacting user ID
FINDING-10
MEDIUM
chat/views.py:930
FUNCTIONAL
Pinned message toggle API does not emit real-time WebSocket event
FINDING-11
MEDIUM
chat/consumers.py:1
FUNCTIONAL
Missing typing indicator handlers in ChatConsumer
FINDING-12
LOW
meetings/consumers.py:125
FUNCTIONAL
Deprecated WebRTC mesh signaling handlers broadcast redundant group messages
FINDING-13
HIGH
chat/views.py:121
PERFORMANCE
N+1 query loop when calculating unread messages across workspace channels
FINDING-14
HIGH
meetings/consumers.py:505
PERFORMANCE
In-memory cache backend dependency for multi-tab socket tracking and heartbeats
FINDING-15
MEDIUM
templates/chat/channel_view.html:1376
PERFORMANCE
Static 4000ms WebSocket reconnect interval without exponential backoff or jitter
FINDING-16
MEDIUM
templates/chat/shared_files.html:46
PERFORMANCE
Shared files repository lacks pagination
FINDING-17
MEDIUM
chat/views.py:620
PERFORMANCE
Pinned assets view loads all workspace pinned items into Python memory for permission filtering
FINDING-18
HIGH
chat/views.py:806
DATA INTEGRITY
Message polling fallback timestamp filtering drops messages with duplicate millisecond timestamps
FINDING-19
MEDIUM
templates/chat/channel_view.html:1288
DATA INTEGRITY
Client-side optimistic message deduplication collides on identical consecutive text
FINDING-20
MEDIUM
chat/consumers.py:168
DATA INTEGRITY
Message timestamp in WebSocket broadcast lacks ISO 8601 UTC date string
FINDING-21
MEDIUM
meetings/consumers.py:85
DATA INTEGRITY
Abrupt WebSocket disconnect can leave MeetingParticipant left_at unrecorded
FINDING-22
LOW
templates/chat/pinned_assets.html:169
FUNCTIONAL
Unpinning message triggers full page reload instead of dynamic DOM update
FINDING-23
LOW
templates/meetings/meeting_detail.html:362
FUNCTIONAL
In-room chat transcript is completely lost after meeting conclusion
FINDING-24
MEDIUM
templates/meetings/meeting_schedule.html:351
PERFORMANCE
Entire workspace membership serialized into inline JavaScript array in HTML template
CAL-SEC-001
HIGH
calendars/services.py:41
SECURITY
In Personal calendar event queries, if member_id is omitted, PERSONAL events of all workspace members are returned.
CAL-SEC-002
HIGH
calendars/views.py:427
SECURITY
Workspace Managers and Admins can view, edit, and delete private PERSONAL calendar events of other members.
CAL-SEC-003
MEDIUM
calendars/forms.py:121
SECURITY
CalendarEventForm does not validate cross-workspace boundary on linked_task, linked_bug, or linked_meeting in clean().
CAL-FUNC-001
HIGH
calendars/views.py:1
FUNCTIONAL
Missing RSVP endpoint and view specified in blueprint (POST /calendar/w//events//rsvp/).
CAL-FUNC-002
MEDIUM
calendars/models.py:74
FUNCTIONAL
CalendarEvent defines repeat choices (DAILY, WEEKLY, MONTHLY) but recurrence projection is not implemented in matrix generators.
CAL-FUNC-003
MEDIUM
calendars/views.py:440
FUNCTIONAL
Editing a calendar event with a linked_meeting does not synchronize title, start_at, or end_at with the Meeting model.
CAL-PERF-001
MEDIUM
calendars/views.py:120
PERFORMANCE
calendar_view executes duplicate schedule queries for upcoming events immediately after computing month matrix.
CAL-PERF-002
LOW
calendars/views.py:188
PERFORMANCE
calendar_feed_api serializes entire month items without limit or field deferral.
CAL-UI-001
MEDIUM
templates/calendars/calendar_view.html:165
UI/UX
7-day monthly calendar grid overflows viewport and clips event pills on mobile devices (<640px).
CAL-UI-002
LOW
templates/calendars/event_detail.html:110
UI/UX
Event detail template lacks interactive RSVP action controls for invited attendee.
CAL-UI-003
LOW
templates/calendars/event_create.html:1
UI/UX
700+ lines of Alpine.js and HTML form logic are duplicated between event_create.html and event_edit.html.
NOTIF-SEC-001
MEDIUM
notifications/views.py:40
SECURITY
notification_center_view, api_unread_notifications, and api_unread_count leak workspace metadata without membership verification.
NOTIF-SEC-002
LOW
notifications/views.py:82
SECURITY
mark_all_notifications_read_view accepts unvalidated category string in POST payload.
NOTIF-FUNC-001
MEDIUM
notifications/email_service.py:120
FUNCTIONAL
Immediate notification emails ignore user notification preferences (email_frequency).
NOTIF-FUNC-002
MEDIUM
templates/notifications/emails/general_notification.html:1
FUNCTIONAL
Notification email template is an empty 49-byte stub lacking branding, action links, and unsubscribe headers.
NOTIF-FUNC-003
LOW
notifications/models.py:20
FUNCTIONAL
NotificationType choices TASK_DUE_SOON and MEETING_STARTING lack automated background triggers or management commands.
NOTIF-PERF-001
CRITICAL
notifications/context_processors.py:15
PERFORMANCE
notifications_context executes 2 un-cached database queries on EVERY request across the entire application.
NOTIF-PERF-002
HIGH
notifications/email_backend.py:35
PERFORMANCE
ResendEmailBackend executes synchronous HTTP request to external API during web request-response cycle.
NOTIF-PERF-003
MEDIUM
notifications/models.py:90
PERFORMANCE
Notification table lacks composite index for common query pattern (recipient, is_read, -created_at).
NOTIF-UI-001
LOW
templates/notifications/notification_center.html:65
UI/UX
"Mark all as read" button disappears when global unread count reaches zero.
NOTIF-UI-002
LOW
templates/notifications/notification_center.html:130
UI/UX
Missing batch selection checkboxes to perform bulk deletion or status updates on notifications.
TIME-SEC-001
HIGH
timetracking/views.py:970
SECURITY
export_timesheet_csv outputs user inputs directly into CSV without formula injection sanitization.
TIME-SEC-002
MEDIUM
timetracking/views.py:830
SECURITY
Manager editing a contributor's time entry is restricted by form assignee check intended for standard users.
TIME-FUNC-001
MEDIUM
timetracking/views.py:783
FUNCTIONAL
Manual time entry defaults start time to current wall-clock time when start_time is omitted.
TIME-FUNC-002
LOW
timetracking/models.py:315
FUNCTIONAL
TimeEntry allows unbounded duration logging without maximum sanity check.
TIME-PERF-001
HIGH
timetracking/views.py:346
PERFORMANCE
workspace_timesheet executes 7 separate database queries in a loop to build weekly effort overview.
TIME-PERF-002
MEDIUM
timetracking/views.py:338
PERFORMANCE
workspace_timesheet runs 8 individual sequential aggregate/count queries for dashboard summary cards.
TIME-PERF-003
HIGH
timetracking/views.py:485
PERFORMANCE
api_timer_start lacks select_for_update / atomic lock, allowing concurrent duplicate running timers.
TIME-UI-001
MEDIUM
templates/timetracking/timesheet.html:897
UI/UX
9-column timesheet table lacks column width constraints and breaks layout on tablets and mobile screens.
TIME-UI-002
LOW
templates/timetracking/no_workspaces.html:1
UI/UX
No workspaces fallback page is unstyled and lacks navigation back to Master Dashboard.
SET-SEC-001
CRITICAL
user_settings/views.py:326
SECURITY
Workspace Admin can modify max_seats and storage_quota_mb without Platform Administrator authorization.
SET-SEC-002
MEDIUM
user_settings/views.py:86
SECURITY
Profile banner URL processing bypasses form validation and does not validate against allowed URL schemes.
SET-SEC-003
MEDIUM
user_settings/views.py:270
SECURITY
Active session settings view only inspects current session without multi-session revocation controls.
SET-FUNC-001
HIGH
templates/settings/integrations.html:108
FUNCTIONAL
Webhook Endpoint URL input field is completely unbound and has no backing model, form, or save action.
SET-FUNC-002
MEDIUM
user_settings/views.py:46
FUNCTIONAL
Saving timezone in Account settings updates User model but fails to activate timezone in active Django session.
SET-FUNC-003
LOW
user_settings/forms.py:11
FUNCTIONAL
COMMON_TIMEZONES only contains 13 hardcoded timezones, omitting major global regions.
SET-PERF-001
LOW
user_settings/views.py:289
PERFORMANCE
workspaces_settings queries memberships without prefetching workspace member count or quota consumption.
SET-UI-001
MEDIUM
templates/settings/appearance.html:7
UI/UX
Live theme synchronization can cause dark/light mode flashing on page refresh.
SET-UI-002
LOW
templates/settings/profile.html:81
UI/UX
Banner preview overlay squashes identity avatar and user name on mobile viewports (<640px).
AUDIT-001
HIGH
templates/base.html:36
ACCESSIBILITY
Missing skip-to-content navigation link for keyboard and screen reader users
AUDIT-002
MEDIUM
templates/base.html:70
ACCESSIBILITY
Main content landmark lacks anchor target id and programmatic focusability
AUDIT-003
LOW
templates/base.html:15
UI/UX CONSISTENCY
Dark/light theme initialization script lacks color-scheme CSS declaration
AUDIT-004
HIGH
templates/components/sidebar.html:70-85
NAVIGATION
Global narrow rail is missing the Calendar navigation item
AUDIT-005
MEDIUM
templates/components/sidebar.html:511
NAVIGATION
Inconsistent active state resolution for Admin Panel navigation link
AUDIT-006
MEDIUM
templates/components/sidebar.html:43,58,74,90,323,342,361,380
ACCESSIBILITY
Active navigation links lack aria-current attributes
AUDIT-007
MEDIUM
templates/components/sidebar.html:112
ACCESSIBILITY
Sidebar expand/collapse toggle button missing ARIA expanded and controls attributes
AUDIT-008
MEDIUM
templates/components/sidebar.html:125-140
RESPONSIVE
Mobile sidebar drawer lacks keyboard focus trap
AUDIT-009
HIGH
templates/components/header.html:962
ACCESSIBILITY
Search modal input has native HTML autofocus attribute
AUDIT-010
MEDIUM
templates/components/header.html:11-16
ACCESSIBILITY
Mobile hamburger button missing dynamic aria-expanded attribute
AUDIT-011
MEDIUM
templates/components/header.html:994-1180
ACCESSIBILITY
Quick search results container lacks combobox/listbox ARIA roles
AUDIT-012
MEDIUM
templates/components/header.html:1181-1205
NAVIGATION
Quick actions in search palette assume active workspace without fallback
AUDIT-013
LOW
templates/components/header.html:45-55
UI/UX CONSISTENCY
Notification badge uses ad-hoc rose color token instead of unified system badge palette
AUDIT-014
HIGH
templates/components/rich_text_editor.html:245-290
SECURITY
Client-side markdown preview executes unsanitized regex transformations into x-html
AUDIT-015
MEDIUM
templates/components/rich_text_editor.html:42-120
ACCESSIBILITY
Rich text formatting toolbar buttons lack aria-label attributes
AUDIT-016
MEDIUM
templates/components/rich_text_editor.html:38
RESPONSIVE
Rich text toolbar overflows horizontally on mobile viewports without wrapping
AUDIT-017
MEDIUM
templates/components/people_search_select.html:70-120
ACCESSIBILITY
People search dropdown options lack listbox and option ARIA roles
AUDIT-018
LOW
templates/components/people_search_select.html:35-48
UI/UX CONSISTENCY
Assignee selection chips deviate from standardized identity badge component styling
AUDIT-019
MEDIUM
templates/components/universal_hover_card.html:15-28
ACCESSIBILITY
Hover card popup cannot be opened or navigated via keyboard focus
AUDIT-020
MEDIUM
templates/components/universal_hover_card.html:85-110
RESPONSIVE
Hover card positioning lacks boundary checking against mobile viewports
AUDIT-021
LOW
templates/components/code_review_card.html:88
UI/UX CONSISTENCY
Hardcoded hex color #18181b in status menu dropdown
AUDIT-022
LOW
templates/components/identity_picker.html:4-18
ACCESSIBILITY
Embedded style tags in template body violate HTML5 standards
AUDIT-023
MEDIUM
templates/components/incoming_call_modal.html:15
ACCESSIBILITY
Incoming call modal lacks alertdialog role and assertive live region announcement
AUDIT-024
HIGH
templates/core/landing.html:634-644
SECURITY
Newsletter subscription section has email input and submit button with no form tag or CSRF token
AUDIT-025
MEDIUM
templates/core/landing.html:574, 580, 600, 601, 610-613, 621-624, 649, 650
NAVIGATION
Multiple dead navigation links with placeholder href="#" across footer and pricing
AUDIT-026
LOW
templates/core/landing.html:245-290
UI/UX CONSISTENCY
Feature showcase cards use dark-only translucent styles regardless of active theme
AUDIT-027
LOW
templates/core/about.html:10
NAVIGATION
Missing breadcrumb navigation trail on About page
AUDIT-028
LOW
templates/core/about.html:85-115
UI/UX CONSISTENCY
Metric statistics card typography deviates from platform monospace standard
AUDIT-029
LOW
templates/core/module_maintenance.html:25,65
ACCESSIBILITY
Skipped heading hierarchy levels from h1 directly to h4
AUDIT-030
MEDIUM
templates/profile/base_profile.html:115
NAVIGATION
Hardcoded workspace URL string instead of Django reverse lookup
AUDIT-031
LOW
templates/profile/base_profile.html:68
RESPONSIVE
Profile horizontal tab navigation clips on mobile screens without scroll hints
AUDIT-032
MEDIUM
templates/profile/my_profile.html:362
SECURITY
CSRF token injected into inline JavaScript via raw template interpolation
AUDIT-033
MEDIUM
templates/profile/my_profile.html:165,223,252
NAVIGATION
Action buttons hardcode task and bug URL paths
AUDIT-034
LOW
templates/profile/my_profile.html:95-120
ACCESSIBILITY
Profile skills and certifications lack semantic list markup
AUDIT-035
MEDIUM
templates/profile/edit_profile.html:48-62
ACCESSIBILITY
Visually hidden avatar file input lacks keyboard focus ring and change announcement
AUDIT-036
MEDIUM
templates/profile/edit_profile.html:248-260
SECURITY
Client-side avatar file preview creates object URL without MIME type validation
AUDIT-037
LOW
templates/profile/my_activity.html:54,88,122
ACCESSIBILITY
Timeline activity entries lack semantic time elements
AUDIT-038
LOW
templates/profile/my_activity.html:42-50
UI/UX CONSISTENCY
Timeline vertical connector line misaligns with icon nodes on high-DPI displays
AUDIT-039
MEDIUM
templates/profile/my_tasks.html:123
NAVIGATION
Task row click target uses hardcoded URL path
AUDIT-040
MEDIUM
templates/profile/my_bugs.html:117
NAVIGATION
Bug row click target uses hardcoded URL path
AUDIT-041
MEDIUM
templates/profile/my_tasks.html:85 & my_bugs.html:80
RESPONSIVE
Data tables lack responsive wrapper, causing severe horizontal squeeze on mobile
AUDIT-042
HIGH
templates/profile/public_profile.html:92-108
SECURITY
External social and portfolio links open in target="_blank" without rel="noopener noreferrer"
AUDIT-043
MEDIUM
templates/profile/public_profile.html:140
NAVIGATION
Direct message action button hardcodes unverified chat route
AUDIT-044
LOW
templates/profile/workspace_roles.html:56-72
UI/UX CONSISTENCY
Workspace role badges redefine ad-hoc color classes instead of using shared component
AUDIT-045
LOW
templates/errors/base_error.html:37
ACCESSIBILITY
Centered SVG error illustration scale animation ignores prefers-reduced-motion
AUDIT-046
MEDIUM
templates/errors/base_error.html:49-52
NAVIGATION
Error page secondary back button fails if accessed via direct link or bookmark
AUDIT-047
LOW
templates/errors/400.html:15, 401.html:15, 403.html:25, 404.html:13, 408.html:15, 429.html:15, 500.html:22, 503.html:15, network_error.html:15
ACCESSIBILITY
Error illustration SVGs lack internal title and desc tags
AUDIT-048
LOW
templates/errors/400.html:63-71
UI/UX CONSISTENCY
Action button order inverted on 400 Bad Request compared to all other error pages
AUDIT-049
HIGH
templates/errors/403.html:87,107
UI/UX CONSISTENCY
Request Access button dispatches Alpine event to an empty modal block
AUDIT-050
LOW
static/css/src/input.css:46-175 & 552-695
UI/UX CONSISTENCY
Verbatim duplicate CSS rule block for markdown typography bloating bundle size
AUDIT-051
HIGH
static/js/aether_markdown.js:105-115
SECURITY
Fallback markdown link parser regex susceptible to attribute breakout XSS
AUDIT-052
LOW
static/js/aether_markdown.js:32-45
UI/UX CONSISTENCY
Code block syntax highlighting lacks fallback styling when highlight.js CDN is unavailable
AUDIT-053
LOW
tailwind.config.js:18-35
UI/UX CONSISTENCY
Missing semantic color aliases for AGENTS.md Obsidian Dark & Clean Slate palette
AUDIT-054
HIGH
core/urls.py:22-30 & core/views.py:110-180
SECURITY
Error test harness endpoints exposed unconditionally without DEBUG or staff permission checks
AUDIT-055
LOW
core/urls.py:12-32
NAVIGATION
Missing core SEO and crawler discovery endpoints (robots.txt and sitemap.xml)
AUDIT-056
LOW
core/context_processors.py:15-45
UI/UX CONSISTENCY
Context processor lacks active_module helper, forcing fragile template path slicing
AUDIT-057
MEDIUM
core/middleware.py:20-60
SECURITY
Middleware lacks workspace-specific PermissionDenied handling for AJAX and HTMX requests
FINDING-BL-01
CRITICAL
calendars/views.py:48
BROKEN LINKS
Unhandled NoReverseMatch exception when unassigned user accesses Calendar router
FINDING-BL-02
CRITICAL
files/views.py:83
BROKEN LINKS
Unhandled NoReverseMatch exception when unassigned user accesses Files router
FINDING-BL-03
HIGH
templates/profile/my_tasks.html:123
BROKEN LINKS
Profile task links hardcode UUID primary key instead of 6-digit task code, causing 404s
FINDING-BL-04
HIGH
templates/profile/my_bugs.html:117
BROKEN LINKS
Profile bug links hardcode UUID primary key instead of B-prefix defect code, causing 404s
FINDING-BL-05
HIGH
templates/profile/my_profile.html:223
BROKEN LINKS
Profile overview assigned task preview cards link to UUID instead of task code
FINDING-BL-06
HIGH
templates/profile/my_profile.html:252
BROKEN LINKS
Profile overview assigned defect preview cards link to UUID instead of bug code
FINDING-BL-07
LOW
templates/accounts/register.html:214
BROKEN LINKS
Self-registration view contains dead placeholder anchor tags for terms and policy
FINDING-BL-08
LOW
templates/core/landing.html:600-650
BROKEN LINKS
Landing page footer navigation contains 10 dead placeholder links
FINDING-MR-01
HIGH
calendars/urls.py:1-21
MISSING ROUTES
Documented asynchronous calendar attendee RSVP route is not registered
FINDING-MR-02
MEDIUM
workspaces/urls.py:1-31
MISSING ROUTES
Missing workspace list/selector route 'workspaces:workspace_list' required by cross-module fallbacks
FINDING-MR-03
LOW
aetherspace/urls.py:23-31
MISSING ROUTES
Global navigation shell routes in core/urls.py are shadowed by root URL pattern order
FINDING-DG-01
HIGH
docs/03_DATABASE_SCHEMA.md:1-297
DOCUMENTATION GAPS
Eight active production models are omitted from the authoritative database schema documentation
FINDING-DG-02
HIGH
docs/05_MODULES/07_CALENDAR_AND_EVENTS.md:27-38
DOCUMENTATION GAPS
Module 07 specifications cite non-existent templates, views, and URL names
FINDING-DG-03
MEDIUM
docs/05_MODULES/09_NOTIFICATIONS.md:26-49
DOCUMENTATION GAPS
Module 09 documentation lists outdated templates, view names, and API paths
FINDING-DG-04
MEDIUM
docs/05_MODULES/11_PROFILE_AND_PEOPLE.md:25-38
DOCUMENTATION GAPS
Module 11 documentation lists obsolete template paths in accounts/ instead of profile/
FINDING-DG-05
MEDIUM
docs/05_MODULES/13_SETTINGS_AND_THEMES.md:20-30
DOCUMENTATION GAPS
Module 13 documentation references non-existent user_settings/ templates and view names
FINDING-DG-06
MEDIUM
docs/02_SYSTEM_ARCHITECTURE.md:58
DOCUMENTATION GAPS
Architecture document asserts non-existent WorkspaceMiddleware in request pipeline
FINDING-DG-07
LOW
docs/00_DOCUMENTATION_INDEX.md:20-55
DOCUMENTATION GAPS
Legacy draft documents coexist with authoritative specifications without deprecation notices
FINDING-CM-01
HIGH
chat/models.py:353
CROSS-MODULE ISSUES
Chat message attachments bypass Supabase Storage, storing binaries on ephemeral local disk
FINDING-CM-02
MEDIUM
tasks/models.py:224-231
CROSS-MODULE ISSUES
Task model maintains dual divergent sprint attribution fields
FINDING-CM-03
MEDIUM
bugs/models.py:228-231
CROSS-MODULE ISSUES
Defect model lacks relational foreign key to Sprint cycles
FINDING-CM-04
LOW
tasks/models.py:24 & timetracking/models.py:12
CROSS-MODULE ISSUES
Unidirectional aggregation coupling between Task and TimeEntry
FINDING-DP-01
CRITICAL
requirements.txt:1-19
DEPENDENCY ISSUES
Missing openpyxl dependency in requirements.txt causes backup service crash in production
FINDING-DP-02
MEDIUM
requirements.txt:11-12
DEPENDENCY ISSUES
Redundant ASGI/WSGI servers declared in requirements.txt
FINDING-DP-03
MEDIUM
.env.example:1-23
DEPENDENCY ISSUES
22 runtime environment variables referenced in settings.py are missing from .env.example
FINDING-DP-04
LOW
.env.example:13
DEPENDENCY ISSUES
Phantom environment variable in .env.example unused in codebase


SECTION 14: SEVERITY AND BUSINESS IMPACT MATRIX
Severity Level
Count
Business & Technical Impact
Urgency
CRITICAL
24
Immediate account takeover, route 500 crashes, privilege escalation, production data loss
Must fix before any public staging/production deployment
HIGH
111
Persistent superuser privileges, N+1 database bottlenecks, stored/reflected XSS, broken agile workflows
Priority 1 remediation in Milestone 1
MEDIUM
173
Concurrency race conditions, missing validations, accessibility non-compliance, schema drift
Priority 2 remediation in Milestone 2
LOW
105
Inconsistent padding, missing CSS color-scheme meta, redundant database queries in dev shell
Priority 3 polish & cleanup


SECTION 15: RECOMMENDED REMEDIATION STRATEGIES
Auth & Security Hardening:
Strip dev_reset_url and verification links from HTTP responses unless settings.DEBUG is True.
Remove hardcoded SECRET_KEY fallback in settings.py; enforce raising ValueError in all environments.
Restrict direct_add_member to @workspace_admin_required and remove ADMIN role option for Managers.
In accounts/models.py, ensure role demotions explicitly set is_staff = False and is_superuser = False.
Route & Crash Prevention:
In calendars/views.py and files/views.py, change fallback redirect to workspaces:dashboard_router.
In profile templates, update detail URL generators to use task.task_code and bug.bug_code.
Rename template invocation in meetings/views.py to meeting_confirm_cancel.html.
Performance Optimization:
Cache permissions in request session to eliminate context processor queries on every request.
Replace property-based N+1 counts with SQL conditional aggregation (Count("id", filter=Q(...))).
Cross-Module & Storage Integrity:
Migrate chat.MessageAttachment to use Supabase Storage (StoredFile) instead of local disk.
Connect submit_code_review_decision to advance task status to TESTING.

SECTION 16: DEPENDENCIES AND DEPLOYMENT RISKS
Missing openpyxl Package: Add openpyxl>=3.1.2 to requirements.txt to prevent Render build failure.
Missing Environment Variables: Synchronize .env.example with the 22 required production settings.
WebSocket CSWSH Exposure: Add AllowedHostsOriginValidator to aetherspace/asgi.py.

SECTION 17: ITEMS REQUIRING PRODUCT OWNER CLARIFICATION
Single-Workspace Manager Experience: Should Managers belonging to only 1 workspace be allowed access to the Master Dashboard, or should they always land on their Workspace Dashboard?
Defect Code Scope: Should defect codes (B-XXXXXX) remain globally unique across the entire database, or be scoped per workspace (unique_together = ("workspace", "bug_code"))?
Code Review Quality Gates: Should quality gate checkboxes be persisted per-reviewer in the database, or should any gate failure permanently block the Approve button?
WebRTC Architecture: Should meetings continue to run embedded 8x8 JaaS / Jitsi, or should the custom Django Channels WebRTC signaling consumer be wired up to the frontend?

SECTION 18: RECOMMENDED IMPLEMENTATION ROADMAP
Phase 1: Critical Security & Zero-Crash Hotfixes (Immediate)
Eliminate exposed reset/verify token links from responses.
Enforce mandatory SECRET_KEY in environment.
Fix broken workspace_list redirects in Calendar and Files.
Correct Profile task/bug URL generators from UUID to human codes.
Add openpyxl to requirements.txt.
Phase 2: RBAC & Data Integrity Hardening (Next)
Enforce Admin-only restriction on member promotion.
Fix superuser de-escalation flaw on role demotion.
Wrap registration in transaction.atomic() .
Synchronize Task.sprint and Task.sprint_ref.
Wire Code Review approval to advance Task to TESTING.
Phase 3: Performance & Realtime Refinement
Cache context processor queries to eliminate per-request database overhead.
Migrate Chat attachments to Supabase Storage.
Fix Meetings cancel template crash and wire WebSocket room consumer.
Replace in-memory list filtering with PostgreSQL aggregation.
Phase 4: UI/UX & Documentation Synchronization
Update docs/03_DATABASE_SCHEMA.md with all 8 missing models.
Correct documentation drift across docs/05_MODULES/.
Add skip-to-content accessibility link and fix mobile timesheet table constraints.

End of Audit Report. Awaiting Product Owner (Yaswanth) review and authorization before proceeding with any code remediation.


