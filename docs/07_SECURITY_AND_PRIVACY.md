# AetherSpace Security, Privacy & Compliance Architecture

This document audits the security controls, privacy safeguards, and vulnerability defenses implemented in AetherSpace.

---

## 1. Security Controls Verification Matrix

| Security Control | Implementation Mechanism | Verification Status | Source Reference |
|---|---|:---:|---|
| **Multi-Tenant Workspace Isolation** | Server-side `@workspace_member_required` decorator checks membership per slug on every request. | **Verified in Code** | `workspaces/decorators.py` |
| **CSRF Defense** | Django `CsrfViewMiddleware` enforces token on all `POST`/`PUT`/`DELETE` HTTP requests. | **Verified in Code** | `aetherspace/settings.py` |
| **Cross-Site Scripting (XSS)** | `bleach` and `markdown` sanitize chat and task descriptions; Django template auto-escaping enabled. | **Verified in Code** | `core/utils.py`, `tests/test_bad_tag_filter_and_xss_security.py` |
| **Open-Redirect Protection** | Redirect targets validated via `url_has_allowed_host_and_scheme` and `is_safe_external_url`. | **Verified in Code** | `tests/test_redirect_security.py`, `core/utils.py` |
| **SQL Injection Defense** | 100% Django ORM parameterized queries; raw SQL queries avoided. | **Verified in Code** | Project-wide ORM audit |
| **WebSocket Origin & Auth** | `AllowedHostsOriginValidator` wraps `AuthMiddlewareStack` on WebSocket ASGI routing; session cookie validated on handshake (`M3.2`). | **Owner Verified (Phase 1A)** | `aetherspace/asgi.py`, `meetings/consumers.py` |
| **WebSocket Channel & Message Authorization** | Consumers verify workspace and channel/DM membership on `connect()` (`4003`); `toggle_reaction` (`chat/services.py`), `ChatConsumer.handle_reaction`, and cursor-scoped `api_*_messages` enforce exact channel membership / DM participation, block deleted messages, preserve external DM participants, and reject cross-conversation targets (`CHAT-06`). | **Implemented — Owner Verification Pending (`CHAT-06`)** | `chat/consumers.py`, `chat/services.py`, `chat/views.py`, `meetings/consumers.py` |
| **File Upload & Version Validation** | Centralized `validate_uploaded_file` enforces 20 MB limit, dangerous extension & executable magic-byte blocking, strict XML SVG validation (`validate_svg_bytes`), filename sanitization, and workspace quotas on both initial and replacement version uploads, with server-side RBAC on version updates (`M2.4`). | **Owner Verified (Phase 1A)** | `files/services.py`, `files/forms.py`, `files/views.py`, `core/utils.py` |
| **Zero Binary in DB & Private Bucket** | All Files Hub, Tasks, Bugs, and Chat uploads/versions upload fail-closed to private bucket `aetherspace-private` (`20 MB` cap), served strictly via RBAC-checked signed URLs + CSP-sandboxed SVG proxy. Public logos/avatars remain in `'Aether Space 1'`. | **Owner Verified (`M3.1`)** | `files/services.py`, `core/supabase_storage.py`, `aetherspace/urls.py` |
| **Auth Throttling (`SEC-01`)** | Upstash Redis + local fallback enforces independent IP/account cooldowns (Login 5/15m, Register 5/1h, Reset 3/15m, Verify 5/15m, Resend 3/15m) with trusted proxy IP extraction. | **Implemented (`SEC-01`)** | `core/cache_utils.py`, `accounts/views.py`, `admin_panel/permissions.py` |
| **Docs Sanitization & Strict Mermaid** | Public & internal Markdown passes through Bleach (`DOCS_ALLOWED_TAGS`, `http`/`https`/`mailto` only) and client Mermaid uses `securityLevel: 'strict'`. | **Implemented (`ASP-PROP-DOC-001`)** | `core/docs_engine.py`, `templates/core/docs/_mermaid_scripts.html` |
| **Secret Management & Prod Config** | `load_dotenv(..., override=False)` preserves OS deployment env over `.env`; `DEBUG` defaults to `False`; explicit non-placeholder `DJANGO_SECRET_KEY`, non-wildcard `ALLOWED_HOSTS`/`CSRF_TRUSTED_ORIGINS`, and verified `DEFAULT_FROM_EMAIL` required (`settings.py`, `M1.1`, Phase 1B). | **Phase 1A Verified / Phase 1B Verification Pending** | `aetherspace/settings.py`, `.env.example`, `render.yaml` |
| **Zero Secret Logging** | `AuditLog` and `EmailDeliveryLog` services explicitly omit passwords, tokens, and raw keys. | **Verified in Code** | `admin_panel/models.py`, `notifications/models.py` |
| **SSL Proxy Configuration** | `SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')` for Render reverse proxy. | **Verified in Code** | `aetherspace/settings.py` (lines 293–307) |
| **Production Cookie Security** | `SESSION_COOKIE_SECURE = True`, `CSRF_COOKIE_SECURE = True`, `SECURE_BROWSER_XSS_FILTER = True`. | **Verified in Code** | `aetherspace/settings.py` |
| **Rate Limiting & Cache Outage Fallback** | Upstash Redis (`RedisCache`) handles atomic auth throttling; Redis outages fall back to per-process `caches['local']` without silently disabling login protection. | **Implemented — Prod Check Pending (`SEC-04`)** | `core/cache_utils.py`, `aetherspace/settings.py` |
| **Database Encryption at Rest** | AES-256 encryption at rest managed natively by Supabase Cloud. | **Requires Runtime Verification**| Supabase Managed Infrastructure |

