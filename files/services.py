import os
import re
import uuid
import mimetypes
import hashlib
import logging
from urllib.parse import urlparse
from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.core.files.storage import default_storage
from django.core.files.base import ContentFile
import requests

from .models import StoredFile, Folder, FileCategory, FileShare, FileShareAccess, FileActivity

logger = logging.getLogger(__name__)

# Max upload limits per free-tier architecture (docs/05_FREE_TIER_ARCHITECTURE.md)
MAX_FILE_SIZE_BYTES = 20 * 1024 * 1024  # 20 MB max general limit
DEFAULT_STORAGE_QUOTA_MB = 50  # 50 MB default quota for Supabase Free Tier
DEFAULT_STORAGE_QUOTA_BYTES = DEFAULT_STORAGE_QUOTA_MB * 1024 * 1024

DANGEROUS_EXTENSIONS = {
    'exe', 'bat', 'cmd', 'com', 'msi', 'scr', 'vbs', 'vbe', 'wsf', 'wsh', 'ps1',
    'dll', 'cpl', 'hta', 'pif', 'jar', 'reg', 'lnk',
}


def lock_workspace_for_quota(workspace):
    """
    Acquire a row-level lock on Workspace inside an active @transaction.atomic block
    so concurrent uploads and governance actions serialize before quota calculation and storage writes.
    Accepts either a Workspace instance or a Workspace primary key (UUID/str).
    """
    if workspace is None:
        return None
    pk = getattr(workspace, 'pk', None) or workspace
    if not pk:
        return None
    from workspaces.models import Workspace
    return Workspace.objects.select_for_update().get(pk=pk)


def can_user_edit_stored_file(user, membership, stored_file) -> bool:
    """Return True if the user can manage workspace content, uploaded the file, or has EDIT share."""
    if not user or not membership or not stored_file:
        return False
    if membership.can_manage_content or stored_file.uploaded_by == user:
        return True
    return stored_file.shares.filter(
        shared_with=user,
        access_level=FileShareAccess.EDIT
    ).exists()


def validate_uploaded_file(file_obj, workspace=None, current_file_size: int = 0) -> tuple[bool, str, str, str | None]:
    """
    Centralized validator for both initial file uploads and replacement file versions.
    Enforces size limit, dangerous extension blocking, executable magic-byte blocking,
    strict SVG XML safety, filename sanitization, and workspace storage quota checks.

    Returns:
        (is_valid, cleaned_filename, mime_type, error_message)
    """
    if not file_obj or not getattr(file_obj, 'name', ''):
        return False, '', '', "Please select a valid file to upload."

    if file_obj.size > MAX_FILE_SIZE_BYTES:
        size_mb = file_obj.size / (1024 * 1024)
        return False, '', '', f"File size ({size_mb:.1f} MB) exceeds maximum allowed limit of 20 MB."

    original_name = str(file_obj.name)
    if '\0' in original_name or '\r' in original_name or '\n' in original_name:
        return False, '', '', "Filename contains illegal control characters."

    ext = os.path.splitext(original_name)[1].lstrip('.').lower()
    if ext in DANGEROUS_EXTENSIONS:
        return False, '', '', f"File extension '.{ext}' is restricted for security reasons."

    # Check executable binary magic headers to block disguised native binaries
    file_obj.seek(0)
    header = file_obj.read(4)
    file_obj.seek(0)
    if header.startswith(b'MZ') or header.startswith(b'\x7fELF'):
        return False, '', '', "Executable binary files are restricted for security reasons."

    clean_name = sanitize_filename(original_name)
    guessed_mime, _ = mimetypes.guess_type(clean_name)
    raw_content_type = (getattr(file_obj, 'content_type', '') or '').split(';')[0].strip().lower()
    mime_type = guessed_mime or raw_content_type or 'application/octet-stream'

    if ext == 'svg' or mime_type.lower() == 'image/svg+xml' or raw_content_type == 'image/svg+xml':
        from core.utils import validate_svg_bytes
        file_obj.seek(0)
        svg_bytes = file_obj.read()
        file_obj.seek(0)
        is_safe_svg, svg_err = validate_svg_bytes(svg_bytes)
        if not is_safe_svg:
            return False, '', '', svg_err or "SVG file failed security validation."

    if workspace is not None:
        metrics = get_workspace_storage_metrics(workspace)
        quota_bytes = metrics.get('quota_bytes', 0)
        if quota_bytes > 0:
            projected_bytes = max(0, metrics['total_bytes'] - max(0, current_file_size)) + file_obj.size
            if projected_bytes > quota_bytes:
                return False, '', '', f"Upload exceeds workspace storage quota ({metrics['quota_label']})."

    return True, clean_name, mime_type, None


def sanitize_filename(filename):
    """Clean filename to avoid directory traversal or dangerous characters."""
    clean = re.sub(r'[^a-zA-Z0-9_.\- ]', '_', filename)
    clean = clean.strip().lstrip('.')
    return clean or 'unnamed_file'


def compute_sha256(file_obj):
    """Calculate SHA256 checksum of an uploaded file."""
    sha = hashlib.sha256()
    file_obj.seek(0)
    for chunk in file_obj.chunks(chunk_size=65536):
        sha.update(chunk)
    file_obj.seek(0)
    return sha.hexdigest()


def detect_file_category(filename, mime_type='', is_url=False):
    """Categorize file for filtering and icon display."""
    if is_url:
        return FileCategory.URL_LINK

    ext = os.path.splitext(filename)[1].lstrip('.').lower()

    if ext in ['pdf']:
        return FileCategory.DOCUMENT
    if ext in ['doc', 'docx', 'odt', 'rtf', 'pages']:
        return FileCategory.DOCUMENT
    if ext in ['xls', 'xlsx', 'csv', 'tsv', 'ods', 'numbers']:
        return FileCategory.SPREADSHEET
    if ext in ['ppt', 'pptx', 'odp', 'key']:
        return FileCategory.PRESENTATION
    if ext in ['png', 'jpg', 'jpeg', 'gif', 'svg', 'webp', 'bmp', 'ico'] or mime_type.startswith('image/'):
        return FileCategory.IMAGE
    if ext in ['mp4', 'webm', 'mov', 'avi', 'mkv'] or mime_type.startswith('video/'):
        return FileCategory.VIDEO
    if ext in ['mp3', 'wav', 'ogg', 'm4a', 'flac'] or mime_type.startswith('audio/'):
        return FileCategory.AUDIO
    if ext in ['zip', 'rar', 'tar', 'gz', '7z', 'bz2']:
        return FileCategory.ARCHIVE
    if ext in ['py', 'js', 'ts', 'jsx', 'tsx', 'html', 'css', 'json', 'md', 'txt', 'sql', 'sh', 'yml', 'yaml', 'xml']:
        return FileCategory.CODE
    return FileCategory.OTHER


