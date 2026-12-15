from datetime import timedelta

from django.db.models import Avg, Count, Exists, F, OuterRef, Prefetch, Q, Subquery
from django.db.models import BooleanField, Value
from django.utils import timezone

from apps.bookings.models import Booking
from apps.properties.models import Review, Room, RoomImage


def public_room_queryset(user=None, *, include_reviews=True):
    active_schedules = Booking.objects.filter(
        room_id=OuterRef("pk"),
        status__in=["pending", "confirmed"],
        requested_move_in_at__isnull=False,
    ).order_by("requested_move_in_at")

    rooms = Room.objects.filter(
            is_active=True,
            property__moderation_status="approved",
        )
    rooms = rooms.annotate(
            scheduled_move_in_at=Subquery(active_schedules.values("requested_move_in_at")[:1]),
            is_scheduled=Exists(active_schedules),
            average_rating=Avg("reviews__rating", filter=Q(reviews__is_visible=True)),
            occupied_count=Count(
                "bookings",
                filter=Q(
                    bookings__status__in=["pending", "confirmed"],
                    bookings__start_date__lt=timezone.localdate() + timedelta(days=1),
                    bookings__end_date__gt=timezone.localdate(),
                ),
                distinct=True,
            ),
        )
    rooms = rooms.select_related("property", "property__owner", "property__location")
    prefetches = [
        Prefetch(
            "images",
            queryset=RoomImage.objects.order_by("order", "created_at").only(
                "id",
                "room",
                "image",
                "image_blob",
                "order",
                "created_at",
            ),
        ),
    ]
    if include_reviews:
        prefetches.append(
            Prefetch(
                "reviews",
                queryset=Review.objects.filter(is_visible=True).select_related("reviewer", "room__property"),
                to_attr="prefetched_reviews",
            )
        )
    rooms = rooms.prefetch_related(*prefetches).distinct()
    return rooms.annotate(is_saved=Value(False, output_field=BooleanField()))


def bookable_room_queryset(user=None, *, include_reviews=True):
    return public_room_queryset(user, include_reviews=include_reviews).filter(
        is_scheduled=False,
        status="available",
        current_tenants__lt=F("capacity"),
        occupied_count__lt=F("capacity"),
        monthly_rent__gt=0,
    )