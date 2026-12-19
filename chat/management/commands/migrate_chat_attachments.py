import hashlib
import os
from django.conf import settings
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand
from django.db import transaction

from chat.models import MessageAttachment
from files.services import SupabaseStorageService, sanitize_filename


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Command(BaseCommand):
    help = "Idempotently migrate legacy local MessageAttachment files to private Supabase Storage with remote SHA-256 verification."

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--dry-run', action='store_true', help='Inspect inventory and deterministic paths without transferring files (default).')
        mode.add_argument('--execute', action='store_true', help='Upload legacy local attachments to private bucket and verify remote SHA-256.')
        mode.add_argument('--verify', action='store_true', help='Verify migrated records against remote private bucket SHA-256 checksums.')

    def _deterministic_path(self, att):
        msg = att.message
        scope_id = msg.channel_id or msg.conversation_id or 'unscoped'
        cleaned = sanitize_filename(att.file_name or 'attachment')
        return f"chat/{msg.workspace_id}/{scope_id}/{att.id}/{cleaned}"

    def _collect_local_disk_files(self):
        chat_root = os.path.join(settings.MEDIA_ROOT, 'chat')
        disk_rel_paths = set()
        if os.path.isdir(chat_root):
            for root, _, files in os.walk(chat_root):
                for fn in files:
                    abs_p = os.path.join(root, fn)
                    rel_p = os.path.relpath(abs_p, settings.MEDIA_ROOT).replace('\\', '/')
                    disk_rel_paths.add(rel_p)
        return disk_rel_paths

    def handle(self, *args, **options):
        execute = bool(options.get('execute'))
        verify = bool(options.get('verify'))
        private_bucket = SupabaseStorageService.get_private_bucket()

        all_attachments = list(
            MessageAttachment.objects.select_related('message__workspace', 'message__channel', 'message__conversation')
            .order_by('uploaded_at', 'id')
        )

        if verify:
            self._run_verify(all_attachments, private_bucket)
            return

        if not execute:
            self._run_dry_run(all_attachments, private_bucket)
            return

        self._run_execute(all_attachments, private_bucket)

    def _run_dry_run(self, all_attachments, private_bucket):
        disk_files = self._collect_local_disk_files()
        referenced_local = set()
        already_migrated = 0
        pending = []
        matched = 0
        missing = 0
        total_bytes = 0
        sample_paths = []

        for att in all_attachments:
            local_name = (att.file.name or '').replace('\\', '/') if att.file else ''
            if local_name:
                referenced_local.add(local_name)

            if att.storage_path:
                already_migrated += 1
                continue

            pending.append(att)
            det_path = self._deterministic_path(att)
            if len(sample_paths) < 5:
                sample_paths.append(det_path)

            if local_name and default_storage.exists(local_name):
                matched += 1
                try:
                    total_bytes += default_storage.size(local_name)
                except Exception:
                    total_bytes += int(att.file_size or 0)
            else:
                missing += 1

        orphans = sorted(disk_files - referenced_local)
        self.stdout.write(f"DRY_RUN_BUCKET={private_bucket}")
        self.stdout.write(f"TOTAL_DB_RECORDS={len(all_attachments)}")
        self.stdout.write(f"ALREADY_MIGRATED={already_migrated}")
        self.stdout.write(f"PENDING_MIGRATION={len(pending)}")
        self.stdout.write(f"MATCHED_LOCAL_FILES={matched}")
        self.stdout.write(f"MISSING_LOCAL_FILES={missing}")
        self.stdout.write(f"ORPHAN_DISK_FILES={len(orphans)}")
        self.stdout.write(f"TOTAL_MIGRATION_BYTES={total_bytes}")
        self.stdout.write(f"TOTAL_MIGRATION_MB={total_bytes / (1024 * 1024):.3f}")
        for idx, p in enumerate(sample_paths, 1):
            self.stdout.write(f"SAMPLE_PATH_{idx}={p}")
        for idx, op in enumerate(orphans[:10], 1):
            self.stdout.write(f"ORPHAN_FILE_{idx}={op}")

    def _run_execute(self, all_attachments, private_bucket):
        migrated = 0
        skipped = 0
        failed = 0

        for att in all_attachments:
            if att.storage_path:
                skipped += 1
                continue
            local_name = (att.file.name or '').replace('\\', '/') if att.file else ''
            if not local_name or not default_storage.exists(local_name):
                failed += 1
                self.stderr.write(f"MISSING_LOCAL attachment_id={att.id} path={local_name}")
                continue

            det_path = self._deterministic_path(att)
            with default_storage.open(local_name, 'rb') as fh:
                local_bytes = fh.read()
                local_hash = _sha256_bytes(local_bytes)

                # Safe resume: check if remote object already exists before uploading
                existing_remote, _ = SupabaseStorageService.get_file_content(
                    det_path,
                    bucket=private_bucket,
                    allow_local_fallback=False,
                    allow_public_fallback=False,
                )
                if existing_remote is not None:
                    if _sha256_bytes(existing_remote) != local_hash:
                        failed += 1
                        self.stderr.write(f"REMOTE_HASH_CONFLICT attachment_id={att.id} path={det_path}")
                        continue
                else:
                    fh.seek(0)
                    SupabaseStorageService.upload_file(
                        fh,
                        att.message.workspace_id,
                        att.file_name,
                        content_type=att.mime_type or 'application/octet-stream',
                        bucket=private_bucket,
                        storage_path=det_path,
                        allow_local_fallback=False,
                        upsert=False,
                    )

            remote_bytes, _ = SupabaseStorageService.get_file_content(
                det_path,
                bucket=private_bucket,
                allow_local_fallback=False,
                allow_public_fallback=False,
            )
            if remote_bytes is None or _sha256_bytes(remote_bytes) != local_hash:
                failed += 1
                self.stderr.write(f"SHA256_MISMATCH attachment_id={att.id} path={det_path}")
                continue

            with transaction.atomic():
                MessageAttachment.objects.filter(id=att.id, storage_path='').update(
                    storage_path=det_path,
                    storage_bucket=private_bucket,
                    sha256=local_hash,
                )
            migrated += 1

        self.stdout.write(f"EXECUTE_DONE migrated={migrated} skipped={skipped} failed={failed}")

    def _run_verify(self, all_attachments, private_bucket):
        verified = 0
        failed = 0
        for att in all_attachments:
            if not att.storage_path:
                continue
            bucket = att.storage_bucket or private_bucket
            remote_bytes, _ = SupabaseStorageService.get_file_content(
                att.storage_path,
                bucket=bucket,
                allow_local_fallback=False,
                allow_public_fallback=False,
            )
            if remote_bytes is None or (att.sha256 and _sha256_bytes(remote_bytes) != att.sha256):
                failed += 1
                self.stderr.write(f"VERIFY_FAIL attachment_id={att.id} path={att.storage_path}")
            else:
                verified += 1
        self.stdout.write(f"VERIFY_DONE verified={verified} failed={failed}")