def detect_external_provider(url):
    """
    Identify cloud platform if the URL is an external link.
    Uses authoritative hostname parsing and domain matching to eliminate
    py/incomplete-url-substring-sanitization (CWE-20) vulnerabilities.
    """
    if not url or not isinstance(url, str):
        return 'Web Resource'

    clean_url = url.strip()
    if '\\' in clean_url or '\r' in clean_url or '\n' in clean_url or '\0' in clean_url:
        return 'Web Resource'

    try:
        parsed = urlparse(clean_url)
    except Exception:
        return 'Web Resource'

    # External links must strictly use http or https scheme and have a valid hostname
    if parsed.scheme.lower() not in ('http', 'https') or not parsed.hostname:
        return 'Web Resource'

    from core.utils import is_domain_match
    hostname = parsed.hostname.lower()

    if is_domain_match(hostname, ('figma.com',)):
        return 'Figma Design'
    if is_domain_match(hostname, ('drive.google.com', 'docs.google.com')):
        return 'Google Drive'
    if is_domain_match(hostname, ('github.com',)):
        return 'GitHub'
    if is_domain_match(hostname, ('notion.so', 'notion.site')):
        return 'Notion'
    if is_domain_match(hostname, ('dropbox.com',)):
        return 'Dropbox'
    if is_domain_match(hostname, ('box.com',)):
        return 'Box'
    if is_domain_match(hostname, ('loom.com',)):
        return 'Loom Video'
    if is_domain_match(hostname, ('youtube.com', 'youtu.be')):
        return 'YouTube'
    return 'Web Resource'


class PrivateStorageUploadError(RuntimeError):
    """Raised when a private object upload fails (fail-closed; never falls back to local disk)."""

    def __init__(self, message, storage_path='', ambiguous=False):
        super().__init__(message)
        self.storage_path = storage_path or ''
        self.ambiguous = bool(ambiguous)


