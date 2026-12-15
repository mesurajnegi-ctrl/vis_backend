from django.db import migrations, models


def normalize_rules(apps, schema_editor):
    Room = apps.get_model("properties", "Room")
    updates = []
    for room in Room.objects.all().only("id", "rules"):
        if isinstance(room.rules, dict):
            values = [str(value).strip() for value in room.rules.values() if str(value).strip()]
            room.rules = values[:5]
            updates.append(room)
    if updates:
        Room.objects.bulk_update(updates, ["rules"], batch_size=500)


class Migration(migrations.Migration):
    dependencies = [
        ("properties", "0015_align_room_preference_defaults"),
    ]

    operations = [
        migrations.AddField(
            model_name="room",
            name="room_number",
            field=models.CharField(blank=True, default="", max_length=40),
        ),
        migrations.AddField(
            model_name="room",
            name="room_name",
            field=models.CharField(blank=True, default="", max_length=120),
        ),
        migrations.AddField(
            model_name="room",
            name="current_tenants",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="room",
            name="status",
            field=models.CharField(
                choices=[("available", "Available"), ("full", "Full"), ("inactive", "Inactive")],
                default="available",
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name="room",
            name="rules",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.RunPython(normalize_rules, migrations.RunPython.noop),
        migrations.RemoveField(model_name="room", name="availability_from"),
        migrations.RemoveField(model_name="room", name="tenant_preference"),
        migrations.AlterField(
            model_name="room",
            name="room_type",
            field=models.CharField(
                choices=[
                    ("single", "Single"),
                    ("double", "Double"),
                    ("shared", "Shared"),
                    ("studio", "Studio"),
                    ("private", "Private Room"),
                    ("twin", "Twin Sharing"),
                    ("triple", "Triple Sharing"),
                    ("1rk", "1 RK"),
                ],
                max_length=10,
            ),
        ),
    ]
