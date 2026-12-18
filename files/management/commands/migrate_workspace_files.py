import hashlib
import mimetypes
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand
from django.db import transaction

from files.models import StoredFile, FileVersion
from files.services import SupabaseStorageService, sanitize_filename


class Command(BaseCommand):
    help = (
        "Idempotently migrate referenced legacy StoredFile and FileVersion binaries "
        "from public/local storage into the private Supabase bucket with SHA-256 verification."
    )

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument(
            '--dry-run',
            action='store_true',
            help='Inventory legacy workspace/task/bug files without modifying cloud storage or database rows.',
        )
        mode.add_argument(
            '--execute',
            action='store_true',
            help='Copy referenced legacy binaries into aetherspace-private and update storage_bucket/storage_path.',
        )
        mode.add_argument(
            '--verify',
            action='store_true',
            help='Verify migrated private objects exist remotely and match expected SHA-256.',
        )

    def _compute_sha256(self, raw_bytes):
        return hashlib.sha256(raw_bytes).hexdigest()

    def _deterministic_path(self, stored_file, version_number=1):
        clean_name = sanitize_filename(stored_file.original_name or stored_file.name or 'file')
        return f"workspaces/{stored_file.workspace_id}/{stored_file.id}/v{version_number}_{clean_name}"

    def _load_legacy_bytes(self, old_path, old_bucket):
        public_bucket = SupabaseStorageService.get_public_bucket()
        target_bucket = old_bucket or public_bucket
        content, ctype = SupabaseStorageService.get_file_content(
            old_path,
            bucket=target_bucket,
            allow_local_fallback=True,
            allow_public_fallback=True,
        )
        return content, ctype

    def _collect_inventory(self):
        private_bucket = SupabaseStorageService.get_private_bucket()
        public_bucket = SupabaseStorageService.get_public_bucket()

        files_qs = StoredFile.objects.filter(is_external_link=False).exclude(storage_path='').prefetch_related('versions')
        referenced_items = []
        missing_seed_items = []
        already_private = []
        dedup_version_count = 0

        for sf in files_qs:
            if sf.storage_bucket == private_bucket:
                already_private.append(sf)
                continue

            old_bucket = sf.storage_bucket or public_bucket
            in_public = bool(
                SupabaseStorageService.get_file_content(
                    sf.storage_path,
                    bucket=old_bucket,
                    allow_local_fallback=False,
                    allow_public_fallback=True,
                )[0]
            )
            in_local = default_storage.exists(sf.storage_path)

            if not in_public and not in_local:
                missing_seed_items.append(sf)
                continue

            matching_versions = [v for v in sf.versions.all() if v.storage_path == sf.storage_path]
            extra_versions = [v for v in sf.versions.all() if v.storage_path and v.storage_path != sf.storage_path and v.storage_bucket != private_bucket]
            dedup_version_count += len(matching_versions)

            latest_ver_num = max([v.version_number for v in matching_versions], default=1)
            referenced_items.append({
                'stored_file': sf,
                'source': 'public_bucket' if in_public else 'local_media',
                'old_bucket': old_bucket,
                'old_path': sf.storage_path,
                'dest_path': self._deterministic_path(sf, version_number=latest_ver_num),
                'dedup_versions': matching_versions,
                'extra_versions': extra_versions,
            })

        return {
            'total_binary': files_qs.count(),
            'external_links': StoredFile.objects.filter(is_external_link=True).count(),
            'already_private': already_private,
            'referenced': referenced_items,
            'missing_seed': missing_seed_items,
            'dedup_versions': dedup_version_count,
        }

    def handle(self, *args, **options):
        private_bucket = SupabaseStorageService.get_private_bucket()

        if options.get('verify'):
            priv_files = StoredFile.objects.filter(is_external_link=False, storage_bucket=private_bucket)
            verified = 0
            failed = 0
            for sf in priv_files:
                raw, _ = SupabaseStorageService.get_file_content(
                    sf.storage_path,
                    bucket=private_bucket,
                    allow_local_fallback=False,
                    allow_public_fallback=False,
                )
                if not raw:
                    failed += 1
                    self.stderr.write(f"[FAIL] StoredFile {sf.id}: missing in {private_bucket} ({sf.storage_path})")
                    continue
                actual_sha = self._compute_sha256(raw)
                if sf.checksum and actual_sha != sf.checksum:
                    failed += 1
                    self.stderr.write(f"[FAIL] StoredFile {sf.id}: SHA-256 mismatch")
                    continue
                verified += 1
                self.stdout.write(f"[OK] StoredFile {sf.id}: {sf.storage_path} sha256={actual_sha[:12]}...")
            self.stdout.write(f"Verify summary: verified={verified}, failed={failed}")
            return

        inv = self._collect_inventory()
        if not options.get('execute'):
            total_bytes = sum(item['stored_file'].size_bytes for item in inv['referenced'])
            self.stdout.write("=== migrate_workspace_files DRY-RUN ===")
            self.stdout.write(f"Total binary StoredFile records: {inv['total_binary']}")
            self.stdout.write(f"External links (preserved): {inv['external_links']}")
            self.stdout.write(f"Already in {private_bucket}: {len(inv['already_private'])}")
            self.stdout.write(f"Referenced objects to migrate: {len(inv['referenced'])} ({total_bytes} bytes)")
            self.stdout.write(f"Deduplicated FileVersion references: {inv['dedup_versions']}")
            self.stdout.write(f"Missing/unbacked seed records (preserved untouched): {len(inv['missing_seed'])}")
            for item in inv['referenced']:
                sf = item['stored_file']
                self.stdout.write(
                    f"  - {sf.id} ({item['source']}): {item['old_path']} -> "
                    f"{private_bucket}/{item['dest_path']} [dedup_versions={len(item['dedup_versions'])}]"
                )
            for sf in inv['missing_seed']:
                self.stdout.write(f"  - [SKIP missing/seed] {sf.id}: {sf.storage_path}")
            return

        # Execute mode (only runs when explicitly passed --execute)
        migrated = 0
        for item in inv['referenced']:
            sf = item['stored_file']
            raw, ctype = self._load_legacy_bytes(item['old_path'], item['old_bucket'])
            if not raw:
                self.stderr.write(f"[SKIP] Could not read bytes for StoredFile {sf.id}")
                continue

            sha = self._compute_sha256(raw)
            if sf.checksum and sf.checksum != sha:
                self.stderr.write(f"[ABORT] Checksum mismatch for StoredFile {sf.id}; skipping")
                continue

            mime_type = sf.mime_type or ctype or mimetypes.guess_type(sf.original_name)[0] or 'application/octet-stream'
            dest_path = item['dest_path']

            existing_priv, _ = SupabaseStorageService.get_file_content(
                dest_path,
                bucket=private_bucket,
                allow_local_fallback=False,
                allow_public_fallback=False,
            )
            if existing_priv:
                if self._compute_sha256(existing_priv) != sha:
                    self.stderr.write(f"[ABORT] Existing remote object mismatch at {dest_path}")
                    continue
            else:
                from django.core.files.base import ContentFile
                SupabaseStorageService.upload_file(
                    file_obj=ContentFile(raw, name=sf.original_name),
                    workspace_id=sf.workspace_id,
                    filename=sf.original_name,
                    content_type=mime_type,
                    bucket=private_bucket,
                    storage_path=dest_path,
                    allow_local_fallback=False,
                )

            with transaction.atomic():
                sf.storage_bucket = private_bucket
                sf.storage_path = dest_path
                if not sf.checksum:
                    sf.checksum = sha
                sf.save(update_fields=['storage_bucket', 'storage_path', 'checksum', 'updated_at'])

                for ver in item['dedup_versions']:
                    ver.storage_bucket = private_bucket
                    ver.storage_path = dest_path
                    if not ver.checksum:
                        ver.checksum = sha
                    ver.save(update_fields=['storage_bucket', 'storage_path', 'checksum'])

            migrated += 1
            self.stdout.write(f"[MIGRATED] StoredFile {sf.id} -> {private_bucket}/{dest_path}")

        self.stdout.write(f"Migration execute complete: migrated={migrated}")
