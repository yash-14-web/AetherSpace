# Module 01: Workspaces & Members

## 1. Purpose
Provides multi-tenant project isolation for agile teams of 5–15 members. All tasks, bugs, channels, meetings, files, and time tracking entries are strictly partitioned by Workspace.

## 2. Implementation Status
* **Status**: **Implemented and Tested**
* **Evidence**: `workspaces/models.py`, `workspaces/views.py`, `workspaces/decorators.py`, `workspaces/tests.py`.

## 3. Main User Workflows
1. **Workspace Creation**: Platform Admins and authorized managers create a workspace with a unique name, slug, description, max seats (default 15), and storage quota (default 50 MB).
2. **Member Invitation**: Workspace Admins invite users via email with an assigned role (`ADMIN`, `MANAGER`, `CONTRIBUTOR`). System generates a secure 64-char token expiring in 7 days (`WorkspaceInvitation`).
3. **Invitation Acceptance**: Invitee accepts via `/workspaces/invitations/<token>/accept/`, creating an active `WorkspaceMembership`.
4. **Access Request Flow**: When an unauthorized user attempts to visit a workspace, they encounter the custom 403 page and submit a `WorkspaceAccessRequest` with an optional note.
5. **Workspace Visual Identity & Branding**: Workspace Admins customize branding in Workspace Settings:
   - Curated built-in icons (14 options: `#`, `</>`, `🚀`, `✨`, `📢`, `💬`, `💼`, `💡`, `🪲`, `📁`, `🔒`, `🌐`, `🛡️`, `🧊`) persisted with canonical `icon:<key>` format.
   - Live responsive selector grid (4 columns on mobile, 6 columns on desktop) with active state rings.
   - Custom square image uploads with local preview, or default 2-letter uppercase initials fallback.
   - Enforced backend allowlist validation (`ALLOWED_WORKSPACE_ICONS`) and server-side RBAC.
6. **Temporary Privilege Elevation**: Contributors submit `GlobalAccessRequest` for specific actions (`task.delete`, `file.upload`), and Admins grant time-bounded `TemporaryAccessGrant` records without permanent role elevation.

## 4. User Roles & Permissions
* **Workspace Admin**: Can edit workspace profile, manage seat allocations, revoke invitations, change member roles, and approve access requests.
* **Workspace Manager**: Can coordinate sprints, view member reporting structures, and assign tasks across members.
* **Workspace Contributor**: Can participate in daily operations within assigned workspaces; cannot modify workspace settings or seat allocations.

## 5. Pages & Templates
* `templates/workspaces/workspace_dashboard.html`: Main workspace cockpit.
* `templates/workspaces/workspace_members.html`: Team member directory with functional roles, reporting hierarchy, and invite modals.
* `templates/workspaces/workspace_settings.html`: Workspace settings, storage quota usage, seat configuration.
* `templates/workspaces/workspace_invitation_accept.html`: Acceptance screen for new members.
* `templates/core/403.html`: Access request modal and denied state.

## 6. URLs, Views, Services & Models
* **URLs**: `workspaces/urls.py` (`workspace_dashboard`, `workspace_members`, `workspace_settings`, `invite_member`, `accept_invitation`).
* **Views**: `workspaces/views.py` (`workspace_members_view`, `workspace_settings_view`, `request_access_view`).
* **Models**: `Workspace`, `WorkspaceMembership`, `WorkspaceInvitation`, `WorkspaceAccessRequest`, `WorkspaceModule`, `GlobalAccessRequest`, `TemporaryAccessGrant`.

## 7. Business Rules & Invariants
* Unique constraint on `(workspace, slug)` and `(workspace, user)` for memberships.
* `max_seats` enforces capacity limit (default 15); warnings display when `seats_assigned >= max_seats`.
* Storage quota defaults to 50 MB (`storage_quota_mb`); calculated dynamically in bytes.
* Workspace deletion uses `models.PROTECT` on the owner relationship to prevent orphaned workspaces.

## 8. Database Relationships
* `Workspace` has many `WorkspaceMembership` (CASCADE).
* `Workspace` has many `WorkspaceModule` (CASCADE).
* `Workspace` has many `Task`, `Bug`, `Meeting`, `Channel`, `StoredFile`, `TimeEntry`.

