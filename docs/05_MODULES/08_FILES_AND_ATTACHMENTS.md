# Module 08: Files & Attachments

## 1. Purpose
Provides centralized asset management, hierarchical folder organization, file version history, direct peer sharing, external cloud resource links (Figma, GitHub, Notion), and cloud storage synchronization via Supabase Storage.

## 2. Implementation Status
* **Status**: **Owner Verified (`M3.1` Closed; `M1.5` Quota Runtime Checks Pending)**
* **Evidence**: `files/models.py`, `files/views.py`, `files/services.py`, `files/forms.py`, `workspaces/context_processors.py`, `core/context_processors.py`, `files/migrations/0002_pendingstoragedeletion_fileversion_storage_bucket_and_more.py`, `files/migrations/0003_pendingstoragedeletion_rls.py`, `files/management/commands/process_pending_deletions.py`, `files/management/commands/migrate_workspace_files.py`, `aetherspace/urls.py`, `files/tests.py`.
* **`M1.5` Quota & Restore Hardening (2026-12-13 — Owner Verification Pending)**:
  - Applied `files.0004_pendingstoragedeletion_size_bytes` (`OK`, `[X]`): `get_workspace_storage_metrics()` counts active `StoredFile`, historical `FileVersion`, non-deleted Chat `MessageAttachment`, trashed `StoredFile`, and unresolved `PendingStorageDeletion` (`resolved_at__isnull=True`), deduplicated by normalized `(bucket, storage_path)` without double-counting.
  - `delete_stored_file_permanently()` and `chat/services.py:delete_message_for_everyone()` capture `size_bytes` before deleting DB references and persist it inside the same `transaction.atomic()`.
  - `file_restore` (`files/views.py`) enforces `POST`-only + `can_manage_content or uploaded_by == request.user` RBAC under `lock_workspace_for_quota()`.
* **`M3.1` Step D & Step E Final Hardening & Cleanup (2026-12-13)**:
  - Executed `migrate_workspace_files --execute` (`migrated=3`, `110,262` B) and `--verify` (`verified=5, failed=0`, confirming remote SHA-256 hashes for all 3 migrated legacy files + 2 owner-uploaded Step C files).
  - Applied `files.0003_pendingstoragedeletion_rls` (`OK`, `[X]`): verified `relrowsecurity=True`, `pg_policies=[]`, `anon`/`authenticated`/`PUBLIC` grants `[]`, and Django outbox access intact (`1` resolved row, `0` unresolved).
  - Deleted ONLY the 2 migrated public objects (`9eaad1f8f21c_chrome-capture-2026-10-24.png` and `a6fb28b32f0f_build-with-gemini.1.png`) from `Aether Space 1` after confirming `0` active DB references; verified old public URLs return `400` and private signed URLs return `200`.
  - Preserved all local files (`media/`), public branding, `3` missing seed records, `2` external links, and owner verification files.
  - **Step C Defect Fixes (2026-12-13)**: Added missing module-level `import uuid` and `from django.db import transaction` in `files/services.py`, restored `max_size_mb` (`MAX_FILE_SIZE_BYTES`) and `metrics` on `file_upload` error re-renders in `files/views.py`, replaced raw internal exception strings with safe user-facing messages + `logger.exception()` across `files/views.py` and `bugs/views.py`, and exposed `max_file_size_mb` globally via `core/context_processors.py` (`Max 20MB` in Task & Bug attachment UIs).
* **Phase 1 Reliability & Integrity Fixes (`REL-02` & `REL-05` — Implemented `20 Dec 2026`, Owner Verification & Uniqueness Migration Approval Pending)**:
  - **`REL-02` Outbox Retry Restoration & Supabase `NoSuchKey` Fix (`files/services.py`, Verified `20 Dec 2026`)**: Moved the stranded `with transaction.atomic()` retry loop out of unreachable dead code after `return True` in `cleanup_unreferenced_attachment_file()` back into `process_pending_storage_deletions()` (`dry_run=False` path), preserving `skip_locked=True`, `_lock_outbox_object_scope()`, `is_storage_object_referenced()`, and exponential backoff. Removed exact shadowed duplicate definitions of `store_private_workspace_file`, `delete_stored_file_permanently`, and `cleanup_unreferenced_attachment_file`. Added `_is_supabase_object_not_found()` so `SupabaseStorageService.delete_file()` treats Supabase's `HTTP 400` response as already absent **only** when the response explicitly confirms `code == 'NoSuchKey'` / `statusCode == '404' & error == 'not_found'` (or authenticated `object/info` confirms absence). Live recovery resolved the 3 stale `tasks/156656/*` rows (`due=3, resolved=3, failed=0`, audit history `10/10` preserved), dropping AetherSpace Core reported usage from `4,781,334` B (`4.6 MB`) to **`240,919` B (`235.3 KB`, `0.5%`)**.
  - **`REL-05` Serialized Version Allocation (`files/services.py`, `files/views.py`, `files/models.py`)**: Locked `StoredFile` (`select_for_update()`) inside `transaction.atomic()` for both binary (`store_private_workspace_file(..., version_number=None, upsert=False)`) and external link version uploads, allocating `(Max('version_number') or 0) + 1` and building `v{version_number}_{clean_name}` under lock with Supabase `'x-upsert': 'false'` so concurrent uploads cannot overwrite existing blobs. **Applied to Supabase (`20 Dec 2026`):** `files.0005_fileversion_unique_file_version_number` (`[X]`, constraint `unique_file_version_number` `'u'`, `FV_COUNT: 1`, `DUP_GROUPS: 0`, RLS `True`).

