from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("properties", "0027_remove_payment_qr_code"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="room",
            name="description",
        ),
        migrations.RemoveField(
            model_name="room",
            name="minimum_stay",
        ),
        migrations.RemoveField(
            model_name="room",
            name="maximum_stay",
        ),
        migrations.AlterField(
            model_name="room",
            name="deposit",
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True),
        ),
    ]