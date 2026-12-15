"""Owner payment request, invoice, and earnings endpoints."""

from decimal import Decimal
from datetime import date

from django.core.paginator import Paginator
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.bookings.models import Booking
from apps.payments.models import OwnerChargeInvoice, OwnerMonthlyBonus, PaymentRequest
from apps.payments.ownerBonusReport import build_owner_bonus_report
from apps.properties.models import Room
from apps.properties.services.image_plans import commission_for_days
from apps.users.models import User

from ._shared import (
    bonus_month_response,
    is_admin,
    owner_charge_invoice_data,
    payment_request_data,
)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@transaction.atomic
def create_payment_request_for_user(request):
    """Create a payment request for a selected user and owner-controlled room."""
    if not (is_admin(request.user) or request.user.role == "owner"):
        return Response({"detail": "Only an admin or room owner can create a payment request for another user."}, status=status.HTTP_403_FORBIDDEN)
    payment_type = str(request.data.get("payment_type", "generated"))
    if payment_type not in {choice[0] for choice in PaymentRequest.PAYMENT_TYPE_CHOICES}:
        return Response({"detail": "Invalid payment type."}, status=status.HTTP_400_BAD_REQUEST)
    if payment_type == "rent":
        return Response(
            {"detail": "Monthly rent requests are created automatically from the booking schedule."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    try:
        target_user = User.objects.get(id=request.data.get("user_id"), role="user", is_active=True)
        start_date = date.fromisoformat(str(request.data.get("start_date")))
        end_date = date.fromisoformat(str(request.data.get("end_date")))
        room = Room.objects.select_for_update().select_related("property").get(
            id=request.data.get("room_id"),
            property__owner__owner_kyc__status="verified",
            property__moderation_status="approved",
            is_active=True,
        )
    except User.DoesNotExist:
        return Response({"detail": "Target user was not found."}, status=status.HTTP_404_NOT_FOUND)
    except Room.DoesNotExist:
        return Response(
            {"detail": "Active approved room with a verified owner was not found."},
            status=status.HTTP_404_NOT_FOUND,
        )
    except (TypeError, ValueError):
        return Response({"detail": "Valid user, room, and dates are required."}, status=status.HTTP_400_BAD_REQUEST)

    if request.user.role == "owner" and room.property.owner_id != request.user.id:
        return Response({"detail": "You can only create requests for rooms you own."}, status=status.HTTP_403_FORBIDDEN)
    if end_date <= start_date or start_date < date.today():
        return Response({"detail": "Booking dates are invalid."}, status=status.HTTP_400_BAD_REQUEST)
    if room.bookings.filter(
        status__in=["pending", "confirmed"],
        start_date__lt=end_date,
        end_date__gt=start_date,
    ).count() >= room.capacity:
        return Response({"detail": "The room has no remaining capacity."}, status=status.HTTP_409_CONFLICT)

    rent = room.monthly_rent or Decimal("0")
    if rent <= 0:
        return Response({"detail": "Room has no active pricing."}, status=status.HTTP_400_BAD_REQUEST)
    commission = commission_for_days(room.image_plan, 30)
    booking = Booking.objects.create(
        user=target_user,
        room=room,
        start_date=start_date,
        end_date=end_date,
        total_amount=rent + commission + (room.deposit or Decimal("0")),
        status="pending",
    )
    payment_request = PaymentRequest.objects.create(
        user=target_user,
        room=room,
        booking=booking,
        amount=booking.total_amount,
        commission_amount=commission,
        note=str(request.data.get("note", "Payment request created by property manager"))[:2000],
        payment_type=payment_type,
    )
    return Response(payment_request_data(payment_request), status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def payment_generation_options(request):
    """Return paginated rooms and active renters available for billing."""
    admin = is_admin(request.user)
    if not admin and request.user.role != "owner":
        return Response({"detail": "Owner or admin access required."}, status=status.HTTP_403_FORBIDDEN)

    try:
        room_page_number = max(int(request.query_params.get("room_page", 1)), 1)
        user_page_number = max(int(request.query_params.get("user_page", 1)), 1)
        page_size = min(max(int(request.query_params.get("page_size", 20)), 1), 100)
    except (TypeError, ValueError):
        return Response({"detail": "Pagination values must be valid integers."}, status=status.HTTP_400_BAD_REQUEST)

    rooms = Room.objects.filter(
        is_active=True,
        status__in=["available", "full"],
        property__moderation_status="approved",
    )
    if not admin:
        rooms = rooms.filter(property__owner=request.user)
    rooms = rooms.select_related("property").order_by("property__house_name", "room_type", "id")
    room_page = Paginator(rooms, page_size).get_page(room_page_number)
    room_ids = list(room_page.object_list.values_list("id", flat=True))

    users = User.objects.filter(
        role="user",
        is_active=True,
        bookings__status__in=["pending", "confirmed"],
        bookings__room__is_active=True,
    )
    if not admin:
        users = users.filter(bookings__room__property__owner=request.user)
    selected_room_id = request.query_params.get("room_id")
    if selected_room_id:
        try:
            selected_room_id = int(selected_room_id)
        except (TypeError, ValueError):
            return Response({"detail": "room_id must be a valid integer."}, status=status.HTTP_400_BAD_REQUEST)
        users = users.filter(bookings__room_id=selected_room_id)
    users = users.order_by("name", "email").distinct()
    user_page = Paginator(users, page_size).get_page(user_page_number)
    bookings = Booking.objects.filter(
        room_id__in=room_ids,
        status__in=["pending", "confirmed"],
        user__role="user",
    ).values("room_id", "user_id")
    room_user_ids = {}
    for booking in bookings:
        room_user_ids.setdefault(str(booking["room_id"]), []).append(booking["user_id"])

    return Response({
        "rooms": [
            {
                "id": room.id,
                "label": f"{room.property.house_name} · {room.room_type} · Room #{room.id}",
            }
            for room in room_page.object_list
        ],
        "users": [
            {
                "id": user.id,
                "name": user.name or user.email,
                "email": user.email,
                "phone": user.phone,
            }
            for user in user_page.object_list
        ],
        "room_user_ids": room_user_ids,
        "pagination": {
            "rooms": {"page": room_page.number, "pages": room_page.paginator.num_pages, "total": room_page.paginator.count, "page_size": page_size},
            "users": {"page": user_page.number, "pages": user_page.paginator.num_pages, "total": user_page.paginator.count, "page_size": page_size},
        },
    })


@api_view(["POST"])
@permission_classes([IsAuthenticated])
@transaction.atomic
def generate_payment_requests(request):
    """Create validated owner charges for existing renter bookings."""
    admin = is_admin(request.user)
    if not admin and request.user.role != "owner":
        return Response({"detail": "Owner or admin access required."}, status=status.HTTP_403_FORBIDDEN)

    entries = request.data.get("payments")
    if not isinstance(entries, list) or not entries or len(entries) > 20:
        return Response({"detail": "Provide between 1 and 20 payments."}, status=status.HTTP_400_BAD_REQUEST)

    allowed_types = {"generated", "wifi", "electricity", "gas"}
    created = []
    for entry in entries:
        if not isinstance(entry, dict):
            return Response({"detail": "Each payment must be an object."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            user_id = int(entry.get("user_id"))
            room_id = int(entry.get("room_id"))
            amount = Decimal(str(entry.get("amount")))
        except (TypeError, ValueError, ArithmeticError):
            return Response({"detail": "Each payment needs a valid user, room, and amount."}, status=status.HTTP_400_BAD_REQUEST)

        payment_type = str(entry.get("payment_type", "generated")).strip().lower()
        if payment_type not in allowed_types:
            return Response({"detail": "Room rent is generated automatically. Choose Wi-Fi, electricity, gas, or other payment."}, status=status.HTTP_400_BAD_REQUEST)
        if amount <= 0 or amount.as_tuple().exponent < -2 or amount > Decimal("999999999.99"):
            return Response({"detail": "Amount must be greater than zero and have at most two decimals."}, status=status.HTTP_400_BAD_REQUEST)

        booking = Booking.objects.select_related("room", "room__property", "user").filter(
            user_id=user_id,
            room_id=room_id,
            status__in=["pending", "confirmed"],
            user__role="user",
            user__is_active=True,
        ).order_by("-created_at").first()
        if not booking or (not admin and booking.room.property.owner_id != request.user.id):
            return Response({"detail": "The selected user does not have an active booking in that room."}, status=status.HTTP_400_BAD_REQUEST)

        if PaymentRequest.objects.filter(
            booking=booking,
            payment_type=payment_type,
            status__in=["requested", "approved", "paid"],
        ).exists():
            return Response({"detail": "An active payment of this type already exists for this booking."}, status=status.HTTP_409_CONFLICT)

        created.append(PaymentRequest.objects.create(
            user=booking.user,
            room=booking.room,
            booking=booking,
            amount=amount,
            payment_type=payment_type,
            status="approved",
            note=str(entry.get("note", ""))[:2000],
            reviewed_at=timezone.now(),
        ))

    created_ids = [item.id for item in created]
    response_items = PaymentRequest.objects.select_related(
        "user", "room", "room__property", "booking"
    ).filter(id__in=created_ids).order_by("id")
    return Response([payment_request_data(item) for item in response_items], status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def owner_charge_invoice_list(request):
    """List recent charge invoices belonging to the authenticated owner."""
    if request.user.role != "owner":
        return Response({"detail": "Owner access required."}, status=status.HTTP_403_FORBIDDEN)
    invoices = OwnerChargeInvoice.objects.filter(owner=request.user).select_related(
        "owner"
    ).prefetch_related("line_items")
    return Response([owner_charge_invoice_data(invoice) for invoice in invoices[:200]])


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def owner_monthly_bonus(request):
    """Return the authenticated owner's earnings and bonus summary."""
    if request.user.role != "owner":
        return Response({"detail": "Owner access required."}, status=status.HTTP_403_FORBIDDEN)
    parsed, error = bonus_month_response(request)
    if error:
        return error
    month, _, _ = parsed
    report = build_owner_bonus_report(month, owner_id=request.user.id)
    owner_report = next(
        (row for row in report if row["owner_id"] == request.user.id),
        None,
    )
    if owner_report is None:
        owner_report = {
            "owner_id": request.user.id,
            "owner_name": request.user.name or request.user.email,
            "owner_email": request.user.email,
            "owner_phone": request.user.phone,
            "online_rent_collected": Decimal("0.00"),
            "platform_commission_collected": Decimal("0.00"),
            "bonus_amount": Decimal("0.00"),
            "admin_note": "",
            "month": month.isoformat(),
            "payout_account_count": 0,
            "room_breakdown": [],
        }
        saved_bonus = OwnerMonthlyBonus.objects.filter(
            owner=request.user,
            month=month,
        ).first()
        if saved_bonus:
            owner_report["bonus_amount"] = saved_bonus.bonus_amount
            owner_report["admin_note"] = saved_bonus.admin_note
    return Response(owner_report)
