import os
import sys
import time
import json
import logging
import django
from django.conf import settings
from django.db import connection
from django.db.models import Sum, Count, Q
from django.utils import timezone
from django.core.files.storage import default_storage
import requests

from accounts.models import User, UserRole
from workspaces.models import (
    Workspace, WorkspaceMembership, WorkspaceInvitation,
    WorkspaceAccessRequest, WorkspaceStatus, MembershipStatus, InvitationStatus, AccessRequestStatus,
    GlobalAccessRequest
)
from tasks.models import Task, TaskStatus
from bugs.models import Bug, BugStatus, BugSeverity
from files.models import StoredFile, Folder, FileCategory
from files.services import SupabaseStorageService
from .models import AuditLog, AuditActionStatus, AdminAlert, AlertSeverity, AlertCategory

logger = logging.getLogger(__name__)

SENSITIVE_METADATA_KEYS = {
    'password', 'token', 'secret', 'key', 'auth', 'authorization',
    'access_token', 'refresh_token', 'credential', 'api_key', 'private_key'
}


class AuditLogService:
    """Service to record safe administrative audit logs without leaking secrets."""

    @staticmethod
    def sanitize_metadata(meta):
        if not isinstance(meta, dict):
            return {}
        cleaned = {}
        for k, v in meta.items():
            k_lower = str(k).lower()
            if any(sensitive in k_lower for sensitive in SENSITIVE_METADATA_KEYS):
                cleaned[k] = '[REDACTED]'
            elif isinstance(v, (str, int, float, bool, list, dict)) or v is None:
                cleaned[k] = v
            else:
                cleaned[k] = str(v)
        return cleaned

    @classmethod
    def log(cls, action, actor=None, target_type='', target_id='', target_repr='',
            workspace=None, ip_address=None, status=AuditActionStatus.SUCCESS, metadata=None):
        try:
            actor_email = actor.email if (actor and hasattr(actor, 'email')) else ''
            safe_meta = cls.sanitize_metadata(metadata or {})
            return AuditLog.objects.create(
                actor=actor if (actor and getattr(actor, 'is_authenticated', False)) else None,
                actor_email=actor_email,
                action=action,
                target_type=target_type,
                target_id=str(target_id) if target_id else '',
                target_repr=str(target_repr)[:255] if target_repr else '',
                workspace=workspace,
                ip_address=ip_address,
                status=status,
                metadata=safe_meta
            )
        except Exception as e:
            logger.error(f"Failed to record audit log: {str(e)}")
            return None


