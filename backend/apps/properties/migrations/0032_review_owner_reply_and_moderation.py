from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("properties", "0031_room_fields_and_custom_rules"),
    ]

    operations = [
        migrations.AddField(
            model_name="review",
            name="owner_reply",
            field=models.TextField(blank=True, default=""),
        ),
        migrations.AddField(
            model_name="review",
            name="owner_replied_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="review",
            name="is_visible",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="review",
            name="moderation_note",
            field=models.CharField(blank=True, default="", max_length=500),
        ),
        migrations.AddField(
            model_name="review",
            name="moderated_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
