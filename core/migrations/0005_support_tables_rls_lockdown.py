"""
Re-runs Supabase PostgreSQL RLS & PostgREST API privilege lockdown after adding
the core Support System tables (0004).
"""

import importlib
from django.db import migrations

lockdown_0003 = importlib.import_module('core.migrations.0003_supabase_database_security_lockdown')


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0004_supportrequest_supportresponse_supportinternalnote_and_more'),
    ]

    operations = [
        migrations.RunPython(
            lockdown_0003.enable_rls_and_revoke_api_access,
            lockdown_0003.disable_rls_and_restore_access,
        ),
    ]
