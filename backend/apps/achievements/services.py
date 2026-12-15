from collections.abc import Mapping
from datetime import date, timedelta
from decimal import Decimal
import re
import secrets
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.bookings.models import Booking
from apps.properties.models import Room

from .models import (
    AchievementPoint,
    BookingReward,
    PoliceVerification,
)


_REQUIRED_VERIFICATION_ADDRESS_FIELDS = (
    "country",
    "village",
)
_REQUIRED_INDIA_ADDRESS_FIELDS = ("state", "district", "police_station")


def _has_age_details(data: Mapping[str, Any], prefix: str = "") -> bool:
    mode = data.get(f"{prefix}age_entry_mode")
    if not isinstance(mode, str) or mode not in {
        "date_of_birth",
        "year_of_birth",
        "age",
        "range",
    }:
        if data.get(f"{prefix}date_of_birth"):
            mode = "date_of_birth"
        elif data.get(f"{prefix}age_range_from") or data.get(f"{prefix}age_range_to"):
            mode = "range"
        elif data.get(f"{prefix}year_of_birth"):
            mode = "year_of_birth"
        elif data.get(f"{prefix}age_years"):
            mode = "age"
        else:
            return False

    today = timezone.localdate()
    if mode == "date_of_birth":
        birth_date = data.get(f"{prefix}date_of_birth")
        if not isinstance(birth_date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", birth_date):
            return False
        try:
            parsed_birth_date = date.fromisoformat(birth_date)
        except ValueError:
            return False
        if parsed_birth_date > today:
            return False
        age_years = today.year - parsed_birth_date.year
        if (today.month, today.day) < (parsed_birth_date.month, parsed_birth_date.day):
            age_years -= 1
        return 0 <= age_years < 150

    if mode == "year_of_birth":
        birth_year = data.get(f"{prefix}year_of_birth")
        if not isinstance(birth_year, str) or not re.fullmatch(r"\d{4}", birth_year):
            return False
        return today.year - 149 <= int(birth_year) < today.year

    if mode == "age":
        age_years = data.get(f"{prefix}age_years")
        age_months = data.get(f"{prefix}age_months", "0") or "0"
        maximum_months = 11 if prefix else 12
        if (
            not isinstance(age_years, str)
            or not re.fullmatch(r"\d{1,3}", age_years)
            or not isinstance(age_months, str)
            or not re.fullmatch(r"\d{1,2}", age_months)
        ):
            return False
        years = int(age_years)
        months = int(age_months)
        return (
            0 <= years < 150
            and 0 <= months <= maximum_months
            and years * 12 + months < 150 * 12
        )

    age_from = data.get(f"{prefix}age_range_from")
    age_to = data.get(f"{prefix}age_range_to")
    if (
        not isinstance(age_from, str)
        or not re.fullmatch(r"\d{1,3}", age_from)
        or not isinstance(age_to, str)
        or not re.fullmatch(r"\d{1,3}", age_to)
    ):
        return False
    lower_bound = int(age_from)
    upper_bound = int(age_to)
    return 0 <= lower_bound <= upper_bound < 150


def police_verification_missing_fields(
    owner_data: Mapping[str, Any],
    tenant_data: Mapping[str, Any],
) -> list[str]:
    """Return starred form paths that must be completed before checkout."""
    required_owner = ("first_name", "occupation")
    required_tenant = (
        "first_name",
        "relation_type",
        "relative_name",
        "occupation",
        "tenancy_purpose",
        "family_first_name",
        "family_relation",
    )
    missing = [
        f"owner.{key}"
        for key in required_owner
        if not owner_data.get(key)
    ]
    owner_address = owner_data.get("address", {})
    required_address_fields = _REQUIRED_VERIFICATION_ADDRESS_FIELDS + (
        _REQUIRED_INDIA_ADDRESS_FIELDS
        if str(owner_address.get("country", "")).strip().lower() in {"80", "india", "भारत"}
        else ()
    )
    missing.extend(
        f"owner.address.{key}"
        for key in required_address_fields
        if not owner_address.get(key)
    )
    missing.extend(
        f"tenant.{key}"
        for key in required_tenant
        if not tenant_data.get(key)
    )
    for address_name in ("present_address", "permanent_address"):
        address = tenant_data.get(address_name) or {}
        required_address_fields = _REQUIRED_VERIFICATION_ADDRESS_FIELDS + (
            _REQUIRED_INDIA_ADDRESS_FIELDS
            if str(address.get("country", "")).strip().lower() in {"80", "india", "भारत"}
            else ()
        )
        missing.extend(
            f"tenant.{address_name}.{key}"
            for key in required_address_fields
            if not address.get(key)
        )
    if not _has_age_details(tenant_data):
        missing.append("tenant.age_details")
    if not _has_age_details(tenant_data, "family_"):
        missing.append("tenant.family_age_details")
    purpose = str(tenant_data.get("tenancy_purpose", "")).strip().lower()
    if purpose in {"2", "commercial"} and len(
        str(tenant_data.get("details", "")).strip()
    ) < 10:
        missing.append("tenant.details")
    if tenant_data.get("criminal_record") is None:
        missing.append("tenant.criminal_record")
    if tenant_data.get("criminal_record") and len(
        str(tenant_data.get("criminal_record_details", "")).strip()
    ) < 10:
        missing.append("tenant.criminal_record_details")
    if tenant_data.get("information_true") is not True:
        missing.append("tenant.information_true")
    return missing


@transaction.atomic
def record_points(
    *,
    user,
    points,
    event_type,
    description,
    source_key,
    booking=None,
    room=None,
    police_verification=None,
):
    entry, _ = AchievementPoint.objects.get_or_create(
        source_key=source_key,
        defaults={
            "user": user,
            "points": points,
            "event_type": event_type,
            "description": description,
            "booking": booking,
            "room": room,
            "police_verification": police_verification,
        },
    )
    return entry


@transaction.atomic
def recalculate_achievement_points(role: str) -> int:
    """Backfill missing event points for one role without creating booking rewards."""
    if role not in {"user", "owner"}:
        raise ValueError("role must be user or owner")

    created_count = 0

    confirmed_bookings = (
        Booking.objects.filter(status="confirmed")
        .select_related("user", "room__property__owner")
        .iterator(chunk_size=500)
    )
    for booking in confirmed_bookings:
        recipient = booking.user if role == "user" else booking.room.property.owner
        room_label = booking.room.room_name or f"Room {booking.room.room_number}"
        _, created = record_points(
            user=recipient,
            points=50,
            event_type="booking_success",
            description=f"Successful booking · {room_label}",
            source_key=f"booking-success:{booking.id}:{role}:{recipient.id}",
            booking=booking,
        )
        created_count += int(created)

    paid_verifications = (
        PoliceVerification.objects.filter(status="paid")
        .select_related("user", "booking__room__property__owner")
        .iterator(chunk_size=500)
    )
    for verification in paid_verifications:
        booking = verification.booking
        if booking is None:
            if role == "owner":
                continue
            recipient = verification.user
            room_label = "Standalone application"
        else:
            recipient = verification.user if role == "user" else booking.room.property.owner
            room_label = booking.room.room_name or f"Room {booking.room.room_number}"
        _, created = record_points(
            user=recipient,
            points=100,
            event_type="police_verification",
            description=f"Police verification paid · {room_label}",
            source_key=f"police-verification:{verification.id}:{role}:{recipient.id}",
            booking=booking,
            police_verification=verification,
        )
        created_count += int(created)

    if role == "owner":
        active_rooms = (
            Room.objects.filter(is_active=True)
            .select_related("property__owner")
            .iterator(chunk_size=500)
        )
        for room in active_rooms:
            owner = room.property.owner
            room_label = room.room_name or f"Room {room.room_number}"
            _, created = record_points(
                user=owner,
                points=30,
                event_type="room_published",
                description=f"Room published · {room_label}",
                source_key=f"room-published:{room.id}:owner:{owner.id}",
                room=room,
            )
            created_count += int(created)
    else:
        recent_cancellations = (
            Booking.objects.filter(
                status="cancelled",
                created_at__gte=timezone.now() - timedelta(days=15),
            )
            .select_related("user")
            .iterator(chunk_size=500)
        )
        for booking in recent_cancellations:
            _, created = record_points(
                user=booking.user,
                points=-60,
                event_type="booking_cancellation",
                description=f"Booking cancelled within 15 days · Booking #{booking.id}",
                source_key=f"booking-cancelled:{booking.id}:user:{booking.user_id}",
                booking=booking,
            )
            created_count += int(created)

    return created_count


def calculate_booking_cashback(plan_code: str) -> Decimal:
    """Return a server-generated cashback amount. Every plan stays below the ₹15 card maximum."""
    if plan_code == "free":
        return Decimal("0.00")
    if plan_code == "standard":
        paise = secrets.SystemRandom().randrange(200, 301)
        return Decimal(paise) / Decimal("100")
    if plan_code == "plus":
        return Decimal("5.00")
    if plan_code == "premium":
        paise = secrets.SystemRandom().randrange(600, 1001)
        return Decimal(paise) / Decimal("100")
    return Decimal("0.00")


@transaction.atomic
def award_booking_success(booking):
    owner = booking.room.property.owner
    room_label = booking.room.room_name or f"Room {booking.room.room_number}"
    plan_code = booking.room.image_plan

    recipients = (
        (booking.user, "user", f"booking-success:{booking.id}:user:{booking.user_id}"),
        (owner, "owner", f"booking-success:{booking.id}:owner:{owner.id}"),
    )
    for recipient, role, source_key in recipients:
        record_points(
            user=recipient,
            points=50,
            event_type="booking_success",
            description=f"Successful booking · {room_label}",
            source_key=source_key,
            booking=booking,
        )
        cashback_amount = calculate_booking_cashback(plan_code)
        BookingReward.objects.get_or_create(
            source_key=f"booking-reward:{booking.id}:{role}:{recipient.id}",
            defaults={
                "user": recipient,
                "booking": booking,
                "room": booking.room,
                "recipient_role": role,
                "plan_code": plan_code,
                "cashback_amount": cashback_amount,
                "points": 50,
            },
        )


@transaction.atomic
def award_room_published(room):
    owner = room.property.owner
    room_label = room.room_name or f"Room {room.room_number}"
    record_points(
        user=owner,
        points=30,
        event_type="room_published",
        description=f"Room published · {room_label}",
        source_key=f"room-published:{room.id}:owner:{owner.id}",
        room=room,
    )


@transaction.atomic
def award_booking_cancellation(booking):
    if not booking.created_at or timezone.now() > booking.created_at + timedelta(days=15):
        return None
    return record_points(
        user=booking.user,
        points=-60,
        event_type="booking_cancellation",
        description=f"Booking cancelled within 15 days · Booking #{booking.id}",
        source_key=f"booking-cancelled:{booking.id}:user:{booking.user_id}",
        booking=booking,
    )


@transaction.atomic
def complete_police_verification(payment_order):
    verification = PoliceVerification.objects.select_for_update().select_related(
        "booking__user",
        "booking__room__property__owner",
    ).get(pk=payment_order.police_verification_id)
    if verification.status == "paid":
        return
    verification.status = "paid"
    verification.paid_at = payment_order.paid_at or timezone.now()
    verification.save(update_fields=["status", "paid_at"])

    booking = verification.booking
    if booking is None:
        recipients = ((verification.user, "user"),)
        room_label = "Standalone application"
    else:
        owner = booking.room.property.owner
        recipients = ((verification.user, "user"), (owner, "owner"))
        room_label = booking.room.room_name or f"Room {booking.room.room_number}"
    for recipient, role in recipients:
        record_points(
            user=recipient,
            points=100,
            event_type="police_verification",
            description=f"Police verification paid · {room_label}",
            source_key=f"police-verification:{verification.id}:{role}:{recipient.id}",
            booking=booking,
            police_verification=verification,
        )
