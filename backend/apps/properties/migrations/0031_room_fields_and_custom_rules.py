from django.db import migrations, models


def backfill_room_data(apps, schema_editor):
    Room = apps.get_model("properties", "Room")
    database = schema_editor.connection.alias

    for room in Room.objects.using(database).filter(room_number="").only("pk").iterator():
        Room.objects.using(database).filter(pk=room.pk).update(room_number=f"LEGACY-{room.pk}")

    for room in Room.objects.using(database).all().only("pk", "rules").iterator():
        if isinstance(room.rules, dict):
            converted_rules = [f"{key}: {value}" for key, value in room.rules.items()]
            Room.objects.using(database).filter(pk=room.pk).update(rules=converted_rules)


class Migration(migrations.Migration):

    dependencies = [
        ("properties", "0030_room_submission_key"),
    ]

    operations = [
        migrations.RunPython(backfill_room_data, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="room",
            name="room_number",
            field=models.CharField(max_length=40),
        ),
        migrations.AddConstraint(
            model_name="room",
            constraint=models.CheckConstraint(
                condition=~models.Q(room_number=""),
                name="room_number_nonblank",
            ),
        ),
        migrations.RemoveField(model_name="room", name="room_size"),
        migrations.RemoveField(model_name="room", name="room_view"),
        migrations.RemoveField(model_name="room", name="furnishing"),
        migrations.RemoveField(model_name="room", name="occupancy_type"),
        migrations.RemoveField(model_name="room", name="tenant_preference"),
    ]