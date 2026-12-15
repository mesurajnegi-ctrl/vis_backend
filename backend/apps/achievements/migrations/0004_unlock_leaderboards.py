from django.db import migrations, models


def unlock_users(apps, schema_editor):
    LeaderboardControl = apps.get_model("achievements", "LeaderboardControl")
    control, _ = LeaderboardControl.objects.get_or_create(pk=1)
    control.user_leaderboard_enabled = True
    control.save(update_fields=["user_leaderboard_enabled"])


class Migration(migrations.Migration):
    dependencies = [
        ("achievements", "0003_bookingreward"),
    ]

    operations = [
        migrations.AlterField(
            model_name="leaderboardcontrol",
            name="user_leaderboard_enabled",
            field=models.BooleanField(default=True),
        ),
        migrations.RunPython(unlock_users, migrations.RunPython.noop),
    ]