class SupabaseStorageService:
    """
    Centralized multi-bucket Supabase Storage service.
    - Public branding bucket: SUPABASE_STORAGE_BUCKET ('Aether Space 1')
    - Private workspace/chat bucket: SUPABASE_PRIVATE_BUCKET ('aetherspace-private')
    Preserves backward compatibility for existing callers while supporting fail-closed
    private uploads, deterministic object paths, and short-lived signed URLs.
    """

    @classmethod
    def resolve_bucket_and_fallbacks(cls, storage_bucket):
        """
        Resolve effective bucket and fallback policy for a stored object.
        Explicit private-bucket objects NEVER fall back to public or local storage.
        """
        private_bucket = cls.get_private_bucket()
        public_bucket = cls.get_public_bucket()
        bucket = (storage_bucket or '').strip()
        if bucket == private_bucket:
            return private_bucket, False, False
        if bucket:
            return bucket, True, True
        return public_bucket, True, True
    @classmethod
    def get_public_bucket(cls):
        return getattr(settings, 'SUPABASE_STORAGE_BUCKET', 'Aether Space 1') or 'Aether Space 1'

    @classmethod
    def get_private_bucket(cls):
        return getattr(settings, 'SUPABASE_PRIVATE_BUCKET', 'aetherspace-private') or 'aetherspace-private'

    @classmethod
    def is_supabase_configured(cls, bucket=None):
        """
        Returns True only when Supabase is enabled and the target bucket is configured.
        Bypasses during unit tests or when explicitly disabled.
        """
        import sys
        if 'test' in sys.argv:
            return False

        if os.environ.get('DISABLE_SUPABASE_STORAGE', '').lower() in ['true', '1']:
            return False

        bucket_ready = (
            getattr(settings, 'SUPABASE_STORAGE_READY', False) or
            os.environ.get('SUPABASE_STORAGE_READY', '').lower() in ['true', '1']
        )
        if not bucket_ready:
            return False

        url = getattr(settings, 'SUPABASE_URL', '')
        key = getattr(settings, 'SUPABASE_SECRET_KEY', '') or getattr(settings, 'SUPABASE_PUBLISHABLE_KEY', '')
        target_bucket = bucket or cls.get_public_bucket()
        return bool(url and key and target_bucket and not url.startswith('http://test') and not url.startswith('https://example'))

    @classmethod
    def _auth_headers(cls, prefer_secret=True):
        if prefer_secret:
            auth_key = getattr(settings, 'SUPABASE_SECRET_KEY', '') or getattr(settings, 'SUPABASE_PUBLISHABLE_KEY', '')
        else:
            auth_key = getattr(settings, 'SUPABASE_PUBLISHABLE_KEY', '') or getattr(settings, 'SUPABASE_SECRET_KEY', '')
        return {
            'apikey': auth_key,
            'Authorization': f"Bearer {auth_key}",
        }

    @classmethod
    def upload_file(
        cls,
        file_obj,
        workspace_id,
        filename,
        content_type='application/octet-stream',
        bucket=None,
        storage_path=None,
        allow_local_fallback=True,
        upsert=True,
    ):
        """
        Upload a file to Supabase Storage and return its relative storage_path.
        When allow_local_fallback=False (required for private objects), raises
        PrivateStorageUploadError if Supabase is unavailable or rejects the upload.
        """
        import urllib.parse
        import uuid

        if not storage_path:
            unique_prefix = uuid.uuid4().hex[:12]
            sanitized = sanitize_filename(filename)
            storage_path = f"workspaces/{workspace_id}/{unique_prefix}_{sanitized}"
        else:
            storage_path = storage_path.lstrip('/')

        target_bucket = bucket or cls.get_public_bucket()

        if cls.is_supabase_configured(bucket=target_bucket):
            try:
                base_url = settings.SUPABASE_URL.rstrip('/')
                encoded_bucket = urllib.parse.quote(target_bucket)
                encoded_path = urllib.parse.quote(storage_path, safe='/')
                api_url = f"{base_url}/storage/v1/object/{encoded_bucket}/{encoded_path}"
                headers = {
                    **cls._auth_headers(prefer_secret=True),
                    'Content-Type': content_type or 'application/octet-stream',
                    'x-upsert': 'true' if upsert else 'false',
                }
                file_obj.seek(0)
                resp = requests.post(api_url, headers=headers, data=file_obj.read(), timeout=15)
                file_obj.seek(0)
                if resp.status_code in [200, 201]:
                    return storage_path
                err_msg = f"Supabase upload to '{target_bucket}' returned {resp.status_code}"
                logger.warning("%s: %s", err_msg, resp.text[:300])
                if not allow_local_fallback:
                    raise PrivateStorageUploadError(
                        err_msg,
                        storage_path=storage_path,
                        ambiguous=(resp.status_code >= 500 or resp.status_code == 408),
                    )
            except PrivateStorageUploadError:
                raise
            except Exception as e:
                logger.warning("Supabase upload to '%s' failed (%s).", target_bucket, str(e))
                file_obj.seek(0)
                if not allow_local_fallback:
                    raise PrivateStorageUploadError(
                        f"Private upload failed: {e}",
                        storage_path=storage_path,
                        ambiguous=True,
                    ) from e
        elif not allow_local_fallback:
            raise PrivateStorageUploadError(
                "Private cloud storage is not configured.",
                storage_path=storage_path,
                ambiguous=False,
            )

        # Local storage fallback (public/dev callers only; blocked when allow_local_fallback=False)
        file_obj.seek(0)
        saved_name = default_storage.save(storage_path, ContentFile(file_obj.read()))
        file_obj.seek(0)
        return saved_name

    @classmethod
    def create_signed_url(cls, storage_path, expires_in=None, bucket=None, download_name=None):
        """
        Generate a short-lived signed URL for an authorized private object download/preview.
        Requires SUPABASE_SECRET_KEY. Returns None if signing fails.
        """
        if not storage_path:
            return None
        target_bucket = bucket or cls.get_private_bucket()
        if not cls.is_supabase_configured(bucket=target_bucket):
            return None
        secret_key = getattr(settings, 'SUPABASE_SECRET_KEY', '')
        if not secret_key:
            logger.error("SUPABASE_SECRET_KEY is required to sign private storage URLs.")
            return None

        import urllib.parse
        ttl = int(expires_in or getattr(settings, 'SUPABASE_SIGNED_URL_TTL', 60) or 60)
        ttl = max(15, min(ttl, 3600))
        base_url = settings.SUPABASE_URL.rstrip('/')
        encoded_bucket = urllib.parse.quote(target_bucket)
        encoded_path = urllib.parse.quote(storage_path.lstrip('/'), safe='/')
        api_url = f"{base_url}/storage/v1/object/sign/{encoded_bucket}/{encoded_path}"
        headers = {
            'apikey': secret_key,
            'Authorization': f"Bearer {secret_key}",
            'Content-Type': 'application/json',
        }
        try:
            resp = requests.post(api_url, headers=headers, json={'expiresIn': ttl}, timeout=10)
            if resp.status_code != 200:
                logger.warning("Supabase sign URL for '%s/%s' returned %s", target_bucket, storage_path, resp.status_code)
                return None
            signed_rel = (resp.json() or {}).get('signedURL') or ''
            if not signed_rel:
                return None
            if signed_rel.startswith('http'):
                full_url = signed_rel
            elif signed_rel.startswith('/storage/v1'):
                full_url = f"{base_url}{signed_rel}"
            else:
                full_url = f"{base_url}/storage/v1{signed_rel if signed_rel.startswith('/') else '/' + signed_rel}"
            if download_name:
                sep = '&' if '?' in full_url else '?'
                full_url = f"{full_url}{sep}download={urllib.parse.quote(sanitize_filename(download_name))}"
            return full_url
        except Exception as exc:
            logger.warning("Failed to generate signed URL for '%s/%s': %s", target_bucket, storage_path, exc)
            return None

    @classmethod
    def get_file_content(cls, storage_path, bucket=None, allow_local_fallback=True, allow_public_fallback=True):
        """
        Retrieve raw file bytes and content type from the target bucket.
        """
        target_bucket = bucket or cls.get_public_bucket()
        if cls.is_supabase_configured(bucket=target_bucket):
            try:
                import urllib.parse
                base_url = settings.SUPABASE_URL.rstrip('/')
                encoded_bucket = urllib.parse.quote(target_bucket)
                encoded_path = urllib.parse.quote(storage_path.lstrip('/'), safe='/')
                headers = cls._auth_headers(prefer_secret=True)
                api_url = f"{base_url}/storage/v1/object/authenticated/{encoded_bucket}/{encoded_path}"
                resp = requests.get(api_url, headers=headers, timeout=20)
                if resp.status_code == 200:
                    content_type = resp.headers.get('Content-Type', 'application/octet-stream')
                    return resp.content, content_type
                if allow_public_fallback:
                    public_url = f"{base_url}/storage/v1/object/public/{encoded_bucket}/{encoded_path}"
                    resp_pub = requests.get(public_url, headers={'apikey': headers['apikey']}, timeout=20)
                    if resp_pub.status_code == 200:
                        content_type = resp_pub.headers.get('Content-Type', 'application/octet-stream')
                        return resp_pub.content, content_type
            except Exception as e:
                logger.warning("Supabase download from '%s' failed (%s).", target_bucket, str(e))

        if allow_local_fallback and default_storage.exists(storage_path):
            with default_storage.open(storage_path, 'rb') as f:
                content = f.read()
                mime, _ = mimetypes.guess_type(storage_path)
                return content, (mime or 'application/octet-stream')

        return None, None

    @classmethod
    def _is_supabase_object_not_found(cls, resp):
        """Return True only when a Supabase response explicitly confirms the object does not exist."""
        if resp is None:
            return False
        if resp.status_code == 404:
            return True
        if resp.status_code != 400:
            return False
        try:
            payload = resp.json()
        except ValueError:
            return False
        if not isinstance(payload, dict):
            return False
        code = str(payload.get('code') or '').strip()
        status_code = str(payload.get('statusCode') or '').strip()
        err = str(payload.get('error') or '').strip().lower()
        return code == 'NoSuchKey' or (status_code == '404' and err == 'not_found')

    @classmethod
    def delete_file(
        cls,
        storage_path,
        bucket=None,
        allow_local=True,
        workspace=None,
        enqueue_on_failure=True,
        require_cloud_confirmation=False,
    ):
        """
        Delete file from target storage bucket (and optionally local fallback).
        Returns True if deletion succeeded or object was conclusively confirmed absent,
        False on failure while logging recoverable bucket/path metadata and enqueueing
        durable retry outbox.

        When require_cloud_confirmation=True, returns False if Supabase storage is
        unavailable/unconfigured rather than reporting a false-positive deletion.
        """
        if not storage_path:
            return True

        target_bucket = bucket or cls.get_public_bucket()
        cloud_ok = True
        last_error = ''

        if cls.is_supabase_configured(bucket=target_bucket):
            try:
                import urllib.parse
                base_url = settings.SUPABASE_URL.rstrip('/')
                encoded_bucket = urllib.parse.quote(target_bucket)
                encoded_path = urllib.parse.quote(storage_path.lstrip('/'), safe='/')
                headers = cls._auth_headers(prefer_secret=True)
                api_url = f"{base_url}/storage/v1/object/{encoded_bucket}/{encoded_path}"
                resp = requests.delete(api_url, headers=headers, timeout=10)
                if resp.status_code not in (200, 204):
                    absent_confirmed = cls._is_supabase_object_not_found(resp)
                    if not absent_confirmed and resp.status_code == 400:
                        info_url = f"{base_url}/storage/v1/object/info/authenticated/{encoded_bucket}/{encoded_path}"
                        info_resp = requests.get(info_url, headers=headers, timeout=10)
                        absent_confirmed = cls._is_supabase_object_not_found(info_resp)
                    if not absent_confirmed:
                        cloud_ok = False
                        last_error = f"HTTP {resp.status_code}"
                        logger.error(
                            "Recoverable cloud delete failure bucket='%s' path='%s' status=%s",
                            target_bucket,
                            storage_path,
                            resp.status_code,
                        )
            except Exception as e:
                cloud_ok = False
                last_error = str(e)
                logger.error("Recoverable cloud delete exception bucket='%s' path='%s': %s", target_bucket, storage_path, e)
        elif require_cloud_confirmation:
            cloud_ok = False
            last_error = 'Cloud storage is unavailable or unconfigured'
            logger.error(
                "Recoverable cloud delete deferred (unconfigured/unavailable) bucket='%s' path='%s'",
                target_bucket,
                storage_path,
            )

        if allow_local and default_storage.exists(storage_path):
            try:
                default_storage.delete(storage_path)
            except Exception as e:
                cloud_ok = False
                last_error = last_error or str(e)
                logger.warning("Local storage delete failed for '%s': %s", storage_path, e)

        if not cloud_ok and enqueue_on_failure:
            enqueue_pending_storage_deletion(
                bucket=target_bucket,
                storage_path=storage_path,
                workspace=workspace,
                error_message=last_error,
            )

        return cloud_ok

    @classmethod
    def get_download_url(cls, stored_file):
        """
        Generates appropriate download URL:
        - If external link -> external_url
        - Otherwise returns workspace-protected view URL
        """
        if stored_file.is_external_link:
            return stored_file.external_url
        from django.urls import reverse
        return reverse('files:file_download', kwargs={'slug': stored_file.workspace.slug, 'file_id': stored_file.id})

    @classmethod
    def get_preview_url(cls, stored_file):
        """
        Generates appropriate preview URL:
        - If external link -> external_url
        - Otherwise returns workspace-protected inline preview URL
        """
        if stored_file.is_external_link:
            return stored_file.external_url
        from django.urls import reverse
        return reverse('files:file_preview', kwargs={'slug': stored_file.workspace.slug, 'file_id': stored_file.id})


