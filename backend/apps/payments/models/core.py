"""Payment orders, requests, owner charges, and settlement models."""

from django.conf import settings
from django.db import models
from django.db.models import Q


class PaymentOrder(models.Model):
    STATUS_CHOICES = [
        ("created", "Created"),
        ("paid", "Paid"),
        ("failed", "Failed"),
        ("cancelled", "Cancelled"),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="payment_orders")
    booking = models.ForeignKey(
        "bookings.Booking",
        on_delete=models.PROTECT,
        related_name="payment_orders",
        null=True,
        blank=True,
    )
    payment_request = models.OneToOneField(
        "payments.PaymentRequest",
        related_name="payment_order",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
    )
    police_verification = models.ForeignKey(
        "achievements.PoliceVerification",
        related_name="payment_orders",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
    )
    provider_order_id = models.CharField(max_length=100, unique=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="INR")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="created")
    provider_payload = models.JSONField(default=dict, blank=True)
    paid_at = models.DateTimeField(blank=True, null=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

class PaymentRequest(models.Model):
    PAYMENT_TYPE_CHOICES = [
        ("generated", "Owner generated"),
        ("wifi", "Wi-Fi"),
        ("electricity", "Electricity"),
        ("gas", "Gas"),
        ("rent", "Room rent"),
    ]
    STATUS_CHOICES = [
        ("requested", "Requested"),
        ("approved", "Approved"),
        ("rejected", "Rejected"),
        ("paid", "Paid"),
        ("cancelled", "Cancelled"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="payment_requests",
        on_delete=models.PROTECT,
    )
    room = models.ForeignKey(
        "properties.Room",
        related_name="payment_requests",
        on_delete=models.PROTECT,
    )
    booking = models.ForeignKey(
        "bookings.Booking",
        related_name="payment_requests",
        on_delete=models.PROTECT,
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    commission_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    payment_type = models.CharField(max_length=20, choices=PAYMENT_TYPE_CHOICES, default="generated")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="requested")
    due_date = models.DateField(null=True, blank=True)
    note = models.TextField(blank=True)
    review_note = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["booking", "payment_type", "due_date"],
                condition=Q(payment_type="rent", due_date__isnull=False),
                name="unique_rent_request_per_booking_due",
            ),
        ]


class OwnerSettlement(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("ready", "Ready for payout"),
        ("paid", "Paid"),
        ("failed", "Failed"),
        ("refunded", "Refunded"),
    ]

    payment_order = models.OneToOneField(
        PaymentOrder,
        related_name="owner_settlement",
        on_delete=models.PROTECT,
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="owner_settlements",
        on_delete=models.PROTECT,
    )
    gross_amount = models.DecimalField(max_digits=12, decimal_places=2)
    commission_amount = models.DecimalField(max_digits=12, decimal_places=2)
    owner_amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    paid_at = models.DateTimeField(blank=True, null=True)
    provider_payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]


class OwnerChargeInvoice(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("paid", "Paid"),
        ("waived", "Waived"),
    ]

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="owner_charge_invoices",
    )
    invoice_number = models.CharField(max_length=40, unique=True)
    billing_month = models.DateField()
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="pending")
    payment_reference = models.CharField(max_length=120, blank=True, default="")
    admin_note = models.TextField(blank=True, default="")
    email_sent_at = models.DateTimeField(null=True, blank=True)
    email_attempt_count = models.PositiveSmallIntegerField(default=0)
    email_last_error = models.CharField(max_length=500, blank=True, default="")
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-billing_month", "owner_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "billing_month"],
                name="unique_owner_charge_invoice_month",
            ),
        ]
        indexes = [
            models.Index(
                fields=["status", "billing_month"],
                name="payments_ow_status_15b3b7_idx",
            ),
        ]


class OwnerChargeLineItem(models.Model):
    invoice = models.ForeignKey(
        OwnerChargeInvoice,
        on_delete=models.CASCADE,
        related_name="line_items",
    )
    booking = models.ForeignKey(
        "bookings.Booking",
        on_delete=models.PROTECT,
        related_name="owner_charge_line_items",
    )
    room = models.ForeignKey(
        "properties.Room",
        on_delete=models.PROTECT,
        related_name="owner_charge_line_items",
    )
    renter_name = models.CharField(max_length=255)
    renter_email = models.EmailField()
    property_name = models.CharField(max_length=255)
    room_number = models.CharField(max_length=40)
    image_plan = models.CharField(max_length=20)
    amount = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ["property_name", "room_number", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["booking", "invoice"],
                name="unique_booking_per_owner_charge_invoice",
            ),
        ]


class OwnerMonthlyBonus(models.Model):
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="monthly_bonuses",
    )
    month = models.DateField()
    bonus_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    admin_note = models.CharField(max_length=500, blank=True, default="")
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="updated_owner_bonuses",
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-month", "owner_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "month"],
                name="unique_owner_monthly_bonus",
            ),
        ]
