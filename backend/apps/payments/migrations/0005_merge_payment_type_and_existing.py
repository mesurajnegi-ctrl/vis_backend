from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("payments", "0002_paymentrequest_payment_type"),
        ("payments", "0004_paymentrequest_commission_amount"),
    ]

    operations = []