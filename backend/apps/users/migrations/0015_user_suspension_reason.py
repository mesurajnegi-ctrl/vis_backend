from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("users", "0014_sync_application_admin_staff_flag"),
    ]

    operations = [
        migrations.AddField(
            model_name="user",
            name="suspension_reason",
            field=models.CharField(blank=True, default="", max_length=500),
        ),
    ]
