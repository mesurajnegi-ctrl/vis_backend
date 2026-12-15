"""Public configuration required by browser-facing property features."""

from django.conf import settings
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView


class GoogleMapsConfigAPIView(APIView):
    """Expose the restricted browser key needed by the Google Maps picker."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        api_key = settings.GOOGLE_MAPS_API_KEY
        if not api_key:
            return Response(
                {"detail": "Google Maps is not configured on this server."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({"google_maps_api_key": api_key})
