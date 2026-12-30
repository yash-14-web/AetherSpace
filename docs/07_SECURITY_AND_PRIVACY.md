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
| `#103` | High | `js/xss-through-dom` | `templates/core/docs/_mermaid_scripts.html:156` (rescan `#105` at `:145`) | Mitigated (`securityLevel: 'strict'`) + Hardened (DOMPurify `3.5.1`) | Initially replaced `.innerHTML` with `DOMParser`; rescan (`25199cd` `#105`) flagged `DOMParser`. Replaced `DOMParser` completely with vendored `DOMPurify 3.5.1` (`static/js/vendor/purify.min.js`) using `{ USE_PROFILES: { svg: true, svgFilters: true }, ADD_TAGS: ['style'], FORBID_TAGS: ['foreignobject', 'script', 'iframe', 'object', 'embed', 'meta', 'base', 'link', 'applet', 'animate', 'set'], RETURN_DOM: true }`, safe `<style>` / internal `#fragment` URI checks, `document.importNode`, and fail-closed `Diagram fallback` text output. |
| `#102`, `#99` | High / Med | `js/xss` & `js/client-side-unvalidated-url-redirection` | `templates/components/incoming_call_modal.html:784` | Defense-in-depth | Validated `data.room_url` against leading `/` (excluding `//`, `/\\`), same-origin `window.location.origin`, and `http:`/`https:` before assignment. |
| `#101` | High | `js/xss` | `static/js/aether_chat_stream.js:1014` | **Genuine Vulnerability** | Replaced template-string `.innerHTML` (`sender_name`) with `document.createElement('div')`, `.textContent`, and `replaceChildren`. |
| `#100` | High | `js/xss` | `static/js/aether_chat_stream.js:980` (rescan `#106` at `:59`) | Mitigated (`render_rich_text` Bleach) + Hardened (DOMPurify `3.5.1`) | Initially replaced `ssrBody.innerHTML` with `DOMParser`; rescan (`25199cd` `#106`) flagged `DOMParser`. Replaced `DOMParser` completely with vendored `DOMPurify 3.5.1` (`static/js/vendor/purify.min.js` loaded in `templates/chat/base_chat.html`) using `{ ALLOWED_TAGS, ALLOWED_ATTR, RETURN_DOM_FRAGMENT: true }`, strict `hardenSanitizedChatFragment()` rejecting `//`/`/\`, enforcing `rel="noopener noreferrer"` on `target="_blank"`, restricting `data-*` to hover attrs on `<span>`, checkbox-only `disabled` inputs, and fail-closed plain-text `Text` node fallback. |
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
| `#80`–`#72`, `#70`, `#68`, `#66`, `#64`–`#58` (rescan `#107`–`#110` at `meetings/views.py:1577, 1596, 1617, 1636`) | Medium (x19) | `py/stack-trace-exposure` | See **PR #1 Rescan Section 4.1** below (`chat/views.py`, `meetings/views.py`, `tasks/views.py`, `calendars/views.py`) | Option A — Verified Curated Domain Exceptions | All 19 alerts catch explicit domain/validation exceptions only; unhandled `Exception` handlers return static `500` error strings (`meetings/views.py` `500` leaks `#65, #67, #69, #71` already resolved on `25199cd`). Individual per-alert verification recorded below without stripping API validation feedback or manually dismissing alerts. |
| `#57`, `#56` | High (x2) | `py/reflective-xss` | `meetings/views.py:1066`, `calendars/views.py:470` | **Genuine Sink (low blast radius)** | Replaced raw `HttpResponseForbidden(denial_reason)` with `raise PermissionDenied(denial_reason)` so `AetherSpaceGlobalErrorMiddleware` renders auto-escaped `403.html` without double-escaping. |

</details>

### 4.1 PR #1 Commit `25199cd` CodeQL Rescan Follow-Up (`21` Remaining Alerts -> `2` High Remediated + `19` Medium Option A Verified)

After commit `25199cd` reduced open PR `#1` CodeQL alerts from `49` (`21` High / `28` Medium) to **`21` (`2` High / `19` Medium)** (analyses `2441785783` JS/TS, `2441786396` Python). Vendored `DOMPurify 3.5.1` was verified byte-for-byte against official npm/CDN release artifacts (`purify.min.js` SHA-256 `A13BE6D8A4A810F42894A3112B219D642E403146100AFEE22D923A0AE9476D64`, `DOMPURIFY_LICENSE.txt` SHA-256 `CFC7749B96F63BD31C3C42B5C471BF756814053E847C10F3EB003417BC523D30`):

