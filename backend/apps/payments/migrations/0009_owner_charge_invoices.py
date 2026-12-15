from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("bookings", "0006_booking_rent_collection_method"),
        ("payments", "0008_paymentorder_paid_at"),
        ("properties", "0031_room_fields_and_custom_rules"),
    ]

    operations = [
        migrations.CreateModel(
            name="OwnerChargeInvoice",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("invoice_number", models.CharField(max_length=40, unique=True)),
                ("billing_month", models.DateField()),
                ("total_amount", models.DecimalField(decimal_places=2, max_digits=12)),
                ("status", models.CharField(choices=[("pending", "Pending"), ("paid", "Paid"), ("waived", "Waived")], default="pending", max_length=10)),
                ("payment_reference", models.CharField(blank=True, default="", max_length=120)),
                ("admin_note", models.TextField(blank=True, default="")),
                ("email_sent_at", models.DateTimeField(blank=True, null=True)),
                ("email_attempt_count", models.PositiveSmallIntegerField(default=0)),
                ("email_last_error", models.CharField(blank=True, default="", max_length=500)),
                ("paid_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("owner", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="owner_charge_invoices", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["-billing_month", "owner_id"],
            },
        ),
        migrations.CreateModel(
            name="OwnerChargeLineItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("renter_name", models.CharField(max_length=255)),
                ("renter_email", models.EmailField(max_length=254)),
                ("property_name", models.CharField(max_length=255)),
                ("room_number", models.CharField(max_length=40)),
                ("image_plan", models.CharField(max_length=20)),
                ("amount", models.DecimalField(decimal_places=2, max_digits=12)),
                ("booking", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="owner_charge_line_items", to="bookings.booking")),
                ("invoice", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="line_items", to="payments.ownerchargeinvoice")),
                ("room", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="owner_charge_line_items", to="properties.room")),
            ],
            options={
                "ordering": ["property_name", "room_number", "id"],
            },
        ),
        migrations.AddConstraint(
            model_name="ownerchargeinvoice",
            constraint=models.UniqueConstraint(fields=("owner", "billing_month"), name="unique_owner_charge_invoice_month"),
        ),
        migrations.AddIndex(
            model_name="ownerchargeinvoice",
            index=models.Index(fields=["status", "billing_month"], name="payments_ow_status_15b3b7_idx"),
        ),
        migrations.AddConstraint(
            model_name="ownerchargelineitem",
            constraint=models.UniqueConstraint(fields=("booking", "invoice"), name="unique_booking_per_owner_charge_invoice"),
        ),
    ]
