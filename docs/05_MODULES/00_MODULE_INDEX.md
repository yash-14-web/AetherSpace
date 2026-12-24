# AetherSpace Modules Directory & Status Index

This index registers all operational and collaboration modules in AetherSpace, their status, dependencies, and navigation links.

---

## Module Status Register

| Index | Module Document | Subsystem / App | Lifecycle Status | Primary Dependencies |
|:---:|---|---|---|---|
| **01** | [01_WORKSPACES_AND_MEMBERS.md](01_WORKSPACES_AND_MEMBERS.md) | `workspaces` | **Implemented and Tested** | `accounts` |
| **02** | [02_DASHBOARDS.md](02_DASHBOARDS.md) | `workspaces`, `admin_panel` | **Owner Accepted (Cross-User Staging QA Pending)** | `tasks`, `bugs`, `meetings`, `chat` |
| **03** | [03_TASK_MANAGEMENT.md](03_TASK_MANAGEMENT.md) | `tasks` | **Implemented (CR/Subtask Updates Staging QA Pending)** | `workspaces`, `accounts`, `timetracking` |
| **04** | [04_BUG_MANAGEMENT.md](04_BUG_MANAGEMENT.md) | `bugs` | **Owner Verified (`M3.1` Private Evidence)** | `workspaces`, `tasks`, `files` |
| **05** | [05_CHAT_AND_MESSAGING.md](05_CHAT_AND_MESSAGING.md) | `chat` | **Implemented (XSS Adversarial / Multi-User QA Pending)** | `workspaces`, `accounts`, `channels` |
| **06** | [06_MEET_HUB.md](06_MEET_HUB.md) | `meetings` | **Implemented (`GOV-01`–`03` Approved; Multi-User `CALL-CC` / `DEP-GATE` Staging Pending; `GOV-04` Deferred)** | `workspaces`, `channels`, Jitsi/JaaS Engine |
| **07** | [07_CALENDAR_AND_EVENTS.md](07_CALENDAR_AND_EVENTS.md) | `calendars` | **Implemented (`M3.4` & `EML-01`–`04` Staging E2E Pending)** | `workspaces`, `tasks`, `bugs`, `meetings` |
| **08** | [08_FILES_AND_ATTACHMENTS.md](08_FILES_AND_ATTACHMENTS.md) | `files` | **Owner Verified (`M3.1` Closed; `M1.5` Quota Runtime Checks Pending)** | `workspaces`, Supabase Storage |
| **09** | [09_NOTIFICATIONS.md](09_NOTIFICATIONS.md) | `notifications` | **Implemented (Brevo Staging Delivery Pending)** | `accounts`, `workspaces` |
| **10** | [10_TIME_TRACKING.md](10_TIME_TRACKING.md) | `timetracking` | **Implemented (`REL-03` Notes Widening Owner Verification Pending)** | `workspaces`, `tasks`, `accounts` |
| **11** | [11_PROFILE_AND_PEOPLE.md](11_PROFILE_AND_PEOPLE.md) | `accounts` | **Implemented (`M3.7` Single-User Verified; Cross-User Pending)** | `accounts`, `workspaces` |
| **12** | [12_ADMINISTRATION.md](12_ADMINISTRATION.md) | `admin_panel` | **Owner Accepted (`ADM-FIN-01`–`04` Owner Verified; Live Staging Checks Pending)** | `accounts`, `core`, all apps |
| **13** | [13_SETTINGS_AND_THEMES.md](13_SETTINGS_AND_THEMES.md) | `user_settings` | **Implemented and Tested** | `accounts` |

---

<details markdown="1">
<summary>Technical Reference: Standard 14-Section Module Documentation Blueprint</summary>

## Standard Module Document Structure

Every module technical specification adheres to this 14-point template:
1. **Purpose**: Executive summary and domain mission.
2. **Implementation Status**: Authoritative classification.
3. **Main User Workflows**: Step-by-step user interactions.
4. **User Roles & Permissions**: Access control enforcement.
5. **Pages & Templates**: HTML view files and UI components.
6. **URLs, Views, Services & Models**: Code reference locations.
7. **Business Rules**: Invariants, constraints, and validation.
8. **Database Relationships**: Foreign keys and cascades.
9. **API & WebSocket Interactions**: Real-time events and payloads.
10. **Notifications & Integrations**: Cross-subsystem hooks.
11. **Error States & Edge Cases**: 400, 403, 404, empty states.
12. **Tests & Verification Evidence**: Unit and integration test suites.
13. **Known Limitations**: Technical constraints or boundaries.
14. **Future Work**: Explicitly planned enhancements.

</details>
