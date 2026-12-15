from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("properties", "0016_delete_savedroom"),
        ("properties", "0017_backfill_room_occupancy"),
    ]

    operations = []