def log_file_activity(stored_file, actor, action, details=''):
    """Record an audit entry for a file."""
    try:
        FileActivity.objects.create(
            file=stored_file,
            actor=actor,
            action=action,
            details=details
        )
    except Exception as e:
        logger.error(f"Failed to log file activity: {e}")


def invalidate_workspace_storage_display_cache(workspace_id):
    """Clear process-local read-only storage display cache for a workspace."""
    if not workspace_id:
        return
    try:
        from django.core.cache import caches
        caches['local'].delete(f"ws_storage_display_v1:{workspace_id}")
    except Exception:
        pass


def get_workspace_storage_metrics(workspace, user=None, use_cache=False, include_shared_count=True):
    """
    Computes storage metrics for a workspace:
    - Total files count
    - Total folders count
    - Total shared with user count (when include_shared_count=True and user is authenticated)
    - Storage used in bytes and formatted
    - Storage quota percentage

    NOTE: Authoritative quota enforcement callers MUST keep use_cache=False (default) so
    transactional locks always compute exact live counts. Read-only UI display callers may pass
    use_cache=True to reuse short-lived process-local summary data invalidated on file/folder writes.
    """
    import sys
    ws_id = getattr(workspace, 'id', None)
    use_local_cache = bool(use_cache and ws_id and ('test' not in sys.argv))
    cache_key = f"ws_storage_display_v1:{ws_id}" if ws_id else None

    core_metrics = None
    if use_local_cache and cache_key:
        try:
            from django.core.cache import caches
            core_metrics = caches['local'].get(cache_key)
        except Exception:
            core_metrics = None

    if core_metrics is None:
        files_qs = StoredFile.objects.filter(workspace=workspace, is_trashed=False)
        total_files = files_qs.count()
        total_folders = Folder.objects.filter(workspace=workspace).count()

        from .models import FileVersion, PendingStorageDeletion

        default_bucket = SupabaseStorageService.get_public_bucket()
        seen_objects = {}
        trashed_seen = {}
        pending_seen = {}

        def _norm_key(bucket_val, path_val, fallback_id=''):
            b = (bucket_val or '').strip() or default_bucket
            p = (path_val or '').lstrip('/') or fallback_id
            return (b, p)

        # 1. All StoredFile rows (active AND trashed count toward physical quota until purged)
        for sf in StoredFile.objects.filter(workspace=workspace, is_external_link=False).values(
            'id', 'storage_bucket', 'storage_path', 'size_bytes', 'is_trashed'
        ):
            key = _norm_key(sf['storage_bucket'], sf['storage_path'], f"__unbacked__:{sf['id']}")
            sz = int(sf['size_bytes'] or 0)
            seen_objects.setdefault(key, sz)
            if sf['is_trashed']:
                trashed_seen.setdefault(key, sz)

        # 2. All historical FileVersion rows (deduplicated against StoredFile by bucket+path)
        for fv in FileVersion.objects.filter(
            file__workspace=workspace,
            file__is_external_link=False,
        ).exclude(storage_path='').values('storage_bucket', 'storage_path', 'size_bytes', 'file__is_trashed'):
            key = _norm_key(fv['storage_bucket'], fv['storage_path'])
            sz = int(fv['size_bytes'] or 0)
            seen_objects.setdefault(key, sz)
            if fv['file__is_trashed']:
                trashed_seen.setdefault(key, sz)

        # 3. Non-deleted Chat MessageAttachment rows
        from chat.models import MessageAttachment
        for ma in MessageAttachment.objects.filter(
            message__workspace=workspace,
            message__is_deleted=False,
        ).values('id', 'storage_bucket', 'storage_path', 'file', 'file_size'):
            path_val = ma['storage_path'] or ma['file'] or f"__chat__:{ma['id']}"
            key = _norm_key(ma['storage_bucket'], path_val)
            seen_objects.setdefault(key, int(ma['file_size'] or 0))

        # 4. Unresolved PendingStorageDeletion rows (count until physical cleanup succeeds)
        for pd in PendingStorageDeletion.objects.filter(
            workspace=workspace,
            resolved_at__isnull=True,
        ).values('bucket', 'storage_path', 'size_bytes'):
            key = _norm_key(pd['bucket'], pd['storage_path'])
            sz = int(pd['size_bytes'] or 0)
            if key not in seen_objects:
                seen_objects[key] = sz
                pending_seen[key] = sz

        core_metrics = {
            'total_files': total_files,
            'total_folders': total_folders,
            'total_bytes': sum(seen_objects.values()),
            'trashed_bytes': sum(trashed_seen.values()),
            'pending_cleanup_bytes': sum(pending_seen.values()),
        }
        if use_local_cache and cache_key:
            try:
                from django.core.cache import caches
                caches['local'].set(cache_key, core_metrics, timeout=30)
            except Exception:
                pass

    total_files = core_metrics['total_files']
    total_folders = core_metrics['total_folders']
    total_bytes = core_metrics['total_bytes']
    trashed_bytes = core_metrics['trashed_bytes']
    pending_cleanup_bytes = core_metrics['pending_cleanup_bytes']

    shared_with_me = 0
    if include_shared_count and user and user.is_authenticated:
        shared_with_me = FileShare.objects.filter(
            file__workspace=workspace,
            file__is_trashed=False,
            shared_with=user
        ).count()

    # Formatted strings
    used_size = total_bytes
    formatted_used = "0 B"
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if used_size < 1024.0:
            formatted_used = f"{used_size:.1f} {unit}" if unit != 'B' else f"{int(used_size)} {unit}"
            break
        used_size /= 1024.0

    # Storage quota calculation based on workspace allocation (defaults to 50 MB)
    quota_mb = getattr(workspace, 'storage_quota_mb', DEFAULT_STORAGE_QUOTA_MB) or DEFAULT_STORAGE_QUOTA_MB
    quota_bytes = quota_mb * 1024 * 1024
    percentage = min(100.0, (total_bytes / quota_bytes) * 100) if quota_bytes else 0
    quota_label = f"{quota_mb} MB" if quota_mb < 1024 else f"{quota_mb / 1024:.1f} GB"
    remaining_bytes = max(0, quota_bytes - total_bytes)

    return {
        'total_files': total_files,
        'total_folders': total_folders,
        'shared_with_me': shared_with_me,
        'total_bytes': total_bytes,
        'trashed_bytes': trashed_bytes,
        'pending_cleanup_bytes': pending_cleanup_bytes,
        'quota_bytes': quota_bytes,
        'remaining_bytes': remaining_bytes,
        'formatted_used': formatted_used,
        'quota_label': quota_label,
        'percentage': round(percentage, 1),
    }


