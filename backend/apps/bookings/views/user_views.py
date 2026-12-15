"""Renter dashboard, booking lifecycle, and calendar endpoints."""

from datetime import date, datetime, time, timedelta

from django.core.paginator import Paginator
from django.db import transaction
from django.db.utils import ProgrammingError
from django.db.models import F, Q, Sum
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.api_cache import cache_api_get
from apps.common.permissions import RentPaymentRestrictionPermission
from apps.bookings.models import Booking
from apps.bookings.monthlyRentLogic import (
    RENT_PAYMENT_WINDOW_DAYS,
    RENT_REMINDER_LEAD_DAYS,
    monthly_tenure_end_date,
)
from apps.bookings.rent_payment_access import get_rent_payment_access
from apps.payments.cashfree import (
    CashfreeOrderCancellationError,
    cancel_open_payment_orders,
)
from apps.payments.models import PaymentRequest
from apps.bookings.serializers import BookingSerializer
from apps.achievements.services import award_booking_cancellation


class CancelBookingAPIView(APIView):
    """Cancel one of the authenticated renter's bookings."""

    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    @transaction.atomic
    def post(self, request, booking_id):
        booking = Booking.objects.select_for_update().filter(
            id=booking_id,
            user=request.user,
        ).first()
        if not booking:
            return Response({"detail": "Booking not found."}, status=status.HTTP_404_NOT_FOUND)
        if booking.status == "cancelled":
            return Response(BookingSerializer(booking).data, status=status.HTTP_200_OK)
        try:
            cancel_open_payment_orders(booking, allow_paid_cancellation=True)
        except CashfreeOrderCancellationError as error:
            return Response(
                {"detail": str(error)},
                status=error.http_status,
            )
        booking.refresh_from_db(fields=["status"])
        was_confirmed = booking.status == "confirmed"
        booking.status = "cancelled"
        booking.save(update_fields=["status"])
        award_booking_cancellation(booking)
        room = booking.room
        if was_confirmed and room.current_tenants > 0:
            room.current_tenants -= 1
            room.status = "available" if room.status != "inactive" else "inactive"
            room.save(update_fields=["current_tenants", "status"])
        PaymentRequest.objects.filter(
            booking=booking,
            status__in=["requested", "approved"],
        ).update(status="cancelled", reviewed_at=timezone.now(), updated_at=timezone.now())
        return Response(BookingSerializer(booking).data, status=status.HTTP_200_OK)


