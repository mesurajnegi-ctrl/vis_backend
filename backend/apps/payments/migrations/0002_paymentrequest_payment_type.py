from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("payments", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="paymentrequest",
            name="payment_type",
            field=models.CharField(
                choices=[
                    ("generated", "Owner generated"),
                    ("wifi", "Wi-Fi"),
                    ("electricity", "Electricity"),
                    ("gas", "Gas"),
                    ("rent", "Room rent"),
                ],
                default="generated",
                max_length=20,
            ),
        ),
    ]