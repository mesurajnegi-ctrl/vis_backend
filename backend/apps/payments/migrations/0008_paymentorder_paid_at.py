from django.db import migrations, models
from django.db.models import F


def backfill_paid_at(apps, schema_editor):
    PaymentOrder = apps.get_model("payments", "PaymentOrder")
    PaymentOrder.objects.using(schema_editor.connection.alias).filter(
        status="paid",
        paid_at__isnull=True,
    ).update(paid_at=F("updated_at"))


class Migration(migrations.Migration):
    dependencies = [
        ("payments", "0007_paymentrequest_due_date_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="paymentorder",
            name="paid_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.RunPython(backfill_paid_at, migrations.RunPython.noop),
    ]
