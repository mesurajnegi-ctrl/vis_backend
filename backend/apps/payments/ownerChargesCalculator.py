from datetime import date
from decimal import Decimal

from django.db import transaction

from apps.bookings.models import Booking
from apps.properties.services.image_plans import commission_for_days
from .models import OwnerChargeInvoice, OwnerChargeLineItem, PaymentOrder


def get_monthly_owner_charge_for_room(room):
    """Return the configured fixed monthly charge for a room's image plan."""
    return commission_for_days(room.image_plan, 30)


def _month_bounds(billing_month):
    if billing_month.day != 1:
        raise ValueError("billing_month must be the first day of a month.")
    next_month = date(
        billing_month.year + (billing_month.month == 12),
        1 if billing_month.month == 12 else billing_month.month + 1,
        1,
    )
    return billing_month, next_month


def generate_owner_charge_invoices(billing_month):
    """Create one idempotent invoice per owner for offline platform bookings."""
    month_start, next_month = _month_bounds(billing_month)
    online_paid_booking_ids = PaymentOrder.objects.filter(
        status="paid",
        payment_request__payment_type="rent",
        payment_request__due_date__gte=month_start,
        payment_request__due_date__lt=next_month,
    ).values_list("booking_id", flat=True)
    bookings = (
        Booking.objects.filter(
            status="confirmed",
            rent_collection_method="offline",
            start_date__lt=next_month,
            end_date__gt=month_start,
            user__role="user",
        )
        .exclude(id__in=online_paid_booking_ids)
        .select_related("user", "room", "room__property", "room__property__owner")
        .order_by("room__property__owner_id", "id")
    )
    bookings_by_owner = {}
    charges_by_plan = {}
    for booking in bookings:
        if booking.room.image_plan not in charges_by_plan:
            charges_by_plan[booking.room.image_plan] = get_monthly_owner_charge_for_room(booking.room)
        amount = charges_by_plan[booking.room.image_plan]
        if amount > Decimal("0.00"):
            bookings_by_owner.setdefault(booking.room.property.owner, []).append((booking, amount))

    invoice_ids = []
    for owner, owner_bookings in bookings_by_owner.items():
        total = sum((amount for _, amount in owner_bookings), Decimal("0.00"))
        invoice_number = f"OC-{month_start:%Y%m}-{owner.id}"
        with transaction.atomic():
            invoice, created = OwnerChargeInvoice.objects.get_or_create(
                owner=owner,
                billing_month=month_start,
                defaults={
                    "invoice_number": invoice_number,
                    "total_amount": total,
                },
            )
            if created:
                OwnerChargeLineItem.objects.bulk_create([
                    OwnerChargeLineItem(
                        invoice=invoice,
                        booking=booking,
                        room=booking.room,
                        renter_name=booking.user.name or booking.user.email,
                        renter_email=booking.user.email,
                        property_name=booking.room.property.house_name,
                        room_number=booking.room.room_number,
                        image_plan=booking.room.image_plan,
                        amount=amount,
                    )
                    for booking, amount in owner_bookings
                ])
            invoice_ids.append(invoice.id)
    return invoice_ids