---

## 2. Threat Modeling & Mitigation Analysis

### 2.1 Cross-Workspace Tenant Tampering (IDOR)
* **Threat**: A malicious user belonging to Workspace A modifies URL parameters (e.g. changing slug to `workspace-b` or task ID to `619347`) to read or manipulate another team's data.
* **Mitigation**:
  1. Every workspace route passes through `@workspace_member_required`.
  2. The decorator queries `WorkspaceMembership` matching `(workspace, request.user, status=ACTIVE)`.
  3. If no active membership exists and the user is not a platform superuser, Django terminates the pipeline with a `403 Forbidden` response.
  4. Task, bug, channel, and file lookups are always scoped: `workspace.tasks.get(task_code=...)`.

### 2.2 Malicious File Uploads & Quota Exhaustion
* **Threat**: Attacker uploads malicious `.exe` / `.sh` files or massive 500 MB files to exhaust cloud storage quotas.
* **Mitigation**:
  1. File size is checked before streaming to storage.
  2. Workspace active storage is computed and checked via centralized `validate_uploaded_file` (`files/services.py`) against workspace storage quotas, dangerous extensions, executable magic bytes, and strict SVG XML safety (`core.utils.validate_svg_bytes`) across both initial uploads and `file_version_upload`.
  3. File downloads proxy through authenticated views that verify workspace membership before issuing binary streams, while replacement version uploads require `can_user_edit_stored_file`.
  4. External links are validated to ensure only safe `http://` and `https://` schemes are rendered, preventing `javascript:` injection.

### 2.3 Real-Time WebSocket Channel Snooping
* **Threat**: An unauthorized user connects to `ws/chat/c/<channel_id>/` and attempts to eavesdrop on private messages.
* **Mitigation**:
  1. `AllowedHostsOriginValidator` verifies the WebSocket `Origin` against `ALLOWED_HOSTS` before `AuthMiddlewareStack` extracts `request.user` from the authenticated session.
  2. `ChatConsumer.connect()` queries `channel.has_member(user)`.
  3. If user is unauthorized, the socket immediately closes with code `4003` (Forbidden) prior to joining any Channels group.

### 2.4 Credentials & Service Role Isolation
* **Threat**: Supabase service-role secret keys or database passwords leaked into browser JavaScript bundles.
* **Mitigation**: All secret credentials remain server-side only; client templates receive only non-sensitive configuration needed for UI behavior.

<details markdown="1">
<summary>Technical Reference: Service Isolation Code, Regression Tests & Private Storage Enforcement</summary>

1. Supabase service secrets (`SUPABASE_SECRET_KEY`) are utilized **strictly** in Python backend services (`core/supabase_storage.py`).
2. Templates expose only public, non-sensitive tokens where required.
3. Automated test `tests/test_supabase_database_security_lockdown.py` asserts that client templates contain zero service credentials.

</details>

---

## 3. Privacy & Data Handling Practices

