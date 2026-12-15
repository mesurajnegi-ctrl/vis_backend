from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("properties", "0010_room_image_plan"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="propertycontact",
            name="preferred_contact",
        ),
        migrations.AddField(
            model_name="room",
            name="availability_from",
            field=models.CharField(default="immediately", max_length=40),
        ),
        migrations.AddField(
            model_name="room",
            name="billable_services",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="room",
            name="gender_preference",
            field=models.CharField(default="anyone", max_length=30),
        ),
        migrations.AddField(
            model_name="room",
            name="included_services",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="room",
            name="maximum_stay",
            field=models.CharField(default="no limit", max_length=40),
        ),
        migrations.AddField(
            model_name="room",
            name="minimum_stay",
            field=models.CharField(default="1 month", max_length=40),
        ),
        migrations.AddField(
            model_name="room",
            name="room_size",
            field=models.CharField(blank=True, default="", max_length=80),
        ),
        migrations.AddField(
            model_name="room",
            name="rules",
            field=models.JSONField(blank=True, default=dict),
        ),
        migrations.AddField(
            model_name="room",
            name="tenant_preference",
            field=models.CharField(default="anyone", max_length=30),
        ),
        migrations.AddField(
            model_name="room",
            name="why_love",
            field=models.JSONField(blank=True, default=list),
        ),
    ]