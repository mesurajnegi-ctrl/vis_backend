from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.paginator import EmptyPage, Paginator
from django.db import transaction
from django.db.models import Count, Sum
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.api_cache import cache_api_get
from apps.bookings.models import Booking
from apps.common.permissions import (
    IsApplicationAdmin,
    RentPaymentRestrictionPermission,
)
from apps.users.admin_audit import record_admin_action

from .models import AchievementPoint, BookingReward, LeaderboardControl
from .police_verification_views import PoliceVerificationApplicationAPIView
from .services import recalculate_achievement_points


def _role_points(user):
    return user.achievement_points.aggregate(total=Sum("points"))["total"] or 0


class AchievementSummaryAPIView(APIView):
    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    @cache_api_get(
        key_prefix="achievement-summary",
        allowed_roles=frozenset({"user", "owner"}),
    )
    def get(self, request):
        if request.user.role not in {"user", "owner"}:
            return Response({"detail": "Achievements are available to users and owners."}, status=status.HTTP_403_FORBIDDEN)

        entries = AchievementPoint.objects.filter(user=request.user)
        try:
            history_page = int(request.query_params.get("history_page", 1))
        except (TypeError, ValueError):
            return Response({"detail": "history_page must be a positive integer."}, status=status.HTTP_400_BAD_REQUEST)
        if history_page < 1:
            return Response({"detail": "history_page must be a positive integer."}, status=status.HTTP_400_BAD_REQUEST)
        history = Paginator(entries, 15)
        try:
            history_slice = history.page(history_page)
        except EmptyPage:
            return Response({"detail": "history_page is outside the available history."}, status=status.HTTP_400_BAD_REQUEST)

        points = entries.values("event_type").annotate(count=Count("id"))
        event_totals = {item["event_type"]: item["count"] for item in points}
        recent_activity = [
            {
                "id": entry.id,
                "event_type": entry.event_type,
                "description": entry.description,
                "points": entry.points,
                "created_at": entry.created_at,
                "booking_id": entry.booking_id,
                "room_id": entry.room_id,
            }
            for entry in history_slice.object_list
        ]

        eligible_bookings = []
        if request.user.role == "user":
            bookings = Booking.objects.filter(
                user=request.user,
                status="confirmed",
            ).select_related("room", "room__property", "room__property__owner")
            eligible_bookings = [
                {
                    "id": booking.id,
                    "room": booking.room.room_name or f"Room {booking.room.room_number}",
                    "property": booking.room.property.house_name,
                    "owner": booking.room.property.owner.name or booking.room.property.owner.email,
                    "start_date": booking.start_date,
                    "end_date": booking.end_date,
                }
                for booking in bookings
            ]

        rewards = BookingReward.objects.filter(user=request.user)
        cashback_balance = rewards.filter(status="revealed").aggregate(total=Sum("cashback_amount"))["total"] or Decimal("0.00")
        scratch_cards = rewards.filter(status="available", cashback_amount__gt=0).order_by("-created_at")[:20]
        reward_history = [
            {
                "id": reward.id,
                "booking_id": reward.booking_id,
                "room_id": reward.room_id,
                "plan_code": reward.plan_code,
                "points": reward.points,
                "status": reward.status,
                "created_at": reward.created_at,
            }
            for reward in scratch_cards
        ]

        fee = settings.POLICE_VERIFICATION_BOOKED_FEE
        return Response(
            {
                "role": request.user.role,
                "total_points": _role_points(request.user),
                "cashback_balance": str(cashback_balance),
                "scratch_card_count": len(reward_history),
                "scratch_cards": reward_history,
                "event_totals": event_totals,
                "recent_activity": recent_activity,
                "history_page": history_page,
                "history_pages": history.num_pages,
                "history_total": history.count,
                "eligible_bookings": eligible_bookings,
                "police_verification_fee": str(fee) if fee > 0 else None,
            }
        )


