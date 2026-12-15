"""Public house previews, room listings, and image proxy endpoints."""

import random
import urllib.request
import urllib.error

from django.conf import settings
from django.db import connection
from django.db import DatabaseError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from rest_framework import status

from apps.properties.models import Property
from apps.properties.selectors.room_queries import bookable_room_queryset
from apps.properties.serializers import RoomSerializer
from apps.properties.services.r2_upload import R2_Uploader


def _ensure_neon_database():
    """Reject house rendering requests when the configured DB is not PostgreSQL."""
    if connection.vendor != "postgresql":
        return Response(
            {
                "code": "ROOM_RENDER_REQUIRES_NEON",
                "detail": "Room rendering is available only from the configured Neon/PostgreSQL database.",
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    return None


class HousePreviewListAPIView(APIView):
    """Build the public house listing used by the home page."""

    permission_classes = [AllowAny]

    def get(self, request):
        database_error = _ensure_neon_database()
        if database_error:
            return database_error
        properties = (
            Property.objects.filter(moderation_status="approved")
            .prefetch_related("location", "rooms__images", "contact", "owner__owner_kyc")
        )

        houses = []
        for property_obj in properties:
            room_images = [img.image for room in property_obj.rooms.filter(is_active=True) for img in room.images.all()]
            room_cover = random.choice(room_images) if room_images else None

            try:
                city = property_obj.location.city if property_obj.location else "Unknown"
            except Exception:
                city = "Unknown"

            house_image = property_obj.house_image if hasattr(property_obj, "house_image") and property_obj.house_image else None
            final_cover = house_image or room_cover

            # Use direct R2 URLs (assuming bucket is public)
            # def map_to_proxy(url):
            #     if url and '/room-images/' in url and not url.startswith('/api/house-render/images/'):
            #         path_start = url.find('/room-images/')
            #         if path_start != -1:
            #             image_path = url[path_start + 1:]
            #             return f"/api/house-render/images/{image_path}"
            #     return url

            # final_cover = map_to_proxy(final_cover)
            # house_image = map_to_proxy(house_image)

            houses.append(
                {
                    "id": property_obj.id,
                    "house_name": property_obj.house_name,
                    "house_number": property_obj.house_number,
                    "city": city,
                    "cover_image": final_cover,
                    "house_image": house_image,
                    "owner_kyc_status": getattr(getattr(property_obj.owner, "owner_kyc", None), "status", None),
                    "room_count": property_obj.rooms.filter(is_active=True).count(),
                }
            )

        random.shuffle(houses)
        return Response({"results": houses}, status=status.HTTP_200_OK)


class ImageProxyView(APIView):
    """Proxy public Cloudflare R2 images for clients that cannot access R2."""
    permission_classes = []
    authentication_classes = []

    def get(self, request, image_path):
        image_path = urllib.parse.unquote(image_path)
        key = image_path.lstrip("/")

        try:
            client = R2_Uploader._get_client()
            r2_response = client.get_object(
                Bucket=settings.CLOUDFLARE_R2_BUCKET_NAME,
                Key=key,
            )

            content = r2_response["Body"].read()
            content_type = r2_response.get("ContentType", "application/octet-stream")
            response = HttpResponse(content, content_type=content_type)
            response["Access-Control-Allow-Origin"] = "*"
            response["Cache-Control"] = "public, max-age=3600"
            return response

        except client.exceptions.NoSuchKey:
            return Response({"detail": "Image not found"}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"detail": f"Image proxy error: {str(e)}"}, status=status.HTTP_502_BAD_GATEWAY)


class HouseRoomsAPIView(APIView):
    """List rooms available to browse for one property."""

    permission_classes = [AllowAny]

    def get(self, request, property_id):
        database_error = _ensure_neon_database()
        if database_error:
            return database_error
        try:
            property_obj = get_object_or_404(Property, pk=property_id)

            rooms = bookable_room_queryset(request.user).filter(property_id=property_obj.id)
            serialized_rooms = RoomSerializer(rooms, many=True)

            return Response(
                {
                    "property_id": property_obj.id,
                    "house_name": property_obj.house_name,
                    "house_number": property_obj.house_number,
                    "rooms": serialized_rooms.data,
                },
                status=status.HTTP_200_OK,
            )
        except DatabaseError:
            return Response(
                {"detail": "Database temporarily unavailable. Please try again shortly."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except Exception as e:
            return Response(
                {"detail": "Failed to retrieve room data."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
