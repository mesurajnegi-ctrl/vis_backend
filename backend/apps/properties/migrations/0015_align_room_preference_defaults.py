from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("properties", "0014_savedroom"),
    ]

    operations = [
        migrations.AlterField(
            model_name="room",
            name="availability_from",
            field=models.CharField(blank=True, default="immediately", max_length=40),
        ),
        migrations.AlterField(
            model_name="room",
            name="gender_preference",
            field=models.CharField(blank=True, default="anyone", max_length=30),
        ),
        migrations.AlterField(
            model_name="room",
            name="maximum_stay",
            field=models.CharField(blank=True, default="no limit", max_length=40),
        ),
        migrations.AlterField(
            model_name="room",
            name="minimum_stay",
            field=models.CharField(blank=True, default="1 month", max_length=40),
        ),
        migrations.AlterField(
            model_name="room",
            name="tenant_preference",
            field=models.CharField(blank=True, default="anyone", max_length=30),
        ),
    ]