## 9. API & WebSocket Interactions
* `POST /workspaces/w/<slug>/api/request-access/`: Submits JSON access request.
* `POST /workspaces/w/<slug>/api/grant-access/`: Approves temporary access grant.

## 10. Notifications & Integrations
* Dispatches `WORKSPACE_INVITE` and `ROLE_UPDATED` notifications to recipients.
* Logs administrative membership changes to `admin_panel.AuditLog`.

## 11. Error States & Edge Cases
* Visiting invalid workspace slug -> `404 Not Found`.
* Visiting workspace without membership -> `403 Forbidden` + `WorkspaceAccessRequest` modal.
* Duplicate invite to existing member -> Form validation error: "User is already a member."

## 12. Tests & Verification Evidence
* `workspaces/tests.py`: 100% passing tests covering membership creation, RBAC checks, access requests, and seat calculations.

## 13. Known Limitations
* Multi-workspace aggregation requires switching context via the Master Dashboard.

## 14. Future Work
* Bulk CSV member invitation import.


## 15. Project Details & Teams Targeted Fixes (Phase 17)

### A. Project Management — Project Details (`workspaces:project_details`)
1. **GitHub Repository Links Section**:
   - Integrated compact GitHub destinations section supporting:
     - Repository: `https://github.com/<owner>/<repo>`
     - Code: `https://github.com/<owner>/<repo>`
     - Issues: `https://github.com/<owner>/<repo>/issues`
     - Contributions: `https://github.com/<owner>/<repo>/blob/main/CONTRIBUTING.md`
   - Validated server-side via `urllib.parse` (host must be `github.com` with valid owner/repo path; strips `.git`).
   - Unavailable links are hidden when unconfigured rather than inventing fake URLs.
   - **Per-Workspace GitHub Persistence (Migration 0009)**:
     - The `Workspace` model supports 4 dedicated fields: `github_repo_url`, `github_code_url`, `github_issues_url`, `github_contributions_url` (added via migration `0009_workspace_github_urls.py`).
     - Exposed in workspace creation (`WorkspaceCreateForm`), settings (`WorkspaceUpdateForm`), and Project Details Edit Modal.
     - Supported destinations automatically fall back to primary repository endpoints when sub-links are omitted.
     - Displays clean empty state when no URLs are configured, with a 1-click Link Repository action.

2. **Card Styling Refinement**:
   - Replaced rounded card corners (`rounded-2xl`, `rounded-xl`, `rounded-full`) with sharp rectangular corners (`rounded-none`).
   - Standardized 1px subtle borders (`border-slate-200 dark:border-zinc-800`).
   - Eliminated excessive nested card wrappers and decorative blurred glow effects.
   - Preserved dark/light mode responsiveness and color contrast.

3. **Central Rich-Text Formatting for Project Scope & Architecture**:
   - Upgraded display to render with `|render_rich_text` within `.prose` containers.
   - Upgraded edit modal with central rich-text markdown editors supporting:
     - Headings (H1, H2, H3)
     - Inline styles (Bold, Italic)
     - Alignment (Left, Center, Right using `<div class="text-center">` compatible with `bleach.clean` and `render_rich_text`)
     - Lists (Bullet, Numbered)
     - Links
     - Clear formatting
     - Undo & Redo history stacks
     - Write & Preview tabs integrating `window.AetherMarkdown.render` with client fallback.
   - Server-side sanitization on POST enforces `bleach.clean` with `ALLOWED_TAGS` and `ALLOWED_ATTRIBUTES` from `core.templatetags.rich_text`, completely preventing XSS while preserving formatting.

### B. Teams — Organizational Structure (`workspaces:team`)
1. **Prevent Legend From Obscuring Member Cards**:
   - Converted floating Hierarchy Legend and structure metrics into a dismissable/toggleable modal drawer (`[ℹ Legend & Stats]` button in toolbar).
   - Added persistent compact horizontal tier bar (`Owner`, `Managers`, `Contributors`) in the header with 0px overlap over the chart.
   - Pinned legend contains close button (X) and `data-prevent-pan` attribute.
