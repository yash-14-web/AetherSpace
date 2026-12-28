import uuid

from django.core.management.base import BaseCommand, CommandError

from notifications.digest_service import process_due_digests


class Command(BaseCommand):
    help = "Process due consolidated email digests (MAIL-DIG-03) with safe locking, permission revalidation, and retention cleanup."

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Report due recipients without claiming or sending emails.')
        parser.add_argument('--limit', type=int, default=50, help='Maximum number of recipients to process (1-200).')
        parser.add_argument('--cleanup-days', type=int, default=30, help='Retention window in days for sent/skipped digest items (ignored when --recipient-id is set).')
        parser.add_argument(
            '--recipient-id',
            type=str,
            default=None,
            help='Optional strict recipient UUID allowlist for controlled one-time smoke testing (disables retention cleanup and scopes recovery/dispatch strictly to this UUID).',
        )

    def handle(self, *args, **options):
        dry_run = bool(options['dry_run'])
        limit = max(1, min(200, int(options['limit'])))
        cleanup_days = max(0, int(options['cleanup_days']))
        raw_recipient_id = options.get('recipient_id')
        target_recipient_id = None
        if raw_recipient_id is not None:
            cleaned = str(raw_recipient_id).strip()
            if not cleaned:
                raise CommandError("Invalid --recipient-id: must be a valid non-empty UUID.")
            try:
                target_recipient_id = str(uuid.UUID(cleaned))
            except (ValueError, TypeError):
                raise CommandError("Invalid --recipient-id: must be a valid UUID.")

        mode = 'dry_run' if dry_run else ('smoke_scoped' if target_recipient_id else 'scheduled')

        stats = process_due_digests(
            limit_recipients=limit,
            dry_run=dry_run,
            cleanup_days=cleanup_days,
            mode=mode,
            recipient_id=target_recipient_id,
        )
        self.stdout.write(
            f"EMAIL_DIGEST_RUN mode={mode} recipient_scoped={stats.get('recipient_scoped', False)} "
            f"recipients={stats['recipients_processed']} "
            f"digests_sent={stats['digests_sent']} items_sent={stats['items_sent']} "
            f"items_skipped={stats['items_skipped']} items_failed={stats['items_failed']} "
            f"quota_deferred={stats['quota_deferred']} recovered_sent={stats['recovered_sent']} "
            f"requeued={stats['requeued']} cleaned_items={stats['cleaned_items']} cleaned_runs={stats['cleaned_runs']} "
            f"backend_unavailable={stats.get('backend_unavailable', False)}"
        )
        if not dry_run and stats.get('backend_unavailable'):
            reason = stats.get('backend_block_reason') or 'smtp_unavailable'
            raise CommandError(
                f"Digest dispatch aborted ({reason}): real SMTP backend is not configured; queued items preserved as PENDING."
            )
