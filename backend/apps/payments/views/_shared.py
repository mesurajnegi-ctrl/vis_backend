"""Helpers shared by payment views."""

from decimal import Decimal, InvalidOperation

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.payments.ownerBonusReport import (
    parse_bonus_month,
    parse_collection_range,
)
from apps.properties.models import Room
from apps.bookings.monthlyRentLogic import (
    advance_booking_rent_schedule,
    initialize_booking_rent_schedule,
    monthly_tenure_end_date,
)
from apps.bookings.models import Booking
from apps.properties.services.image_plans import commission_for_days


def is_admin(user):
    return user.is_staff and user.role == "admin"


def create_booking_for_room(user, room_id, start_date, end_date):
    if not user.is_active or user.role != "user":
        raise ValueError("Only active renter accounts can create bookings.")
    room = Room.objects.select_for_update().select_related("property").filter(
        id=room_id,
        is_active=True,
        property__moderation_status="approved",
        property__owner__owner_kyc__status="verified",
    ).first()
    if not room:
        raise ValueError(
            "Room not found, inactive, or not approved for booking."
        )
    if end_date <= start_date or start_date < timezone.localdate():
        raise ValueError("Booking dates are invalid.")
    end_date = monthly_tenure_end_date(start_date)
    if room.bookings.filter(
        status__in=["pending", "confirmed"],
        start_date__lt=end_date,
        end_date__gt=start_date,
    ).exists():
        raise ValueError("Room is already booked for those dates.")
    monthly_price = room.monthly_rent
    if monthly_price is None or monthly_price <= 0:
        raise ValueError("Room has no active pricing.")
    commission = commission_for_days(room.image_plan, 30)
    return Booking.objects.create(
        user=user,
        room=room,
        start_date=start_date,
        end_date=end_date,
        total_amount=monthly_price + commission + (room.deposit or Decimal("0")),
    )


def validate_provider_order_details(
    payment_order,
    provider_payload,
    require_amount_and_currency=False,
):
    provider_order_id = provider_payload.get("order_id")
    provider_amount = provider_payload.get("order_amount")
    provider_currency = provider_payload.get("order_currency")
    if require_amount_and_currency and provider_order_id != payment_order.provider_order_id:
        raise ValueError("Cashfree order ID does not match the local order.")
    if provider_order_id and provider_order_id != payment_order.provider_order_id:
        raise ValueError("Cashfree order ID does not match the local order.")
    if require_amount_and_currency and (
        provider_amount is None or provider_currency is None
    ):
        raise ValueError("Cashfree order amount and currency are required.")
    if provider_amount is not None:
        try:
            amount = Decimal(str(provider_amount))
        except (InvalidOperation, TypeError, ValueError) as error:
            raise ValueError("Cashfree order amount is invalid.") from error
        if not amount.is_finite() or amount != payment_order.amount:
            raise ValueError("Cashfree order amount does not match the local order.")
    if provider_currency is not None and provider_currency != payment_order.currency:
        raise ValueError("Cashfree order currency does not match the local order.")
    if require_amount_and_currency and provider_currency != payment_order.currency:
        raise ValueError("Cashfree order currency does not match the local order.")


def reconcile_payment_order(payment_order, provider_payload):
    status_name = str(
        provider_payload.get("order_status") or provider_payload.get("status") or ""
    ).upper()
    validate_provider_order_details(
        payment_order,
        provider_payload,
        require_amount_and_currency=status_name == "PAID",
    )

    if payment_order.status == "paid" and status_name != "PAID":
        return False
    if payment_order.status == "cancelled" and status_name != "PAID":
        return False
    if status_name == "PAID":
        payment_order.provider_payload = {
            **payment_order.provider_payload,
            "latest_payment_attempt_status": "SUCCESS",
        }
        if payment_order.police_verification_id:
            payment_order.status = "paid"
            if payment_order.paid_at is None:
                raw_timestamp = (
                    provider_payload.get("payment_time")
                    or provider_payload.get("payment_completion_time")
                )
                parsed_timestamp = parse_datetime(str(raw_timestamp)) if raw_timestamp else None
                if parsed_timestamp is not None and timezone.is_naive(parsed_timestamp):
                    parsed_timestamp = timezone.make_aware(
                        parsed_timestamp,
                        timezone.get_current_timezone(),
                    )
                payment_order.paid_at = parsed_timestamp or timezone.now()
            return True
        if payment_order.booking.status == "cancelled":
            payment_order.status = "paid"
            if payment_order.paid_at is None:
                raw_timestamp = (
                    provider_payload.get("payment_time")
                    or provider_payload.get("payment_completion_time")
                )
                parsed_timestamp = parse_datetime(str(raw_timestamp)) if raw_timestamp else None
                if parsed_timestamp is not None and timezone.is_naive(parsed_timestamp):
                    parsed_timestamp = timezone.make_aware(
                        parsed_timestamp,
                        timezone.get_current_timezone(),
                    )
                payment_order.paid_at = parsed_timestamp or timezone.now()
            return False
        if (
            payment_order.status == "paid"
            and payment_order.provider_payload.get("booking_capacity_review_required")
        ):
            return False
        if payment_order.status != "paid" and payment_order.booking.status != "confirmed":
            room = Room.objects.select_for_update().get(pk=payment_order.booking.room_id)
            overlapping_bookings = Booking.objects.filter(
                room_id=room.id,
                status__in=["pending", "confirmed"],
                start_date__lt=payment_order.booking.end_date,
                end_date__gt=payment_order.booking.start_date,
            ).exclude(pk=payment_order.booking_id).count()
            if (
                not room.is_active
                or room.status == "inactive"
                or room.current_tenants >= room.capacity
                or overlapping_bookings >= room.capacity
            ):
                payment_order.status = "paid"
                payment_order.provider_payload = {
                    **payment_order.provider_payload,
                    "booking_capacity_review_required": True,
                }
                if payment_order.paid_at is None:
                    raw_timestamp = (
                        provider_payload.get("payment_time")
                        or provider_payload.get("payment_completion_time")
                    )
                    parsed_timestamp = parse_datetime(str(raw_timestamp)) if raw_timestamp else None
                    if parsed_timestamp is not None and timezone.is_naive(parsed_timestamp):
                        parsed_timestamp = timezone.make_aware(
                            parsed_timestamp,
                            timezone.get_current_timezone(),
                        )
                    payment_order.paid_at = parsed_timestamp or timezone.now()
                return False
            room.current_tenants += 1
            room.status = "full" if room.current_tenants >= room.capacity else "available"
            room.save(update_fields=["current_tenants", "status"])
        payment_order.status = "paid"
        if payment_order.paid_at is None:
            raw_timestamp = (
                provider_payload.get("payment_time")
                or provider_payload.get("payment_completion_time")
            )
            parsed_timestamp = parse_datetime(str(raw_timestamp)) if raw_timestamp else None
            if parsed_timestamp is not None and timezone.is_naive(parsed_timestamp):
                parsed_timestamp = timezone.make_aware(
                    parsed_timestamp,
                    timezone.get_current_timezone(),
                )
            payment_order.paid_at = parsed_timestamp or timezone.now()
        booking = payment_order.booking
        booking.status = "confirmed"
        booking.save(update_fields=["status"])
        if booking.next_payment_date is None:
            initialize_booking_rent_schedule(booking)
        if payment_order.payment_request_id:
            payment_request = payment_order.payment_request
            if payment_request.status != "paid":
                payment_request.status = "paid"
                payment_request.save(update_fields=["status", "updated_at"])
                if payment_request.payment_type == "rent" and payment_request.due_date:
                    advance_booking_rent_schedule(booking, payment_request.due_date)
        return True
    if status_name in {"EXPIRED", "TERMINATED", "FAILED"}:
        payment_order.status = "failed"
    elif status_name in {"ACTIVE", "CREATED"}:
        payment_order.status = "created"
    return False


