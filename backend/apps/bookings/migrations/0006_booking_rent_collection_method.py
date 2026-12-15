from django.db import migrations, models
from django.db.models import Q


def classify_existing_bookings(apps, schema_editor):
    Booking = apps.get_model("bookings", "Booking")
    PaymentOrder = apps.get_model("payments", "PaymentOrder")
    alias = schema_editor.connection.alias
    online_booking_ids = PaymentOrder.objects.using(alias).filter(status="paid").filter(
        Q(payment_request__isnull=True) | Q(payment_request__payment_type="rent")
    ).values_list("booking_id", flat=True)
    Booking.objects.using(alias).exclude(pk__in=online_booking_ids).update(
        rent_collection_method="offline",
    )


class Migration(migrations.Migration):
    dependencies = [
        ("bookings", "0005_monthly_rent_reminder_policy"),
        ("payments", "0008_paymentorder_paid_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="booking",
            name="rent_collection_method",
            field=models.CharField(
                choices=[("online", "Online"), ("offline", "Offline")],
                default="online",
                max_length=10,
            ),
        ),
        migrations.RunPython(classify_existing_bookings, migrations.RunPython.noop),
    ]