def get_workspaces_storage_bytes_map(workspace_ids):
    """
    Batched cross-workspace storage calculation preserving the exact deduplication
    semantics of get_workspace_storage_metrics() in O(1) (4) database queries.
    """
    ws_ids = list(workspace_ids or [])
    if not ws_ids:
        return {}

    from .models import FileVersion, PendingStorageDeletion
    from chat.models import MessageAttachment

    default_bucket = SupabaseStorageService.get_public_bucket()
    seen_by_ws = {ws_id: {} for ws_id in ws_ids}

    def _norm_key(bucket_val, path_val, fallback_id=''):
        b = (bucket_val or '').strip() or default_bucket
        p = (path_val or '').lstrip('/') or fallback_id
        return (b, p)

    # 1. All StoredFile rows (active AND trashed count toward physical quota until purged)
    for sf in StoredFile.objects.filter(workspace_id__in=ws_ids, is_external_link=False).values(
        'workspace_id', 'id', 'storage_bucket', 'storage_path', 'size_bytes'
    ):
        key = _norm_key(sf['storage_bucket'], sf['storage_path'], f"__unbacked__:{sf['id']}")
        seen_by_ws[sf['workspace_id']].setdefault(key, int(sf['size_bytes'] or 0))

    # 2. All historical FileVersion rows (deduplicated against StoredFile by bucket+path)
    for fv in FileVersion.objects.filter(
        file__workspace_id__in=ws_ids,
        file__is_external_link=False,
    ).exclude(storage_path='').values('file__workspace_id', 'storage_bucket', 'storage_path', 'size_bytes'):
        key = _norm_key(fv['storage_bucket'], fv['storage_path'])
        seen_by_ws[fv['file__workspace_id']].setdefault(key, int(fv['size_bytes'] or 0))

    # 3. Non-deleted Chat MessageAttachment rows
    for ma in MessageAttachment.objects.filter(
        message__workspace_id__in=ws_ids,
        message__is_deleted=False,
    ).values('message__workspace_id', 'id', 'storage_bucket', 'storage_path', 'file', 'file_size'):
        path_val = ma['storage_path'] or ma['file'] or f"__chat__:{ma['id']}"
        key = _norm_key(ma['storage_bucket'], path_val)
        seen_by_ws[ma['message__workspace_id']].setdefault(key, int(ma['file_size'] or 0))

    # 4. Unresolved PendingStorageDeletion rows
    for pd in PendingStorageDeletion.objects.filter(
        workspace_id__in=ws_ids,
        resolved_at__isnull=True,
    ).values('workspace_id', 'bucket', 'storage_path', 'size_bytes'):
        key = _norm_key(pd['bucket'], pd['storage_path'])
        seen_by_ws[pd['workspace_id']].setdefault(key, int(pd['size_bytes'] or 0))

    return {ws_id: sum(objects.values()) for ws_id, objects in seen_by_ws.items()}


def _compute_deletion_backoff_seconds(attempts):
    return min(3600, 60 * (2 ** min(max(0, int(attempts)), 6)))


def is_storage_object_referenced(bucket, storage_path):
    """
    Return True if any active StoredFile, FileVersion, or non-deleted Chat MessageAttachment
    still references this (bucket, storage_path) pair (including legacy blank-bucket records),
    protecting shared objects from deletion.
    """
    if not storage_path:
        return False

    from django.db.models import Q
    from .models import StoredFile, FileVersion
    from chat.models import MessageAttachment

    bucket_q = Q(storage_bucket=bucket) | Q(storage_bucket='')

    if StoredFile.objects.filter(bucket_q, is_external_link=False, storage_path=storage_path).exists():
        return True
    if FileVersion.objects.filter(bucket_q, storage_path=storage_path).exists():
        return True
    if MessageAttachment.objects.filter(
        bucket_q,
        storage_path=storage_path,
        message__is_deleted=False,
    ).exists():
        return True
    if bucket == SupabaseStorageService.get_private_bucket():
        from workspaces.models import GlobalAccessRequest
        if GlobalAccessRequest.objects.filter(evidence_file=f"{PRIVATE_EVIDENCE_PREFIX}{storage_path}").exists():
            return True
    return False


def _persist_pending_storage_deletion(bucket, storage_path, workspace_id=None, error_message='', size_bytes=0):
    from datetime import timedelta
    from django.db import IntegrityError
    from django.utils import timezone
    from .models import PendingStorageDeletion

    now = timezone.now()
    err_text = str(error_message or '')[:2000]
    next_retry = now + timedelta(seconds=_compute_deletion_backoff_seconds(1))
    clean_size = max(0, int(size_bytes or 0))

    try:
        entry, created = PendingStorageDeletion.objects.get_or_create(
            bucket=bucket,
            storage_path=storage_path,
            resolved_at__isnull=True,
            defaults={
                'workspace_id': workspace_id,
                'size_bytes': clean_size,
                'last_error': err_text,
                'attempts': 1,
                'next_retry_at': next_retry,
            },
        )
        if not created:
            entry.attempts += 1
            if clean_size > entry.size_bytes:
                entry.size_bytes = clean_size
            if err_text:
                entry.last_error = err_text
            if workspace_id and not entry.workspace_id:
                entry.workspace_id = workspace_id
            entry.next_retry_at = now + timedelta(seconds=_compute_deletion_backoff_seconds(entry.attempts))
            entry.save(update_fields=['attempts', 'size_bytes', 'last_error', 'workspace_id', 'next_retry_at'])
        return entry
    except IntegrityError:
        return PendingStorageDeletion.objects.filter(
            bucket=bucket,
            storage_path=storage_path,
            resolved_at__isnull=True,
        ).first()


def _lock_outbox_object_scope(item):
    """
    Prevent concurrent reference creation from racing with outbox deletion.
    Locks the workspace row when known, and for nullable-workspace entries uses
    a PostgreSQL transaction advisory lock plus row-level locks on matching references.
    """
    from django.db import connection
    from django.db.models import Q
    from .models import StoredFile, FileVersion
    from chat.models import MessageAttachment

    if item.workspace_id:
        lock_workspace_for_quota(item.workspace_id)
        return

    if connection.vendor == 'postgresql':
        lock_key = f"{item.bucket}:{item.storage_path}"
        with connection.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [lock_key])

    bucket_q = Q(storage_bucket=item.bucket) | Q(storage_bucket='')
    list(StoredFile.objects.select_for_update().filter(bucket_q, storage_path=item.storage_path).values_list('id', flat=True))
    list(FileVersion.objects.select_for_update().filter(bucket_q, storage_path=item.storage_path).values_list('id', flat=True))
    list(MessageAttachment.objects.select_for_update().filter(bucket_q, storage_path=item.storage_path).values_list('id', flat=True))
    if item.bucket == SupabaseStorageService.get_private_bucket():
        from workspaces.models import GlobalAccessRequest
        list(
            GlobalAccessRequest.objects.select_for_update()
            .filter(evidence_file=f"{PRIVATE_EVIDENCE_PREFIX}{item.storage_path}")
            .values_list('id', flat=True)
        )


