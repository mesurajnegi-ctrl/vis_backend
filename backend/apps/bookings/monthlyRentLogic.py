import calendar
from datetime import date, time, timedelta

from django.utils import timezone


RENT_REQUEST_LEAD_DAYS = 5
RENT_PAYMENT_WINDOW_DAYS = 5
RENT_REMINDER_LEAD_DAYS = {
    "three_day": 3,
    "one_day": 1,
    "three_hour": 0,
}
RENT_EMAIL_LOCAL_TIME = time(19, 30)


def monthly_tenure_end_date(start_date: date) -> date:
    """Return the same day in the following month, clamped to that month's end."""
    month_index = start_date.month % 12 + 1
    year = start_date.year + (start_date.month // 12)
    return date(year, month_index, min(start_date.day, calendar.monthrange(year, month_index)[1]))


def next_month_due_date(current_due_date: date, anchor_day: int) -> date:
    if not 1 <= anchor_day <= 31:
        raise ValueError("anchor_day must be between 1 and 31")

    month_index = current_due_date.month % 12 + 1
    year = current_due_date.year + (current_due_date.month // 12)
    day = min(anchor_day, calendar.monthrange(year, month_index)[1])
    return date(year, month_index, day)


def rent_request_creation_date(due_date: date) -> date:
    return due_date - timedelta(days=RENT_REQUEST_LEAD_DAYS)


def rent_payment_window_start_date(due_date: date) -> date:
    return due_date - timedelta(days=RENT_PAYMENT_WINDOW_DAYS - 1)


def reminder_date_for(due_date: date, reminder_type: str) -> date:
    try:
        days_before = RENT_REMINDER_LEAD_DAYS[reminder_type]
    except KeyError as error:
        raise ValueError(f"Unsupported rent reminder type: {reminder_type}") from error
    return due_date - timedelta(days=days_before)


def initialize_booking_rent_schedule(booking) -> bool:
    if booking.status != "confirmed" or not booking.room.monthly_rent:
        return False

    due_date = booking.end_date
    booking.rent_anchor_day = booking.start_date.day
    booking.next_payment_date = due_date
    booking.rent_reminder_date = rent_request_creation_date(due_date)
    booking.save(update_fields=["rent_anchor_day", "next_payment_date", "rent_reminder_date"])
    return True


def advance_booking_rent_schedule(
    booking, paid_due_date: date, as_of_date: date | None = None
) -> bool:
    if (
        booking.status != "confirmed"
        or booking.next_payment_date != paid_due_date
        or booking.rent_anchor_day is None
    ):
        return False

    next_due_date = next_month_due_date(paid_due_date, booking.rent_anchor_day)
    effective_date = as_of_date or timezone.localdate()
    while next_due_date <= effective_date:
        next_due_date = next_month_due_date(next_due_date, booking.rent_anchor_day)

    booking.end_date = next_due_date
    booking.next_payment_date = next_due_date
    booking.rent_reminder_date = rent_request_creation_date(next_due_date)
    booking.save(update_fields=["end_date", "next_payment_date", "rent_reminder_date"])
    return True


def is_rent_email_time(now=None) -> bool:
    local_now = timezone.localtime(now) if now else timezone.localtime()
    return local_now.time().replace(second=0, microsecond=0, tzinfo=None) == RENT_EMAIL_LOCAL_TIME
