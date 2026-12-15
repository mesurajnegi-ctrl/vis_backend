"""Renter review submission and role-specific review panel endpoints."""

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.permissions import RentPaymentRestrictionPermission
from apps.properties.models import Review, Room
from apps.properties.serializers import (
    OwnerReplySerializer,
    ReviewPanelSerializer,
    ReviewSerializer,
)
from apps.properties.services.reviews import review_creation_error


class ReviewViewSet(viewsets.ModelViewSet):
    """Expose visible reviews and allow authors to manage their own reviews."""

    serializer_class = ReviewSerializer
    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def get_queryset(self):
        room_id = self.kwargs.get("room_id")
        if not room_id:
            return Review.objects.none()

        reviews = Review.objects.filter(room_id=room_id).select_related(
            "reviewer",
            "room__property",
            "room__property__owner",
        ).order_by("-created_at")
        if self.action in {"update", "partial_update", "destroy"}:
            return reviews.filter(reviewer=self.request.user)
        return reviews.filter(is_visible=True)

    def create(self, request, *args, **kwargs):
        room = get_object_or_404(Room, pk=self.kwargs.get("room_id"))
        access_error = review_creation_error(request.user, room)
        if access_error:
            error_status, message = access_error
            return Response({"detail": message}, status=error_status)
        if Review.objects.filter(room=room, reviewer=request.user).exists():
            return Response(
                {"detail": "You can write only one review for a purchased room."},
                status=status.HTTP_409_CONFLICT,
            )
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        room = get_object_or_404(Room, pk=self.kwargs.get("room_id"))
        serializer.save(reviewer=self.request.user, room=room)

    def perform_update(self, serializer):
        access_error = review_creation_error(
            self.request.user,
            serializer.instance.room,
        )
        if access_error:
            raise PermissionDenied("You can only edit reviews you wrote.")
        serializer.save()


class PanelReviewsAPIView(APIView):
    """Return the review panel data permitted for the authenticated role."""

    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def get(self, request):
        role = getattr(request.user, "role", "")
        reviews = Review.objects.select_related(
            "reviewer",
            "room",
            "room__property",
            "room__property__owner",
        )
        if role == "user":
            reviews = reviews.filter(reviewer=request.user)
            reviewed_room_ids = reviews.values_list("room_id", flat=True)
            reviewable_rooms = Room.objects.filter(
                bookings__user=request.user,
                bookings__status="confirmed",
            ).exclude(
                id__in=reviewed_room_ids,
            ).select_related("property").distinct().order_by("room_number")
            return Response({
                "reviews": ReviewPanelSerializer(
                    reviews.order_by("-created_at"),
                    many=True,
                ).data,
                "reviewable_rooms": [
                    {
                        "id": room.id,
                        "room_number": room.room_number,
                        "room_type": room.room_type,
                        "property_name": room.property.house_name,
                    }
                    for room in reviewable_rooms
                ],
            })
        if role == "owner":
            reviews = reviews.filter(room__property__owner=request.user)
        elif role != "admin" or not request.user.is_staff:
            return Response(
                {"detail": "You do not have access to panel reviews."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response({
            "reviews": ReviewPanelSerializer(
                reviews.order_by("-created_at"),
                many=True,
            ).data,
            "reviewable_rooms": [],
        })


class OwnerReviewReplyAPIView(APIView):
    """Allow a property's owner to reply to a visible review."""

    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def patch(self, request, review_id):
        if getattr(request.user, "role", "") != "owner":
            return Response(
                {"detail": "Only the room owner can reply to this review."},
                status=status.HTTP_403_FORBIDDEN,
            )
        review = get_object_or_404(
            Review.objects.select_related(
                "reviewer",
                "room",
                "room__property",
                "room__property__owner",
            ),
            pk=review_id,
            room__property__owner=request.user,
            is_visible=True,
        )
        serializer = OwnerReplySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        review.owner_reply = serializer.validated_data["owner_reply"]
        review.owner_replied_at = timezone.now() if review.owner_reply else None
        review.save(update_fields=["owner_reply", "owner_replied_at", "updated_at"])
        return Response(ReviewPanelSerializer(review).data)


__all__ = [
    "OwnerReviewReplyAPIView",
    "PanelReviewsAPIView",
    "ReviewViewSet",
]