2. **Accessible Nodes Beyond Viewport & Pan/Zoom/Fit-to-View**:
   - Added interactive canvas drag-panning (`startPan`, `doPan`, `endPan`) supporting both mouse and touch input.
   - Set `transform-origin: 0 0` with `translate(panX, panY) scale(...)` to completely eliminate negative coordinate clipping.
   - Added "Fit to View" action button (`fitToView()`) that dynamically measures canvas scroll dimensions against viewport size and sets optimal zoom (40%–100%) and center coordinates.
   - Added "Reset" button (`resetView()`) returning view to 100% centered.
3. **Rigid Reporting Line Alignment**:
   - Enforced `shrink-0` on branch columns (`org_chart_branch.html`) and child row containers to prevent flexbox distortion during zoom and pan.
   - Drop lines and horizontal crossbars remain anchored to the center of each card.
   - Square-corner visual system applied to member cards (`org_chart_card.html`) with `rounded-none`.


### C. Workspace Settings Redesign & GitHub Integration (Phase 18)
1. **Visual & Structural System**:
   - Replaced legacy rounded corners (`rounded-xl`, `rounded-2xl`) with consistent square corners (`rounded-none`).
   - Clean 1px borders (`border-slate-200 dark:border-zinc-800`) across all cards, inputs, and action buttons.
   - Organized into a balanced 2-column layout (`lg:col-span-7` main configuration form, `lg:col-span-5` specifications & danger zone).

2. **Main Configuration Sections**:
   - **Section 1 (General Information)**: Workspace name (`required`), tagline/description, and workspace URL with animated 1-click clipboard copy.
   - **Section 2 (Visual Identity & Branding)**: Reusable `identity_picker.html` supporting uploaded logo and curated icon avatars.
   - **Section 3 (Team Seats & Capacity)**: Real-time seats usage badge, seat capacity input (`max_seats`), and square-corner capacity bar.
   - **Section 4 (Storage Quota Allocation)**: Storage quota input (`storage_quota_mb`), limit badge, and Supabase Free Tier allocation guidelines.
   - **Section 5 (GitHub Repository Integration)**:
     - Clear status badge (`Connected` in emerald vs `Unconfigured` in slate).
     - Primary Repository URL (`github_repo_url`, required for integration).
     - Sub-destinations: Code URL (`github_code_url`), Issues URL (`github_issues_url`), Contributions URL (`github_contributions_url`) arranged in a 3-column desktop grid.
     - Sub-destinations cleanly fall back to primary repository endpoints when omitted.
   - **Section 6 (Lifecycle & Status)**: Active vs Archived operational state selector with clear guidance on read-only semantics.

3. **Specifications & Danger Zone Panels**:
   - **Workspace Specifications**: Monospaced Workspace UUID with 1-click copy action, URL slug, Created On, Created By, Timezone, Language, Team Seats, and Plan.
   - **Workspace Modules**: Active module count badge, description, and direct link to Manage Modules (`workspaces:modules`).
   - **Danger Zone**: Visually separated with rose styling; includes Archive Workspace confirmation action and Delete Workspace modal requiring typing the exact workspace name to prevent accidental deletion.

4. **UI Styling Refinements & Surface Token Fixes**:
   - Resolved flat grey panel backgrounds in dark mode for Team Seats & Capacity and Storage Quota Allocation. Replaced uncompiled arbitrary opacity classes (`dark:bg-[#0c1322]/50`, which did not exist in compiled CSS and caused `bg-slate-50/50` to evaluate as an opaque grey surface) with compiled design tokens: `bg-slate-50 dark:bg-[#090d16] border border-slate-200 dark:border-zinc-800`.
   - Standardized section headers across all 6 sections with consistent indicator dot (`bg-blue-600`), uppercase tracking, typography, and `divide-y divide-slate-200 dark:divide-zinc-800` section separation.
   - Enforced consistent `px-3.5 py-2 text-xs rounded-none border border-slate-200 dark:border-zinc-800 bg-white dark:bg-[#0c1322]` sizing, focus rings, and font styling across all input fields.
   - Standardized capacity progress bar with `h-2 rounded-none` and high-contrast `bg-blue-600` / `bg-rose-500` fill on `bg-slate-200 dark:bg-zinc-800` track.