def _attempt_outbox_entry_cleanup(entry_id):
    """
    Best-effort post-commit cleanup of a single PendingStorageDeletion row.
    Serializes against concurrent reference creation via lock_workspace_for_quota().
    """
    from datetime import timedelta
    from django.utils import timezone
    from .models import PendingStorageDeletion

    try:
        with transaction.atomic():
            item = PendingStorageDeletion.objects.select_for_update(skip_locked=True).filter(
                id=entry_id,
                resolved_at__isnull=True,
            ).first()
            if not item:
                return False

            _lock_outbox_object_scope(item)

            now = timezone.now()
            if is_storage_object_referenced(item.bucket, item.storage_path):
                item.resolved_at = now
                item.last_error = 'Skipped: object still referenced in database'
                item.save(update_fields=['resolved_at', 'last_error'])
                return True

            is_private = (item.bucket == SupabaseStorageService.get_private_bucket())
            ok = SupabaseStorageService.delete_file(
                item.storage_path,
                bucket=item.bucket,
                allow_local=(not is_private),
                enqueue_on_failure=False,
                require_cloud_confirmation=is_private,
            )
            if ok:
                item.resolved_at = now
                item.save(update_fields=['resolved_at'])
                return True

            item.attempts += 1
            item.last_error = item.last_error or 'Post-commit cleanup failed'
            item.next_retry_at = now + timedelta(seconds=_compute_deletion_backoff_seconds(item.attempts))
            item.save(update_fields=['attempts', 'last_error', 'next_retry_at'])
            return False
    except Exception as exc:
        logger.error("Post-commit outbox cleanup failed for %s: %s", entry_id, exc)
        return False


def enqueue_pending_storage_deletion(bucket, storage_path, workspace=None, error_message='', schedule_cleanup=False, size_bytes=0):
    """
    Synchronously persist a PendingStorageDeletion record inside the current atomic transaction
    so logical deletion and outbox creation commit or roll back together.
    When schedule_cleanup=True inside an atomic block, schedules cloud deletion via transaction.on_commit().
    """
    if not bucket or not storage_path:
        return None

    from django.db import connection
    workspace_id = getattr(workspace, 'id', workspace)
    entry = None
    try:
        entry = _persist_pending_storage_deletion(
            bucket=bucket,
            storage_path=storage_path,
            workspace_id=workspace_id,
            error_message=error_message,
            size_bytes=size_bytes,
        )
    except Exception as exc:
        logger.error("Failed to persist PendingStorageDeletion for '%s/%s': %s", bucket, storage_path, exc)
        return None

    if schedule_cleanup and entry:
        if connection.in_atomic_block:
            transaction.on_commit(lambda eid=entry.id: _attempt_outbox_entry_cleanup(eid))
        else:
            _attempt_outbox_entry_cleanup(entry.id)
    return entry


def process_pending_storage_deletions(limit=50, dry_run=False):
    """
    Process due PendingStorageDeletion entries with exponential backoff and
    shared-object reference protection serialized via lock_workspace_for_quota().
    """
    from datetime import timedelta
    from django.utils import timezone
    from .models import PendingStorageDeletion

    now = timezone.now()
    stats = {'due': 0, 'resolved': 0, 'skipped_referenced': 0, 'failed': 0}

    if dry_run:
        due_qs = PendingStorageDeletion.objects.filter(
            resolved_at__isnull=True,
            next_retry_at__lte=now,
        ).order_by('next_retry_at', 'created_at')[:limit]
        for item in due_qs:
            stats['due'] += 1
            if is_storage_object_referenced(item.bucket, item.storage_path):
                stats['skipped_referenced'] += 1
        return stats

    with transaction.atomic():
        due_items = list(
            PendingStorageDeletion.objects.select_for_update(skip_locked=True)
            .filter(resolved_at__isnull=True, next_retry_at__lte=now)
            .order_by('next_retry_at', 'created_at')[:limit]
        )
        for item in due_items:
            stats['due'] += 1
            _lock_outbox_object_scope(item)
            if is_storage_object_referenced(item.bucket, item.storage_path):
                item.resolved_at = now
                item.last_error = 'Skipped: object still referenced in database'
                item.save(update_fields=['resolved_at', 'last_error'])
                stats['skipped_referenced'] += 1
                continue

            is_private = (item.bucket == SupabaseStorageService.get_private_bucket())
            ok = SupabaseStorageService.delete_file(
                item.storage_path,
                bucket=item.bucket,
                allow_local=(not is_private),
                enqueue_on_failure=False,
                require_cloud_confirmation=is_private,
            )
            if ok:
                item.resolved_at = now
                item.save(update_fields=['resolved_at'])
                stats['resolved'] += 1
            else:
                item.attempts += 1
                item.last_error = (
                    'Cloud storage unavailable during deletion retry'
                    if (is_private and not SupabaseStorageService.is_supabase_configured(bucket=item.bucket))
                    else 'Retry deletion failed'
                )
                item.next_retry_at = now + timedelta(seconds=_compute_deletion_backoff_seconds(item.attempts))
                item.save(update_fields=['attempts', 'last_error', 'next_retry_at'])
                stats['failed'] += 1

    return stats


