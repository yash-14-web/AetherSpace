# Module 07: Calendar & Events

## 1. Purpose
Provides time-based operational coordination, standalone calendar events, team milestones, work sessions, formatted agendas, and cross-entity scheduling linked directly to Tasks, Bugs, and Meetings.

## 2. Implementation Status
* **Status**: **Implemented (`M3.4` & `EML-01`–`04` Staging E2E Pending; `REL-01` & `REL-06` Implemented `20 Dec 2026`)**
* **Evidence**: `calendars/models.py`, `calendars/views.py`, `calendars/services.py`, `calendars/tests.py`.
* **Phase 2 Reliability Fixes (`20 Dec 2026`, Owner Verification Pending)**:
  - **`REL-01` Timestamp Guard & Private Call Exclusion (`calendars/services.py`)**: `get_upcoming_schedule_items()` falls back to `m.scheduled_start or m.actual_start or m.created_at` before `.astimezone()`, and both `get_unified_schedule_items()` and `get_upcoming_schedule_items()` reuse `get_meethub_meetings_base_queryset(workspace=workspace)` so private Chat calls stay excluded from shared Calendar and Meet Hub listings.
  - **`REL-06` Meetings-Only Filter (`calendars/services.py`)**: Both `get_unified_schedule_items()` and `get_upcoming_schedule_items()` classify `CalendarEvent` rows with `event_type == CalendarEventType.MEETING` or `linked_meeting_id is not None` under category `'meetings'` (`Meeting`, purple) so `?cats=meetings` displays both Calendar-linked and unlinked Meet Hub meetings.

## 3. Main User Workflows
1. **Event Creation**: User schedules an event:
   - Event Types: `MEETING`, `MILESTONE`, `TASK_DEADLINE`, `WORK_SESSION`, `GENERAL`.
   - Category: `WORKSPACE` (team-wide) or `PERSONAL` (private to user).
   - Timing: Start date/time, end date/time, or `is_all_day = True`.
   - Recurrence: `NONE`, `DAILY`, `WEEKLY`, `MONTHLY`.
2. **Cross-Entity Linking**: Organizers optionally attach:
   - Linked Task (`tasks.Task`): Shows task code and due date.
   - Linked Bug (`bugs.Bug`): Shows defect code and severity.
   - Linked Meeting (`meetings.Meeting`): Provides direct "Join Call" launch button.
3. **Agenda & Resources**: Formatted agenda text and structured reference links (`[{'title': '...', 'url': '...'}]`).
4. **Attendee Management**: Invite team members (`CalendarEventAttendee`); invitees RSVP as `ACCEPTED`, `DECLINED`, or `TENTATIVE`.

## 4. User Roles & Permissions
* **Workspace Admin & Manager**: Can create workspace-wide events, milestones, and edit any event.
* **Workspace Contributor**: Can create personal events and workspace work sessions, invite peers, and RSVP to invitations.

<details markdown="1">
<summary>Technical Reference: Calendar Templates, URLs, Sync Guards & Signed RSVP Services</summary>

## 5. Pages & Templates
* `templates/calendars/calendar_month.html`: Full month calendar grid with day cells, event badges, and filter toggles.
* `templates/calendars/calendar_week.html`: Time-blocked weekly schedule view.
* `templates/calendars/calendar_day.html`: Granular daily agenda schedule.
* `templates/calendars/event_detail.html`: Event cockpit with agenda, attendee list, linked task/bug cards, and attachments.
* `templates/calendars/event_form.html`: Event creation/editing modal and form.

## 6. URLs, Views, Services & Models
* **URLs**: `calendars/urls.py` (`calendar_view`, `agenda_view`, `upcoming_deadlines`, `event_create`, `event_detail`, `event_rsvp`, `event_edit`, `event_delete`, `calendar_feed_api`).
* **Views**: `calendars/views.py` (`calendar_view`, `event_detail_view`, `event_rsvp_view`, `event_edit_view`, `event_delete_view`).
* **Services**: `calendars/services.py` (`sync_calendar_event_to_meeting`), `meetings/services.py` (`sync_meeting_to_calendar`).
* **Models**: `CalendarEvent`, `CalendarEventAttendee`, `CalendarEventAttachment`.

## 7. Business Rules & Invariants
* End Time Validation: `clean()` ensures `end_at >= start_at`.
* Live Now Indicator: `is_live_now` property evaluates `start_at <= timezone.now() <= end_at`.
* Workspace Isolation & Governance: Events, tasks, bugs, and linked meetings must belong to the same workspace (`CalendarEvent.clean()` + `CalendarEventForm.clean()`); linked meeting Join actions and RSVPs respect Meet Governance (`check_user_meet_access`) and `user_can_access_meeting`.
* Bidirectional Meeting Sync (`M3.4`, `CAL-M34-01`–`04`):
  - `sync_meeting_to_calendar()` and `sync_calendar_event_to_meeting()` synchronize title, description, schedule, status, and invitees atomically with recursion guards (`_syncing_from_calendar` / `_syncing_from_meeting`) and preserve existing RSVP states (never converting `TENTATIVE` to `INVITED`).
  - `POST /calendar/w/<slug>/events/<event_id>/rsvp/` (`event_rsvp_view`) and `meeting_rsvp_view` bidirectionally synchronize `CalendarEventAttendee` (`ACCEPTED`, `DECLINED`, `TENTATIVE`) and `MeetingInvite` (`ACCEPTED`, `DECLINED`, `PENDING`).
  - Deleting an active linked `CalendarEvent` requires explicit `confirm_cancel_meeting=1` confirmation and cancels the linked `Meeting` atomically while preserving `Meeting` history.
  - `create_calendar_event` auto-links canonical `/meetings/room/<code/>` and `/meetings/w/` URLs without creating duplicate meetings, and `get_unified_schedule_items` filters unlinked `Meeting` fallbacks by `host` OR `participants` OR `invites`.

