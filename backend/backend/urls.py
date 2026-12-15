from django.urls import path, include
from django.http import JsonResponse


def api_root(request):
    return JsonResponse({
        "message": "Room Booking API running",
        "endpoints": {
            "auth": "/api/",
            "properties": "/api/properties/",
        },
    })


urlpatterns = [
    path("", api_root, name="api-root"),
    path("api/", include("apps.users.urls")),
    path("api/bookings/", include("apps.bookings.urls")),
    path("api/properties/", include("apps.properties.urls")),
    path("api/rooms/", include("apps.rooms.urls")),
    path("api/payments/", include("apps.payments.urls")),
    path("api/achievements/", include("apps.achievements.urls")),
    path("api/house-render/", include("apps.house_renderer.urls")),
]  