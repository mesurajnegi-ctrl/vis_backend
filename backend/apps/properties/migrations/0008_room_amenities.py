from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("properties", "0007_add_review_model")]

    operations = [
        migrations.AddField(
            model_name="room",
            name="amenities",
            field=models.JSONField(blank=True, default=list),
        ),
    ]