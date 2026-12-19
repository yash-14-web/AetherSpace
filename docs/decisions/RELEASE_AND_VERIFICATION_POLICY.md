# AetherSpace Release & Verification Policy

## 1. Core Principle

**No sensitive, real-time, or mission-critical feature in AetherSpace may be released to general workspace contributors based solely on automated unit tests or UI mockups.**

Passing automated unit tests proves that database models, view dispatchers, and state transitions function in isolation under simulated request environments. However, automated tests **do not prove** that physical hardware interfaces (microphones, cameras, speakers), browser network policies, cross-device acoustic behavior, or third-party cloud engines operate correctly in the real world.

---

## 2. Release Status Taxonomy

Every feature, module, and subsystem in AetherSpace must be assigned one of the following authoritative statuses:

| Status | Definition | Criteria for Assignment |
|---|---|---|
| **Implemented** | Source code exists in the repository. | Implementation located in models, views, templates, or services. |
| **Implemented and Tested** | Source code and automated test coverage exist. | `python manage.py test <app>` passes 100% with dedicated test assertions. |
| **Manually Verified** | Real-world interactive verification has succeeded. | Formally documented test results conducted across two distinct physical devices or user sessions. |
| **Partially Implemented** | Foundational logic exists; key edge cases or sub-features remain unbuilt. | Code exists but specific workflows are stubbed or incomplete. |
| **Planned** | Proposed or architected in blueprints, but unwritten. | Documented in specs or issues; no source code exists. |
| **Gated / Coming Soon** | Intentionally restricted to administrators or disabled for all users. | Guarded server-side by `ModuleStatus` (`STATUS_COMING_SOON` or `STATUS_MAINTENANCE`). |
| **Unverified** | Implementation exists, but required manual or hardware verification is pending. | Code complete, but real-time or third-party behavior unconfirmed in production. |
| **Deprecated** | Intentionally superseded or disabled. | Documented rationale; superseded by hardened implementation. |

---

## 3. The Feature Gating Mechanism (`ModuleStatus`)

### Enforcement Protocol
1. **Server-Side Enforcement**: Gating is strictly enforced in Python view logic (e.g. `check_meetings_maintenance(request, slug)`). Attempting to navigate directly to a gated module URL or API endpoint returns a `503 Service Unavailable` maintenance page or redirects safely.
2. **UI Navigation Transparency**: Global navigation rails, workspace trees, and action buttons dynamically render maintenance or "Coming Soon" badges based on `ModuleStatus.objects.all()`.
3. **Admin Exemption**: Platform Administrators (`User.role == 'ADMIN'` or `User.is_superuser`) may access gated modules for testing and configuration purposes without exposing the feature to contributors.

---

## 4. Meet Hub Release Acceptance Criteria

Meet Hub (`GOV-01`–`03`, `CALL-CC-01`–`07`, `M3.7`, and 600s empty-room grace) is **Implemented (`ModuleStatus` currently `AVAILABLE` in runtime for staging evaluation)**, with single-user flows verified and multi-user live staging verification pending:

1. **Automated Backend Suite**: Backend suites in `meetings`, `meetings/test_calls.py`, `meetings/test_jaas.py`, and `tests/test_meeting_webrtc_signaling.py` validate state machines, concurrency locking, RS256 JWTs, and WebSocket signaling (note: automated tests do not verify physical microphone/camera media bridges).
2. **System Check**: `python manage.py check` reports 0 issues.
3. **Owner Manual Two-User Staging Verification (Pending)**:
   - [ ] Successful bidirectional voice & video transmission between two distinct physical devices / rooms.
   - [ ] Screen sharing verified with display-capture permissions.
   - [ ] Cross-page incoming call modal and single-tab `Ready_State.mp3` ringtone verified across two live user sessions and browser tabs.
   - [ ] Concurrent call safety (`A+C → B` busy rejection, `A ↔ B` cross-calling first-call preservation, 45s timeout, 30s accept grace, and DM `CALL_INVITE` card synchronization).
   - [ ] Absence of acoustic feedback loops when testers use separate rooms or headphones.
4. **Third-Party Conference Provider Activation**:
   - [ ] JaaS (8x8 Jitsi as a Service) RS256 JWT signing active in deployment, eliminating public `meet.jit.si` 5-minute demo caps (`GOV-04` webhook integration remains deferred).
5. **Pre-Launch Gate Sign-Off (`DEP-GATE`)**:
   - [ ] Formal owner pre-launch confirmation of live `ModuleStatus` values (`COMING_SOON` vs `AVAILABLE`) and sign-off in `docs/16_DEVELOPMENT_AND_ENHANCEMENT_TRACKER.md`.

<details markdown="1">
<summary>Technical Reference: Module Gating & Authorization Guards</summary>

* `core/models.py` (`ModuleStatus`), `core/middleware.py` (`ModuleMaintenanceMiddleware`), `meetings/views.py` (`check_meetings_maintenance`), `workspaces/decorators.py` (`@workspace_member_required`).

</details>

---

## 5. Prohibition on Unauthorized Release

No developer, automated script, or AI coding assistant may:
- Alter live `ModuleStatus` values in Supabase without explicit owner authorization (`DEP-GATE`).
- Remove `@workspace_member_required`, `check_user_meet_access()`, or `check_meetings_maintenance` guards.
- Bypass authentication or RBAC to make pages viewable to unauthorized users.
- Claim that staging-pending multi-user features are fully launch-verified.