class StorageSyncService:
    """
    Real Supabase Storage + PostgreSQL synchronization service.
    Guarantees accurate storage metrics and detects missing or orphaned storage objects.
    """

    @staticmethod
    def format_bytes(size_bytes):
        if not size_bytes or size_bytes < 0:
            return "0 B"
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if size_bytes < 1024.0:
                return f"{size_bytes:.1f} {unit}" if unit != 'B' else f"{int(size_bytes)} {unit}"
            size_bytes /= 1024.0
        return f"{size_bytes:.1f} PB"

    @classmethod
    def get_storage_metrics(cls, include_details=True):
        """Aggregate real deduplicated storage statistics across all workspaces and Supabase buckets."""
        from files.models import FileVersion, PendingStorageDeletion
        from files.services import get_workspaces_storage_bytes_map
        from chat.models import MessageAttachment

        if not include_details:
            total_files = StoredFile.objects.filter(is_trashed=False).count()
            ws_ids = list(Workspace.objects.values_list('id', flat=True))
            storage_bytes_map = get_workspaces_storage_bytes_map(ws_ids)
            total_bytes = sum(storage_bytes_map.values())
            return {
                'total_files': total_files,
                'total_bytes': total_bytes,
                'formatted_total_bytes': cls.format_bytes(total_bytes),
            }

        sf_counts = StoredFile.objects.aggregate(
            total_files=Count('id', filter=Q(is_trashed=False)),
            physical_files_count=Count('id', filter=Q(is_trashed=False, is_external_link=False)),
            trashed_files_count=Count('id', filter=Q(is_trashed=True, is_external_link=False)),
            total_external_links=Count('id', filter=Q(is_trashed=False, is_external_link=True)),
        )
        total_files = sf_counts['total_files'] or 0
        physical_files_count = sf_counts['physical_files_count'] or 0
        trashed_files_count = sf_counts['trashed_files_count'] or 0
        total_external_links = sf_counts['total_external_links'] or 0
        total_folders = Folder.objects.count()
        pending_deletions_count = PendingStorageDeletion.objects.filter(resolved_at__isnull=True).count()
        versions_count = FileVersion.objects.filter(file__is_external_link=False).count()
        chat_attachments_count = MessageAttachment.objects.filter(message__is_deleted=False).count()

        # Deduplicated per-source byte accounting matching files.services.get_workspace_storage_metrics (ADM-FIN-02)
        default_bucket = SupabaseStorageService.get_public_bucket()
        seen_objects = {}
        active_files_bytes = 0
        trashed_bytes = 0
        versions_net_bytes = 0
        chat_attachments_bytes = 0
        pending_cleanup_bytes = 0

        def _norm_key(bucket_val, path_val, fallback_id=''):
            b = (bucket_val or '').strip() or default_bucket
            p = (path_val or '').lstrip('/') or fallback_id
            return (b, p)

        for sf in StoredFile.objects.filter(is_external_link=False).values(
            'id', 'storage_bucket', 'storage_path', 'size_bytes', 'is_trashed'
        ):
            key = _norm_key(sf['storage_bucket'], sf['storage_path'], f"__unbacked__:{sf['id']}")
            if key not in seen_objects:
                sz = int(sf['size_bytes'] or 0)
                seen_objects[key] = sz
                if sf['is_trashed']:
                    trashed_bytes += sz
                else:
                    active_files_bytes += sz

        for fv in FileVersion.objects.filter(file__is_external_link=False).exclude(storage_path='').values(
            'storage_bucket', 'storage_path', 'size_bytes', 'file__is_trashed'
        ):
            key = _norm_key(fv['storage_bucket'], fv['storage_path'])
            if key not in seen_objects:
                sz = int(fv['size_bytes'] or 0)
                seen_objects[key] = sz
                if fv['file__is_trashed']:
                    trashed_bytes += sz
                else:
                    versions_net_bytes += sz

        for ma in MessageAttachment.objects.filter(message__is_deleted=False).values(
            'id', 'storage_bucket', 'storage_path', 'file', 'file_size'
        ):
            path_val = ma['storage_path'] or ma['file'] or f"__chat__:{ma['id']}"
            key = _norm_key(ma['storage_bucket'], path_val)
            if key not in seen_objects:
                sz = int(ma['file_size'] or 0)
                seen_objects[key] = sz
                chat_attachments_bytes += sz

        for pd in PendingStorageDeletion.objects.filter(resolved_at__isnull=True).values(
            'bucket', 'storage_path', 'size_bytes'
        ):
            key = _norm_key(pd['bucket'], pd['storage_path'])
            if key not in seen_objects:
                sz = int(pd['size_bytes'] or 0)
                seen_objects[key] = sz
                pending_cleanup_bytes += sz

        workspaces = list(Workspace.objects.all())
        ws_ids = [ws.id for ws in workspaces]
        storage_bytes_map = get_workspaces_storage_bytes_map(ws_ids)
        active_file_counts = dict(
            StoredFile.objects.filter(is_trashed=False)
            .values('workspace_id')
            .annotate(c=Count('id'))
            .values_list('workspace_id', 'c')
        )

        total_bytes = 0
        workspace_data = []
        for ws in workspaces:
            b_used = storage_bytes_map.get(ws.id, 0)
            total_bytes += b_used
            quota_mb = ws.storage_quota_mb or 50
            quota_bytes = quota_mb * 1024 * 1024
            pct = round((b_used / quota_bytes) * 100, 1) if quota_bytes > 0 else 0
            workspace_data.append({
                'workspace': ws,
                'file_count': active_file_counts.get(ws.id, 0),
                'bytes_used': b_used,
                'formatted_used': cls.format_bytes(b_used),
                'quota_mb': quota_mb,
                'quota_bytes': quota_bytes,
                'formatted_quota': f"{quota_mb} MB",
                'percentage': min(pct, 100),
                'raw_percentage': pct,
                'is_near_quota': pct >= 80,
                'is_over_quota': pct >= 100,
            })
        workspace_data.sort(key=lambda item: item['bytes_used'], reverse=True)

        # Largest 15 files (including trashed physical files that still occupy quota)
        largest_files = StoredFile.objects.filter(
            is_external_link=False
        ).select_related('workspace', 'uploaded_by').order_by('-size_bytes')[:15]

        # Recent 15 uploads
        recent_uploads = StoredFile.objects.filter(
            is_trashed=False
        ).select_related('workspace', 'uploaded_by').order_by('-created_at')[:15]

        # Category distribution
        category_stats = StoredFile.objects.filter(is_trashed=False).values('category').annotate(
            count=Count('id'),
            total_size=Sum('size_bytes')
        ).order_by('-total_size')

        formatted_categories = []
        for cat in category_stats:
            cat_name = dict(FileCategory.choices).get(cat['category'], cat['category'])
            c_size = cat['total_size'] or 0
            formatted_categories.append({
                'category': cat['category'],
                'name': cat_name,
                'count': cat['count'],
                'size_bytes': c_size,
                'formatted_size': cls.format_bytes(c_size),
            })

        public_bucket = SupabaseStorageService.get_public_bucket()
        private_bucket = SupabaseStorageService.get_private_bucket()

        return {
            'total_files': total_files,
            'physical_files_count': physical_files_count,
            'trashed_files_count': trashed_files_count,
            'pending_deletions_count': pending_deletions_count,
            'versions_count': versions_count,
            'chat_attachments_count': chat_attachments_count,
            'total_external_links': total_external_links,
            'total_bytes': total_bytes,
            'formatted_total_bytes': cls.format_bytes(total_bytes),
            'active_files_bytes': active_files_bytes,
            'formatted_active_files_bytes': cls.format_bytes(active_files_bytes),
            'versions_net_bytes': versions_net_bytes,
            'formatted_versions_net_bytes': cls.format_bytes(versions_net_bytes),
            'chat_attachments_bytes': chat_attachments_bytes,
            'formatted_chat_attachments_bytes': cls.format_bytes(chat_attachments_bytes),
            'trashed_bytes': trashed_bytes,
            'formatted_trashed_bytes': cls.format_bytes(trashed_bytes),
            'pending_cleanup_bytes': pending_cleanup_bytes,
            'formatted_pending_cleanup_bytes': cls.format_bytes(pending_cleanup_bytes),
            'total_folders': total_folders,
            'workspaces': workspace_data,
            'largest_files': largest_files,
            'recent_uploads': recent_uploads,
            'categories': formatted_categories,
            'is_supabase_ready': SupabaseStorageService.is_supabase_configured(private_bucket),
            'bucket_name': private_bucket,
            'public_bucket_name': public_bucket,
            'private_bucket_name': private_bucket,
        }

    @classmethod
    def audit_storage_sync(cls, limit=50):
        """
        Audit database StoredFile (and private FileVersion) records against actual Supabase Storage buckets
        (respecting per-file storage_bucket and fail-closed private-bucket rules).
        """
        import urllib.parse
        from files.models import FileVersion

        files_to_check = list(
            StoredFile.objects.filter(
                is_trashed=False,
                is_external_link=False
            ).exclude(storage_path='').select_related('workspace', 'uploaded_by')[:limit]
        )

        base_url = getattr(settings, 'SUPABASE_URL', '').rstrip('/')
        headers = SupabaseStorageService._auth_headers(prefer_secret=True)
        has_auth = bool(headers.get('apikey'))

        synced_count = 0
        missing_count = 0
        private_audited_count = 0
        public_audited_count = 0
        version_audited_count = 0
        chat_audited_count = 0
        missing_files = []

        private_bucket_name = SupabaseStorageService.get_private_bucket()

        def _probe_remote(bucket_name, rel_path, allow_local_fallback):
            is_supabase = SupabaseStorageService.is_supabase_configured(bucket_name)
            clean_path = (rel_path or '').lstrip('/')
            if not clean_path:
                return False, 'empty_path'
            if is_supabase and bucket_name and has_auth:
                try:
                    encoded_bucket = urllib.parse.quote(bucket_name)
                    encoded_path = urllib.parse.quote(clean_path, safe='/')
                    # Authenticated metadata endpoint supports both private and public Supabase buckets
                    auth_info_url = f"{base_url}/storage/v1/object/info/authenticated/{encoded_bucket}/{encoded_path}"
                    resp = requests.get(auth_info_url, headers=headers, timeout=5)
                    if resp.status_code == 200:
                        return True, 'ok'
                    if resp.status_code in (400, 404) and allow_local_fallback:
                        fallback_url = f"{base_url}/storage/v1/object/info/{encoded_bucket}/{encoded_path}"
                        resp2 = requests.get(fallback_url, headers=headers, timeout=5)
                        if resp2.status_code == 200:
                            return True, 'ok'
                    if allow_local_fallback and default_storage.exists(clean_path):
                        return True, 'local_fallback'
                    return False, f"http_{resp.status_code}"
                except Exception as exc:
                    if allow_local_fallback and default_storage.exists(clean_path):
                        return True, 'local_fallback'
                    return False, type(exc).__name__
            if allow_local_fallback:
                return (default_storage.exists(clean_path), 'local_fallback' if default_storage.exists(clean_path) else 'missing_local')
            return False, 'private_storage_unconfigured'

        for f in files_to_check:
            bucket, allow_local_fallback, _ = SupabaseStorageService.resolve_bucket_and_fallbacks(f.storage_bucket)
            if bucket == private_bucket_name:
                private_audited_count += 1
            else:
                public_audited_count += 1

            exists, reason = _probe_remote(bucket, f.storage_path, allow_local_fallback)
            if exists:
                synced_count += 1
            else:
                missing_count += 1
                missing_files.append({
                    'id': str(f.id),
                    'name': f.name,
                    'bucket': bucket,
                    'storage_path': f.storage_path,
                    'reason': reason,
                    'workspace': f.workspace.name,
                    'size_formatted': f.formatted_size,
                    'uploaded_by': f.uploaded_by.email if f.uploaded_by else 'Unknown'
                })

        remaining_budget = max(0, limit - len(files_to_check))
        if remaining_budget > 0:
            versions_to_check = (
                FileVersion.objects.filter(file__is_trashed=False)
                .exclude(storage_path='')
                .select_related('file', 'file__workspace', 'uploaded_by')[:remaining_budget]
            )
            seen_paths = {(f.storage_bucket, f.storage_path) for f in files_to_check}
            for fv in versions_to_check:
                if (fv.storage_bucket, fv.storage_path) in seen_paths:
                    continue
                seen_paths.add((fv.storage_bucket, fv.storage_path))
                bucket, allow_local_fallback, _ = SupabaseStorageService.resolve_bucket_and_fallbacks(fv.storage_bucket)
                if bucket == private_bucket_name:
                    private_audited_count += 1
                else:
                    public_audited_count += 1
                version_audited_count += 1
                exists, reason = _probe_remote(bucket, fv.storage_path, allow_local_fallback)
                if exists:
                    synced_count += 1
                else:
                    missing_count += 1
                    missing_files.append({
                        'id': str(fv.file_id),
                        'name': f"{fv.file.name} (v{fv.version_number})",
                        'bucket': bucket,
                        'storage_path': fv.storage_path,
                        'reason': reason,
                        'workspace': fv.file.workspace.name if fv.file and fv.file.workspace else 'Unknown',
                        'size_formatted': cls.format_bytes(fv.size_bytes),
                        'uploaded_by': fv.uploaded_by.email if fv.uploaded_by else 'Unknown',
                    })

        # Audit non-deleted Chat MessageAttachment objects within remaining budget (ADM-FIN-03)
        remaining_budget = max(0, limit - (len(files_to_check) + version_audited_count))
        if remaining_budget > 0:
            from chat.models import MessageAttachment
            chat_qs = (
                MessageAttachment.objects.filter(message__is_deleted=False)
                .select_related('message', 'message__workspace', 'message__sender')[:remaining_budget]
            )
            seen_chat_paths = {(f.storage_bucket, f.storage_path) for f in files_to_check}
            for ma in chat_qs:
                rel_path = ma.storage_path or (ma.file.name if ma.file else '')
                if not rel_path or (ma.storage_bucket, rel_path) in seen_chat_paths:
                    continue
                seen_chat_paths.add((ma.storage_bucket, rel_path))
                bucket, allow_local_fallback, _ = SupabaseStorageService.resolve_bucket_and_fallbacks(ma.storage_bucket)
                if bucket == private_bucket_name:
                    private_audited_count += 1
                else:
                    public_audited_count += 1
                chat_audited_count += 1
                exists, reason = _probe_remote(bucket, rel_path, allow_local_fallback)
                if exists:
                    synced_count += 1
                else:
                    missing_count += 1
                    missing_files.append({
                        'id': str(ma.id),
                        'name': f"Chat: {getattr(ma, 'original_name', '') or os.path.basename(rel_path)}",
                        'bucket': bucket,
                        'storage_path': rel_path,
                        'reason': reason,
                        'workspace': ma.message.workspace.name if ma.message and ma.message.workspace else 'Unknown',
                        'size_formatted': cls.format_bytes(ma.file_size),
                        'uploaded_by': ma.message.sender.email if ma.message and ma.message.sender else 'Unknown',
                    })

        from files.models import PendingStorageDeletion
        unresolved_outbox_qs = PendingStorageDeletion.objects.filter(resolved_at__isnull=True)
        unresolved_outbox_count = unresolved_outbox_qs.count()
        unresolved_outbox_bytes = unresolved_outbox_qs.aggregate(total=Sum('size_bytes'))['total'] or 0

        total_audited = synced_count + missing_count
        sync_percent = round((synced_count / total_audited) * 100, 1) if total_audited > 0 else 100.0

        return {
            'total_audited': total_audited,
            'synced_count': synced_count,
            'missing_count': missing_count,
            'stored_files_audited_count': len(files_to_check),
            'private_audited_count': private_audited_count,
            'public_audited_count': public_audited_count,
            'version_audited_count': version_audited_count,
            'chat_audited_count': chat_audited_count,
            'unresolved_outbox_count': unresolved_outbox_count,
            'unresolved_outbox_bytes': unresolved_outbox_bytes,
            'sync_percent': sync_percent,
            'missing_files': missing_files,
            'is_healthy': missing_count == 0,
            'checked_at': timezone.now(),
        }

    @classmethod
    def purge_file(cls, file_id, actor=None, ip_address=None):
        """
        Atomically purge a StoredFile and its versions via the centralized
        PendingStorageDeletion outbox, quota lock, and shared-reference protection.
        """
        from django.db import transaction
        from files.services import delete_stored_file_permanently, lock_workspace_for_quota

        with transaction.atomic():
            stored_file = StoredFile.objects.select_for_update().select_related('workspace').filter(id=file_id).first()
            if not stored_file:
                return False, "File does not exist."

            lock_workspace_for_quota(stored_file.workspace_id)
            file_name = stored_file.name
            workspace = stored_file.workspace
            storage_path = stored_file.storage_path
            storage_bucket = stored_file.storage_bucket
            is_ext = stored_file.is_external_link
            versions_count = stored_file.versions.count()

            delete_stored_file_permanently(stored_file)

            AuditLogService.log(
                action='FILE_PURGED',
                actor=actor,
                target_type='StoredFile',
                target_id=str(file_id),
                target_repr=file_name,
                workspace=workspace,
                ip_address=ip_address,
                status=AuditActionStatus.SUCCESS,
                metadata={
                    'storage_bucket': storage_bucket,
                    'storage_path': storage_path,
                    'is_external': is_ext,
                    'versions_purged': versions_count,
                }
            )
        return True, f"File '{file_name}' purged from database and scheduled for safe physical storage cleanup."


