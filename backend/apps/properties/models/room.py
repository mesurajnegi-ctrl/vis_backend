from django.core.validators import MinValueValidator
from django.db import models

from .property import Property


class Room(models.Model):
    IMAGE_PLAN_CHOICES = [
        ("free", "Free - 2 images"),
        ("standard", "Standard - 4 images"),
        ("plus", "Plus - 8 images"),
        ("premium", "Premium - 13 images"),
    ]
    ROOM_TYPE_CHOICES = [
        ("single", "Single"),
        ("double", "Double"),
        ("shared", "Shared"),
        ("studio", "Studio"),
        ("private", "Private Room"),
        ("twin", "Twin Sharing"),
        ("triple", "Triple Sharing"),
        ("1rk", "1 RK"),
    ]
    STATUS_CHOICES = [
        ("available", "Available"),
        ("full", "Full"),
        ("inactive", "Inactive"),
    ]

    property = models.ForeignKey(
        Property,
        related_name="rooms",
        on_delete=models.CASCADE,
    )
    room_number = models.CharField(max_length=40)
    room_name = models.CharField(max_length=120, blank=True, default="")
    room_type = models.CharField(max_length=10, choices=ROOM_TYPE_CHOICES)
    capacity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    current_tenants = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="available")
    monthly_rent = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )
    deposit = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    maintenance_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
    )
    image_plan = models.CharField(
        max_length=20,
        choices=IMAGE_PLAN_CHOICES,
        default="free",
    )
    is_active = models.BooleanField(default=True)
    amenities = models.JSONField(default=list, blank=True)
    included_services = models.JSONField(default=list, blank=True)
    billable_services = models.JSONField(default=list, blank=True)
    why_love = models.JSONField(default=list, blank=True)
    rules = models.JSONField(default=list, blank=True)
    floor = models.CharField(max_length=40, blank=True, default="")
    available_from = models.DateField(null=True, blank=True)
    gender_preference = models.CharField(max_length=30, blank=True, default="anyone")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(room_number=""),
                name="room_number_nonblank",
            ),
        ]

    def __str__(self):
        return f"Room {self.room_type} - {self.property}"


class RoomImage(models.Model):
    room = models.ForeignKey(
        Room,
        related_name="images",
        on_delete=models.CASCADE,
    )
    image = models.CharField(
        max_length=500,
        blank=True,
        default="",
        help_text="Legacy external URL or database media marker",
    )
    image_blob = models.BinaryField(blank=True, null=True, editable=False)
    image_content_type = models.CharField(max_length=100, blank=True, default="")
    image_name = models.CharField(max_length=255, blank=True, default="")
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order", "created_at"]

    def __str__(self):
        return f"Image for {self.room}"