1. **JS DOM XSS & SVG XSS Sinks Eliminated (`#106` & `#105` — DOMPurify `3.5.1`)**:
   - **Alert `#106` (`static/js/aether_chat_stream.js:59`, `js/xss`)**: Removed `new DOMParser().parseFromString(...)` and the custom recursive HTML walker; vendored `DOMPurify 3.5.1` (`static/js/vendor/purify.min.js` + `DOMPURIFY_LICENSE.txt`, loaded in `templates/chat/base_chat.html`) and updated `sanitizeChatHtmlFragment(rawHtml, plainFallback)` to call `window.DOMPurify.sanitize(..., { ALLOWED_TAGS, ALLOWED_ATTR, RETURN_DOM_FRAGMENT: true })` plus `hardenSanitizedChatFragment()` (rejecting `//` and `/\` URLs, enforcing `rel="noopener noreferrer"` on `target="_blank"`, restricting `data-*` hover attributes to `<span>`, requiring disabled `checkbox` inputs) and failing closed to `document.createTextNode(plainFallback)` if DOMPurify is absent.
   - **Alert `#105` (`templates/core/docs/_mermaid_scripts.html:145`, `js/xss-through-dom`)**: Removed `new DOMParser().parseFromString(..., 'image/svg+xml')` and manual `cleanTree()`; loaded `purify.min.js` cleanly via `{% static 'js/vendor/purify.min.js' %}` and updated `sanitizeAndImportMermaidSvg()` to call `window.DOMPurify.sanitize(..., { USE_PROFILES: { svg: true, svgFilters: true }, ADD_TAGS: ['style'], FORBID_TAGS: ['foreignobject', 'script', 'iframe', 'object', 'embed', 'meta', 'base', 'link', 'applet', 'animate', 'set'], RETURN_DOM: true })` with safe `<style>` / `#fragment`-only link verification, `document.importNode`, and fail-closed `Diagram fallback` rendering.

<details markdown="1">
<summary>Individual Evidence Register for All 19 Option A Medium py/stack-trace-exposure Alerts (Commit 25199cd)</summary>

| Alert ID | Location (`25199cd`) | Exception Caught & Response | Verified Origin & Non-Leakage Evidence |
|---|---|---|---|
| `#110` | `meetings/views.py:1636` | `except PermissionError as e` -> `403` JSON `{'success': False, 'error': str(e)}` | Shifted from `L1628` (`#64`); `meetings.services.cancel_call_session()` raises curated permission strings (`"You do not have permission to cancel this call."` / membership denial). Broad `except Exception` at `L1638` logs via `logger.exception` and returns static `500` JSON. |
| `#109` | `meetings/views.py:1617` | `except PermissionError as e` -> `403` JSON `{'success': False, 'error': str(e)}` | Shifted from `L1610` (`#66`); `meetings.services.decline_call_session()` raises curated strings (`"You do not have permission to decline this call."` / membership denial). Broad `except Exception` at `L1619` returns static `500` JSON. |
| `#108` | `meetings/views.py:1596` | `except PermissionError as e` -> `403` JSON `{'success': False, 'error': str(e)}` | Shifted from `L1590` (`#68`); `meetings.services.accept_call_session()` raises curated restriction/recipient-permission strings. Broad `except Exception` at `L1598` returns static `500` JSON. |
| `#107` | `meetings/views.py:1577` | `except PermissionError as e` -> `403` JSON `{'success': False, 'error': str(e)}` | Shifted from `L1572` (`#70`); `meetings.services.initiate_call_session()` raises curated strings including opaque `"Recipient is unavailable for calls."` (never leaking restriction reasons). Broad `except Exception` at `L1579` returns static `500` JSON. |
| `#80` | `chat/views.py:1107` | `except PermissionDenied as e` -> `403` JSON `{'status': 'error', 'message': str(e)}` | `api_ack_receipts` (`POST`); `chat.services.record_message_receipts()` raises fixed workspace/conversation access strings (`"Access denied."` / membership denial). |
| `#79` | `chat/views.py:1059` | `except ValidationError as e` -> `400` JSON `{'status': 'error', 'message': err_msg}` | `api_delete_message` (`POST`); `chat.services.delete_message_for_everyone()` raises fixed validation strings (e.g., already-deleted message guard). |
| `#78` | `chat/views.py:1056` | `except PermissionDenied as e` -> `403` JSON `{'status': 'error', 'message': str(e)}` | `api_delete_message` (`POST`); raises fixed sender-only / workspace authorization string. |
| `#77` | `chat/views.py:1038` | `except ValidationError as e` -> `400` JSON `{'status': 'error', 'message': err_msg}` | `api_edit_message` (`POST`); `chat.services.edit_message()` raises fixed content-length, edit-window, or deleted-message validation messages. |
| `#76` | `chat/views.py:1035` | `except PermissionDenied as e` -> `403` JSON `{'status': 'error', 'message': str(e)}` | `api_edit_message` (`POST`); raises fixed sender-only / workspace authorization string. |
| `#75` | `chat/views.py:368` | `except ValidationError as e` -> `400` JSON `{'status': 'error', 'message': err_msg}` | `direct_message` DM send; `chat/services.py:134, 141` raises static validator messages from `files.services.validate_uploaded_file()` or workspace storage-quota string. Broad `except Exception` (`L370`) returns static `500` JSON. |
| `#74` | `chat/views.py:363` | `except PermissionDenied as e` -> `403` JSON `{'status': 'error', 'message': err_msg}` | `direct_message` DM send; raises fixed DM/workspace permission denial string. Broad `except Exception` (`L370`) returns static `500` JSON. |
| `#73` | `chat/views.py:237` | `except ValidationError as e` -> `400` JSON `{'status': 'error', 'message': err_msg}` | `channel_view` message send; `chat/services.py:134, 141` raises static file validator / quota validation message. Broad `except Exception` (`L239`) returns static `500` JSON. |
| `#72` | `chat/views.py:232` | `except PermissionDenied as e` -> `403` JSON `{'status': 'error', 'message': err_msg}` | `channel_view` message send; raises fixed channel/workspace permission denial string. Broad `except Exception` (`L239`) returns static `500` JSON. |
| `#63` | `meetings/views.py:1575` | `except ValidationError as e` -> `409` JSON `{'success': False, 'error': err_msg}` | `initiate_call_api`; raises curated concurrent-call conflict / invalid recipient validation message (`409`). Broad `except Exception` (`L1579`) returns static `500` JSON. |
| `#62` | `meetings/views.py:364` | `except PermissionError as e` -> `403` JSON `{'success': False, 'error': err_msg}` | `meeting_start_chat_call`; `meetings.services.create_chat_call()` raises curated restriction/membership/unavailable strings without raw stack or DB details. |
| `#61` | `meetings/views.py:370` | `except ValidationError as e` -> `409` JSON `{'success': False, 'error': err_msg}` | `meeting_start_chat_call`; raises curated concurrent-call conflict validation message (`409`). |
| `#60` | `tasks/views.py:2324` | `except (ValidationError, ValueError)` -> `HttpResponseBadRequest(user_msg)` | Non-AJAX `task_status_update_view`; `ValueError` strictly gated to `"Invalid status" in str(e)` else `"Invalid task status."`; `tasks.services.change_task_status()` raises only `"Invalid status '{new_status}'"`. Unhandled `Exception` (`L2325`) logs and redirects with generic flash message. |
| `#59` | `tasks/views.py:2322` | `except (ValidationError, ValueError)` -> `400` JSON `{'success': False, 'message': user_msg}` | AJAX `task_status_update_view`; same bounded `ValidationError` / `"Invalid status"` guard and generic `500` fallback (`L2329`). |
| `#58` | `calendars/views.py:778` | `except PermissionDenied as exc` -> `HttpResponseForbidden(str(exc))` | `event_edit_view`; `calendars/services.py:1007` raises static domain string `"You do not have permission to modify the linked meeting."`. Preserved unchanged to maintain existing HTTP 403 validation contract. |

</details>

### 4.2 PR #2 CodeQL Alert `#111` Remediation (`staging/meet-hub-test` — Option C Inert `<template>` + Validation)

- **Finding:** CodeQL JS analysis on PR `#2` (commit `8120c5e`) raised high-severity alert **`#111`** (`js/xss-through-dom`, `static/js/landing.js:1263`) because `ensureVideoSourceLoaded()` read `demoVideo.getAttribute("data-demo-src")` (`DOM text`) and passed it directly into `demoVideo.setAttribute("src", src)`.
- **Remediation (Option C — Owner Approved `19 Dec 2026`):**
  1. Strengthened centralized `_is_safe_demo_media_url()` in `core/views.py` using `urllib.parse.urlsplit()` to reject backslashes, control characters, whitespace, quotes/angle brackets (`<`, `>`, `"`, `'`, `` ` ``), protocol-relative prefixes (`//`, `/\`), non-`http`/`https` schemes (`javascript:`, `data:`), and malformed URLs missing hosts while preserving safe `http://`, `https://`, and local `/...` relative paths.
  2. Replaced `data-demo-src` on `<video id="product-demo-video">` in `templates/core/landing.html` with a server-rendered, inert `<template id="product-demo-source-template">` containing Django auto-escaped `<source src="{{ product_demo_video_url }}" type="video/mp4">`.
  3. Updated `static/js/landing.js` (`ensureVideoSourceLoaded()`) to clone the existing `<source>` node via `demoSourceTemplate.content.cloneNode(true)` and attach it once with `demoVideo.appendChild(sourceEl)` (`demoSourceAttached || demoVideo.querySelector("source")` deduplication guard), completely eliminating the `getAttribute` -> `setAttribute("src", ...)` flow without adding inline JS globals, CSP exceptions, or external libraries.
- **Verification:** `node --check static/js/landing.js`, `python -W default -B manage.py check` (`0` issues), `23/23` `CoreViewsTest` + `test_batch10_codeql_security` tests (`:memory:` SQLite), and headless Playwright verification confirming `0` pre-modal `/demo/video/` requests, `1` post-open `/demo/video/` request, and `1` `<source>` child after 3 open/close cycles (`0` console errors). Alert `#111` left open for automated GitHub CodeQL PR `#2` rescan (`0` alerts manually dismissed).

### 4.3 Pre-Release Blocker Hardening (`BLK-01`, `BLK-03` & Dependabot `#10` — `23 Dec 2026`)

- **`BLK-01` (WhiteNoise Strict Manifest Integrity):** Removed dangling `//# sourceMappingURL=purify.min.js.map` trailer from vendored `static/js/vendor/purify.min.js` without disabling `CompressedManifestStaticFilesStorage` strict validation. Isolated `DEBUG=False` `collectstatic --noinput` passes cleanly (`purify.min.<hash>.js`, `Ready_State.<hash>.mp3`).
- **`BLK-03` (Mermaid SVG Sanitization — Zero `DOMParser` & Zero Template `innerHTML`):** Replaced `convertForeignObjectLabelsToSvgText` (`new DOMParser()`) in `templates/core/docs/_mermaid_scripts.html` with `replaceSanitizedForeignObjectsWithSvgText(svgRoot, isDark)`, which runs directly on the `DOMPurify.sanitize(svgCode, { USE_PROFILES: { svg: true, svgFilters: true }, RETURN_DOM: true })` output DOM, converts every `<foreignObject>` label into native SVG `<text>` / `<tspan>` with Light & Dark theme contrast, and returns `null` if any `<foreignObject>` survives. Also replaced static toolbar `card.innerHTML` with `document.createElement` DOM construction, restoring zero-`innerHTML` compliance across all Django templates.
- **Dependabot `#10` (`CVE-2026-144684`, `postcss-selector-parser` `<7.1.8`):** Added targeted `"overrides": { "postcss-selector-parser": ">=7.1.8" }` in `package.json` and refreshed `package-lock.json` (`7.1.6 -> 7.2.1`) with zero unrelated dependency upgrades.

### 4.4 Legacy `.innerHTML` Sink Elimination (`BLK-03` follow-up — 23 Dec 2026)

All six remaining `.innerHTML =` assignments in templates were replaced; the repo-wide scan `test_zero_inner_html_assignments_in_all_templates` is unchanged and now passes (`0` matches). The read-only `editor.innerHTML` in `timesheet.html:syncFromEditor` is not an assignment.

| Location | Purpose / data source | Replacement |
|---|---|---|
| `meetings/meeting_room.html` (retry Jitsi) | Clear container (static `''`) | `container.replaceChildren()` |
| `tasks/kanban_board.html` (`updateCardMenuForms`) | "Move To" menu built from a fixed status list, CSRF token and current path | `document.createElement` for header/forms/inputs/buttons; `textContent` labels; `replaceChildren(...nodes)` |
| `tasks/task_detail.html` (`refreshComments`) x2 | Same-origin, server-rendered (already sanitized) comment thread / counts fragments fetched and parsed in an inert document | `replaceChildren(...importNode(child, true))` then `Alpine.initTree` |
| `timetracking/timesheet.html` clear editor | Static `''` | `editor.replaceChildren()` |
| `timetracking/timesheet.html` edit modal | Stored entry description (user-authored rich text) | Vendored DOMPurify (`js/vendor/purify.min.js`, `RETURN_DOM_FRAGMENT`) then `replaceChildren`; `textContent` fallback if DOMPurify is absent |

Test review: no genuine defect was masked by the earlier test updates. Several loosened assertions were re-strengthened. The hover-card "+N more" expander markup is no longer rendered by the protected `universal_hover_card.html` (residual `expandedWorkspaces` JS state only); recorded for owner review.

### CodeQL Alerts `#112` & `#113` Remediation (`24 Dec 2026`, `py/stack-trace-exposure`)
- **`timetracking/views.py:api_timer_start`:** Replaced exception-derived `ValidationError` (`#112`) and `PermissionDenied` (`#113`) JSON response messages with fixed, safe user-facing strings (`'Selected work item was not found.'` with HTTP `404`; `'You do not have permission to track time on this work item.'` with HTTP `403`). Preserves RBAC, validate-before-mutate timer switching, and existing API response shape without exposing internal exception details.

### Render Production Configuration Audit (`PROD-CFG-01`, `25 Dec 2026`)
- **`render.yaml` & `.env.example`:** All secrets (`DATABASE_URL`, `DJANGO_SECRET_KEY`, `SUPABASE_SECRET_KEY`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `REDIS_URL`, `JAAS_APP_ID`, `JAAS_API_KEY_ID`, `JAAS_PRIVATE_KEY`) remain `sync: false` / `generateValue: true` with zero committed credentials. Uses `runtime: python`, `autoDeployTrigger: checksPass`, `branch: main`, `SUPABASE_STORAGE_READY=True`, `EMAIL_PORT=2525` + `EMAIL_USE_TLS=True` + `EMAIL_USE_SSL=False` (Render Free blocks outbound port `587`), and 8x8 JaaS media config (`JITSI_DOMAIN=8x8.vc`). Fresh encrypted pre-deployment DB backup stored outside Git at `20261225T062214Z` (`plaintext_deleted=True`). Note: local `.env` `SITE_URL` uses a temporary devtunnel and must be set to exact HTTPS production domain on Render; `DATABASE_URL` should use Supabase Session Pooler hostname with `?sslmode=require`.

---

## 5. `PROD-CHAT-SEC-01` Focused Security Remediation (`29 Dec 2026`)

Focused remediation addressing the Google Search Console phishing/deceptive-pages audit on branch `staging/production-improvements` (base `f27187f`, PR #9 merged). **Status:** 🔵 **IMPLEMENTED** — awaiting owner PR review, merge, deployment, and Google Search Console reassessment (email scheduler untouched; `19` open medium CodeQL `py/stack-trace-exposure` alerts kept as a separate batch).

| Item | Change | Verification |
|---|---|---|
| **F1 — Login `next` validation & encoding** | Validated `raw_next` on both `GET` and `POST` in `accounts/views.py:login_view()` via centralized `core.utils.safe_redirect_target()` with a null-byte (`\x00`) sentinel so missing/rejected `next` cleanly yields `''` (preserving `workspaces:dashboard` fallback instead of falling back to `'/'`); encoded `next_url` with `|urlencode` in `templates/accounts/login.html` (`?next={{ next_url|urlencode }}`). | Covered by `ProdChatSec01RemediationTests` (`GET`/`POST` external/protocol-relative/`javascript:` rejection + safe internal URL encoding + authenticated POST redirect). |
| **F2 — Security response headers** | Added `core.middleware.SecurityHeadersMiddleware` in `aetherspace/settings.py` (right after `XFrameOptionsMiddleware`). Emits `Permissions-Policy` preserving `camera`, `microphone`, `display-capture`, `fullscreen`, and `autoplay` for `self`, `https://meet.jit.si`, `https://8x8.vc`, and dynamic `JITSI_DOMAIN` while denying `geolocation`, `payment`, `usb`, and `browsing-topics`. Emits **`Content-Security-Policy-Report-Only`** (Report-Only first; **not** enforcing yet) allowing `'self'`, `'unsafe-inline'`, `'unsafe-eval'` (Alpine.js), `https://cdn.jsdelivr.net`, Google Fonts, `ws:`/`wss:`, Supabase (`https://*.supabase.co` + dynamic `SUPABASE_URL`), and Jitsi/JaaS (`https://meet.jit.si`, `https://8x8.vc`, `https://*.8x8.vc`), with `frame-ancestors 'none'`, `base-uri 'self'`, `form-action 'self'`, and `object-src 'none'`. | Verified headers on `/` and custom `JITSI_DOMAIN` / `SUPABASE_URL` via `override_settings`; confirmed `Content-Security-Policy` is **not** set. |
| **H1 — Verified SHA-384 SRI** | Added TLS-verified SHA-384 `integrity` + `crossorigin="anonymous"` to Alpine.js `3.14.8` in `templates/base.html` (`sha384-X9kJyAubVxnP0hcA+AMMs21U445qsnqhnUF8EBlEpP3a42Kh/JwWjlv2ZcvGfphb`, single approved line) and Three.js `0.147.0` in `templates/core/landing.html` (`sha384-vV17nr/rMaJqmeZkFUzXLpHdQ+ME5QHKdydaqqN+3Ga39RJlNrTatJxHwGV4ml2C`). | Verified rendered HTML on `/` and `/auth/login/`. |
| **H2 — `X-Robots-Tag` without `robots.txt` blocking** | `SecurityHeadersMiddleware` sends `X-Robots-Tag: noindex, nofollow` on `/auth/*`, `/accounts/*`, and error status codes (`400`, `401`, `403`, `404`, `408`, `429`, `500`, `503`). Deliberately leaves `/robots.txt` without `Disallow: /auth/` or `Disallow: /accounts/` so Googlebot can crawl and honor the `noindex` directive. | Verified auth routes + `404` carry `noindex, nofollow`; `/` does not; `/robots.txt` does not block `/auth/`. |
| **H3 — Simulated verification link removal** | Removed `"Simulated Verification Link (Local Dev)"` block from `templates/accounts/verification.html` and stopped writing/passing `last_verify_url` / `verify_url` in `accounts/views.py` even when `DEBUG=True` (parity with `PRE-EML-01` password-reset cleanup). | Updated `accounts/tests.py` + `ProdChatSec01RemediationTests` (`DEBUG=True` and `DEBUG=False`). |
| **H4 — `/media/` route dependency audit** | **Audit only — route NOT restricted.** Confirmed active `/media/` dependencies: `accounts/services.py` (avatar/banner local fallback), `workspaces/services.py` (logo local fallback), `chat/services.py` (channel avatar local fallback), and `workspaces/views.py:2465` (`evidence_file` saved directly via `default_storage.save()`). `/media/chat/` and `/media/workspaces/` already return `403`. | 🟣 **DEFERRED:** Migrate `evidence_file` to `aetherspace-private` and confirm zero fallback usage before restricting `aetherspace/urls.py` `/media/` `serve` route (and note `/media/evidence/` is not yet blocked like `/media/chat/` & `/media/workspaces/`). |
| **Separate batch (untouched)** | `19` open `medium` CodeQL `py/stack-trace-exposure` alerts (`calendars/views.py`, `tasks/views.py`, `meetings/views.py`, `chat/views.py`) remain tracked separately as Option A domain exceptions. | 🟣 **DEFERRED:** Separate batch. |

- **Verification Summary (`29 Dec 2026`):** `tests.test_prod_chat_sec_01` + `tests.test_redirect_security` + `accounts`: **`77/77` OK (`104.696s`)**; `core.tests`: **`37/37` OK** (run in prior batch; untouched by the `accounts/views.py` fix); `manage.py check --deploy` (`DJANGO_DEBUG=False`): **`0` issues**; `manage.py makemigrations --check --dry-run`: **`No changes detected`**.

---

## 6. Final `PROD-CHAT-SEC-01` Remediation — Access Request Fix & `H4` Evidence Upload Security (`29 Dec 2026`)

Merged via **[PR #11](https://github.com/yash-14-web/AetherSpace/pull/11)** (final head **`f223a86`**, merge commit **`9abbb61`**) on top of PR #10 (`35c2fd5`). **Code & Production Status:** 🟢 **MERGED & DEPLOYED** (`4/4` CI green, Codex `0` findings after resolving P1 media-normalization bypass in `618d6ca` & CodeQL static strings in `f223a86`). **External Review Status:** 🟡 **IN PROGRESS** — Google Search Console sitemap submitted **29 Dec 2026** (`23` discovered pages, indexing count unverified) and security reassessment submitted by the Project Owner (not cleared). No database migrations, no production storage deletions, no email scheduler modifications.

| Item | Root Cause & Remediation |
|---|---|
| **P1 — Access Request Modal `404` (`POST /admin-panel/[object%20HTMLSelectElement]`)** | In `templates/components/request_access_modal.html`, `<select name="action">` shadowed the native `HTMLFormElement.action` property, so `fetch(formEl.action, ...)` coerced the `<select>` element to `"[object HTMLSelectElement]"`. Replaced with `formEl.getAttribute('action')` (with empty-URL fail-closed guard) pointing to `{% url 'workspaces:submit_access_request' %}`. Audited all other `form.action` / `name="action"` usages across `templates/` and `static/js/` — no other collision exists. |
| **P1 — `H4` Evidence Upload Security (Zero-Migration)** | Added centralized `validate_access_request_evidence()`, `parse_access_request_evidence_ref()`, `store_access_request_evidence()`, and `cleanup_orphaned_access_request_evidence()` in `files/services.py`: enforces `<= 5 MB`, raster image allowlist **`png`/`jpg`/`jpeg`/`webp`/`gif` only** (blocks PDF, HTML, JS, SVG, XML, executables on new uploads), MIME consistency, magic-byte signatures, active-markup/`%PDF-` prefix rejection, and Pillow `.verify()`. Uploads fail-closed to `aetherspace-private` (`evidence/<user_id>/<uuid32>.<ext>`, `allow_local_fallback=False`, `upsert=False`, stored with `private:` prefix in existing `evidence_file` column). Storage outages return HTTP `503` truthfully without creating requests or dropping attachments. `SupabaseStorageService.delete_file()` supports `require_cloud_confirmation=True` (default `False` preserving legacy callers), so unconfigured/unavailable cloud storage returns `False` instead of false-positive `True`. Post-upload DB failures and **ambiguous upload failures** (network timeout / HTTP `5xx` / `408`) trigger `cleanup_orphaned_access_request_evidence()` **outside** the rolled-back transaction (with `PendingStorageDeletion` outbox fallback); `process_pending_storage_deletions()` / `_attempt_outbox_entry_cleanup()` enforce `require_cloud_confirmation` on `aetherspace-private` and `is_storage_object_referenced()` / `_lock_outbox_object_scope()` protect active `GlobalAccessRequest.evidence_file` refs. |
| **P1 — `H4` Authorized Evidence Retrieval & Normalized `/media/` Private-Prefix Block** | Added `workspaces:access_request_evidence` (`/workspaces/access-request/<uuid:request_id>/evidence/`) permitting **only** active Platform Admins (or superusers) and the requester (`401` AJAX / login redirect for anon, `403` for workspace-only admins and unrelated users). Private objects return short-lived `60s` signed URLs (`Cache-Control: no-store, private`, `X-Content-Type-Options: nosniff`); signing failures return `503`. Legacy bare `evidence/<filename>` paths remain readable strictly via this endpoint with forced `Content-Disposition: attachment`, `nosniff`, `LEGACY_EVIDENCE_SAFE_MIMES`, and `application/octet-stream` for non-allowlisted extensions. Blocked direct `/media/evidence/` **and** normalized path-bypass attempts (`/media//evidence/`, dot-segments, backslashes, single/double percent-encoded separators across `chat`, `workspaces`, `evidence`) via `_serve_public_media()` in `aetherspace/urls.py` (`403` even when `DEBUG=True`, static error string). Also replaced forwarded `ValidationError.messages` in `workspaces/views.py` with a fixed static error message (`f223a86`). Updated Admin Access Request Dossier (`admin_panel/views.py`, `workspace_requests.html`) to expose only the authorized endpoint URL and sanitized basename (never raw `private:` object paths). |
| **Related Upload Audit — Channel Avatar SVG Hardening** | Replaced naive `'<script' in svg_text.lower()` check in `chat/services.py:process_and_save_channel_avatar()` with centralized `core.utils.validate_svg_bytes()` (blocking `<svg onload=...>`, DTD/XXE, foreign elements, and event handlers). |
| **Separately Reported Pre-Existing Finding (Untouched)** | In `chat/services.py:1114`, when Supabase Storage is configured, `public_url` is computed for uploaded channel avatars but never assigned to `channel.avatar`. Reported without changing unrelated avatar URL behavior. Also, public/branding local fallbacks (`accounts/services.py` avatars/banners, `workspaces/services.py` logos, `chat/services.py` channel avatars) remain preserved on `/media/` intentionally. |

- **Owner Local & Production Verification (`29 Dec 2026` — PR #11 `9abbb61`):**
  - Local manual QA **`7/7` PASS:** Access Request submission, valid image upload, authorized admin download, direct `/media/evidence/` `403`, unauthorized contributor `403`, anonymous `302` to login, expired Supabase signed URL `400 InvalidJWT` (`exp` claim timestamp check failed).
  - Production verification **PASS:** Direct `/media/evidence/` path and repeated-slash bypass (`/media//evidence/`) returned **`403`**; evidence upload/download PASS; duplicate request rejection PASS.
  - External Google Search Console: sitemap submitted **29 Dec 2026** (`23` discovered pages, indexing count unverified); security reassessment submitted — **🟡 IN PROGRESS (not cleared)**.
- **Automated Verification (`29 Dec 2026`):**
  - Final targeted corrections batch (`tests.test_access_request_and_h4_security`, `admin_panel.tests.AdminAlertsIntegrationsAndAccessRequestTests`, `admin_panel.tests.AdminPhaseBRemediationTests`, `files.tests`): **`54/54` OK (`116.688s`)**
  - Media normalization & static-string fixes (`618d6ca`, `f223a86`): `20/20` bypass assertions `403` + `/media/avatars/ok.png` `200` (`2/2` OK); `4/4` GitHub CodeQL CI green; Codex `0` findings.
  - Prior PR #11 suites: `workspaces.tests` + `H4` (`55/55` OK), `AdminWorkspaceAndRequestsTests` + `test_adm_sec_01` (`22/22` OK), `tests.test_stack_trace_exposure_security` + `tests.test_redirect_security` + `notifications.test_digest` (`74/74` OK)
  - Node DOM shadowing check: `shadowed: [object HTMLSelectElement]` / `safe: /workspaces/access-request/submit/`
  - `manage.py check --deploy` (`DJANGO_DEBUG=False`): **`0` issues**
  - `manage.py makemigrations --check --dry-run`: **`No changes detected`**

---

## 7. `MEET-PREJOIN-01` & `Permissions-Policy` Refinement (`30 Dec 2026`)

- 🟢 **`MEET-PREJOIN-01` Privacy & Admission Controls (PR #13 Pending Merge):** Camera and microphone start OFF by default with explicit user consent before `getUserMedia()`, race-safe track cleanup (`camReqSeq`/`micReqSeq`), server-side session admission enforced on room `POST`, WebSocket (`4003`), heartbeat (`403`), and leave beacons, failed-JaaS `503` without false attendance, and corrected `"Encrypted in transit (WebRTC/TLS)"` disclosure on `meeting_start.html`.
- 🟢 **Deprecated Header Directive Cleanup (`core/middleware.py`):** Removed deprecated `browsing-topics=()` from `Permissions-Policy` (eliminating browser DevTools console warning) while preserving all active directives (`camera`, `microphone`, `display-capture`, `fullscreen`, `autoplay`, `geolocation=()`, `payment=()`, `usb=()`) and `Content-Security-Policy-Report-Only`. Verified by `tests.test_prod_chat_sec_01` (`8/8` PASS).
