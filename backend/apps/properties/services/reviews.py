from apps.bookings.models import Booking


REVIEW_TITLE_MAX_WORDS = 20
REVIEW_COMMENT_MAX_WORDS = 200


def word_count(value):
    return len(str(value or "").split())


def review_creation_error(user, room):
    """Return (status_code, message) when a user cannot create a room review."""
    if user.role != "user" or room.property.owner_id == user.id:
        return 403, "Owners and administrators cannot write room reviews."

    if not Booking.objects.filter(
        user=user,
        room=room,
        status="confirmed",
    ).exists():
        return 403, "You can review this room only after purchasing it."

    return None