class RevealBookingRewardAPIView(APIView):
    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    @transaction.atomic
    def post(self, request, reward_id):
        reward = BookingReward.objects.select_for_update().select_related("booking").filter(
            pk=reward_id,
            user=request.user,
        ).first()
        if reward is None:
            return Response({"detail": "Scratch card not found."}, status=status.HTTP_404_NOT_FOUND)
        if reward.status == "revealed":
            return Response(
                {
                    "status": "revealed",
                    "cashback_amount": str(reward.cashback_amount),
                    "cashback_balance": str(
                        BookingReward.objects.filter(user=request.user, status="revealed").aggregate(
                            total=Sum("cashback_amount")
                        )["total"] or Decimal("0.00")
                    ),
                },
                status=status.HTTP_200_OK,
            )

        reward.status = "revealed"
        reward.revealed_at = timezone.now()
        reward.save(update_fields=["status", "revealed_at"])
        balance = BookingReward.objects.filter(user=request.user, status="revealed").aggregate(
            total=Sum("cashback_amount")
        )["total"] or Decimal("0.00")
        return Response(
            {
                "status": "revealed",
                "cashback_amount": str(reward.cashback_amount),
                "cashback_balance": str(balance),
            },
            status=status.HTTP_200_OK,
        )


class AchievementLeaderboardAPIView(APIView):
    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def get(self, request):
        if request.user.role not in {"user", "owner"}:
            return Response({"detail": "Achievements are available to users and owners."}, status=status.HTTP_403_FORBIDDEN)
        if request.user.role == "user" and not LeaderboardControl.get_solo().user_leaderboard_enabled:
            return Response({"detail": "The user leaderboard is currently locked."}, status=status.HTTP_403_FORBIDDEN)

        User = get_user_model()
        participants = list(
            User.objects.filter(role=request.user.role, is_active=True)
            .annotate(points=Sum("achievement_points__points"))
            .exclude(points__isnull=True)
            .order_by("-points", "id")[:10]
        )
        leaderboard = []
        rank = 0
        previous_points = None
        for index, participant in enumerate(participants, start=1):
            if participant.points != previous_points:
                rank = index
                previous_points = participant.points
            leaderboard.append(
                {
                    "rank": rank,
                    "name": participant.name or participant.email,
                    "points": participant.points,
                    "is_current_user": participant.id == request.user.id,
                }
            )
        return Response(leaderboard)


class LeaderboardControlAPIView(APIView):
    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def get(self, request):
        if request.user.role not in {"user", "owner", "admin"}:
            return Response({"detail": "Leaderboard access is unavailable."}, status=status.HTTP_403_FORBIDDEN)
        control = LeaderboardControl.get_solo()
        return Response(
            {
                "user_leaderboard_enabled": control.user_leaderboard_enabled,
                "owner_leaderboard_enabled": True,
            }
        )


class AdminLeaderboardControlAPIView(APIView):
    permission_classes = [IsAuthenticated, IsApplicationAdmin]

    @transaction.atomic
    def patch(self, request):
        enabled = request.data.get("user_leaderboard_enabled")
        if not isinstance(enabled, bool):
            return Response(
                {"detail": "user_leaderboard_enabled must be a boolean."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        control, _ = LeaderboardControl.objects.select_for_update().get_or_create(pk=1)
        previous_value = control.user_leaderboard_enabled
        control.user_leaderboard_enabled = enabled
        control.save(update_fields=["user_leaderboard_enabled"])
        if previous_value != enabled:
            record_admin_action(
                actor=request.user,
                action="leaderboard_user_access_updated",
                target_type="leaderboard_control",
                target_id=control.pk,
                changes={
                    "user_leaderboard_enabled": {
                        "before": previous_value,
                        "after": enabled,
                    },
                },
            )
        return Response(
            {
                "user_leaderboard_enabled": control.user_leaderboard_enabled,
                "owner_leaderboard_enabled": True,
            }
        )


class AdminAchievementPointsRecalculationAPIView(APIView):
    permission_classes = [IsAuthenticated, IsApplicationAdmin]

    @transaction.atomic
    def post(self, request):
        role = request.data.get("role")
        if role not in {"user", "owner"}:
            return Response(
                {"detail": "role must be either user or owner."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        created_count = recalculate_achievement_points(role)
        record_admin_action(
            actor=request.user,
            action="achievement_points_recalculated",
            target_type="achievement_points",
            target_id=0,
            changes={"role": role, "points_created": created_count},
        )
        return Response(
            {"role": role, "points_created": created_count},
            status=status.HTTP_200_OK,
        )
