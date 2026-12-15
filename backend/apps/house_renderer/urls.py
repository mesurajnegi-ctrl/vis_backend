from django.urls import path
from .views.public_views import HousePreviewListAPIView, HouseRoomsAPIView, ImageProxyView

app_name = "house_renderer"

urlpatterns = [
    path("", HousePreviewListAPIView.as_view(), name="house-preview"),
    path("<int:property_id>/rooms/", HouseRoomsAPIView.as_view(), name="house-rooms"),
    path("images/<path:image_path>/", ImageProxyView.as_view(), name="image-proxy"),
]
 