## 3. Main User Workflows
1. **Folder Organization**: Users create nested folders (`Folder`) with custom color tags (amber, blue, purple, emerald) to categorize project documents.
2. **File Upload**: Users upload documents, images, PDFs, code files, or archives (`StoredFile`). System validates size against workspace quota, computes SHA-256 checksum, and streams the binary to Supabase Storage (`Aether Space 1`).
3. **External Cloud Links**: To conserve storage quota, users link external design or doc assets (Figma, Notion, Google Drive). These consume 0 bytes of workspace storage.
4. **File Versioning**: Users upload new revisions (`FileVersion`), preserving historical versions with timestamps and uploader metadata.
5. **Direct Sharing**: Users grant specific team members view or edit access (`FileShare`).
6. **Trash & Recovery**: Files can be moved to Trash (`is_trashed = True`) and restored or permanently purged by Admins.

## 4. User Roles & Permissions
* **Workspace Admin**: Can manage storage quotas, purge trashed files permanently, and view all workspace folders.
* **Workspace Manager**: Can organize folders, share assets, and upload team deliverables.
* **Workspace Contributor**: Can upload files within quota limits, create folders, share their files, and link external resources.

<details markdown="1">
<summary>Technical Reference: File Templates, URLs, Views, Models, APIs & Test Evidence</summary>

## 5. Pages & Templates
* `templates/files/file_list.html`: Folder grid, file table, storage usage bar, and upload drag-and-drop zone.
* `templates/files/file_detail.html`: File inspection cockpit, metadata, version history, comments, and sharing permissions.
* `templates/files/file_preview.html`: In-browser preview modal for images, PDFs, audio, video, and syntax-highlighted code.
* `templates/files/trash.html`: Trashed file recovery console.

## 6. URLs, Views, Services & Models
* **Business Rules (Phase 1A Hardening — Owner Verification Pending)**:
  * Both initial uploads (`FileUploadForm`) and replacement versions (`FileVersionUploadForm` / `file_version_upload`) share centralized server-side validation (`files.services.validate_uploaded_file`): 20 MB per-file cap, restricted extension blocklist, executable binary header (`MZ`/`ELF`) rejection, strict SVG XML safety (`core.utils.validate_svg_bytes`), filename sanitization, and workspace quota verification.
  * Uploading a new file version (`file_version_upload`) enforces server-side permission via `can_user_edit_stored_file` (`can_manage_content`, original uploader, or `EDIT` share access) and hides the upload form in `file_detail.html` when `can_edit` is false.
* **URLs**: `files/urls.py` (`file_list`, `folder_detail`, `file_upload`, `file_detail`, `file_version_upload`, `file_download`, `file_preview`, `file_trash`).
* **Views**: `files/views.py` (`file_list_view`, `file_upload`, `file_version_upload`, `file_download_view`, `file_preview_view`).
* **Services**: `core/supabase_storage.py` (`SupabaseStorageClient`).
* **Models**: `Folder`, `StoredFile`, `FileShare`, `FileVersion`, `FileComment`, `FileActivity`.