## 8. Database Relationships
* `CalendarEvent` belongs to `Workspace` (CASCADE).
* `CalendarEvent` optionally links to `tasks.Task`, `bugs.Bug`, `meetings.Meeting` (SET_NULL).
* `CalendarEvent` has many `CalendarEventAttendee` (CASCADE).
* `CalendarEvent` has many `CalendarEventAttachment` (CASCADE).

## 9. API & WebSocket Interactions
* `POST /calendar/w/<slug>/events/<event_id>/rsvp/`: Authorized POST-only RSVP endpoint with bidirectional `MeetingInvite` sync.

## 10. Notifications & Integrations
* Dispatches `MEETING_INVITE` / event notification to newly added attendees.
* Synchronizes with Dashboard "Today's Schedule" widget.

## 11. Error States & Edge Cases
* End time before start time -> Form validation error: "End time cannot precede start time."
* Deleting linked task -> Event retains its record; `linked_task` is set to NULL.
* Unassigned user visiting `/calendar/` (`calendar_router`) -> Uses `resolve_user_active_workspace_or_raise()`; redirects Admins/Managers to `workspaces:create` and renders HTTP `403 Access Restricted` (`errors/403.html`) for Contributors without any active workspace.

## 12. Tests & Verification Evidence
* `calendars/tests.py`: Unit tests for event lifecycle, attendee RSVP transitions, cross-entity linkages, and unassigned-user `403` / `workspaces:create` routing (`CalendarZeroWorkspaceAccessTests`).

## 13. Known Limitations
* External iCal / Google Calendar two-way synchronization is not currently connected.

## 14. Future Work
* Exportable `.ics` calendar subscription feeds.

---

## Email Invitations & Signed RSVP Flow (`EML-01`–`04`)

* **Centralized Brevo Dispatch:** `notifications.email_service.send_calendar_event_email` dispatches invitation, reschedule/update, cancellation, participant-added, and participant-removed emails (`templates/emails/calendar_event.html` + `.txt`) via `transaction.on_commit()` in `calendars/views.py` (`event_edit_view`, `event_delete_view`) and `calendars/services.py` (`create_calendar_event`).
* **Signed, Expiring, Recipient-Bound RSVP Links:** `generate_email_rsvp_token` / `verify_email_rsvp_token` / `build_email_rsvp_links` in `calendars/services.py` use Django `TimestampSigner` (`salt="aetherspace.calendar_meet.rsvp.v1"`, `max_age=72h`) bound to `uid`, `ws`, `target_type`, `target_id`, and `decision`.
* **Scanner-Safe Confirmation:** `GET /calendar/rsvp/<token>/` (`calendars/views.py:email_rsvp_view`) never mutates state; it validates authentication, recipient identity, active workspace membership, event/meeting status, and Meet Governance access, then renders `templates/calendars/email_rsvp_confirm.html`. Actual RSVP persistence executes only on CSRF-protected `POST` via `apply_rsvp_decision()` with bidirectional `CalendarEventAttendee` <-> `MeetingInvite` synchronization (preserving `TENTATIVE`).

</details>

---

### RSVP Synchronization & Organizer Notifications (`MEET-RSVP-02`, 30 Dec 2026)

- 🟢 **Completed (PR #13 Pending Merge — Owner manual QA & isolated PostgreSQL 17.12 concurrency verification passed):**
  - Centralized `apply_meeting_or_event_rsvp()` in `calendars/services.py` (deterministic `select_for_update()` lock order: `Meeting` → `CalendarEvent(s)`) used identically by Meet Hub (`meeting_rsvp_view`), Calendar (`event_rsvp_view`), and signed email RSVP links (`email_rsvp_view`).
  - Fixed reverse relation lookup (`meeting.calendar_events.order_by('created_at').first()` replacing invalid `linked_calendar_event`) in `calendars/views.py` and `notifications/email_service.py`.
  - Preserved `TENTATIVE` (**Maybe**) bidirectionally with zero downgrade to `PENDING`; added RSVP count chips and color-coded status badges to `templates/calendars/event_detail.html`.
  - Triggers immediate organizer email (`EmailEventType.MEETING_UPDATED`) and matching in-app notification strictly after DB commit (`transaction.on_commit`), suppressing unchanged duplicates and self-notifications while allowing subsequent RSVP changes (`ACCEPTED → DECLINED → ACCEPTED`).