def payment_request_data(payment_request):
    booking = payment_request.booking
    room = payment_request.room
    return {
        "id": payment_request.id,
        "user_id": payment_request.user_id,
        "user_name": payment_request.user.name or payment_request.user.email,
        "room_id": room.id,
        "room_type": room.room_type,
        "property_id": room.property_id,
        "property_name": room.property.house_name,
        "booking_id": booking.id,
        "start_date": booking.start_date,
        "end_date": booking.end_date,
        "amount": payment_request.amount,
        "commission_amount": payment_request.commission_amount,
        "payment_type": payment_request.payment_type,
        "status": payment_request.status,
        "due_date": payment_request.due_date,
        "note": payment_request.note,
        "review_note": payment_request.review_note,
        "created_at": payment_request.created_at,
        "reviewed_at": payment_request.reviewed_at,
    }


def owner_settlement_data(settlement):
    payment_order = settlement.payment_order
    booking = payment_order.booking
    cancellation_review = payment_order.provider_payload.get(
        "cancellation_review",
        {},
    )
    return {
        "id": settlement.id,
        "order_id": payment_order.provider_order_id,
        "booking_id": booking.id,
        "property_name": booking.room.property.house_name,
        "renter_name": booking.user.name or booking.user.email,
        "gross_amount": settlement.gross_amount,
        "commission_amount": settlement.commission_amount,
        "owner_amount": settlement.owner_amount,
        "status": settlement.status,
        "booking_status": booking.status,
        "payment_order_status": payment_order.status,
        "requires_admin_review": bool(
            (
                payment_order.provider_payload.get("cancellation_review_required")
                or payment_order.provider_payload.get(
                    "booking_capacity_review_required",
                )
            )
            and not cancellation_review.get("resolved_at")
        ),
        "cancellation_review": cancellation_review or None,
        "paid_at": settlement.paid_at,
        "created_at": settlement.created_at,
    }


def owner_charge_invoice_data(invoice):
    return {
        "id": invoice.id,
        "invoice_number": invoice.invoice_number,
        "billing_month": invoice.billing_month,
        "total_amount": invoice.total_amount,
        "status": invoice.status,
        "payment_reference": invoice.payment_reference,
        "admin_note": invoice.admin_note,
        "email_sent_at": invoice.email_sent_at,
        "paid_at": invoice.paid_at,
        "created_at": invoice.created_at,
        "owner_name": invoice.owner.name or invoice.owner.email,
        "owner_email": invoice.owner.email,
        "line_items": [
            {
                "id": item.id,
                "booking_id": item.booking_id,
                "renter_name": item.renter_name,
                "renter_email": item.renter_email,
                "property_name": item.property_name,
                "room_number": item.room_number,
                "image_plan": item.image_plan,
                "amount": item.amount,
            }
            for item in invoice.line_items.all()
        ],
    }


def bonus_month_response(request):
    try:
        month = parse_bonus_month(request.query_params.get("month"))
        minimum = parse_collection_range(
            request.query_params.get("min_collected"),
            "min_collected",
        )
        maximum = parse_collection_range(
            request.query_params.get("max_collected"),
            "max_collected",
        )
    except ValueError as error:
        from rest_framework import status
        from rest_framework.response import Response

        return None, Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
    if minimum is not None and maximum is not None and minimum > maximum:
        from rest_framework import status
        from rest_framework.response import Response

        return None, Response(
            {"detail": "min_collected cannot be greater than max_collected."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return (month, minimum, maximum), None