1. **Password Hashing**: Enforces Django's `PBKDF2PasswordHasher` with SHA-256 and salt (minimum 600,000 iterations).
2. **Soft Deletion & Audit Trail**: Messages set `is_deleted = True`; files set `is_trashed = True`. Permanent deletions are restricted to Workspace Administrators.
3. **Session Termination**: Changing passwords immediately invalidates existing session cookies, forcing re-authentication across all active devices.
4. **Chat Encryption & Storage Disclosure**: Chat messages (`Message.content`) are stored as readable text in PostgreSQL (no end-to-end encryption; no encryption migration is proposed).
5. **Private Storage Isolation (`M3.1` — Owner Verified & Closed) & `M1.5` Quota Governance (Verification Pending)**: Chat attachments and Files/Tasks/Bugs uploads/versions/attachments upload fail-closed to private Supabase bucket `aetherspace-private` (`public=False`, `20 MB` limit) via `store_private_workspace_file()` and `lock_workspace_for_quota()`, served strictly via RBAC-checked short-lived signed URLs (plus CSP-sandboxed SVG proxy), with direct `/media/chat/*` and `/media/workspaces/*` access blocked (`403`) even when `DEBUG=True` (`aetherspace/urls.py`). Transactional deletion outbox (`PendingStorageDeletion` with `files.0003` RLS + `files.0004` `size_bytes` applied: `relrowsecurity=True`, `pg_policies=[]`, `anon`/`authenticated`/`PUBLIC` grants `[]`) covers all four modules. Under `M1.5` (implemented, verification pending), `max_seats` and `storage_quota_mb` edits are restricted to Platform Admin (`admin_panel:update_workspace_quota`, locked & lower-bounded against live usage), `activate_workspace_membership()` enforces active seat capacity atomically across invitations/direct-add/access-requests, trashed files and unresolved outbox deletions count toward storage until physical cleanup, and `file_restore` enforces `POST` + uploader/manager RBAC.

---

## 4. PR #1 CodeQL Security Audit & Remediation Register (`49` Alerts: `#56`–`#104`)

Audited against branch `staging/meet-hub-test` (PR `#1`, baseline commit `055ade1`, CodeQL analyses `2437212790` Python and `2437214433` JavaScript/TypeScript). All 49 open alerts were evaluated against source code, remediated in three controlled priority phases (`CODEQL-PR1-AUDIT`, `84/84` focused security tests passing under `.venv_dj52` `:memory:` SQLite + `manage.py check` 0 issues + `pip check` 0 conflicts), and preserved without manual GitHub alert dismissal pending automated CodeQL PR re-scan upon authorized commit/push.

