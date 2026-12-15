from django.urls import path

from .views.public_views import (
    room_detail,
    room_list,
    room_reviews,
    upcoming_room_detail,
    upcoming_rooms,
)

urlpatterns = [
    path("upcoming/", upcoming_rooms, name="upcoming-rooms"),
    path("upcoming/<int:room_id>/", upcoming_room_detail, name="upcoming-room-detail"),
    path("", room_list, name="room-list"),
    path("<int:room_id>/", room_detail, name="room-detail"),
    path("<int:room_id>/reviews/", room_reviews, name="room-reviews"),
]
 