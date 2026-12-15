"""Backward-compatible imports for the former consolidated bookings views module."""

from .admin_views import AdminRoomAllotmentAPIView, _room_occupancy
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
    "_room_occupancy",
]
