from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.bookings.models import Booking, RentReminderDelivery
from apps.bookings.monthlyRentLogic import (
    RENT_REMINDER_LEAD_DAYS,
    RENT_REQUEST_LEAD_DAYS,
    is_rent_email_time,
)
from apps.payments.models import PaymentOrder, PaymentRequest
from apps.payments.ownerChargesCalculator import get_monthly_owner_charge_for_room


class Command(BaseCommand):
    help = "Create due rent requests and send idempotent monthly-rent reminders."

    def handle(self, *args, **options):
        if not is_rent_email_time():
            self.stdout.write("Rent job skipped: it only runs at 19:30 business-local time.")
            return

        today = timezone.localdate()
        reminder_slots = {
            today + timedelta(days=days_before): reminder_type
            for reminder_type, days_before in RENT_REMINDER_LEAD_DAYS.items()
        }
        request_due_date = today + timedelta(days=RENT_REQUEST_LEAD_DAYS)
        retry_deliveries = RentReminderDelivery.objects.filter(
            sent_at__isnull=True,
            attempt_count__gt=0,
            last_error__gt="",
            due_date__gte=today,
            booking__status="confirmed",
            booking__user__is_active=True,
            booking__user__role="user",
        )
        retry_slots_by_cycle = {}
        for delivery in retry_deliveries.values("booking_id", "due_date", "reminder_type"):
            retry_slots_by_cycle.setdefault(
                (delivery["booking_id"], delivery["due_date"]), set()
            ).add(delivery["reminder_type"])
        retry_due_dates = {due_date for _, due_date in retry_slots_by_cycle}
        target_due_dates = set(reminder_slots) | retry_due_dates | {request_due_date}
        bookings = Booking.objects.filter(
            status="confirmed",
            room__monthly_rent__gt=0,
            next_payment_date__in=target_due_dates,
            user__is_active=True,
            user__role="user",
        )

        sent = 0
        created = 0
        for candidate in bookings.select_related("user", "room", "room__property").iterator(chunk_size=100):
            with transaction.atomic():
                booking = Booking.objects.select_for_update().select_related(
                    "user", "room", "room__property"
                ).filter(
                    pk=candidate.pk,
                    status="confirmed",
                    user__is_active=True,
                    user__role="user",
                ).first()
                if not booking or booking.next_payment_date not in target_due_dates:
                    continue

                due_date = booking.next_payment_date
                payment_request, was_created = PaymentRequest.objects.get_or_create(
                    booking=booking,
                    payment_type="rent",
                    due_date=due_date,
                    defaults={
                        "user": booking.user,
                        "room": booking.room,
                        "amount": booking.room.monthly_rent,
                        "commission_amount": get_monthly_owner_charge_for_room(booking.room),
                        "status": "approved",
                        "note": f"Monthly room rent due {due_date:%d %B %Y}.",
                    },
                )
                payment_request = PaymentRequest.objects.select_for_update().get(
                    pk=payment_request.pk
                )
                created += int(was_created)

                if payment_request.status not in {"requested", "approved"}:
                    continue
                if PaymentOrder.objects.filter(
                    payment_request=payment_request,
                    status="paid",
                ).exists():
                    continue
                expected_commission = get_monthly_owner_charge_for_room(booking.room)
                if payment_request.commission_amount != expected_commission:
                    payment_request.commission_amount = expected_commission
                    payment_request.save(update_fields=["commission_amount", "updated_at"])

                reminder_types = []
                current_reminder = reminder_slots.get(due_date)
                if current_reminder:
                    reminder_types.append(current_reminder)
                retry_slots = retry_slots_by_cycle.get((booking.id, due_date), set())
                reminder_types.extend(
                    reminder_type
                    for reminder_type in RENT_REMINDER_LEAD_DAYS
                    if reminder_type in retry_slots and reminder_type not in reminder_types
                )
                for reminder_type in reminder_types:
                    delivery, _ = RentReminderDelivery.objects.get_or_create(
                        booking=booking,
                        due_date=due_date,
                        reminder_type=reminder_type,
                    )
                    delivery = RentReminderDelivery.objects.select_for_update().get(pk=delivery.pk)
                    if delivery.sent_at:
                        continue

                    days_before = RENT_REMINDER_LEAD_DAYS[reminder_type]
                    timing = (
                        "in three hours"
                        if reminder_type == "three_hour"
                        else f"in {days_before} day{'s' if days_before != 1 else ''}"
                    )
                    subject = f"Rooista room rent payment is due {timing}"
                    message = (
                        f"Hello {booking.user.name or booking.user.email},\n\n"
                        f"Rent for {booking.room.property.house_name}, room "
                        f"{booking.room.room_number or booking.room.room_type}, is due on "
                        f"{due_date:%d %B %Y}. Amount: INR {payment_request.amount}.\n\n"
                        "Sign in to your Rooista user panel to review and pay the pending rent."
                    )
                    delivery.attempt_count += 1
                    delivery.last_attempt_at = timezone.now()
                    try:
                        delivered = send_mail(
                            subject,
                            message,
                            settings.DEFAULT_FROM_EMAIL,
                            [booking.user.email],
                            fail_silently=False,
                        )
                        if delivered != 1:
                            raise RuntimeError("Email backend did not accept the reminder.")
                        delivery.sent_at = timezone.now()
                        delivery.last_error = ""
                        sent += 1
                    except Exception as error:
                        delivery.last_error = type(error).__name__
                        self.stderr.write(
                            self.style.WARNING(
                                f"Reminder delivery failed for booking {booking.id} ({reminder_type})."
                            )
                        )
                    delivery.save(
                        update_fields=["attempt_count", "last_attempt_at", "sent_at", "last_error"]
                    )

        self.stdout.write(
            self.style.SUCCESS(f"Created {created} rent request(s); sent {sent} rent reminder(s).")
        )
