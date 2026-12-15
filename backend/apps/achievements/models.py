from django.conf import settings
from django.db import models
from django.db.models import Q


class LeaderboardControl(models.Model):
    user_leaderboard_enabled = models.BooleanField(default=True)

    @classmethod
    def get_solo(cls):
        control, _ = cls.objects.get_or_create(pk=1, defaults={"user_leaderboard_enabled": True})
        return control


class PoliceVerification(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending payment"),
        ("paid", "Paid"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="police_verifications",
    )
    booking = models.ForeignKey(
        "bookings.Booking",
        on_delete=models.PROTECT,
        related_name="police_verifications",
        null=True,
        blank=True,
    )
    tenant_data = models.JSONField(default=dict, blank=True)
    owner_data = models.JSONField(default=dict, blank=True)
    address_document_key = models.CharField(max_length=512, blank=True, default="")
    address_document_name = models.CharField(max_length=255, blank=True, default="")
    address_document_content_type = models.CharField(max_length=100, blank=True, default="")
    address_document_size = models.PositiveIntegerField(default=0)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="pending")
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "status"])]
        constraints = [
            models.UniqueConstraint(
                fields=["booking"],
                condition=Q(status="pending"),
                name="unique_pending_police_verification",
            ),
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(booking__isnull=True, status="pending"),
                name="unique_pending_standalone_police_verification",
            ),
        ]


class PoliceVerificationOwnerProfile(models.Model):
    property = models.OneToOneField(
        "properties.Property",
        on_delete=models.PROTECT,
        related_name="police_verification_owner_profile",
        null=True,
        blank=True,
    )
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="police_verification_owner_profiles",
    )
    form_data = models.JSONField(default=dict, blank=True)
    phone_number = models.CharField(max_length=32, blank=True, default="", db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["property_id"]
        constraints = [
            models.UniqueConstraint(
                fields=["owner", "phone_number"],
                condition=Q(property__isnull=True) & ~Q(phone_number=""),
                name="unique_unlinked_police_owner_phone",
            ),
        ]


class BookingReward(models.Model):
    STATUS_CHOICES = [
        ("available", "Scratch card available"),
        ("revealed", "Cashback revealed"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="booking_rewards",
    )
    booking = models.ForeignKey(
        "bookings.Booking",
        on_delete=models.CASCADE,
        related_name="rewards",
    )
    room = models.ForeignKey(
        "properties.Room",
        on_delete=models.CASCADE,
        related_name="rewards",
    )
    recipient_role = models.CharField(max_length=10)
    plan_code = models.CharField(max_length=20)
    cashback_amount = models.DecimalField(max_digits=8, decimal_places=2)
    points = models.PositiveIntegerField(default=50)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="available")
    source_key = models.CharField(max_length=120, unique=True)
    revealed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["user", "status"]),
            models.Index(fields=["booking", "recipient_role"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["booking", "user", "recipient_role"],
                name="unique_booking_reward_recipient",
            ),
        ]


class AchievementPoint(models.Model):
    EVENT_CHOICES = [
        ("booking_success", "Successful booking"),
        ("room_published", "Room published"),
        ("police_verification", "Police verification payment"),
        ("booking_cancellation", "Booking cancellation"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="achievement_points",
    )
    points = models.IntegerField()
    event_type = models.CharField(max_length=32, choices=EVENT_CHOICES)
    description = models.CharField(max_length=200)
    source_key = models.CharField(max_length=120, unique=True)
    booking = models.ForeignKey(
        "bookings.Booking",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="achievement_points",
    )
    room = models.ForeignKey(
        "properties.Room",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="achievement_points",
    )
    police_verification = models.ForeignKey(
        PoliceVerification,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="achievement_points",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["user", "-created_at"])]
