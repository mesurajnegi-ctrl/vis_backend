"""Admin booking and room-allotment endpoints."""

from datetime import date, timedelta

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.bookings.models import Booking
from apps.bookings.monthlyRentLogic import initialize_booking_rent_schedule
from apps.bookings.serializers import BookingSerializer
from apps.users.admin_audit import record_admin_action
from apps.properties.models import Room
from apps.users.models import User


def _room_occupancy(room, start_date=None, end_date=None):
    """Calculate occupied and remaining beds for a room/date interval."""
    start_date = start_date or timezone.localdate()
    end_date = end_date or (start_date + timedelta(days=1))
    occupied = room.bookings.filter(
        status__in=["pending", "confirmed"],
        start_date__lt=end_date,
        end_date__gt=start_date,
    ).count()
    return {
        "capacity": room.capacity,
        "occupied": occupied,
        "remaining": max(room.capacity - occupied, 0),
    }


class AdminRoomAllotmentAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def _is_admin(self, request):
        return request.user.is_staff and request.user.role == "admin"

    def get(self, request):
        if not self._is_admin(request):
            return Response({"detail": "Admin access required."}, status=status.HTTP_403_FORBIDDEN)
        query = str(request.query_params.get("q", "")).strip()
        rooms = Room.objects.filter(
            property__owner__role__in=("user", "owner"),
        ).select_related("property").annotate(
            occupied_count=Count(
                "bookings",
                filter=Q(
                    bookings__status__in=["pending", "confirmed"],
                    bookings__start_date__lt=timezone.localdate() + timedelta(days=1),
                    bookings__end_date__gt=timezone.localdate(),
                ),
            )
        ).all().order_by("property__house_name", "id")
        if query:
            rooms = rooms.filter(Q(property__house_name__icontains=query) | Q(room_type__icontains=query))
        users = User.objects.filter(role="user", is_active=True).order_by("name", "email")
        if query:
            users = users.filter(Q(name__icontains=query) | Q(email__icontains=query) | Q(phone__icontains=query))
        return Response({
            "rooms": [
                {
                    "id": room.id,
                    "label": f"{room.property.house_name} - {room.room_type} #{room.id}",
                    "property_name": room.property.house_name,
                    "room_type": room.room_type,
                    "capacity": room.capacity,
                    "occupied": room.occupied_count,
                    "remaining": max(room.capacity - room.occupied_count, 0),
                }
                for room in rooms[:100]
            ],
            "users": [
                {"id": user.id, "name": user.name or user.email, "email": user.email, "phone": user.phone}
                for user in users[:100]
            ],
        })

    @transaction.atomic
    def post(self, request):
        if not self._is_admin(request):
            return Response({"detail": "Admin access required."}, status=status.HTTP_403_FORBIDDEN)
        try:
            room = Room.objects.select_for_update().select_related("property").get(
                id=request.data.get("room_id"),
                property__owner__role__in=("user", "owner"),
            )
            user = User.objects.get(id=request.data.get("user_id"), role="user", is_active=True)
            start_date = date.fromisoformat(str(request.data.get("start_date") or timezone.localdate()))
            end_date = date.fromisoformat(str(request.data.get("end_date") or (start_date + timedelta(days=30))))
        except (Room.DoesNotExist, User.DoesNotExist):
            return Response({"detail": "Room or user not found."}, status=status.HTTP_404_NOT_FOUND)
        except (TypeError, ValueError):
            return Response({"detail": "Valid room, user, and dates are required."}, status=status.HTTP_400_BAD_REQUEST)
        if start_date < timezone.localdate():
            return Response({"detail": "Start date cannot be in the past."}, status=status.HTTP_400_BAD_REQUEST)
        if end_date <= start_date:
            return Response({"detail": "End date must be after start date."}, status=status.HTTP_400_BAD_REQUEST)
        occupancy = _room_occupancy(room, start_date, end_date)
        if (
            not room.is_active
            or room.status == "inactive"
            or room.property.moderation_status != "approved"
            or room.current_tenants >= room.capacity
            or occupancy["remaining"] < 1
        ):
            return Response({"detail": "This room is full for the selected dates. Choose another room or date range.", "occupancy": occupancy}, status=status.HTTP_409_CONFLICT)
        if Booking.objects.filter(
            user=user,
            status__in=["pending", "confirmed"],
            start_date__lt=end_date,
            end_date__gt=start_date,
        ).exists():
            return Response({"detail": "This user already has an overlapping booking."}, status=status.HTTP_409_CONFLICT)
        booking = Booking.objects.create(
            user=user,
            room=room,
            start_date=start_date,
            end_date=end_date,
            total_amount=0,
            status="confirmed",
            rent_collection_method="offline",
        )
        initialize_booking_rent_schedule(booking)
        room.current_tenants += 1
        room.status = "full" if room.current_tenants >= room.capacity else "available"
        room.save(update_fields=["current_tenants", "status"])
        record_admin_action(
            actor=request.user,
            action="booking.manually_allotted",
            target_type="booking",
            target_id=booking.id,
            changes={
                "user_id": user.id,
                "room_id": room.id,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "status": booking.status,
            },
        )
        return Response({"booking": BookingSerializer(booking).data, "occupancy": _room_occupancy(room, start_date, end_date)}, status=status.HTTP_201_CREATED)
