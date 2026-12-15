from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("properties", "0015_align_room_preference_defaults")]

    operations = [migrations.DeleteModel(name="SavedRoom")]