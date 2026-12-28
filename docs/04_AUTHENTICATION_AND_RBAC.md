# AetherSpace Authentication, Identity & RBAC Architecture

This document details the identity lifecycle, authentication mechanisms, and Role-Based Access Control (RBAC) rules enforced across AetherSpace.

---

## 1. Authoritative Identity & Contributor IDs

AetherSpace uses a single authoritative identity model anchored in `accounts.User` extending Django's `AbstractUser`.

### 1.1 Contributor ID Specification
* **Format**: Exactly 5 numeric digits followed by an uppercase letter `C` (e.g. `26457C`, `91823C`).
* **Generation**: Implemented in `accounts/models.py` (`generate_unique_contributor_id()`) using cryptographically secure random integers (`secrets.randbelow(90000) + 10000`) with duplicate collision handling (up to 100 retries).
* **Usage**: Contributor ID is indexed (`db_index=True`, `unique=True`) and serves as the primary human identifier for logins, mentions, team hover cards, and audit entries.

### 1.2 Dual Login Identifier Support
Users can authenticate using either their **Contributor ID** or their **Email address**:
* Both inputs are accepted in the single login field at `/auth/login/`.
* `accounts.backends.ContributorOrEmailBackend` (or custom login view logic) tests input format: if ending with `C` and 6 characters long, it matches on `contributor_id`; otherwise, it matches on normalized `email`.

---

## 2. User Lifecycle & Approval State Machine

```mermaid
stateDiagram-v2
    [*] --> PENDING: "User self-registers via /auth/register/"
    PENDING --> APPROVED: "Platform Admin approves (/admin-panel/users/)"
    PENDING --> REJECTED: "Platform Admin rejects with optional reason"
    
    APPROVED --> SUSPENDED: "Platform Admin suspends due to policy breach"
    SUSPENDED --> APPROVED: "Platform Admin reinstates"
    
    APPROVED --> [*]: "Normal platform participation"
    REJECTED --> [*]: "Account purged or denied"
```

### State Machine Rules
1. **Self-Registration**: New registrations default to `PENDING` until an Administrator reviews and approves the account.
2. **Access Barrier**: A pending account cannot enter workspaces, tasks, chat, or APIs and is redirected cleanly to the pending-approval notice upon sign-in.
3. **Approval Action**: Approving a pending user transitions status to `APPROVED` and records the reviewing administrator and timestamp.
4. **Admin Self-Lockout Protection & Role Demotion**: Administrators cannot self-approve, self-reject, self-deactivate, or self-demote (the final active Administrator is always protected). Demoting an Admin automatically revokes staff and superuser flags.
5. **Superuser Bypass**: Django superusers automatically bypass the `PENDING` queue upon creation.
6. **Account Lifecycle & Access Request Emails (`MAIL-01`/`MAIL-02`, `27 Dec 2026`):** `accounts/views.py:verify_email_confirm_view` sends `PENDING_APPROVAL` after email verification via `transaction.on_commit`; `admin_panel/views.py:toggle_user_active` sends `REACTIVATED`/`DEACTIVATED` via `transaction.on_commit`; `workspaces/views.py:submit_access_request` sends requester acknowledgement + authorized approver alerts; `admin_panel/views.py:decide_workspace_request` sends `approved`/`temp_grant`/`rejected` emails strictly excluding internal `admin_note`. All lifecycle & essential access emails bypass optional digest/frequency suppression.

---

## 3. Workspace Membership & Multi-Tenancy Isolation

A single user can belong to multiple workspaces, with distinct roles in each:

```mermaid
flowchart TD
    User["User: Alex Chen (26457C)"]
    
    subgraph Alpha["Workspace: Alpha Platform"]
        RoleAlpha["Workspace Role: ADMIN"]
    end
    
    subgraph Beta["Workspace: Beta Mobile"]
        RoleBeta["Workspace Role: CONTRIBUTOR"]
    end
    
    subgraph Gamma["Workspace: Gamma Research"]
        RoleGamma["Workspace Role: MANAGER"]
    end
    
    User -->|Membership 1| RoleAlpha
    User -->|Membership 2| RoleBeta
    User -->|Membership 3| RoleGamma
```

