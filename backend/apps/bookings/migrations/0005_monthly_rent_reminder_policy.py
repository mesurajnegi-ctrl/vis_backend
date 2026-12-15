from datetime import timedelta

from django.db import migrations, models
from django.db.models import F
from django.db.models.functions import Cast


def set_five_day_request_dates(apps, schema_editor):
    Booking = apps.get_model("bookings", "Booking")
    Booking.objects.using(schema_editor.connection.alias).filter(
        next_payment_date__isnull=False,
    ).update(
        rent_reminder_date=Cast(
            F("next_payment_date") - timedelta(days=5),
            output_field=models.DateField(),
        ),
    )


class Migration(migrations.Migration):
    dependencies = [
        ("bookings", "0004_booking_next_payment_date_booking_rent_anchor_day_and_more"),
    ]

    operations = [
        migrations.AlterField(
            model_name="rentreminderdelivery",
            name="reminder_type",
            field=models.CharField(
                choices=[
                    ("three_day", "Three-day reminder"),
                    ("one_day", "One-day reminder"),
                    ("three_hour", "Three-hour reminder"),
                    ("four_day", "Legacy four-day reminder"),
                    ("due_morning", "Legacy due-date morning reminder"),
                    ("due_evening", "Legacy due-date evening reminder"),
                ],
                max_length=20,
            ),
        ),
        migrations.RunPython(set_five_day_request_dates, migrations.RunPython.noop),
    ]