def store_private_workspace_file(
    workspace,
    uploaded_by,
    file_obj,
    folder=None,
    name=None,
    description='',
    tags='',
    stored_file=None,
    version_number=1,
    version_note='',
):
    """
    Centralized fail-closed private upload for Files Hub, Task Hub, and Bug Management.
    Enforces validate_uploaded_file(), transactional lock_workspace_for_quota(), serialized
    version allocation under StoredFile row lock (when version_number is None), deterministic
    private-bucket paths, SHA-256 checksums, and FileVersion creation without quota double-counting.
    """
    import mimetypes
    from django.core.exceptions import ValidationError
    from .models import StoredFile, FileVersion

    is_valid, clean_name, mime_type, err_msg = validate_uploaded_file(
        file_obj,
        workspace=workspace,
        current_file_size=0,
    )
    if not is_valid:
        raise ValidationError(err_msg)

    private_bucket = SupabaseStorageService.get_private_bucket()
    size_bytes = int(getattr(file_obj, 'size', 0) or 0)
    checksum = compute_sha256(file_obj)
    guessed_type, _ = mimetypes.guess_type(clean_name)
    resolved_mime = mime_type or guessed_type or getattr(file_obj, 'content_type', None) or 'application/octet-stream'
    category = detect_file_category(clean_name, resolved_mime)
    display_name = (name or '').strip() or clean_name

    with transaction.atomic():
        lock_workspace_for_quota(workspace.id)
        if stored_file is not None:
            stored_file = StoredFile.objects.select_for_update().get(pk=stored_file.pk, workspace=workspace)
            target_file_id = stored_file.id
            if version_number is None:
                max_ver = stored_file.versions.aggregate(max_v=Max('version_number'))['max_v'] or 0
                version_number = max_ver + 1
        else:
            target_file_id = uuid.uuid4()
            if version_number is None:
                version_number = 1

        deterministic_path = f"workspaces/{workspace.id}/{target_file_id}/v{version_number}_{clean_name}"

        # Re-check quota inside the workspace lock to prevent concurrent race overruns
        metrics = get_workspace_storage_metrics(workspace)
        if size_bytes > metrics['remaining_bytes']:
            raise ValidationError(
                f"Upload exceeds workspace storage quota ({metrics['quota_label']} limit; "
                f"{metrics['formatted_used']} used)."
            )

        storage_path = SupabaseStorageService.upload_file(
            file_obj=file_obj,
            workspace_id=workspace.id,
            filename=clean_name,
            content_type=resolved_mime,
            bucket=private_bucket,
            storage_path=deterministic_path,
            allow_local_fallback=False,
            upsert=False,
        )

        try:
            if stored_file is None:
                stored_file = StoredFile.objects.create(
                    id=target_file_id,
                    workspace=workspace,
                    folder=folder,
                    uploaded_by=uploaded_by,
                    name=display_name,
                    original_name=clean_name,
                    storage_path=storage_path,
                    storage_bucket=private_bucket,
                    is_external_link=False,
                    mime_type=resolved_mime,
                    category=category,
                    size_bytes=size_bytes,
                    checksum=checksum,
                    description=description,
                    tags=tags,
                )
            else:
                stored_file.storage_path = storage_path
                stored_file.storage_bucket = private_bucket
                stored_file.size_bytes = size_bytes
                stored_file.checksum = checksum
                stored_file.mime_type = resolved_mime
                stored_file.category = category
                stored_file.save(update_fields=[
                    'storage_path', 'storage_bucket', 'size_bytes',
                    'checksum', 'mime_type', 'category', 'updated_at',
                ])

            FileVersion.objects.create(
                file=stored_file,
                version_number=version_number,
                storage_path=storage_path,
                storage_bucket=private_bucket,
                size_bytes=size_bytes,
                uploaded_by=uploaded_by,
                checksum=checksum,
                note=version_note or ('Initial upload' if version_number == 1 else f'Uploaded version {version_number}'),
            )
        except Exception:
            SupabaseStorageService.delete_file(
                storage_path,
                bucket=private_bucket,
                allow_local=False,
                workspace=workspace,
                enqueue_on_failure=True,
            )
            raise

    stored_file._last_version_number = version_number
    return stored_file


def delete_stored_file_permanently(stored_file):
    """
    Permanently delete a StoredFile and all FileVersion rows inside one atomic transaction,
    enqueueing every distinct (bucket, storage_path) in PendingStorageDeletion and triggering
    post-commit cleanup.
    """
    if not stored_file:
        return

    with transaction.atomic():
        workspace = stored_file.workspace
        targets = {}
        if not stored_file.is_external_link and stored_file.storage_path:
            bucket, _, _ = SupabaseStorageService.resolve_bucket_and_fallbacks(stored_file.storage_bucket)
            targets[(bucket, stored_file.storage_path)] = int(stored_file.size_bytes or 0)

        for ver in stored_file.versions.all():
            if ver.storage_path:
                v_bucket, _, _ = SupabaseStorageService.resolve_bucket_and_fallbacks(ver.storage_bucket)
                key = (v_bucket, ver.storage_path)
                targets[key] = max(targets.get(key, 0), int(ver.size_bytes or 0))

        stored_file.delete()

        for (target_bucket, target_path), obj_size in targets.items():
            enqueue_pending_storage_deletion(
                bucket=target_bucket,
                storage_path=target_path,
                workspace=workspace,
                schedule_cleanup=True,
                size_bytes=obj_size,
            )


def cleanup_unreferenced_attachment_file(stored_file):
    """
    After removing a TaskAttachment or BugAttachment, permanently clean up its underlying
    StoredFile (if it was created purely as an attachment outside Files folders and has no
    remaining TaskAttachment, BugAttachment, or CalendarEventAttachment references).
    """
    if not stored_file or stored_file.folder_id is not None:
        return False
    if stored_file.task_attachments.exists() or stored_file.bug_attachments.exists():
        return False
    if hasattr(stored_file, 'calendar_attachments') and stored_file.calendar_attachments.exists():
        return False

    delete_stored_file_permanently(stored_file)
    return True


# ---------------------------------------------------------------------------
# Access Request Evidence — Private Storage & Validation Helpers (H4)
# ---------------------------------------------------------------------------

MAX_EVIDENCE_FILE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB limit
PRIVATE_EVIDENCE_PREFIX = 'private:'
# Upload allowlist: supported raster image screenshots only (PNG, JPEG, WEBP, GIF).
ALLOWED_EVIDENCE_FORMATS = {
    'png': ('image/png', frozenset({'image/png', 'image/x-png'})),
    'jpg': ('image/jpeg', frozenset({'image/jpeg', 'image/jpg', 'image/pjpeg'})),
    'jpeg': ('image/jpeg', frozenset({'image/jpeg', 'image/jpg', 'image/pjpeg'})),
    'webp': ('image/webp', frozenset({'image/webp'})),
    'gif': ('image/gif', frozenset({'image/gif'})),
}
# Read-only safe MIME map preserving authorized access to existing legitimate legacy attachments.
LEGACY_EVIDENCE_SAFE_MIMES = {
    'png': 'image/png',
    'jpg': 'image/jpeg',
    'jpeg': 'image/jpeg',
    'webp': 'image/webp',
    'gif': 'image/gif',
    'pdf': 'application/pdf',
}
_PILLOW_FORMAT_MAP = {
    'png': 'PNG',
    'jpg': 'JPEG',
    'jpeg': 'JPEG',
    'webp': 'WEBP',
    'gif': 'GIF',
}
_LEGACY_EVIDENCE_PATH_RE = re.compile(r'^evidence/[A-Za-z0-9_.\-]+$')
# Retain 'pdf' in read-path regex so any pre-existing private PDF remains retrievable.
_PRIVATE_EVIDENCE_PATH_RE = re.compile(r'^evidence/[A-Za-z0-9\-]+/[a-f0-9]{32}\.(png|jpg|jpeg|webp|gif|pdf)$')


