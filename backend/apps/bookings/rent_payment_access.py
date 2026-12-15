"""Current rent-cycle payment access and deadline rules."""

from datetime import datetime, time, timedelta

from django.db.models import Exists, OuterRef, F
from django.utils import timezone

from apps.bookings.models import Booking
from apps.bookings.monthlyRentLogic import (
    RENT_PAYMENT_WINDOW_DAYS,
    rent_payment_window_start_date,
)
from apps.payments.models import PaymentOrder, PaymentRequest

RENT_PAYMENT_DEADLINE_TIME = time(22, 30)


def _local_now(now: datetime | None = None) -> datetime:
    current_time = now or timezone.now()
    if timezone.is_naive(current_time):
        current_time = timezone.make_aware(
            current_time,
            timezone.get_current_timezone(),
        )
    return timezone.localtime(current_time)


def get_rent_payment_access(user, now: datetime | None = None) -> dict:
    current_time = _local_now(now)
    paid_request = PaymentRequest.objects.filter(
        booking_id=OuterRef("pk"),
        payment_type="rent",
        due_date=OuterRef("next_payment_date"),
        status="paid",
    )
    paid_order = PaymentOrder.objects.filter(
        booking_id=OuterRef("pk"),
        payment_request__payment_type="rent",
        payment_request__due_date=OuterRef("next_payment_date"),
        status="paid",
    )
    booking = (
        Booking.objects.filter(
            user=user,
            status="confirmed",
            next_payment_date__isnull=False,
            room__monthly_rent__gt=0,
        )
        .annotate(
            rent_paid_by_request=Exists(paid_request),
            rent_paid_by_order=Exists(paid_order),
        )
        .filter(rent_paid_by_request=False, rent_paid_by_order=False)
        .select_related("room", "room__property")
        .order_by("next_payment_date", "id")
        .first()
    )
    if booking is None:
        return {
            "has_pending_rent": False,
            "booking_id": None,
            "property_name": None,
            "due_date": None,
            "window_opens_on": None,
            "deadline_at": None,
            "payment_window_open": False,
            "restricted": False,
        }

    due_date = booking.next_payment_date
    window_opens_on = rent_payment_window_start_date(due_date)
    deadline = timezone.make_aware(
        datetime.combine(due_date, RENT_PAYMENT_DEADLINE_TIME),
        timezone.get_current_timezone(),
    )
    return {
        "has_pending_rent": True,
        "booking_id": booking.id,
        "property_name": booking.room.property.house_name,
        "due_date": due_date.isoformat(),
        "window_opens_on": window_opens_on.isoformat(),
        "deadline_at": deadline.isoformat(),
        "payment_window_open": current_time.date() >= window_opens_on,
        "restricted": current_time >= deadline,
    }


def is_rent_payment_restricted(user, now: datetime | None = None) -> bool:
    return get_rent_payment_access(user, now).get("restricted", False)


def can_pay_rent_request(user, payment_request_id, now: datetime | None = None) -> bool:
    try:
        request_id = int(payment_request_id)
    except (TypeError, ValueError):
        return False

    current_time = _local_now(now)
    last_window_due_date = current_time.date() + timedelta(
        days=RENT_PAYMENT_WINDOW_DAYS - 1,
    )
    return PaymentRequest.objects.filter(
        id=request_id,
        user=user,
        payment_type="rent",
        status="approved",
        due_date__lte=last_window_due_date,
        due_date=F("booking__next_payment_date"),
        booking__status="confirmed",
    ).exists()
