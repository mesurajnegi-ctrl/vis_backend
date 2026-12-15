from django.db import migrations


def sync_application_admin_staff_flag(apps, schema_editor):
    User = apps.get_model("users", "User")
    User.objects.using(schema_editor.connection.alias).filter(
        role="admin",
        is_staff=False,
    ).update(is_staff=True)


class Migration(migrations.Migration):
    dependencies = [
        ("users", "0013_create_missing_owner_kyc_table"),
    ]

    operations = [
        migrations.RunPython(
            sync_application_admin_staff_flag,
            reverse_code=migrations.RunPython.noop,
        ),
    ]