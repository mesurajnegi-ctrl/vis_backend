from django.urls import path

from .views.admin_views import AdminRoomAllotmentAPIView
from .views.owner_views import OwnerDashboardAPIView
from .views.user_views import (
    CancelBookingAPIView,
    CreateBookingAPIView,
    CurrentMonthCalendarAPIView,
    RentPaymentAccessAPIView,
    ScheduleBookingMoveInAPIView,
    UserDashboardAPIView,
)

app_name = "bookings"

urlpatterns = [
    path("dashboard/", UserDashboardAPIView.as_view(), name="user-dashboard"),
    path("payment-access/", RentPaymentAccessAPIView.as_view(), name="rent-payment-access"),
    path("calendar/current-month/", CurrentMonthCalendarAPIView.as_view(), name="current-month-calendar"),
    path("owner-dashboard/", OwnerDashboardAPIView.as_view(), name="owner-dashboard"),
    path("create/", CreateBookingAPIView.as_view(), name="create-booking"),
    path("<int:booking_id>/cancel/", CancelBookingAPIView.as_view(), name="cancel-booking"),
    path("<int:booking_id>/schedule-move-in/", ScheduleBookingMoveInAPIView.as_view(), name="schedule-move-in"),
    path(
        "admin/allotment/",
        AdminRoomAllotmentAPIView.as_view(),
        name="admin-room-allotment",
    ),
]
 