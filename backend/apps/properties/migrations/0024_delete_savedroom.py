from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("properties", "0023_savedroom"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunSQL(
                    sql="DROP TABLE IF EXISTS properties_savedroom",
                    reverse_sql=migrations.RunSQL.noop,
                ),
            ],
            state_operations=[migrations.DeleteModel(name="SavedRoom")],
        ),
    ]