from django.core.management.base import BaseCommand
from files.services import process_pending_storage_deletions


class Command(BaseCommand):
    help = "Process pending durable cloud storage deletions from the server-side outbox."

    def add_arguments(self, parser):
        parser.add_argument(
            '--limit',
            type=int,
            default=50,
            help='Maximum number of due outbox entries to process in this run (default: 50).',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Inspect due deletions without modifying outbox records or deleting storage objects.',
        )

    def handle(self, *args, **options):
        limit = max(1, min(options['limit'], 500))
        dry_run = options['dry_run']
        stats = process_pending_storage_deletions(limit=limit, dry_run=dry_run)
        mode = "DRY-RUN" if dry_run else "EXECUTE"
        self.stdout.write(
            f"[{mode}] due={stats['due']} resolved={stats['resolved']} "
            f"skipped_referenced={stats['skipped_referenced']} failed={stats['failed']}"
        )
