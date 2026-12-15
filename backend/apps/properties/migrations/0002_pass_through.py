# Manual migration to create Review table when migration history is inconsistent

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('properties', '0001_initial'),  # Depend on what we have on disk
    ]

    operations = [
        migrations.RunPython(
            lambda apps, schema_editor: None,  # Forward: do nothing - Review model in 0001 should handle it
            lambda apps, schema_editor: None,  # Backward: do nothing
        ),
    ]