def validate_access_request_evidence(file_obj) -> tuple[bool, str, str, str | None]:
    """
    Validate an optional access-request evidence screenshot upload (raster images only).
    Enforces:
      - <= 5 MB size limit
      - explicit extension allowlist (PNG, JPG, JPEG, WEBP, GIF; blocks PDF, HTML, JS, SVG, XML, executables)
      - client MIME consistency check (when non-generic MIME supplied)
      - magic-byte signature verification and active-content rejection
      - Pillow structural image verification

    Returns:
        (is_valid, canonical_ext, canonical_mime, error_message)
    """
    if not file_obj or not getattr(file_obj, 'name', ''):
        return False, '', '', "Invalid evidence file."

    size = int(getattr(file_obj, 'size', 0) or 0)
    if size <= 0:
        return False, '', '', "Uploaded evidence file is empty."
    if size > MAX_EVIDENCE_FILE_SIZE_BYTES:
        return False, '', '', "Evidence file exceeds maximum allowed limit of 5 MB."

    original_name = str(file_obj.name)
    if '\0' in original_name or '\r' in original_name or '\n' in original_name:
        return False, '', '', "Evidence filename contains illegal control characters."

    ext = os.path.splitext(original_name)[1].lstrip('.').lower()
    if ext in DANGEROUS_EXTENSIONS or ext in ('pdf', 'svg', 'svgz', 'html', 'htm', 'xhtml', 'js', 'mjs', 'cjs', 'php', 'xml', 'sh', 'py'):
        return False, '', '', f"File type '.{ext or 'unknown'}' is not allowed for evidence uploads. Allowed formats: PNG, JPG, WEBP, GIF."
    if ext not in ALLOWED_EVIDENCE_FORMATS:
        return False, '', '', "Unsupported evidence file type. Allowed formats: PNG, JPG, WEBP, GIF."

    canonical_mime, allowed_mimes = ALLOWED_EVIDENCE_FORMATS[ext]
    raw_content_type = (getattr(file_obj, 'content_type', '') or '').split(';')[0].strip().lower()
    if raw_content_type and raw_content_type != 'application/octet-stream' and raw_content_type not in allowed_mimes:
        return False, '', '', f"Evidence file MIME type '{raw_content_type}' does not match '.{ext}'."

    file_obj.seek(0)
    raw_bytes = file_obj.read(MAX_EVIDENCE_FILE_SIZE_BYTES + 1)
    file_obj.seek(0)

    if len(raw_bytes) > MAX_EVIDENCE_FILE_SIZE_BYTES:
        return False, '', '', "Evidence file exceeds maximum allowed limit of 5 MB."
    if not raw_bytes:
        return False, '', '', "Uploaded evidence file is empty."

    # Reject executable, PDF, or active-markup prefixes regardless of extension
    head_bytes = raw_bytes[:512]
    head_lower = head_bytes.lstrip().lower()
    if (
        raw_bytes.startswith((b'MZ', b'\x7fELF', b'%PDF-'))
        or head_lower.startswith((b'<!doctype', b'<html', b'<script', b'<svg', b'<?xml', b'javascript:'))
    ):
        return False, '', '', "Evidence file content failed security validation."

    # Magic-byte verification for raster image formats
    magic_ok = False
    if ext == 'png':
        magic_ok = raw_bytes.startswith(b'\x89PNG\r\n\x1a\n')
    elif ext in ('jpg', 'jpeg'):
        magic_ok = raw_bytes.startswith(b'\xff\xd8\xff')
    elif ext == 'webp':
        magic_ok = len(raw_bytes) >= 12 and raw_bytes[:4] == b'RIFF' and raw_bytes[8:12] == b'WEBP'
    elif ext == 'gif':
        magic_ok = raw_bytes.startswith((b'GIF87a', b'GIF89a'))

    if not magic_ok:
        return False, '', '', f"Uploaded file content does not match '.{ext}' format."

    # Verify image structure with Pillow
    try:
        import io
        from PIL import Image
        with Image.open(io.BytesIO(raw_bytes)) as img:
            expected_fmt = _PILLOW_FORMAT_MAP[ext]
            if (img.format or '').upper() != expected_fmt:
                return False, '', '', f"Uploaded image content does not match '.{ext}' format."
            img.verify()
    except Exception:
        return False, '', '', "Uploaded image file could not be verified as a valid image."

    canonical_ext = 'jpg' if ext == 'jpeg' else ext
    return True, canonical_ext, canonical_mime, None


def parse_access_request_evidence_ref(raw_ref: str) -> tuple[str, str]:
    """
    Parse a stored GlobalAccessRequest.evidence_file reference safely.

    Returns:
        ('private', object_path) — object stored in `aetherspace-private` bucket
        ('legacy', object_path)  — legacy relative path under `MEDIA_ROOT/evidence/`
        ('invalid', '')          — empty, malformed, or path-traversal attempt
    """
    ref = (raw_ref or '').strip()
    if not ref or '\x00' in ref or '\\' in ref or '..' in ref:
        return 'invalid', ''

    if ref.startswith(PRIVATE_EVIDENCE_PREFIX):
        obj_path = ref[len(PRIVATE_EVIDENCE_PREFIX):].lstrip('/')
        if _PRIVATE_EVIDENCE_PATH_RE.match(obj_path):
            return 'private', obj_path
        return 'invalid', ''

    normalized = ref.lstrip('/')
    if _LEGACY_EVIDENCE_PATH_RE.match(normalized):
        return 'legacy', normalized
    return 'invalid', ''


def store_access_request_evidence(file_obj, user_id) -> tuple[str, str]:
    """
    Validate and upload access-request evidence fail-closed to `aetherspace-private`.
    Never falls back to public or local disk storage.

    Returns:
        (stored_ref, object_path) where stored_ref starts with 'private:'.
    """
    from django.core.exceptions import ValidationError

    is_valid, canonical_ext, canonical_mime, err_msg = validate_access_request_evidence(file_obj)
    if not is_valid:
        raise ValidationError(err_msg)

    private_bucket = SupabaseStorageService.get_private_bucket()
    safe_user_id = re.sub(r'[^A-Za-z0-9\-]', '', str(user_id)) or 'unknown'
    object_path = f"evidence/{safe_user_id}/{uuid.uuid4().hex}.{canonical_ext}"

    uploaded_path = SupabaseStorageService.upload_file(
        file_obj=file_obj,
        workspace_id='access-requests',
        filename=f"{uuid.uuid4().hex}.{canonical_ext}",
        content_type=canonical_mime,
        bucket=private_bucket,
        storage_path=object_path,
        allow_local_fallback=False,
        upsert=False,
    )
    return f"{PRIVATE_EVIDENCE_PREFIX}{uploaded_path}", uploaded_path


def cleanup_orphaned_access_request_evidence(
    object_path: str,
    workspace=None,
    reason: str = 'Orphaned access-request evidence cleanup after DB failure',
) -> bool:
    """
    Best-effort cleanup for an uploaded evidence object when DB persistence rolls back
    or an upload fails ambiguously (e.g. network timeout / HTTP 5xx).
    Requires explicit cloud confirmation so unconfigured/unavailable storage never
    reports a false-positive deletion. Must be called OUTSIDE any rolled-back transaction
    so durable PendingStorageDeletion enqueueing persists.
    """
    if not object_path:
        return True
    private_bucket = SupabaseStorageService.get_private_bucket()
    deleted = SupabaseStorageService.delete_file(
        object_path,
        bucket=private_bucket,
        allow_local=False,
        workspace=workspace,
        enqueue_on_failure=False,
        require_cloud_confirmation=True,
    )
    if not deleted:
        enqueue_pending_storage_deletion(
            bucket=private_bucket,
            storage_path=object_path,
            workspace=workspace,
            error_message=reason,
        )
    return deleted