<details markdown="1">
<summary>Complete 49-Alert CodeQL Register (#56–#104)</summary>

| Alert(s) | Severity | Rule ID | Location (`055ade1`) | Audit Classification | Remediation / Documented Evidence |
|---|---|---|---|---|---|
| `#104` | High | `js/xss-through-dom` | `templates/tasks/sprint_planning.html:433` | Defense-in-depth | Removed duplicate inline `onchange` attribute; `changeSprint()` enforces `/^[a-zA-Z0-9-]+$/` + `encodeURIComponent`. |
| `#103` | High | `js/xss-through-dom` | `templates/core/docs/_mermaid_scripts.html:156` | Mitigated (`securityLevel: 'strict'`) + Hardened | Retained Mermaid `securityLevel: 'strict'` DOMPurify sanitization; added `sanitizeAndImportMermaidSvg()` (`DOMParser` `image/svg+xml` + recursive tag/attribute/`on*`/URI stripping + `replaceChildren`). |
| `#102`, `#99` | High / Med | `js/xss` & `js/client-side-unvalidated-url-redirection` | `templates/components/incoming_call_modal.html:784` | Defense-in-depth | Validated `data.room_url` against leading `/` (excluding `//`, `/\\`), same-origin `window.location.origin`, and `http:`/`https:` before assignment. |
| `#101` | High | `js/xss` | `static/js/aether_chat_stream.js:1014` | **Genuine Vulnerability** | Replaced template-string `.innerHTML` (`sender_name`) with `document.createElement('div')`, `.textContent`, and `replaceChildren`. |
| `#100` | High | `js/xss` | `static/js/aether_chat_stream.js:980` | Mitigated (`render_rich_text` Bleach) + Hardened | Added strict allowlist DOM sanitizer `sanitizeChatHtmlFragment()` matching `core/templatetags/rich_text.py` tags/attributes/protocols before `ssrBody.replaceChildren`. |
| `#98` | High | `py/polynomial-redos` | `core/utils.py:394` | **Genuine Vulnerability** | Replaced `^<\?xml\s+[^?]*\?>\s*` regex with deterministic $O(N)$ `find('?>')` string slicing in `validate_svg_bytes()`. |
| `#97`, `#96`, `#95`, `#94` | High (x4) | `py/polynomial-redos` | `core/docs_engine.py:448, 363, 163, 162` | Defense-in-depth (repo-owned `.md` only) | Replaced `_HEADING_RE`, `<details>` lookahead regex, and `_strip_markdown_noise` image/link regexes with deterministic $O(N)$ scanners (`_extract_first_h1_heading`, `_inject_details_markdown_attr`, `_strip_markdown_links_and_images`). |
| `#93`, `#90` | High (x2) | `py/incomplete-url-substring-sanitization` | `workspaces/views.py:2545`, `workspaces/models.py:262` | **Genuine Vulnerability** | Replaced `'github.com' in ...` with parsed `urlparse().hostname` + centralized `core.utils.is_domain_match(..., ('github.com',))`. |
| `#92`, `#91` | High (x2) | `py/incomplete-url-substring-sanitization` | `aetherspace/settings.py:361` | False Positive (env validation) + Hardened | Replaced substring checks on `DEFAULT_FROM_EMAIL` with `email.utils.parseaddr` exact domain validation against `{'example.com', 'example.org'}`. |
| `#89` | Medium | `py/url-redirection` | `meetings/views.py:449` | Defense-in-depth (local query interpolation) | Encoded `?code=` via `urllib.parse.urlencode` and routed through `core.utils.safe_redirect()`. |
| `#88`, `#87` | Medium (x2) | `py/url-redirection` | `admin_panel/views.py:1374, 1344` | False Positive (`url_has_allowed_host_and_scheme`) + Refactored | Replaced conditional `next_url` redirect with direct centralized `core.utils.safe_redirect()`. |
| `#86` | Medium | `py/url-redirection` | `bugs/views.py:672` | **Genuine Vulnerability** | Replaced `if next_url and next_url.startswith('/')` (`//evil.com` bypass) with centralized `core.utils.safe_redirect()`. |
| `#85` | High | `py/xml-bomb` | `core/utils.py:400` | Mitigated (`<!DOCTYPE`/`<!ENTITY` check) + Hardened | Migrated SVG XML parsing from stdlib `xml.etree.ElementTree` to `defusedxml.ElementTree` (added `defusedxml>=0.7.1` in `requirements.txt`), catching `DefusedXmlException`. |
| `#84`, `#83`, `#82`, `#81` | High (x4) | `py/path-injection` | `core/docs_engine.py:625, 482, 433, 275` | Mitigated (`_is_safe_subpath` + traversal guards) + Hardened | Replaced direct filesystem joins/`.is_file()` probes on user path strings with lookup against `_get_internal_doc_path_map()` pre-enumerated safely from `INTERNAL_DOCS_DIR`. |
| `#71`, `#69`, `#67`, `#65` (`L1630, 1612, 1592, 1574`) | Medium (x4) | `py/stack-trace-exposure` | `meetings/views.py:1630, 1612, 1592, 1574` | **Genuine Vulnerability** | Logged broad `except Exception` server-side via `logger.exception` and returned static generic `500` JSON messages instead of `str(e)`. |
| `#80`–`#72`, `#70`, `#68`, `#66`, `#64`–`#58` | Medium (x19) | `py/stack-trace-exposure` | `chat/views.py` (`232, 237, 363, 368, 1035, 1038, 1056, 1059, 1107`), `meetings/views.py` (`358, 364, 1570, 1572, 1590, 1610, 1628`), `tasks/views.py` (`2322, 2324`), `calendars/views.py` (`778`) | False Positive (curated domain exceptions) | Handlers catch explicit domain exceptions (`PermissionDenied`, `PermissionError`, `ValidationError`, `ValueError` validation messages) only; unhandled `Exception` in `chat`/`tasks`/middleware returns generic errors. Documented rather than stripping user-facing `400`/`403`/`409` validation messages or dismissing alerts manually. |
| `#57`, `#56` | High (x2) | `py/reflective-xss` | `meetings/views.py:1066`, `calendars/views.py:470` | **Genuine Sink (low blast radius)** | Replaced raw `HttpResponseForbidden(denial_reason)` with `raise PermissionDenied(denial_reason)` so `AetherSpaceGlobalErrorMiddleware` renders auto-escaped `403.html` without double-escaping. |

</details>
