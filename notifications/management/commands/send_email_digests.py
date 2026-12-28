from django.core.management.base import BaseCommand

from notifications.digest_service import process_due_digests


class Command(BaseCommand):
    help = "Process due consolidated email digests (MAIL-DIG-03) with safe locking, permission revalidation, and retention cleanup."

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Report due recipients without claiming or sending emails.')
        parser.add_argument('--limit', type=int, default=50, help='Maximum number of recipients to process (1-200).')
        parser.add_argument('--cleanup-days', type=int, default=30, help='Retention window in days for sent/skipped digest items.')

    def handle(self, *args, **options):
        dry_run = bool(options['dry_run'])
        limit = max(1, min(200, int(options['limit'])))
        cleanup_days = max(0, int(options['cleanup_days']))
        mode = 'dry_run' if dry_run else 'scheduled'

        stats = process_due_digests(
            limit_recipients=limit,
            dry_run=dry_run,
            cleanup_days=cleanup_days,
            mode=mode,
        )
        self.stdout.write(
            f"EMAIL_DIGEST_RUN mode={mode} recipients={stats['recipients_processed']} "
            f"digests_sent={stats['digests_sent']} items_sent={stats['items_sent']} "
            f"items_skipped={stats['items_skipped']} items_failed={stats['items_failed']} "
            f"quota_deferred={stats['quota_deferred']} recovered_sent={stats['recovered_sent']} "
            f"requeued={stats['requeued']} cleaned_items={stats['cleaned_items']} cleaned_runs={stats['cleaned_runs']}"
        )
