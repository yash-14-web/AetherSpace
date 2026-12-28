"""Regression coverage for digest migration security on vanilla and Supabase PostgreSQL."""
from importlib import import_module
from unittest import TestCase
from unittest.mock import MagicMock, call


migration = import_module(
    'notifications.migrations.0004_emaildeliverylog_idempotency_key_emaildigestrun_and_more'
)


class DigestMigrationRoleTests(TestCase):
    def check_roles(self, roles):
        editor = MagicMock()
        editor.connection.vendor = 'postgresql'
        cursor = editor.connection.cursor.return_value.__enter__.return_value
        cursor.fetchall.return_value = [(role,) for role in roles]
        migration.enable_digest_rls_and_revoke(None, editor)
        expected = [call("SELECT rolname FROM pg_roles WHERE rolname IN (%s, %s);",
                         ['anon', 'authenticated'])]
        for table in ('notifications_emaildigestitem', 'notifications_emaildigestrun'):
            expected.append(call(f'ALTER TABLE "public"."{table}" ENABLE ROW LEVEL SECURITY;'))
            expected.append(call(f'REVOKE ALL ON TABLE "public"."{table}" FROM PUBLIC;'))
            for role in ('anon', 'authenticated'):
                if role in roles:
                    expected.append(call(f'REVOKE ALL ON TABLE "public"."{table}" FROM "{role}";'))
        self.assertEqual(cursor.execute.call_args_list, expected)

    def test_standalone_postgresql(self):
        self.check_roles(set())

    def test_only_anon_exists(self):
        self.check_roles({'anon'})

    def test_only_authenticated_exists(self):
        self.check_roles({'authenticated'})

    def test_both_supabase_roles_exist(self):
        self.check_roles({'anon', 'authenticated'})

    def test_non_postgresql_skips_all_ddl(self):
        editor = MagicMock()
        editor.connection.vendor = 'sqlite'
        migration.enable_digest_rls_and_revoke(None, editor)
        migration.disable_digest_rls(None, editor)
        editor.connection.cursor.assert_not_called()

    def test_reverse_preserves_existing_behavior(self):
        editor = MagicMock()
        editor.connection.vendor = 'postgresql'
        cursor = editor.connection.cursor.return_value.__enter__.return_value
        migration.disable_digest_rls(None, editor)
        self.assertEqual(cursor.execute.call_args_list, [
            call('ALTER TABLE "public"."notifications_emaildigestitem" DISABLE ROW LEVEL SECURITY;'),
            call('ALTER TABLE "public"."notifications_emaildigestrun" DISABLE ROW LEVEL SECURITY;'),
        ])
