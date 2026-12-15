from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models

from .room import Room


class Review(models.Model):
    RATING_CHOICES = [
        (1, "Poor"),
        (2, "Fair"),
        (3, "Good"),
        (4, "Very Good"),
        (5, "Excellent"),
    ]

    room = models.ForeignKey(
        Room,
        related_name="reviews",
        on_delete=models.CASCADE,
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        related_name="room_reviews",
        on_delete=models.CASCADE,
    )
    rating = models.PositiveIntegerField(choices=RATING_CHOICES, validators=[MinValueValidator(1)])
    title = models.CharField(max_length=200, blank=True)
    comment = models.TextField(blank=True)
    owner_reply = models.TextField(blank=True, default="")
    owner_replied_at = models.DateTimeField(null=True, blank=True)
    is_visible = models.BooleanField(default=True)
    moderation_note = models.CharField(max_length=500, blank=True, default="")
    moderated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        unique_together = ("room", "reviewer")

    def __str__(self):
        return f"Review by {self.reviewer.name} for {self.room}"
