from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('files', '0002_pendingstoragedeletion_fileversion_storage_bucket_and_more'),
    ]

    operations = [
        migrations.RunSQL(
            sql='ALTER TABLE "files_pendingstoragedeletion" ENABLE ROW LEVEL SECURITY;',
            reverse_sql='ALTER TABLE "files_pendingstoragedeletion" DISABLE ROW LEVEL SECURITY;',
        ),
    ]
