"""Admin booking review and lifecycle management APIs."""

from datetime import timedelta

from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import CharField, Q
from django.db.models.functions import Cast
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.bookings.models import Booking
from apps.bookings.monthlyRentLogic import initialize_booking_rent_schedule
from apps.bookings.serializers import BookingSerializer
from apps.common.permissions import IsApplicationAdmin
from apps.users.admin_audit import record_admin_action
from apps.payments.cashfree import (
    CashfreeOrderCancellationError,
    cancel_open_payment_orders,
)
from apps.payments.models import PaymentRequest


def _booking_data(booking):
    return {
        **BookingSerializer(booking).data,
        "user": {
            "id": booking.user_id,
            "name": booking.user.name or booking.user.email,
            "email": booking.user.email,
            "phone": booking.user.phone,
            "role": booking.user.role,
            "is_active": booking.user.is_active,
        },
        "owner": {
            "id": booking.room.property.owner_id,
            "name": booking.room.property.owner.name or booking.room.property.owner.email,
            "email": booking.room.property.owner.email,
            "phone": booking.room.property.owner.phone,
        },
        "room_id": booking.room_id,
        "room_number": booking.room.room_number,
        "property_id": booking.room.property_id,
        "property_name": booking.room.property.house_name,
        "rent_collection_method": booking.rent_collection_method,
        "payment_orders": [
            {
                "id": order.id,
                "order_id": order.provider_order_id,
                "amount": order.amount,
                "status": order.status,
                "created_at": order.created_at,
                "paid_at": order.paid_at,
            }
            for order in booking.payment_orders.all()
        ],
    }


