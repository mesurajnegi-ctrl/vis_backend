from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("users", "0012_kyc_rejection_reason"),
    ]

    operations = [
        migrations.RunPython(
            code=lambda apps, schema_editor: _create_owner_kyc_table(apps, schema_editor),
            reverse_code=migrations.RunPython.noop,
        ),
    ]


def _create_owner_kyc_table(apps, schema_editor):
    connection = schema_editor.connection
    if "users_kyc" in connection.introspection.table_names():
        return
    schema_editor.create_model(apps.get_model("users", "KYC"))
