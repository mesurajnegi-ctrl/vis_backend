from datetime import date

from django.db import migrations
from django.db.models import Count, Q


def backfill_occupancy(apps, schema_editor):
    Room = apps.get_model("properties", "Room")
    today = date.today()

    rooms = Room.objects.annotate(
        active_tenants=Count(
            "bookings",
            filter=Q(
                bookings__status="confirmed",
                bookings__start_date__lte=today,
                bookings__end_date__gte=today,
            ),
        ),
    ).all()
    updates = []
    for room in rooms:
        room.current_tenants = min(room.active_tenants, room.capacity)
        if room.status != "inactive":
            room.status = "full" if room.current_tenants >= room.capacity else "available"
        updates.append(room)
    Room.objects.bulk_update(updates, ["current_tenants", "status"], batch_size=500)


class Migration(migrations.Migration):
    dependencies = [
        ("properties", "0016_room_occupancy_rules_and_types"),
        ("bookings", "0003_booking_requested_move_in_at"),
    ]

    operations = [
        migrations.RunPython(backfill_occupancy, migrations.RunPython.noop),
    ]