### Workspace Member Guard (`@workspace_member_required`)
Defined in `workspaces/decorators.py`:
1. Inspects the `slug` kwarg from the URL path.
2. Fetches `Workspace.objects.filter(slug=slug).first()`. If missing, returns 404.
3. Checks `user.is_superuser` or `WorkspaceMembership.objects.filter(workspace=workspace, user=user, status=ACTIVE).first()`.
4. If valid, attaches `request.workspace` and `request.membership` to the request object.
5. If invalid, renders `core/403.html` with an option to submit a `WorkspaceAccessRequest`.

---

## 4. Role-Based Access Control (RBAC) Matrix

| Action / Capability | Platform Admin | Workspace Admin | Workspace Manager | Workspace Contributor |
|---|:---:|:---:|:---:|:---:|
| **Approve / Suspend Users** | ✅ Yes | ❌ No | ❌ No | ❌ No |
| **System Audit Logs & Backups** | ✅ Yes | ❌ No | ❌ No | ❌ No |
| **Module Maintenance Toggles** | ✅ Yes | ❌ No | ❌ No | ❌ No |
| **Edit Workspace Quotas (Seats & Storage MB)** (`M1.5-01`) | ✅ Yes | ❌ No *(Read-Only)* | ❌ No | ❌ No |
| **Edit Workspace Settings, Branding & Modules** | ✅ Yes | ✅ Yes *(Own)* | ❌ No | ❌ No |
| **Invite / Remove Workspace Members** | ✅ Yes | ✅ Yes *(Own)* | ❌ No | ❌ No |
| **Create Sprints & Reassign Work** | ✅ Yes | ✅ Yes | ✅ Yes | ❌ No |
| **Create Tasks (`task.create`)** | ✅ Yes | ✅ Yes | ✅ Yes | ❌ No (Request Needed) |
| **Edit Tasks (`task.edit`)** | ✅ Yes | ✅ Yes | ✅ Yes | ✅ Yes (Assigned/Reported) |
| **Create & Edit Bugs (`bug.create`/`edit`)** | ✅ Yes | ✅ Yes | ✅ Yes | ✅ Yes |
| **Delete Tasks / Bugs (`delete`)** | ✅ Yes | ✅ Yes | ✅ Yes | ❌ No (Request Needed) |
| **Log Work & Live Timer** | ✅ Yes | ✅ Yes | ✅ Yes | ✅ Yes |
| **Send Messages & Upload Files** | ✅ Yes | ✅ Yes | ✅ Yes | ✅ Yes |
| **End Meetings for All (Host)** | ✅ (If in room) | ✅ (If in room) | ✅ (If Host) | ❌ (Host Only) |

---

## 5. Temporary Access Grants (Dynamic RBAC)

When a Contributor needs to perform a privileged action without permanent role escalation (e.g. creating or deleting a task, uploading an emergency hotfix), AetherSpace utilizes `workspaces.GlobalAccessRequest` and `workspaces.TemporaryAccessGrant`:

1. Contributor submits request: action (`task.delete`), reason, urgency (`URGENT`), and duration (`1_HOUR`).
2. Workspace Admin or Platform Admin approves the request.
3. System creates a `TemporaryAccessGrant` with `expires_at = timezone.now() + timedelta(hours=1)`.
4. Contributor's permanent role remains `CONTRIBUTOR`.
5. The view checks `TemporaryAccessGrant.has_active_grant(request.user, request.workspace, 'task.delete')`, permitting the single action before the grant auto-expires.

---

## 6. Security Guarantees & Verification Evidence

* **Server-Side Enforcement**: All permission evaluations occur in Python view code and WebSocket consumers (`validate_meeting_access`, `can_post`). Hidden UI buttons never act as security boundaries. Workspace Managers cannot assign the `ADMIN` role via `direct_add_member`, and demoting a Platform Administrator in `update_user_role` / `User.save()` consistently revokes `is_staff` and `is_superuser`.
* **Session Security**:
  - `SESSION_COOKIE_HTTPONLY = True`: Blocks JavaScript access to session cookies.
  - `CSRF_COOKIE_HTTPONLY = False`: Allows Alpine.js / fetch headers to read `csrftoken`.
  - In production (`not DEBUG`), `SESSION_COOKIE_SECURE = True` and `CSRF_COOKIE_SECURE = True`.