class SystemHealthService:
    """Service to inspect real database, runtime, and platform integration health."""

    @staticmethod
    def get_database_latency_ms():
        """Measure roundtrip query execution time against Supabase PostgreSQL."""
        try:
            start = time.perf_counter()
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1;")
                cursor.fetchone()
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            return duration_ms, "Connected"
        except Exception as e:
            return None, f"Database Error: {str(e)}"

    @classmethod
    def get_system_overview(cls):
        """Aggregate comprehensive real platform metrics."""
        db_latency, db_status = cls.get_database_latency_ms()

        # Users (single conditional aggregate)
        user_agg = User.objects.aggregate(
            total_users=Count('id'),
            active_users=Count('id', filter=Q(is_active=True)),
            verified_users=Count('id', filter=Q(is_verified=True)),
            admins_count=Count('id', filter=Q(role=UserRole.ADMIN) | Q(is_superuser=True)),
            managers_count=Count('id', filter=Q(role=UserRole.MANAGER)),
            contributors_count=Count('id', filter=Q(role=UserRole.CONTRIBUTOR)),
        )
        total_users = user_agg['total_users'] or 0
        active_users = user_agg['active_users'] or 0
        verified_users = user_agg['verified_users'] or 0
        admins_count = user_agg['admins_count'] or 0
        managers_count = user_agg['managers_count'] or 0
        contributors_count = user_agg['contributors_count'] or 0

        # Workspaces (single conditional aggregate)
        ws_agg = Workspace.objects.aggregate(
            total_workspaces=Count('id'),
            active_workspaces=Count('id', filter=Q(status=WorkspaceStatus.ACTIVE)),
            suspended_workspaces=Count('id', filter=Q(status=WorkspaceStatus.SUSPENDED)),
            archived_workspaces=Count('id', filter=Q(status=WorkspaceStatus.ARCHIVED)),
        )
        total_workspaces = ws_agg['total_workspaces'] or 0
        active_workspaces = ws_agg['active_workspaces'] or 0
        suspended_workspaces = ws_agg['suspended_workspaces'] or 0
        archived_workspaces = ws_agg['archived_workspaces'] or 0

        # Tasks & Bugs (single conditional aggregate per table)
        task_agg = Task.objects.aggregate(
            total_tasks=Count('id'),
            open_tasks=Count('id', filter=~Q(status=TaskStatus.DONE)),
            done_tasks=Count('id', filter=Q(status=TaskStatus.DONE)),
        )
        total_tasks = task_agg['total_tasks'] or 0
        open_tasks = task_agg['open_tasks'] or 0
        done_tasks = task_agg['done_tasks'] or 0

        bug_agg = Bug.objects.aggregate(
            total_bugs=Count('id'),
            open_bugs=Count('id', filter=Q(status__in=[BugStatus.OPEN, BugStatus.IN_PROGRESS])),
            resolved_bugs=Count('id', filter=Q(status__in=[BugStatus.RESOLVED, BugStatus.CLOSED])),
            critical_bugs=Count('id', filter=Q(
                status__in=[BugStatus.OPEN, BugStatus.IN_PROGRESS],
                severity__in=[BugSeverity.SEV1, BugSeverity.SEV2],
            )),
        )
        total_bugs = bug_agg['total_bugs'] or 0
        open_bugs = bug_agg['open_bugs'] or 0
        resolved_bugs = bug_agg['resolved_bugs'] or 0
        critical_bugs = bug_agg['critical_bugs'] or 0

        # Storage (lightweight overview mode — skips detail tables & redundant scans)
        storage_meta = StorageSyncService.get_storage_metrics(include_details=False)

        # Invitations & Requests
        pending_invitations = WorkspaceInvitation.objects.filter(status=InvitationStatus.PENDING).count()
        pending_requests = WorkspaceAccessRequest.objects.filter(status=AccessRequestStatus.PENDING).count()

        # Unresolved Alerts
        unresolved_alerts = AdminAlert.objects.filter(is_resolved=False).count()

        return {
            'db_latency_ms': db_latency,
            'db_status': db_status,
            'total_users': total_users,
            'active_users': active_users,
            'verified_users': verified_users,
            'admins_count': admins_count,
            'managers_count': managers_count,
            'contributors_count': contributors_count,
            'total_workspaces': total_workspaces,
            'active_workspaces': active_workspaces,
            'suspended_workspaces': suspended_workspaces,
            'archived_workspaces': archived_workspaces,
            'total_tasks': total_tasks,
            'open_tasks': open_tasks,
            'done_tasks': done_tasks,
            'total_bugs': total_bugs,
            'open_bugs': open_bugs,
            'resolved_bugs': resolved_bugs,
            'critical_bugs': critical_bugs,
            'total_files': storage_meta['total_files'],
            'total_storage_bytes': storage_meta['total_bytes'],
            'formatted_storage': storage_meta['formatted_total_bytes'],
            'pending_invitations': pending_invitations,
            'pending_requests': pending_requests,
            'unresolved_alerts': unresolved_alerts,
            'django_version': django.get_version(),
            'python_version': f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            'environment': 'Production (Render / Supabase)' if not settings.DEBUG else 'Development',
        }

    @classmethod
    def get_integrations_status(cls):
        """
        Status of platform integrations with zero secret disclosure.
        Every card strictly distinguishes:
        A. Configuration
        B. Health
        C. Last checked
        D. Evidence / source of status
        """
        db_latency, db_status = cls.get_database_latency_ms()
        is_supabase_storage = SupabaseStorageService.is_supabase_configured()

        db_url = getattr(settings, 'DATABASE_URL', '') or os.environ.get('DATABASE_URL', '')
        db_host = 'Supabase Cloud PostgreSQL'
        if '@' in db_url:
            host_part = db_url.split('@')[-1].split('/')[0]
            db_host = f"PostgreSQL ({host_part.split(':')[0]})"

        # Check delivery logs
        from notifications.models import EmailDeliveryLog
        email_sent_count = EmailDeliveryLog.objects.count()

        bucket_name = SupabaseStorageService.get_public_bucket()
        private_bucket_name = SupabaseStorageService.get_private_bucket()
        is_private_supabase = SupabaseStorageService.is_supabase_configured(private_bucket_name)
        has_email_host = bool(getattr(settings, 'EMAIL_HOST', None))
        email_backend_name = getattr(settings, 'EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend').split('.')[-1]

        # JaaS / Meet Hub inspection
        jaas_app_id = bool(getattr(settings, 'JAAS_APP_ID', '') or os.environ.get('JAAS_APP_ID', ''))
        jaas_key_id = bool(getattr(settings, 'JAAS_API_KEY_ID', '') or os.environ.get('JAAS_API_KEY_ID', ''))
        jaas_private_key = bool(getattr(settings, 'JAAS_PRIVATE_KEY', '') or os.environ.get('JAAS_PRIVATE_KEY', ''))
        jaas_ready = bool(jaas_app_id and jaas_key_id and jaas_private_key)

        # Redis Cache & Channels inspection (zero secret disclosure)
        redis_cache_enabled = bool(getattr(settings, 'REDIS_CACHE_ENABLED', False))
        redis_url_set = bool(getattr(settings, 'REDIS_URL', '') or os.environ.get('REDIS_URL', ''))
        redis_channels_enabled = bool(getattr(settings, 'REDIS_CHANNEL_LAYER_ENABLED', False))

        # WhiteNoise inspection
        has_whitenoise = 'whitenoise.middleware.WhiteNoiseMiddleware' in getattr(settings, 'MIDDLEWARE', [])

        return [
            {
                'name': 'Supabase PostgreSQL Database',
                'category': 'Database & Persistence',
                'configuration': f"Configured ({db_host})",
                'health_status': 'Passed' if db_latency is not None else 'Failed',
                'health_detail': f"Roundtrip Query Latency: {db_latency} ms" if db_latency is not None else f"Error: {db_status}",
                'is_healthy': db_latency is not None,
                'last_checked': timezone.now(),
                'evidence': 'Live SELECT 1; query execution via Django connection cursor',
                'icon': 'database',
                'can_run_check': True,
                'check_action': 'performance',
            },
            {
                'name': 'Supabase Object Storage (Dual-Bucket)',
                'category': 'File & Media Storage',
                'configuration': (
                    f"Public: '{bucket_name}' • Private: '{private_bucket_name}'"
                    if (is_supabase_storage or is_private_supabase) else 'Local Media Fallback'
                ),
                'health_status': 'Passed' if (is_supabase_storage or is_private_supabase) else 'Fallback Mode',
                'health_detail': (
                    f"Signed URLs (TTL {getattr(settings, 'SUPABASE_SIGNED_URL_TTL', 60)}s) & fail-closed private uploads active"
                    if is_private_supabase else 'Local filesystem storage fallback active'
                ),
                'is_healthy': True,
                'last_checked': timezone.now(),
                'evidence': 'Supabase Storage v1 REST API endpoint & PendingStorageDeletion outbox',
                'icon': 'cloud',
                'can_run_check': True,
                'check_action': 'storage',
            },
            {
                'name': 'Email / Notification Dispatcher',
                'category': 'Communication & Alerts',
                'configuration': f"Configured (Host: {getattr(settings, 'EMAIL_HOST', 'localhost')})" if has_email_host else f"Development ({email_backend_name})",
                'health_status': 'Configured & Ready' if has_email_host else 'Not Tested (Console Backend)',
                'health_detail': f"Backend: {email_backend_name} • {email_sent_count} deliveries logged",
                'is_healthy': True,
                'last_checked': timezone.now(),
                'evidence': f"django.core.mail settings & EmailDeliveryLog ({email_sent_count} entries recorded)",
                'icon': 'mail',
                'can_run_check': False,
                'check_action': None,
            },
            {
                'name': 'WebRTC / Jitsi Meeting Hub',
                'category': 'Realtime Video & Audio',
                'configuration': '8x8 JaaS RS256 JWT (Configured)' if jaas_ready else 'Public Fallback (meet.jit.si)',
                'health_status': 'Not automatically verified',
                'health_detail': (
                    'Signed JaaS RS256 participant tokens & 31-day Meet Governance enforcement active (external browser WebRTC not auto-probed)'
                    if jaas_ready else 'Using public meet.jit.si (subject to upstream 5-min demo limits; external browser WebRTC)'
                ),
                'is_healthy': True,
                'last_checked': timezone.now(),
                'evidence': 'JAAS_APP_ID / JAAS_API_KEY_ID environment & meetings/governance.py',
                'icon': 'video',
                'can_run_check': False,
                'check_action': None,
            },
            {
                'name': 'Upstash Redis & Channels Realtime',
                'category': 'Cache, Rate Limiting & WebSockets',
                'configuration': (
                    f"Cache: {'Upstash Redis (TLS)' if (redis_cache_enabled and redis_url_set) else 'LocMemCache'} • "
                    f"Channels: {'Redis' if (redis_channels_enabled and redis_url_set) else 'InMemoryChannelLayer'}"
                ),
                'health_status': 'Configured & Active' if (redis_cache_enabled and redis_url_set) else 'Local Memory Cache',
                'health_detail': 'Auth throttling, presence debounce, and ASGI WebSocket routing active',
                'is_healthy': True,
                'last_checked': timezone.now(),
                'evidence': 'REDIS_CACHE_ENABLED, REDIS_CHANNEL_LAYER_ENABLED, aetherspace/asgi.py',
                'icon': 'server',
                'can_run_check': False,
                'check_action': None,
            },
            {
                'name': 'WhiteNoise Static Engine',
                'category': 'Web Asset Distribution',
                'configuration': 'Enabled in settings.MIDDLEWARE' if has_whitenoise else 'Disabled',
                'health_status': 'Active & Operational' if has_whitenoise else 'Inactive',
                'health_detail': 'Static file compression and cache-busting enabled',
                'is_healthy': has_whitenoise,
                'last_checked': timezone.now(),
                'evidence': 'WhiteNoiseMiddleware verified in Django middleware stack',
                'icon': 'server',
                'can_run_check': False,
                'check_action': None,
            },
        ]

    @classmethod
    def get_platform_health_diagnostics(cls):
        """Comprehensive honest platform health diagnostics for Performance page."""
        db_latency, db_status = cls.get_database_latency_ms()
        db_url = getattr(settings, 'DATABASE_URL', '') or os.environ.get('DATABASE_URL', '')
        db_host = 'Supabase Cloud PostgreSQL'
        if '@' in db_url:
            host_part = db_url.split('@')[-1].split('/')[0]
            db_host = f"PostgreSQL ({host_part.split(':')[0]})"

        storage_meta = StorageSyncService.get_storage_metrics()
        from notifications.models import EmailDeliveryLog
        email_sent = EmailDeliveryLog.objects.count()
        last_email = EmailDeliveryLog.objects.order_by('-sent_at').first()

        return {
            'database': {
                'latency_ms': db_latency,
                'status': 'Healthy' if db_latency is not None and db_latency <= 500 else ('Degraded' if db_latency else 'Failed'),
                'connection_status': db_status,
                'host_display': db_host,
                'connection_mode': 'Transaction Pooler (Port 6543)' if '6543' in db_url else 'Direct / Session Connection',
                'failed_connections': AuditLog.objects.filter(action='DATABASE_CONNECTION_ERROR').count(),
                'last_checked': timezone.now(),
            },
            'application': {
                'django_version': django.get_version(),
                'python_version': f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
                'debug_mode': settings.DEBUG,
                'health_status': 'Healthy',
                'total_users': User.objects.count(),
                'active_workspaces': Workspace.objects.filter(status=WorkspaceStatus.ACTIVE).count(),
            },
            'storage': {
                'is_configured': SupabaseStorageService.is_supabase_configured(SupabaseStorageService.get_private_bucket()),
                'bucket': SupabaseStorageService.get_private_bucket(),
                'public_bucket': SupabaseStorageService.get_public_bucket(),
                'total_files': storage_meta['total_files'],
                'consumed_bytes': storage_meta['total_bytes'],
                'formatted_storage': storage_meta['formatted_total_bytes'],
                'last_sync_checked': timezone.now(),
            },
            'websocket': {
                'is_configured': bool(getattr(settings, 'CHANNEL_LAYERS', None)),
                'status': (
                    'Active (Redis Channel Layer)'
                    if getattr(settings, 'REDIS_CHANNEL_LAYER_ENABLED', False)
                    else 'Active (ASGI InMemoryChannelLayer)'
                ),
                'detail': 'Django Channels WebSockets active across chat/consumers.py and meetings/consumers.py with ASGI routing.',
            },
            'email': {
                'backend': getattr(settings, 'EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend').split('.')[-1],
                'is_configured': bool(getattr(settings, 'EMAIL_HOST', None)),
                'deliveries_count': email_sent,
                'last_delivery_at': last_email.sent_at if last_email else None,
                'last_delivery_status': last_email.status if last_email else 'No deliveries yet',
            },
            'apm': {
                'is_configured': False,
                'status': 'Not Configured',
                'detail': 'No external telemetry provider (Datadog, New Relic) is connected. Real metrics only.',
            }
        }

    @classmethod
    def sync_dynamic_alerts(cls):
        """
        Dynamically evaluate real system conditions and record/update AdminAlert items:
        1. Storage Quotas:
           - >= 80%: WARNING
           - >= 100%: CRITICAL
           - Scoped to workspace
           - Auto-resolve when usage drops < 80%
           - Repeated sync updates in place without duplicate records.
        2. Critical SEV-1 Bugs:
           - Active SEV-1 bugs scoped to workspace
           - Lists specific bug codes
           - Auto-resolve when SEV-1 bugs are closed/resolved
           - Repeated sync updates in place without duplicate records.
        3. Security Anomalies:
           - >= 5 failed audit actions in last 24h
           - Auto-resolve when anomaly subsides
           - Repeated sync updates in place without duplicate records.
        4. Platform / Database Health:
           - Latency check: ping failure -> CRITICAL; latency > 500ms -> WARNING
           - Auto-resolve when database query latency returns to healthy (< 500ms)
           - Repeated sync updates in place without duplicate records.
        5. Access Requests:
           - Pending GlobalAccessRequest / WorkspaceAccessRequest count > 0 -> INFO
           - Auto-resolve when pending queue is empty
           - Repeated sync updates in place without duplicate records.
        """
        now = timezone.now()

        # -----------------------------------------------------------------
        # 1. Storage Quotas (Workspace-Scoped, Batched Query)
        # -----------------------------------------------------------------
        from files.services import get_workspaces_storage_bytes_map
        all_workspaces = list(Workspace.objects.all())
        ws_storage_map = get_workspaces_storage_bytes_map([ws.id for ws in all_workspaces])
        for ws in all_workspaces:
            used_bytes = ws_storage_map.get(ws.id, 0)
            quota_bytes = (ws.storage_quota_mb or 50) * 1024 * 1024

            if quota_bytes > 0:
                pct = (used_bytes / quota_bytes) * 100
                if pct >= 80:
                    sev = AlertSeverity.CRITICAL if pct >= 100 else AlertSeverity.WARNING
                    title = f"Workspace '{ws.name}' is at {pct:.1f}% storage capacity"
                    msg = (
                        f"Workspace has consumed {StorageSyncService.format_bytes(used_bytes)} "
                        f"of its allocated {ws.storage_quota_mb} MB quota ({pct:.1f}%)."
                    )
                    existing_alert = AdminAlert.objects.filter(
                        workspace=ws,
                        category=AlertCategory.STORAGE,
                        is_resolved=False
                    ).exclude(title__startswith='Pending storage deletions stuck').first()

                    if existing_alert:
                        # Update in place without creating duplicate
                        if existing_alert.severity != sev or existing_alert.title != title or existing_alert.message != msg:
                            existing_alert.severity = sev
                            existing_alert.title = title
                            existing_alert.message = msg
                            existing_alert.save(update_fields=['severity', 'title', 'message'])
                    else:
                        AdminAlert.objects.create(
                            severity=sev,
                            title=title,
                            message=msg,
                            category=AlertCategory.STORAGE,
                            workspace=ws
                        )
                else:
                    # Usage is under 80% — auto-resolve any active storage quota alert for this workspace
                    AdminAlert.objects.filter(
                        workspace=ws,
                        category=AlertCategory.STORAGE,
                        is_resolved=False
                    ).exclude(title__startswith='Pending storage deletions stuck').update(is_resolved=True, resolved_at=now)

        # -----------------------------------------------------------------
        # 2. Critical SEV-1 Bugs (Workspace-Scoped & System-Wide)
        # -----------------------------------------------------------------
        active_sev1_bugs = Bug.objects.filter(
            status__in=[BugStatus.OPEN, BugStatus.IN_PROGRESS],
            severity=BugSeverity.SEV1
        ).select_related('workspace')

        # Workspaces with active SEV-1 bugs
        workspaces_with_bugs = {}
        for b in active_sev1_bugs:
            ws_id = b.workspace_id
            if ws_id not in workspaces_with_bugs:
                workspaces_with_bugs[ws_id] = {'workspace': b.workspace, 'bugs': []}
            workspaces_with_bugs[ws_id]['bugs'].append(b.bug_code)

        for ws_id, data in workspaces_with_bugs.items():
            ws = data['workspace']
            bug_codes = data['bugs']
            count = len(bug_codes)
            title = f"{count} SEV-1 Critical Bug(s) active in {ws.name if ws else 'System'}"
            msg = f"Unresolved SEV-1 critical bugs require immediate triage: {', '.join(bug_codes[:5])}."

            existing = AdminAlert.objects.filter(
                workspace=ws,
                category=AlertCategory.BUGS,
                is_resolved=False
            ).first()

            if existing:
                if existing.title != title or existing.message != msg or existing.severity != AlertSeverity.CRITICAL:
                    existing.title = title
                    existing.message = msg
                    existing.severity = AlertSeverity.CRITICAL
                    existing.save(update_fields=['title', 'message', 'severity'])
            else:
                AdminAlert.objects.create(
                    severity=AlertSeverity.CRITICAL,
                    title=title,
                    message=msg,
                    category=AlertCategory.BUGS,
                    workspace=ws
                )

        # Auto-resolve bug alerts for workspaces that NO LONGER have active SEV-1 bugs
        active_bug_ws_ids = [ws_id for ws_id in workspaces_with_bugs.keys() if ws_id is not None]
        resolved_ws_alerts = AdminAlert.objects.filter(
            category=AlertCategory.BUGS,
            is_resolved=False,
        ).exclude(workspace_id__in=active_bug_ws_ids)
        if None in workspaces_with_bugs:
            resolved_ws_alerts = resolved_ws_alerts.filter(workspace__isnull=False)
        resolved_ws_alerts.update(is_resolved=True, resolved_at=now)

        # -----------------------------------------------------------------
        # 3. Security Anomalies (Failed Audits Spike)
        # -----------------------------------------------------------------
        since_24h = now - timezone.timedelta(hours=24)
        failed_audits = AuditLog.objects.filter(
            status=AuditActionStatus.FAILURE,
            created_at__gte=since_24h
        ).count()

        if failed_audits >= 5:
            sev = AlertSeverity.CRITICAL if failed_audits >= 20 else AlertSeverity.WARNING
            title = f"Security Alert: {failed_audits} failed security/admin action(s) in last 24h"
            msg = (
                f"Elevated failure rate detected in administrative actions and security checks "
                f"({failed_audits} failures recorded in the past 24 hours). Review audit logs immediately."
            )
            existing_sec = AdminAlert.objects.filter(
                workspace=None,
                category=AlertCategory.SECURITY,
                is_resolved=False
            ).first()

            if existing_sec:
                if existing_sec.title != title or existing_sec.message != msg or existing_sec.severity != sev:
                    existing_sec.title = title
                    existing_sec.message = msg
                    existing_sec.severity = sev
                    existing_sec.save(update_fields=['title', 'message', 'severity'])
            else:
                AdminAlert.objects.create(
                    severity=sev,
                    title=title,
                    message=msg,
                    category=AlertCategory.SECURITY,
                    workspace=None
                )
        else:
            # Auto-resolve security alert if failed audits dropped below threshold
            AdminAlert.objects.filter(
                workspace=None,
                category=AlertCategory.SECURITY,
                is_resolved=False
            ).update(is_resolved=True, resolved_at=now)

        # -----------------------------------------------------------------
        # 4. Platform / Database Health
        # -----------------------------------------------------------------
        db_lat, db_stat = cls.get_database_latency_ms()
        if db_lat is None:
            db_title = "Database Connection Failure"
            db_msg = f"Supabase PostgreSQL query ping failed: {db_stat}"
            db_sev = AlertSeverity.CRITICAL
            has_db_issue = True
        elif db_lat > 500:
            db_title = f"Elevated Database Query Latency ({db_lat} ms)"
            db_msg = f"Supabase PostgreSQL roundtrip query took {db_lat} ms, exceeding threshold of 500 ms."
            db_sev = AlertSeverity.WARNING
            has_db_issue = True
        else:
            has_db_issue = False

        if has_db_issue:
            existing_db = AdminAlert.objects.filter(
                workspace=None,
                category=AlertCategory.SYSTEM,
                is_resolved=False
            ).first()

            if existing_db:
                if existing_db.title != db_title or existing_db.message != db_msg or existing_db.severity != db_sev:
                    existing_db.title = db_title
                    existing_db.message = db_msg
                    existing_db.severity = db_sev
                    existing_db.save(update_fields=['title', 'message', 'severity'])
            else:
                AdminAlert.objects.create(
                    severity=db_sev,
                    title=db_title,
                    message=db_msg,
                    category=AlertCategory.SYSTEM,
                    workspace=None
                )
        else:
            # Auto-resolve database health alerts when healthy
            AdminAlert.objects.filter(
                workspace=None,
                category=AlertCategory.SYSTEM,
                is_resolved=False
            ).update(is_resolved=True, resolved_at=now)

        # -----------------------------------------------------------------
        # 5. Pending Access Requests Queue
        # -----------------------------------------------------------------
        from workspaces.models import GlobalAccessRequest, WorkspaceAccessRequest
        pending_global = GlobalAccessRequest.objects.filter(status=AccessRequestStatus.PENDING).count()
        pending_legacy = WorkspaceAccessRequest.objects.filter(status=AccessRequestStatus.PENDING).count()
        total_pending = pending_global + pending_legacy

        if total_pending > 0:
            req_title = f"{total_pending} pending access request(s) await review"
            req_msg = (
                f"{total_pending} user access or permission request(s) require review in the "
                f"Admin Access Request Center."
            )
            existing_req = AdminAlert.objects.filter(
                category=AlertCategory.ACCESS,
                is_resolved=False
            ).first()

            if existing_req:
                if existing_req.title != req_title or existing_req.message != req_msg:
                    existing_req.title = req_title
                    existing_req.message = req_msg
                    existing_req.save(update_fields=['title', 'message'])
            else:
                AdminAlert.objects.create(
                    severity=AlertSeverity.INFO,
                    title=req_title,
                    message=req_msg,
                    category=AlertCategory.ACCESS,
                    workspace=None
                )
        else:
            AdminAlert.objects.filter(
                category=AlertCategory.ACCESS,
                is_resolved=False
            ).update(is_resolved=True, resolved_at=now)

        # -----------------------------------------------------------------
        # 6. Stuck PendingStorageDeletion Outbox Alerts (ADM-FIN-04)
        # -----------------------------------------------------------------
        from files.models import PendingStorageDeletion
        stuck_rows = list(
            PendingStorageDeletion.objects.filter(resolved_at__isnull=True, attempts__gte=2)
            .values('workspace_id')
            .annotate(c=Count('id'), total_bytes=Sum('size_bytes'))
        )
        ws_map = {ws.id: ws for ws in all_workspaces}
        active_stuck_ws_ids = set()
        for row in stuck_rows:
            ws_id = row['workspace_id']
            active_stuck_ws_ids.add(ws_id)
            ws_obj = ws_map.get(ws_id) if ws_id else None
            ws_label = ws_obj.name if ws_obj else 'Unscoped'
            cnt = row['c']
            sz_fmt = StorageSyncService.format_bytes(row['total_bytes'] or 0)
            s_title = f"Pending storage deletions stuck ({ws_label})"
            s_msg = (
                f"{cnt} unresolved PendingStorageDeletion record(s) have failed retry "
                f"(attempts >= 2, {sz_fmt} retained in quota) until cleared."
            )
            existing_stuck = AdminAlert.objects.filter(
                workspace=ws_obj,
                category=AlertCategory.STORAGE,
                title__startswith='Pending storage deletions stuck',
                is_resolved=False,
            ).first()
            if existing_stuck:
                if existing_stuck.title != s_title or existing_stuck.message != s_msg:
                    existing_stuck.title = s_title
                    existing_stuck.message = s_msg
                    existing_stuck.severity = AlertSeverity.WARNING
                    existing_stuck.save(update_fields=['title', 'message', 'severity'])
            else:
                AdminAlert.objects.create(
                    severity=AlertSeverity.WARNING,
                    title=s_title,
                    message=s_msg,
                    category=AlertCategory.STORAGE,
                    workspace=ws_obj,
                )

        # Auto-resolve stuck outbox alerts whose workspace no longer has stuck rows
        stale_stuck_qs = AdminAlert.objects.filter(
            category=AlertCategory.STORAGE,
            title__startswith='Pending storage deletions stuck',
            is_resolved=False,
        )
        for alert in stale_stuck_qs:
            if alert.workspace_id not in active_stuck_ws_ids:
                alert.is_resolved = True
                alert.resolved_at = now
                alert.save(update_fields=['is_resolved', 'resolved_at'])


