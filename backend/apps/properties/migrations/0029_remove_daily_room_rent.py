from django.db import migrations


def deactivate_daily_only_rooms(apps, schema_editor):
    Room = apps.get_model("properties", "Room")
    Room.objects.using(schema_editor.connection.alias).filter(
        monthly_rent__isnull=True,
        daily_rent__isnull=False,
    ).update(is_active=False, status="inactive")


class Migration(migrations.Migration):

    dependencies = [
        ("properties", "0028_room_deposit_optional_remove_description_and_stays"),
    ]

    operations = [
        migrations.RunPython(deactivate_daily_only_rooms, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="room",
            name="daily_rent",
        ),
    ]