* **Testing Evidence**:
  - `tests/test_audit_fixes.py`: Validates RBAC enforcement on admin endpoints.
  - `workspaces/tests.py`: Validates cross-workspace isolation and access requests.
  - `meetings/tests.py`: Validates host-only privileges on meeting termination.

---

## Authentication Throttling, POST Logout & Upstash Redis Integration (`SEC-01`, `SEC-03`, `SEC-04`)

* **Atomic Auth Throttling (`SEC-01`):** `core/cache_utils.py:check_auth_rate_limit()` enforces independent IP and account sliding-window throttling on `login_view` (`5 / 900s`), `register_view` (`5 / 3600s`), `forgot_password_view` (`3 / 900s`), `verify_email_confirm_view` (`5 / 900s`), and `verification_view` resend (`3 / 900s`) using atomic `add()` + `incr()` and trusted-proxy IP extraction (`X-Forwarded-For` honored only when `USE_X_FORWARDED_HOST` is enabled), raising `RateLimitExceeded` (HTTP `429` with `Retry-After`) and falling back to `caches['local']` (`LocMemCache`) on Redis outage without silent bypass.
* **POST-Only Logout (`SEC-03`):** `accounts/views.py:logout_view` requires `@require_POST`; `templates/components/header.html` and `templates/workspaces/no_workspaces.html` submit CSRF-protected `POST` forms.
* **Quota-Conscious Upstash Redis (`SEC-04`):** `aetherspace/settings.py` wires native `django.core.cache.backends.redis.RedisCache` via `REDIS_URL` + `REDIS_CACHE_ENABLED` (default `True` when `REDIS_URL` is set) separately from `REDIS_CHANNEL_LAYER_ENABLED` (default `False`, retaining `InMemoryChannelLayer` initially). Presence writes in `UserActivityMiddleware` are debounced (`60s` per worker, `360s` TTL), browser/WS heartbeats run at `120s` (with HTTP heartbeat skipped when global call WS is open), and `get_users_availability_map()` batches reads via `cache.get_many()`.
* **Production Hardening (`SEC-04`):** `USE_X_FORWARDED_HOST` is gated behind `DEBUG=False` / env, `FileHandler` logging is `DEBUG`-only (console-only in prod), `SESSION_COOKIE_HTTPONLY = True`, `SESSION_COOKIE_SAMESITE = 'Lax'`, and `render.yaml` targets `singapore` alongside Upstash AWS Singapore & Supabase Mumbai.
* **Orbit 3D Authentication UI (`ASP-PROP-AUTH-001`):** Login, Registration, and Password Recovery use interactive 3D orbital scenes, Light/Dark modes, and `prefers-reduced-motion` accessibility while retaining all forms, CSRF checks, Redis throttling, email verification, and RBAC guards.

<details markdown="1">
<summary>Technical Reference: Auth & RBAC Code Locations, Limits & Security Settings</summary>

* **Identity & Backend (`accounts/`)**: `accounts/models.py` (`User`, `generate_unique_contributor_id()` using `secrets.randbelow(90000) + 10000`), `accounts/backends.py` (`ContributorOrEmailBackend`), `accounts/views.py` (`login_view`, `register_view`, `forgot_password_view`, `verify_email_confirm_view`, `verification_view`, `@require_POST logout_view`).
* **Workspace Guard (`workspaces/decorators.py`)**: `@workspace_member_required` attaches `request.workspace` and `request.membership`; non-members receive `403 Forbidden` with `WorkspaceAccessRequest` workflow; unassigned `/calendar/`, `/files/`, and `/meetings/` requests fail closed cleanly for Contributors.
* **Throttling Limits (`core/cache_utils.py`)**: Login (`5/900s`), Registration (`5/3600s`), Password Reset (`3/900s`), Verification (`5/900s`), Verification Resend (`3/900s`); falls back safely to `caches['local']` during Redis outages.
* **Orbit Templates & Assets**: `templates/accounts/_orbit_auth_scene.html`, `static/css/orbit_auth.css`, `static/js/orbit_auth.js`.

</details>
