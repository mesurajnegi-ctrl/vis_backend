"""Owner dashboard endpoints."""

from django.db.models import Count, Sum
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.api_cache import cache_api_get
from apps.bookings.models import Booking
from apps.bookings.serializers import BookingSerializer


class OwnerDashboardAPIView(APIView):
    """Return property, occupancy, payment, and booking data for an owner."""

    permission_classes = [IsAuthenticated]

    @cache_api_get(
        key_prefix="owner-dashboard",
        allowed_roles=frozenset({"owner"}),
    )
    def get(self, request):
        if request.user.role != "owner":
            return Response({"detail": "Owner access required."}, status=status.HTTP_403_FORBIDDEN)

        from apps.properties.models import Property

        properties = list(
            Property.objects.filter(owner=request.user)
            .select_related("location")
            .annotate(room_count=Count("rooms"))
            .order_by("-created_at")
        )
        property_ids = [property_obj.id for property_obj in properties]
        bookings = list(
            Booking.objects.filter(room__property_id__in=property_ids)
            .select_related("user", "room", "room__property")
            .order_by("-created_at")[:10]
        )
        total_rooms = sum(property_obj.room_count for property_obj in properties)
        occupied_rooms = (
            Booking.objects.filter(
                room__property__owner=request.user,
                status="confirmed",
            )
            .values("room_id")
            .distinct()
            .count()
        )

        from apps.payments.models import OwnerSettlement

        payments = list(
            OwnerSettlement.objects.filter(owner=request.user, status="paid")
            .select_related(
                "payment_order__booking",
                "payment_order__booking__user",
                "payment_order__booking__room",
                "payment_order__booking__room__property",
            )
            .order_by("-created_at")[:10]
        )
        monthly_earnings = sum(payment.owner_amount for payment in payments)

        from apps.achievements.models import BookingReward

        reward_rows = BookingReward.objects.filter(user=request.user)
        cashback_balance = reward_rows.filter(status="revealed").aggregate(total=Sum("cashback_amount"))["total"] or 0
        scratch_card_count = reward_rows.filter(status="available", cashback_amount__gt=0).count()

        return Response(
            {
                "stats": {
                    "total_properties": len(properties),
                    "total_rooms": total_rooms,
                    "occupied_rooms": occupied_rooms,
                    "occupancy_rate": round((occupied_rooms / total_rooms) * 100, 2) if total_rooms else 0,
                    "monthly_earnings": monthly_earnings,
                    "pending_payout": 0,
                    "cashback_balance": cashback_balance,
                    "scratch_card_count": scratch_card_count,
                },
                "properties": [
                    {
                        "id": property_obj.id,
                        "house_name": property_obj.house_name,
                        "house_number": property_obj.house_number,
                        "city": getattr(getattr(property_obj, "location", None), "city", ""),
                        "room_count": property_obj.room_count,
                        "cover_image": property_obj.house_image,
                    }
                    for property_obj in properties
                ],
                "upcoming_bookings": [
                    {
                        **BookingSerializer(booking).data,
                        "renter_name": booking.user.name or booking.user.email,
                    }
                    for booking in bookings[:5]
                ],
                "recent_bookings": [
                    {
                        **BookingSerializer(booking).data,
                        "renter_name": booking.user.name or booking.user.email,
                    }
                    for booking in bookings[:10]
                ],
                "payments": [
                    {
                        "id": payment.id,
                        "amount": payment.owner_amount,
                        "status": payment.status,
                        "gross_amount": payment.gross_amount,
                        "commission_amount": payment.commission_amount,
                        "property_name": payment.payment_order.booking.room.property.house_name,
                        "renter_name": payment.payment_order.booking.user.name or payment.payment_order.booking.user.email,
                        "created_at": payment.created_at,
                    }
                    for payment in payments
                ],
            },
            status=status.HTTP_200_OK,
        )
