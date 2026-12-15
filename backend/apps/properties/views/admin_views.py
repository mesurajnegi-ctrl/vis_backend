"""Administrative review moderation endpoints."""

from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from django.db import transaction

from apps.properties.models import Review
from apps.properties.serializers import (
    AdminReviewPanelSerializer,
    ReviewModerationSerializer,
)
from apps.users.admin_audit import record_admin_action


class AdminReviewModerationAPIView(APIView):
    """Allow administrators to inspect, moderate, and remove reviews."""

    permission_classes = [IsAuthenticated]

    @staticmethod
    def _is_admin(user):
        return user.is_authenticated and user.is_staff and user.role == "admin"

    def get(self, request, review_id=None):
        if not self._is_admin(request.user):
            return Response(
                {"detail": "Admin access is required."},
                status=status.HTTP_403_FORBIDDEN,
            )
        reviews = Review.objects.select_related(
            "reviewer",
            "room",
            "room__property",
            "room__property__owner",
        ).order_by("-created_at")
        if review_id is not None:
            review = reviews.filter(pk=review_id).first()
            if review is None:
                return Response(
                    {"detail": "Review not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            return Response(AdminReviewPanelSerializer(review).data)
        return Response(AdminReviewPanelSerializer(reviews, many=True).data)

    @transaction.atomic
    def patch(self, request, review_id):
        if not self._is_admin(request.user):
            return Response(
                {"detail": "Admin access is required."},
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
        )
        previous_values = {
            "is_visible": review.is_visible,
            "moderation_note": review.moderation_note,
        }
        serializer = ReviewModerationSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        for field, value in serializer.validated_data.items():
            setattr(review, field, value)
        review.moderated_at = timezone.now()
        review.save(
            update_fields=[
                *serializer.validated_data.keys(),
                "moderated_at",
                "updated_at",
            ]
        )
        record_admin_action(
            actor=request.user,
            action="review.moderated",
            target_type="review",
            target_id=review.id,
            changes={
                "before": previous_values,
                "after": {
                    "is_visible": review.is_visible,
                    "moderation_note": review.moderation_note,
                },
            },
        )
        return Response(AdminReviewPanelSerializer(review).data)

    @transaction.atomic
    def delete(self, request, review_id):
        if not self._is_admin(request.user):
            return Response(
                {"detail": "Admin access is required."},
                status=status.HTTP_403_FORBIDDEN,
            )
        review = get_object_or_404(Review, pk=review_id)
        record_admin_action(
            actor=request.user,
            action="review.deleted",
            target_type="review",
            target_id=review.id,
            changes={"is_visible": review.is_visible},
        )
        review.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


__all__ = ["AdminReviewModerationAPIView"]