class AdminBookingManagementAPIView(APIView):
    """Search bookings and perform safe, auditable lifecycle transitions."""

    permission_classes = [IsAuthenticated, IsApplicationAdmin]

    def get(self, request, booking_id=None):
        bookings = Booking.objects.select_related(
            "user",
            "room",
            "room__property",
            "room__property__owner",
            "room__property__owner",
        ).prefetch_related("payment_orders").filter(
            user__role__in=("user", "owner"),
        )
        if booking_id is not None:
            booking = bookings.filter(pk=booking_id).first()
            if booking is None:
                return Response(
                    {"detail": "Booking not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            return Response(_booking_data(booking))

        query = str(request.query_params.get("q", "")).strip()[:100]
        booking_status = request.query_params.get("status")
        if booking_status:
            if booking_status not in dict(Booking.STATUS_CHOICES):
                return Response(
                    {"detail": "status must be pending, confirmed, or cancelled."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            bookings = bookings.filter(status=booking_status)
        if query:
            bookings = bookings.annotate(
                booking_id_text=Cast("id", output_field=CharField()),
                payment_id_text=Cast("payment_orders__id", output_field=CharField()),
            ).filter(
                Q(user__name__icontains=query)
                | Q(user__email__icontains=query)
                | Q(user__phone__icontains=query)
                | Q(room__property__owner__name__icontains=query)
                | Q(room__property__owner__email__icontains=query)
                | Q(room__property__owner__phone__icontains=query)
                | Q(room__room_number__icontains=query)
                | Q(room__property__house_name__icontains=query)
                | Q(booking_id_text__icontains=query)
                | Q(payment_id_text__icontains=query)
                | Q(payment_orders__provider_order_id__icontains=query)
            ).distinct()
        for query_param, field in (
            ("user_id", "user_id"),
            ("room_id", "room_id"),
            ("property_id", "room__property_id"),
        ):
            value = request.query_params.get(query_param)
            if value:
                try:
                    bookings = bookings.filter(**{field: int(value)})
                except (TypeError, ValueError):
                    return Response(
                        {"detail": f"{query_param} must be a valid integer."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

        try:
            page_number = max(int(request.query_params.get("page", 1)), 1)
            page_size = min(max(int(request.query_params.get("page_size", 20)), 1), 100)
        except (TypeError, ValueError):
            return Response(
                {"detail": "page and page_size must be valid integers."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        page = Paginator(bookings.order_by("-created_at", "-id"), page_size).get_page(
            page_number
        )
        return Response(
            {
                "results": [_booking_data(booking) for booking in page.object_list],
                "pagination": {
                    "page": page.number,
                    "pages": page.paginator.num_pages,
                    "total": page.paginator.count,
                    "page_size": page_size,
                },
            }
        )

    @transaction.atomic
    def patch(self, request, booking_id):
        if set(request.data.keys()) != {"status"}:
            return Response(
                {"detail": "Provide only the requested status."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        next_status = request.data.get("status")
        if not isinstance(next_status, str) or next_status not in dict(
            Booking.STATUS_CHOICES
        ):
            return Response(
                {"detail": "status must be pending, confirmed, or cancelled."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        booking = (
            Booking.objects.select_for_update()
            .select_related("user", "room", "room__property")
            .filter(pk=booking_id, user__role__in=("user", "owner"))
            .first()
        )
        if booking is None:
            return Response(
                {"detail": "Booking not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        if next_status == booking.status:
            return Response(_booking_data(booking))
        if booking.status == "cancelled":
            return Response(
                {"detail": "Cancelled bookings cannot be reopened."},
                status=status.HTTP_409_CONFLICT,
            )

        room = booking.room
        if next_status == "confirmed":
            if booking.status != "pending":
                return Response(
                    {"detail": "Only pending bookings can be confirmed."},
                    status=status.HTTP_409_CONFLICT,
                )
            if booking.rent_collection_method != "offline" and not booking.payment_orders.filter(
                status="paid"
            ).exists():
                return Response(
                    {
                        "detail": (
                            "An online booking cannot be confirmed before its "
                            "payment is paid."
                        )
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            if (
                not room.is_active
                or room.status == "inactive"
                or room.property.moderation_status != "approved"
                or room.current_tenants >= room.capacity
            ):
                return Response(
                    {"detail": "The room is inactive or has no remaining capacity."},
                    status=status.HTTP_409_CONFLICT,
                )
            overlapping = room.bookings.filter(
                status="confirmed",
                start_date__lt=booking.end_date,
                end_date__gt=booking.start_date,
            ).exclude(pk=booking.pk).count()
            if overlapping >= room.capacity:
                return Response(
                    {"detail": "The room is full for the booking date range."},
                    status=status.HTTP_409_CONFLICT,
                )
            room.current_tenants += 1
            room.status = (
                "full"
                if room.current_tenants >= room.capacity
                else "available"
            )
            room.save(update_fields=["current_tenants", "status"])
            previous_status = booking.status
            booking.status = "confirmed"
            booking.save(update_fields=["status"])
            initialize_booking_rent_schedule(booking)
            record_admin_action(
                actor=request.user,
                action="booking.status_updated",
                target_type="booking",
                target_id=booking.id,
                changes={
                    "status": {
                        "from": previous_status,
                        "to": booking.status,
                    },
                    "room_id": room.id,
                },
            )
            return Response(_booking_data(booking))

        try:
            cancel_open_payment_orders(booking, allow_paid_cancellation=True)
        except CashfreeOrderCancellationError as error:
            return Response(
                {"detail": str(error)},
                status=error.http_status,
            )

        was_confirmed = booking.status == "confirmed"
        previous_status = booking.status
        booking.status = "cancelled"
        booking.save(update_fields=["status"])
        if was_confirmed and room.current_tenants > 0:
            room.current_tenants -= 1
            room.status = (
                "inactive"
                if not room.is_active or room.status == "inactive"
                else "full"
                if room.current_tenants >= room.capacity
                else "available"
            )
            room.save(update_fields=["current_tenants", "status"])
        PaymentRequest.objects.filter(
            booking=booking,
            status__in=["requested", "approved"],
        ).update(
            status="cancelled",
            reviewed_at=timezone.now(),
            updated_at=timezone.now(),
        )
        record_admin_action(
            actor=request.user,
            action="booking.status_updated",
            target_type="booking",
            target_id=booking.id,
            changes={
                "status": {
                    "from": previous_status,
                    "to": booking.status,
                },
                "room_id": room.id,
            },
        )
        return Response(_booking_data(booking))
