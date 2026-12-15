"""Booking endpoints grouped by the customer role they serve."""

from .admin_views import AdminRoomAllotmentAPIView
from .owner_views import OwnerDashboardAPIView
from .user_views import (
    CancelBookingAPIView,
    CreateBookingAPIView,
    CurrentMonthCalendarAPIView,
    ScheduleBookingMoveInAPIView,
    UserDashboardAPIView,
)

__all__ = [
    "AdminRoomAllotmentAPIView",
    "CancelBookingAPIView",
    "CreateBookingAPIView",
    "CurrentMonthCalendarAPIView",
    "OwnerDashboardAPIView",
    "ScheduleBookingMoveInAPIView",
    "UserDashboardAPIView",
]