class ScheduleBookingMoveInAPIView(APIView):
    """Set or clear the renter's scheduled move-in timestamp."""

    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    @transaction.atomic
    def post(self, request, booking_id):
        booking = Booking.objects.select_for_update().filter(
            id=booking_id,
            user=request.user,
        ).first()
        if not booking:
            return Response({"detail": "Booking not found."}, status=status.HTTP_404_NOT_FOUND)
        if booking.status == "cancelled":
            return Response({"detail": "Cancelled bookings cannot be rescheduled."}, status=status.HTTP_400_BAD_REQUEST)

        requested_move_in_raw = request.data.get("requested_move_in_at")

        if requested_move_in_raw in (None, "", "null"):
            booking.requested_move_in_at = None
            booking.save(update_fields=["requested_move_in_at"])
            return Response(BookingSerializer(booking).data, status=status.HTTP_200_OK)

        try:
            requested_move_in_at = timezone.datetime.fromisoformat(str(requested_move_in_raw).replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return Response({"detail": "requested_move_in_at must be a valid ISO datetime string."}, status=status.HTTP_400_BAD_REQUEST)

        if timezone.is_naive(requested_move_in_at):
            requested_move_in_at = timezone.make_aware(requested_move_in_at, timezone.get_current_timezone())

        if requested_move_in_at < timezone.now():
            return Response({"detail": "requested_move_in_at must be in the future."}, status=status.HTTP_400_BAD_REQUEST)

        requested_date = requested_move_in_at.date()
        if requested_date < booking.start_date or requested_date > booking.end_date:
            return Response({"detail": "requested_move_in_at must fall within the booking date range."}, status=status.HTTP_400_BAD_REQUEST)

        booking.requested_move_in_at = requested_move_in_at
        booking.save(update_fields=["requested_move_in_at"])
        return Response(BookingSerializer(booking).data, status=status.HTTP_200_OK)


class CurrentMonthCalendarAPIView(APIView):
    """Return role-scoped booking, rent, reminder, and payment calendar events."""

    permission_classes = [IsAuthenticated]

    @cache_api_get(
        key_prefix="booking-calendar",
        allowed_roles=frozenset({"user", "owner", "admin"}),
        staff_admin=True,
    )
    def get(self, request):
        user = request.user
        if user.role == "admin" and user.is_staff:
            bookings = Booking.objects.all()
        elif user.role == "owner":
            bookings = Booking.objects.filter(room__property__owner_id=user.id)
        elif user.role == "user":
            bookings = Booking.objects.filter(user_id=user.id)
        else:
            return Response({"detail": "Panel access required."}, status=status.HTTP_403_FORBIDDEN)

        today = timezone.localdate()
        try:
            year = int(request.query_params.get("year", today.year))
        except (TypeError, ValueError):
            return Response({"detail": "year must be a valid calendar year."}, status=status.HTTP_400_BAD_REQUEST)
        if not 1900 <= year < 9999:
            return Response({"detail": "year must be between 1900 and 9998."}, status=status.HTTP_400_BAD_REQUEST)

        year_start = date(year, 1, 1)
        next_year = date(year + 1, 1, 1)
        year_end = next_year - timedelta(days=1)
        year_start_at = timezone.make_aware(
            datetime.combine(year_start, time.min),
            timezone.get_current_timezone(),
        )
        next_year_at = timezone.make_aware(
            datetime.combine(next_year, time.min),
            timezone.get_current_timezone(),
        )

        bookings = bookings.filter(
            status__in=["pending", "confirmed"],
            start_date__lt=next_year,
            end_date__gte=year_start,
        ).select_related("room", "room__property").order_by("start_date", "id")[:2000]
        bookings = list(bookings)

        events = []
        paid_rent_cycles = set()
        for booking in bookings:
            property_name = booking.room.property.house_name
            room_name = booking.room.room_name or booking.room.room_type
            events.append({
                "id": f"booking-{booking.id}",
                "type": "booking",
                "start_date": booking.start_date,
                "end_date": booking.end_date,
                "label": f"{property_name} · {room_name}",
                "status": booking.status,
            })
            due_date = booking.next_payment_date
            if user.role == "user" and due_date and year_start <= due_date <= year_end:
                events.append({
                    "id": f"rent-{booking.id}-{due_date.isoformat()}",
                    "type": "rent_due",
                    "start_date": due_date,
                    "end_date": due_date,
                    "label": f"Rent due · {property_name} · {room_name}",
                    "status": "pending",
                })
            if user.role == "user" and due_date:
                for reminder_type, days_before in RENT_REMINDER_LEAD_DAYS.items():
                    reminder_date = due_date - timedelta(days=days_before)
                    if year_start <= reminder_date <= year_end:
                        reminder_label = (
                            "in three hours"
                            if reminder_type == "three_hour"
                            else f"in {days_before} day{'s' if days_before != 1 else ''}"
                        )
                        events.append({
                            "id": f"rent-reminder-{booking.id}-{reminder_date.isoformat()}",
                            "type": "rent_reminder",
                            "start_date": reminder_date,
                            "end_date": reminder_date,
                            "label": f"Rent reminder {reminder_label} · {property_name} · {room_name}",
                            "status": "pending",
                        })

        if user.role == "user":
            from apps.payments.models import PaymentOrder, PaymentRequest

            paid_rent_cycles.update(
                PaymentRequest.objects.filter(
                    user_id=user.id,
                    payment_type="rent",
                    status="paid",
                    due_date__range=(year_start, year_end),
                ).values_list("booking_id", "due_date")
            )
            paid_rent_cycles.update(
                PaymentOrder.objects.filter(
                    user_id=user.id,
                    status="paid",
                    payment_request__payment_type="rent",
                    payment_request__due_date__range=(year_start, year_end),
                ).values_list("payment_request__booking_id", "payment_request__due_date")
            )
            if paid_rent_cycles:
                paid_cycle_event_ids = set()
                for booking_id, due_date in paid_rent_cycles:
                    paid_cycle_event_ids.add(f"rent-{booking_id}-{due_date.isoformat()}")
                    for days_before in RENT_REMINDER_LEAD_DAYS.values():
                        reminder_date = due_date - timedelta(days=days_before)
                        paid_cycle_event_ids.add(
                            f"rent-reminder-{booking_id}-{reminder_date.isoformat()}"
                        )
                events = [
                    event for event in events
                    if event["id"] not in paid_cycle_event_ids
                ]

            paid_orders = PaymentOrder.objects.filter(
                user_id=user.id,
                status="paid",
                paid_at__gte=year_start_at,
                paid_at__lt=next_year_at,
            ).filter(
                Q(payment_request__isnull=True)
                | Q(payment_request__payment_type="rent")
            ).select_related(
                "booking__room__property",
            ).order_by("paid_at", "id")[:2000]
            for payment in paid_orders:
                paid_at = timezone.localtime(payment.paid_at)
                room = payment.booking.room
                room_name = room.room_name or room.room_type
                events.append({
                    "id": f"rent-paid-{payment.id}",
                    "type": "rent_paid",
                    "start_date": paid_at.date(),
                    "end_date": paid_at.date(),
                    "label": (
                        f"Rent paid · {room.property.house_name} · {room_name} "
                        f"· INR {payment.amount}"
                    ),
                    "status": "paid",
                    "paid_at": paid_at.isoformat(),
                })

        events.sort(key=lambda event: (event["start_date"], event["type"], event["id"]))
        response_data = {
            "month": today.strftime("%Y-%m"),
            "year": year,
            "today": today,
            "current_time": timezone.localtime().isoformat(),
            "timezone": timezone.get_current_timezone_name(),
            "events": events,
            "truncated": len(bookings) == 2000,
        }
        if user.role == "user":
            next_rent = Booking.objects.filter(
                user_id=user.id,
                status="confirmed",
                next_payment_date__isnull=False,
            ).select_related("room", "room__property").order_by("next_payment_date", "id").first()
            response_data["next_payment"] = (
                {
                    "date": next_rent.next_payment_date,
                    "label": f"{next_rent.room.property.house_name} · {next_rent.room.room_name or next_rent.room.room_type}",
                }
                if next_rent
                else None
            )
        return Response(response_data)


class RentPaymentAccessAPIView(APIView):
    """Return the renter's current rent deadline and restriction state."""

    permission_classes = [IsAuthenticated]

    @cache_api_get(
        key_prefix="rent-payment-access",
        timeout=5,
        allowed_roles=frozenset({"user"}),
    )
    def get(self, request):
        if request.user.role != "user":
            return Response(
                {"detail": "Renter access required."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(get_rent_payment_access(request.user))


class UserDashboardAPIView(APIView):
    """Return paginated booking and payment details for a renter."""

    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    @cache_api_get(
        key_prefix="user-dashboard",
        allowed_roles=frozenset({"user"}),
    )
    def get(self, request):
        if request.user.role != "user":
            return Response(
                {"detail": "Renter access required."},
                status=status.HTTP_403_FORBIDDEN,
            )

        today = timezone.localdate()
        try:
            booking_page_number = max(int(request.query_params.get("bookings_page", 1)), 1)
            payment_page_number = max(int(request.query_params.get("payments_page", 1)), 1)
        except (TypeError, ValueError):
            return Response({"detail": "Page numbers must be valid integers."}, status=status.HTTP_400_BAD_REQUEST)

        all_bookings = request.user.bookings.select_related("room", "room__property").order_by("-created_at")
        booking_page = Paginator(all_bookings, 10).get_page(booking_page_number)
        bookings = list(booking_page.object_list)

        active_bookings = [
            booking for booking in bookings
            if booking.status == "confirmed" and booking.start_date <= today <= booking.end_date
        ]
        upcoming_bookings = [
            booking for booking in bookings
            if booking.status in {"pending", "confirmed"} and booking.start_date > today
        ]

        payments = []
        room_payments = []
        generated_payments = []
        paid_total = 0
        current_month_total = 0
        previous_month_total = 0
        next_month_rent = None
        recent_payment_page = None
        try:
            from apps.payments.models import PaymentOrder, PaymentRequest

            first_day_current = today.replace(day=1)
            first_day_previous = (first_day_current - timedelta(days=1)).replace(day=1)
            first_day_next = (first_day_current + timedelta(days=32)).replace(day=1)
            paid_orders = PaymentOrder.objects.filter(user=request.user, status="paid")
            payment_history_orders = PaymentOrder.objects.filter(
                user=request.user,
                status__in=["paid", "failed"],
                booking__isnull=False,
            )
            recent_payment_page = Paginator(
                payment_history_orders.order_by("-created_at", "-id"),
                5,
            ).get_page(payment_page_number)
            payments = list(recent_payment_page.object_list.select_related("booking", "booking__room", "booking__room__property", "payment_request"))
            room_orders = PaymentOrder.objects.filter(
                user=request.user,
                payment_request__isnull=True,
                booking__status__in=["pending", "confirmed"],
            ).select_related(
                "booking", "booking__room", "booking__room__property"
            ).order_by("-created_at", "-id")
            latest_paid_room_orders = {}
            latest_created_room_orders = {}
            latest_failed_room_orders = {}
            for order in room_orders:
                if order.status == "paid":
                    latest_paid_room_orders.setdefault(order.booking_id, order)
                elif order.status == "created":
                    latest_created_room_orders.setdefault(order.booking_id, order)
                elif order.status == "failed":
                    latest_failed_room_orders.setdefault(order.booking_id, order)
            visible_room_orders = {
                **latest_failed_room_orders,
                **latest_created_room_orders,
                **latest_paid_room_orders,
            }
            room_payments = [
                {
                    "id": payment.id,
                    "order_id": payment.provider_order_id,
                    "booking_id": payment.booking_id,
                    "property_name": payment.booking.room.property.house_name,
                    "amount": payment.amount,
                    "currency": payment.currency,
                    "status": payment.status,
                    "booking_status": payment.booking.status,
                    "payment_attempt_status": payment.provider_payload.get(
                        "latest_payment_attempt_status",
                    ),
                    "payment_type": "rent",
                    "can_pay": (
                        payment.status in {"created", "failed"}
                        and payment.booking.status != "cancelled"
                        and (
                            payment.booking.status != "pending"
                            or (
                                payment.booking.room.is_active
                                and payment.booking.room.status == "available"
                                and payment.booking.room.current_tenants
                                < payment.booking.room.capacity
                            )
                        )
                    ),
                    "created_at": payment.created_at,
                    "paid_at": payment.paid_at,
                }
                for payment in sorted(
                    visible_room_orders.values(),
                    key=lambda item: item.created_at,
                    reverse=True,
                )[:20]
            ]
            payment_requests = PaymentRequest.objects.filter(
                user=request.user,
                booking__status__in=["pending", "confirmed"],
            ).filter(
                Q(
                    payment_type="rent",
                    due_date=F("booking__next_payment_date"),
                )
                & (
                    Q(due_date__lte=today + timedelta(days=RENT_PAYMENT_WINDOW_DAYS - 1))
                    | Q(status="paid")
                    | Q(payment_order__status="paid")
                )
                | ~Q(payment_type="rent")
            ).select_related("room", "room__property", "booking").order_by("-created_at")
            generated_orders = {
                order.payment_request_id: order
                for order in PaymentOrder.objects.filter(
                    user=request.user,
                    payment_request__isnull=False,
                ).select_related("booking").order_by("-created_at", "-id")
            }
            generated_payments = [
                {
                    "id": payment_request.id,
                    "booking_id": payment_request.booking_id,
                    "booking_status": payment_request.booking.status,
                    "property_name": payment_request.room.property.house_name,
                    "room_type": payment_request.room.room_type,
                    "payment_type": payment_request.payment_type,
                    "amount": payment_request.amount,
                    "currency": "INR",
                    "status": (
                        "paid"
                        if payment_request.status == "paid"
                        or (
                            generated_orders.get(payment_request.id)
                            and generated_orders[payment_request.id].status == "paid"
                        )
                        else payment_request.status
                        if payment_request.status not in {"requested", "approved"}
                        else "failed"
                        if (
                            generated_orders.get(payment_request.id)
                            and generated_orders[payment_request.id].status == "failed"
                        )
                        else "pending"
                    ),
                    "due_date": payment_request.due_date,
                    "payment_order_status": generated_orders.get(payment_request.id).status if generated_orders.get(payment_request.id) else None,
                    "payment_attempt_status": (
                        generated_orders[payment_request.id].provider_payload.get(
                            "latest_payment_attempt_status",
                        )
                        if generated_orders.get(payment_request.id)
                        else None
                    ),
                    "created_at": payment_request.created_at,
                    "paid_at": generated_orders.get(payment_request.id).paid_at if generated_orders.get(payment_request.id) else None,
                }
                for payment_request in payment_requests
            ]
            current_month_total = paid_orders.filter(created_at__date__gte=first_day_current).aggregate(total=Sum("amount"))["total"] or 0
            previous_month_total = paid_orders.filter(created_at__date__gte=first_day_previous, created_at__date__lt=first_day_current).aggregate(total=Sum("amount"))["total"] or 0
            paid_total = paid_orders.aggregate(total=Sum("amount"))["total"] or 0
            next_booking = request.user.bookings.filter(status__in=["pending", "confirmed"], start_date__gte=first_day_next).select_related("room", "room__property").order_by("start_date").first()
            if next_booking:
                next_month_rent = {"amount": next_booking.room.monthly_rent or next_booking.total_amount, "due_date": next_booking.start_date, "property_name": next_booking.room.property.house_name, "room_type": next_booking.room.room_type}
        except ProgrammingError:
            pass

        from apps.achievements.models import BookingReward

        reward_rows = BookingReward.objects.filter(user=request.user)
        cashback_balance = reward_rows.filter(status="revealed").aggregate(total=Sum("cashback_amount"))["total"] or 0
        scratch_card_count = reward_rows.filter(status="available", cashback_amount__gt=0).count()

        return Response({
                "timezone": timezone.get_current_timezone_name(),
                "stats": {
                    "total_bookings": len(bookings),
                    "active_stays": len(active_bookings),
                    "upcoming_stays": len(upcoming_bookings),
                    "paid_total": paid_total,
                    "cashback_balance": cashback_balance,
                    "scratch_card_count": scratch_card_count,
                },
                "active_booking": BookingSerializer(active_bookings[0]).data if active_bookings else None,
                "upcoming_bookings": BookingSerializer(upcoming_bookings[:5], many=True).data,
                "recent_bookings": BookingSerializer(bookings, many=True).data,
                "bookings_pagination": {
                    "page": booking_page.number,
                    "pages": booking_page.paginator.num_pages,
                    "total": booking_page.paginator.count,
                    "page_size": 10,
                },
                "next_month_rent": next_month_rent,
                "payment_summary": {
                    "current_month": current_month_total,
                    "previous_month": previous_month_total,
                },
                "payments": [
                    {
                        "id": payment.id,
                        "order_id": payment.provider_order_id,
                        "booking_id": payment.booking_id,
                        "property_name": payment.booking.room.property.house_name,
                        "payment_type": payment.payment_request.payment_type if payment.payment_request_id else "rent",
                        "amount": payment.amount,
                        "currency": payment.currency,
                        "status": payment.status,
                        "booking_status": payment.booking.status,
                        "payment_request_id": payment.payment_request_id,
                        "payment_request_status": (
                            payment.payment_request.status
                            if payment.payment_request_id
                            else None
                        ),
                        "created_at": payment.created_at,
                        "paid_at": payment.paid_at,
                    }
                    for payment in payments
                ],
                "room_payments": room_payments,
                "generated_payments": generated_payments,
                "rent_payment_access": get_rent_payment_access(request.user),
                "payments_pagination": {
                    "page": recent_payment_page.number if recent_payment_page else 1,
                    "pages": recent_payment_page.paginator.num_pages if recent_payment_page else 1,
                    "total": recent_payment_page.paginator.count if recent_payment_page else 0,
                    "page_size": 5,
                },
            },
            status=status.HTTP_200_OK,
        )


class CreateBookingAPIView(APIView):
    """Create a booking request for the authenticated renter."""

    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    @transaction.atomic
    def post(self, request):
        if not request.user.is_active or request.user.role != "user":
            return Response(
                {"detail": "Only active renter accounts can create bookings."},
                status=status.HTTP_403_FORBIDDEN,
            )

        room_id = request.data.get("room_id")
        requested_move_in_raw = request.data.get("requested_move_in_at")
        try:
            start_date = date.fromisoformat(str(request.data.get("start_date")))
            end_date = date.fromisoformat(str(request.data.get("end_date")))
        except (TypeError, ValueError):
            return Response({"detail": "Valid start_date and end_date are required."}, status=status.HTTP_400_BAD_REQUEST)

        requested_move_in_at = None
        if requested_move_in_raw not in (None, "", "null"):
            try:
                requested_move_in_at = timezone.datetime.fromisoformat(str(requested_move_in_raw).replace("Z", "+00:00"))
            except (TypeError, ValueError):
                return Response({"detail": "requested_move_in_at must be a valid ISO datetime string."}, status=status.HTTP_400_BAD_REQUEST)

            if timezone.is_naive(requested_move_in_at):
                requested_move_in_at = timezone.make_aware(requested_move_in_at, timezone.get_current_timezone())

            if requested_move_in_at < timezone.now():
                return Response({"detail": "requested_move_in_at must be in the future."}, status=status.HTTP_400_BAD_REQUEST)

        if not room_id or end_date <= start_date or start_date < timezone.localdate():
            return Response({"detail": "Booking dates are invalid."}, status=status.HTTP_400_BAD_REQUEST)
        end_date = monthly_tenure_end_date(start_date)
        if requested_move_in_at:
            requested_move_in_date = requested_move_in_at.date()
            if requested_move_in_date < start_date or requested_move_in_date > end_date:
                return Response({"detail": "requested_move_in_at must fall within the booking date range."}, status=status.HTTP_400_BAD_REQUEST)

        from apps.properties.models import Room

        room = Room.objects.select_for_update().filter(
            id=room_id,
            is_active=True,
            property__moderation_status="approved",
            property__owner__owner_kyc__status="verified",
        ).first()
        if not room:
            return Response({"detail": "Room not found."}, status=status.HTTP_404_NOT_FOUND)

        occupied = room.bookings.filter(
            status__in=["pending", "confirmed"],
            start_date__lt=end_date,
            end_date__gt=start_date,
        ).count()
        if room.bookings.filter(
            status__in=["pending", "confirmed"],
            requested_move_in_at__isnull=False,
        ).exists():
            return Response(
                {"detail": "This room has a scheduled move-in and cannot be booked until that schedule is cancelled."},
                status=status.HTTP_409_CONFLICT,
            )
        if room.status != "available" or room.current_tenants >= room.capacity or occupied >= room.capacity:
            return Response({"detail": "Room is not available for the selected dates."}, status=status.HTTP_409_CONFLICT)

        monthly_price = room.monthly_rent
        if monthly_price is None or monthly_price <= 0:
            return Response({"detail": "Room has no active pricing."}, status=status.HTTP_400_BAD_REQUEST)

        rent_amount = monthly_price
        # Checkout collects monthly rent first; the deposit and other charges are separate.
        total_amount = rent_amount
        booking = Booking.objects.create(
            user=request.user,
            room=room,
            start_date=start_date,
            end_date=end_date,
            requested_move_in_at=requested_move_in_at,
            total_amount=total_amount,
        )
        return Response(BookingSerializer(booking).data, status=status.HTTP_201_CREATED)
