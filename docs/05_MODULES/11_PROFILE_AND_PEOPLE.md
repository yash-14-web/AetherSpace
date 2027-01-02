# Module 11: Profile & People Directory

## 1. Purpose
Provides the team member directory, Contributor ID displays (`#####C`), live availability presence (Available, In Meeting, Offline), custom status messages, and hover card previews.

## 2. Implementation Status
* **Status**: **Implemented (`M3.7` Single-User Verified; Cross-User Pending)**
* **Evidence**: `accounts/models.py`, `accounts/views.py`, `workspaces/views.py`, `accounts/tests.py`.

## 3. Main User Workflows
1. **People Directory**: Team members inspect `/workspaces/w/<slug>/team/` to view active colleagues, functional roles (e.g. Frontend Engineer), role domain tags, and reporting relationships.
2. **Hover Card Previews**: Hovering over any avatar or Contributor ID badge opens an Alpine.js popover displaying the member's photo, Contributor ID, local timezone time, bio, and direct message trigger.
3. **Presence & Availability Status (`M3.7`)**:
   - Status choices include `available` (green), `busy`, `dnd`, `away`, derived `in_meeting` (**blue indicator, labeled `"In a meeting"`** without revealing confidential meeting titles), and `offline`.
   - Meeting presence is derived automatically while actively participating in a Meet Hub room or an accepted/connected CallSession—without overwriting the user's manual availability preference, and restoring valid prior availability once the last active session ends (or `available` if expired).
   - Setting a custom status message (e.g. "Focus time until 3pm") with an optional expiration timestamp.
   - Cache heartbeat: `user_last_seen_<user.id>` determines online/offline state (`assume_online=False`) using batched reads (`get_users_availability_map()`).
4. **Profile Customization**: Users update full name, headline, bio, phone, avatar (Supabase upload or preset), and profile banner.

## 4. User Roles & Permissions
* **Workspace Admin**: Can reassign member reporting structures and update functional roles in the workspace directory.
* **All Users**: Can view member directory within their workspaces and update their own personal profile.

<details markdown="1">
<summary>Technical Reference: Profile Templates, URLs, Models & APIs</summary>

## 5. Pages & Templates
* `templates/accounts/profile_detail.html`: Full personal profile view.
* `templates/accounts/profile_edit.html`: Profile and avatar editing screen.
* `templates/workspaces/workspace_members.html`: Team member directory with functional hierarchy.
* `templates/components/universal_hover_card.html`: Reusable hover card component (`people_hover_card.html` wrapper).

## 6. URLs, Views, Services & Models
* **URLs**: `accounts/urls.py` (`profile_detail`, `profile_edit`, `user_status_update`).
* **Views**: `accounts/views.py` (`profile_detail_view`, `profile_edit_view`, `update_presence_api`).
* **Models**: `accounts.User`, `accounts.UserProfile`, `workspaces.WorkspaceMembership`.

## 7. Business Rules & Invariants
* Contributor ID Preservation: The Contributor ID (`#####C`) is immutable once generated to maintain permanent identity integrity.
* Presence Expiration: If a custom status has a `status_expires_at` timestamp in the past, `availability_status` automatically reverts to `available`.
* Online Heartbeat Threshold: In production, users without a cache heartbeat within the last 5 minutes resolve to `offline`.

## 8. Database Relationships
* `User` has one `UserProfile` (CASCADE).
* `User` has many `WorkspaceMembership` (CASCADE).

## 9. API & WebSocket Interactions
* `POST /auth/api/presence/status/`: Asynchronous status update API.
* Presence changes broadcast to connected team channels via Channels group relays.

## 10. Notifications & Integrations
* Integrated with Chat, Meetings, Tasks, and Calendar as the standard identity badge.

## 11. Error States & Edge Cases
* Viewing profile of user in another workspace -> Blocked by `@workspace_member_required` to maintain workspace privacy.
* Uploading avatar larger than 5 MB -> Validation error: "Avatar image must be under 5 MB."

## 12. Tests & Verification Evidence
* `accounts/tests.py`: Unit tests for Contributor ID generation, full name display, profile presence logic, and preference serialization.

</details>

## 13. Known Limitations
* Live typing presence is currently scoped to individual Chat channels rather than platform-wide.

## 14. Future Work
* Native Slack-style do-not-disturb (DND) schedules with automated notification silencing.
* **2 Jan 2027 — `PROD-UI-01` Universal Hover Card Reliability Hotfix (`hotfix/prod-ui-01` from `204cb1c`):** 🟢 **OWNER MANUAL QA PASSED (PR #16 Open)** — Fixed async race conditions and stale-card dismissal defects across `templates/components/universal_hover_card.html` (and matching safeguards in `templates/components/people_hover_card.html` with lazy listener attach/detach & native `destroy()`): added `AbortController` + monotonic `activeRequestId` + `pendingTarget`/`document.contains()` guards, ignored `AbortError`, cleared stale data on rapid trigger switching, fixed child-node `mouseout` / timer reset bugs, aborted pending fetches on leave before open, added capture-phase `scroll` (preserving scrolling inside the card itself), capture-phase outside click, `Escape`, window `blur`, `visibilitychange`, and viewport `mouseleave` dismissal. Zero new endpoints, migrations, or visual redesign. Verified **`tests/js/test_universal_hover_card.js` (`6/6` PASS)**, `5/5` module renders HTTP `200` (`task_detail`, `bug_detail`, `code_review_detail`, `chat_channel`, `workspace_team`), `/auth/api/user-card/` (`200`/`404`), `check --deploy` (`0` issues), `makemigrations` clean, and **owner manual QA PASS**.
