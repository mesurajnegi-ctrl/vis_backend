from django.urls import path, include
from rest_framework.routers import DefaultRouter

# Keep endpoints grouped by the role responsible for each operation.
from .views.owner_views import (
    OwnerRoomDetailAPIView,
    OwnerRoomListAPIView,
    RoomImageView,
)
from .views.admin_views import AdminReviewModerationAPIView
from .views.property_views import PropertyViewSet
from .views.public_views import GoogleMapsConfigAPIView
from .views.user_views import (
    OwnerReviewReplyAPIView,
    PanelReviewsAPIView,
    ReviewViewSet,
)

router = DefaultRouter()
router.register(r"", PropertyViewSet, basename="property")

# Nested review routes
review_router = DefaultRouter()
review_router.register(r"reviews", ReviewViewSet, basename="reviews")

app_name = "properties"

urlpatterns = [
    path("maps-config/", GoogleMapsConfigAPIView.as_view(), name="maps-config"),
    path("room-images/<int:image_id>/", RoomImageView.as_view(), name="room-image"),
    path("owner-rooms/", OwnerRoomListAPIView.as_view(), name="owner-rooms"),
    path("owner-rooms/<int:room_id>/", OwnerRoomDetailAPIView.as_view(), name="owner-room-detail"),
    path("reviews/panel/", PanelReviewsAPIView.as_view(), name="panel-reviews"),
    path("reviews/<int:review_id>/owner-reply/", OwnerReviewReplyAPIView.as_view(), name="owner-review-reply"),
    path(
        "reviews/moderation/",
        AdminReviewModerationAPIView.as_view(http_method_names=["get", "head", "options"]),
        name="admin-review-moderation",
    ),
    path(
        "reviews/moderation/<int:review_id>/",
        AdminReviewModerationAPIView.as_view(),
        name="admin-review-moderation-detail",
    ),
    path("", include(router.urls)),
    path("rooms/<int:room_id>/", include(review_router.urls)),
]
  