from django.db import migrations


def enable_rls_and_revoke(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute('ALTER TABLE "public"."chat_messagereceipt" ENABLE ROW LEVEL SECURITY;')
        cursor.execute(
            'REVOKE ALL ON TABLE "public"."chat_messagereceipt" FROM PUBLIC, anon, authenticated;'
        )


def disable_rls(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cursor:
        cursor.execute('ALTER TABLE "public"."chat_messagereceipt" DISABLE ROW LEVEL SECURITY;')


class Migration(migrations.Migration):

    dependencies = [
        ('chat', '0004_messageattachment_sha256_and_more'),
    ]

    operations = [
        migrations.RunPython(enable_rls_and_revoke, reverse_code=disable_rls),
    ]