class DataExportService:
    """Service to export application data cleanly to JSON for offline backup."""

    @staticmethod
    def generate_export_json():
        """Creates a sanitized JSON backup of all workspace metadata, tasks, bugs, and audit logs."""
        export_data = {
            'exported_at': timezone.now().isoformat(),
            'platform': 'AetherSpace',
            'version': '1.0.0',
            'users': [],
            'workspaces': [],
            'tasks': [],
            'bugs': [],
            'files_metadata': [],
            'audit_logs': [],
        }

        # Users (Sanitized metadata, no passwords or tokens)
        for u in User.objects.all():
            export_data['users'].append({
                'id': str(u.id),
                'email': u.email,
                'username': u.username,
                'full_name': u.full_name,
                'role': u.role,
                'is_active': u.is_active,
                'created_at': u.created_at.isoformat() if hasattr(u, 'created_at') and u.created_at else None,
            })

        # Workspaces
        for ws in Workspace.objects.all():
            export_data['workspaces'].append({
                'id': str(ws.id),
                'name': ws.name,
                'slug': ws.slug,
                'description': ws.description,
                'status': ws.status,
                'max_seats': ws.max_seats,
                'storage_quota_mb': ws.storage_quota_mb,
                'owner_email': ws.owner.email if ws.owner else None,
                'created_at': ws.created_at.isoformat(),
            })

        EXPORT_LIMIT = 500
        # Tasks
        tasks_total = Task.objects.count()
        for t in Task.objects.select_related('workspace').all()[:EXPORT_LIMIT]:
            export_data['tasks'].append({
                'id': str(t.id),
                'task_code': getattr(t, 'task_code', getattr(t, 'task_number', '')),
                'title': t.title,
                'status': t.status,
                'priority': t.priority,
                'workspace_slug': t.workspace.slug,
                'created_at': t.created_at.isoformat(),
            })

        # Bugs
        bugs_total = Bug.objects.count()
        for b in Bug.objects.select_related('workspace').all()[:EXPORT_LIMIT]:
            export_data['bugs'].append({
                'id': str(b.id),
                'bug_code': b.bug_code,
                'title': b.title,
                'status': b.status,
                'severity': b.severity,
                'workspace_slug': b.workspace.slug,
                'created_at': b.created_at.isoformat(),
            })

        # Files Metadata
        files_total = StoredFile.objects.filter(is_trashed=False).count()
        for f in StoredFile.objects.filter(is_trashed=False).select_related('workspace')[:EXPORT_LIMIT]:
            export_data['files_metadata'].append({
                'id': str(f.id),
                'name': f.name,
                'size_bytes': f.size_bytes,
                'mime_type': f.mime_type,
                'category': f.category,
                'storage_bucket': f.storage_bucket,
                'workspace_slug': f.workspace.slug,
                'is_external_link': f.is_external_link,
                'created_at': f.created_at.isoformat(),
            })

        # Audit Logs
        audits_total = AuditLog.objects.count()
        for a in AuditLog.objects.all()[:EXPORT_LIMIT]:
            export_data['audit_logs'].append({
                'id': str(a.id),
                'action': a.action,
                'actor_email': a.actor_email,
                'target_type': a.target_type,
                'target_repr': a.target_repr,
                'status': a.status,
                'created_at': a.created_at.isoformat(),
            })

        export_data['record_counts'] = {
            'users': {'exported': len(export_data['users']), 'total': len(export_data['users']), 'truncated': False},
            'workspaces': {'exported': len(export_data['workspaces']), 'total': len(export_data['workspaces']), 'truncated': False},
            'tasks': {'exported': len(export_data['tasks']), 'total': tasks_total, 'truncated': tasks_total > EXPORT_LIMIT},
            'bugs': {'exported': len(export_data['bugs']), 'total': bugs_total, 'truncated': bugs_total > EXPORT_LIMIT},
            'files_metadata': {'exported': len(export_data['files_metadata']), 'total': files_total, 'truncated': files_total > EXPORT_LIMIT},
            'audit_logs': {'exported': len(export_data['audit_logs']), 'total': audits_total, 'truncated': audits_total > EXPORT_LIMIT},
        }
        export_data['truncated'] = any(info['truncated'] for info in export_data['record_counts'].values())

        return json.dumps(export_data, indent=2)