## 7. Business Rules & Invariants
* **Deduplicated Storage Quota Enforcement (`M1.5`)**: Authoritative quota checks (`lock_workspace_for_quota()`) aggregate active `StoredFile` rows, historical `FileVersion` entries, non-deleted Chat `MessageAttachment` records, Trash items (`is_trashed=True`), and unresolved `PendingStorageDeletion` outbox records—deduplicated by normalized `(bucket, storage_path)`—against `workspace.storage_quota_bytes` before allowing uploads or file restores. Only **Platform Administrators** may adjust `storage_quota_mb`, and reductions below live usage are blocked server-side. Restoring from Trash requires a CSRF-protected `POST` and uploader/`can_manage_content` permission.
* **Binary File Isolation (`M3.1`)**: Workspace files and attachments upload privately to `aetherspace-private` (`allow_local_fallback=False`) and download via short-lived signed URLs (`60s`), never stored inside PostgreSQL.
* **Phase A Read-Only Storage Display Cache**: Sidebar display totals may use a short `30s` `caches['local']` cache (`use_cache=True`, invalidated via model signals), while all authoritative uploads, restores, and deletes bypass cache (`use_cache=False`).
* URL Sanitization: External link URLs are strictly validated via `core.utils.is_safe_external_url` to prevent `javascript:` execution.

## 8. Database Relationships
* `Folder` belongs to `Workspace` and optionally a parent `Folder` (CASCADE).
* `StoredFile` belongs to `Workspace` and optionally a `Folder` (SET_NULL).
* `StoredFile` has many `FileVersion`, `FileShare`, `FileComment`, `FileActivity` (CASCADE).

## 9. API & WebSocket Interactions
* `POST /files/w/<slug>/api/upload/`: Asynchronous chunked or multi-file upload endpoint.
* File downloads proxy through authenticated Django view (`files:file_download`), validating workspace membership before streaming.

## 10. Notifications & Integrations
* Dispatches `FILE_SHARED` notification when files are directly shared with team members.
* Integrated with Tasks, Bugs, Chat, and Calendars as linked attachments.

## 11. Error States & Edge Cases
* Exceeding storage quota -> `ValidationError: "Workspace storage quota exceeded. Upgrade quota or link external URLs."`
* Corrupted file download -> Returns `404 Not Found` if object is missing from storage bucket.
* Unassigned user visiting `/files/` (`files_router`) -> Uses `resolve_user_active_workspace_or_raise()`; redirects Admins/Managers to `workspaces:create` and renders HTTP `403 Access Restricted` (`errors/403.html`) for Contributors without any active workspace.

## 12. Tests & Verification Evidence
* `files/tests.py`: Unit tests for file upload validation, folder hierarchy, versioning, quota calculation, trash recovery, and unassigned-user `403` / `workspaces:create` routing (`FilesZeroWorkspaceAccessTests`).

</details>

## 13. Known Limitations
* Direct browser-to-bucket S3 presigned URL uploads are not currently enabled; uploads pass through the Django backend proxy to enforce server-side quota checks.

## 14. Future Work
* Full-text search indexing of PDF and text document contents.

---

### `H4` Access-Request Evidence Private Storage Helpers (`29 Dec 2026`)
- Added centralized `validate_access_request_evidence()`, `parse_access_request_evidence_ref()`, `store_access_request_evidence()`, and `cleanup_orphaned_access_request_evidence()` in `files/services.py` reusing `SupabaseStorageService` (`aetherspace-private`, `allow_local_fallback=False`, `upsert=False`, `60s` signed URLs).
- Enforces `<= 5 MB`, raster-image upload allowlist (`png`/`jpg`/`jpeg`/`webp`/`gif`; PDF uploads rejected while `LEGACY_EVIDENCE_SAFE_MIMES` preserves read-only access to legitimate legacy PDFs), MIME consistency, magic-byte & Pillow verification.
- `SupabaseStorageService.delete_file(..., require_cloud_confirmation=True)` ensures unconfigured/unavailable cloud storage returns `False` instead of false-positive `True` for `aetherspace-private` cleanup and outbox retries; ambiguous upload failures (timeout / `5xx` / `408`) enqueue durable `PendingStorageDeletion` rows outside rolled-back transactions while `is_storage_object_referenced()` protects active `GlobalAccessRequest.evidence_file` refs.
- Direct `/media/evidence/` **and** normalized path-bypass attempts (`/media//evidence/`, dot-segments, backslashes, percent-encoded separators across `chat`, `workspaces`, `evidence`) are blocked with `403 Forbidden` via `_serve_public_media()` in `aetherspace/urls.py` even when `DEBUG=True` ([PR #11](https://github.com/yash-14-web/AetherSpace/pull/11) merged `9abbb61`, head `f223a86`, deployed; production direct & repeated-slash `403` verified). Legacy pre-H4 evidence migration remains 🟠 **PENDING** owner approval.
