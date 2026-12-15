"""Booking and rent-reminder persistence models."""

from django.db import models
from django.conf import settings
from apps.properties.models import Room


class Booking(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("confirmed", "Confirmed"),
        ("cancelled", "Cancelled"),
    ]
    RENT_COLLECTION_METHOD_CHOICES = [
        ("online", "Online"),
        ("offline", "Offline"),
    ]

    user = models.ForeignKey( 
        settings.AUTH_USER_MODEL,
        related_name="bookings",
        on_delete=models.CASCADE,
    )
    room = models.ForeignKey(
        Room,
        related_name="bookings",
        on_delete=models.CASCADE,
    )
    start_date = models.DateField()
    end_date = models.DateField()
    rent_anchor_day = models.PositiveSmallIntegerField(null=True, blank=True)
    next_payment_date = models.DateField(null=True, blank=True, db_index=True)
    rent_reminder_date = models.DateField(null=True, blank=True, db_index=True)
    requested_move_in_at = models.DateTimeField(null=True, blank=True, help_text="Optional date and time selected by the renter for a planned move-in.")
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")
    rent_collection_method = models.CharField(
        max_length=10,
        choices=RENT_COLLECTION_METHOD_CHOICES,
        default="online",
    )
    reminder_5d_sent_at = models.DateTimeField(null=True, blank=True)
    reminder_1d_sent_at = models.DateTimeField(null=True, blank=True)
    reminder_3h_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Booking {self.id} ({self.status}) by {self.user.email}"


class RentReminderDelivery(models.Model):
    REMINDER_TYPES = [
        ("three_day", "Three-day reminder"),
        ("one_day", "One-day reminder"),
        ("three_hour", "Three-hour reminder"),
        ("four_day", "Legacy four-day reminder"),
        ("due_morning", "Legacy due-date morning reminder"),
        ("due_evening", "Legacy due-date evening reminder"),
    ]

    booking = models.ForeignKey(Booking, related_name="rent_reminder_deliveries", on_delete=models.CASCADE)
    due_date = models.DateField()
    reminder_type = models.CharField(max_length=20, choices=REMINDER_TYPES)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["booking", "due_date", "reminder_type"],
                name="unique_rent_reminder_per_cycle",
            ),
        ]
        indexes = [models.Index(fields=["due_date", "reminder_type", "sent_at"])]
