from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("payments", "0010_owner_monthly_bonus"),
    ]

    operations = [
        migrations.AlterField(
            model_name="ownersettlement",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Pending"),
                    ("ready", "Ready for payout"),
                    ("paid", "Paid"),
                    ("failed", "Failed"),
                    ("refunded", "Refunded"),
                ],
                default="pending",
                max_length=20,
            ),
        ),
    ]
