"""Owner property and room creation/update endpoints."""

import json
import logging
import uuid
from urllib.parse import unquote, urlsplit

from django.core.mail import mail_admins
from django.db import IntegrityError, transaction
from django.db.models import Count, F
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.common.db_media import read_uploaded_file
from apps.common.permissions import IsOwnerRole
from apps.properties.models import (
    Property,
    RoomImage,
)
from apps.properties.serializers import (
    PropertyCreateSerializer,
    PropertyDetailSerializer,
    RoomSerializer,
)
from apps.properties.services.image_plans import (
    get_image_plan,
    get_image_plans,
)
from apps.properties.services.r2_upload import R2_Uploader

logger = logging.getLogger(__name__)
MAX_PROPERTIES_PER_OWNER = 6


def _is_configured_room_image_url(image_url: object) -> bool:
    if not isinstance(image_url, str):
        return False
    public_url = R2_Uploader.room_public_url()
    if not public_url:
        return False

    base = urlsplit(public_url)
    try:
        candidate = urlsplit(image_url.strip())
    except ValueError:
        return False
    path = unquote(candidate.path)
    base_path = base.path.rstrip("/")
    required_prefix = f"{base_path}/" if base_path else "/"
    image_path = path[len(required_prefix):] if path.startswith(required_prefix) else ""
    return bool(
        base.scheme.lower() in {"http", "https"}
        and base.netloc
        and candidate.scheme.lower() == base.scheme.lower()
        and candidate.netloc.lower() == base.netloc.lower()
        and candidate.username is None
        and candidate.password is None
        and path.startswith(required_prefix)
        and image_path
        and not candidate.query
        and not candidate.fragment
        and "%" not in candidate.path
        and "\\" not in path
        and all(part not in {".", ".."} for part in image_path.split("/"))
    )


class PropertyViewSet(viewsets.ModelViewSet):
    """Manage the signed-in owner's properties and their rooms."""

    serializer_class = PropertyDetailSerializer
    permission_classes = [IsAuthenticated, IsOwnerRole]

    @staticmethod
    def _ensure_image_plan_capacity(plan_name, image_count):
        plan = get_image_plan(plan_name)
        if image_count > plan["max_images"]:
            raise ValueError(
                "Security policy violation: The selected plan allows at most "
                f"{plan['max_images']} room images. Upload blocked."
            )
        return plan

    def get_queryset(self):
        """Limit property reads and updates to the authenticated owner."""
        return Property.objects.filter(owner=self.request.user).prefetch_related(
            "location",
            "contact",
            "payment",
            "rooms__images",
        )

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        property_obj = self.get_object()
        serializer = PropertyCreateSerializer(
            property_obj,
            data=request.data,
            partial=partial,
        )
        serializer.is_valid(raise_exception=True)
        property_obj = serializer.save()
        response_serializer = PropertyDetailSerializer(
            property_obj,
            context=self.get_serializer_context(),
        )
        return Response(response_serializer.data, status=status.HTTP_200_OK)

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        """Create a verified owner's property from JSON or multipart form data."""
        kyc_obj = getattr(request.user, "owner_kyc", None)
        if not kyc_obj or kyc_obj.status != "verified":
            status_name = kyc_obj.status if kyc_obj else "not submitted"
            return Response(
                {
                    "error": (
                        "Only verified owner accounts can create properties. "
                        "Submit KYC as owner and wait for approval before "
                        f"creating a property. Current KYC status: {status_name}"
                    )
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        data_value = request.data.get("data")
        if not data_value:
            return Response(
                {"error": "Missing 'data' field in request"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            payload = (
                json.loads(data_value)
                if isinstance(data_value, str)
                else data_value
            )
        except json.JSONDecodeError:
            return Response(
                {"error": "Invalid JSON in 'data' field"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not isinstance(payload, dict):
            return Response(
                {"error": "Property data must be a JSON object."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            qr_file = request.FILES.get("qr_code")
            if qr_file:
                try:
                    qr_code_url = self._upload_qr_code(qr_file)
                except Exception as error:
                    logger.exception("QR code upload failed")
                    return Response(
                        {"error": f"Failed to upload QR code: {error}"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if not payload.get("payment"):
                    payload["payment"] = {}
                payload["payment"]["qr_code"] = qr_code_url

            property_count = Property.objects.filter(owner=request.user).count()
            if property_count >= MAX_PROPERTIES_PER_OWNER:
                house_name = payload.get("house_name", "Unknown house")
                house_number = payload.get("house_number", "Unknown number")
                subject = f"Property limit warning for {request.user.email}"
                message = (
                    "Owner property limit reached.\n\n"
                    f"User name: {request.user.name or 'Unknown'}\n"
                    f"Email: {request.user.email}\n"
                    f"Phone: {request.user.phone}\n"
                    f"Attempted property: {house_name} ({house_number})\n"
                    f"Current property count: {property_count}\n"
                    f"Maximum allowed: {MAX_PROPERTIES_PER_OWNER}\n"
                    "Action: blocked new property creation."
                )
                try:
                    mail_admins(subject, message)
                except Exception:
                    logger.exception(
                        "Failed to notify admins about property limit breach"
                    )
                return Response(
                    {
                        "error": (
                            "Property limit reached. Each owner can create a "
                            "maximum of 6 properties. This attempt has been "
                            "blocked and the admin has been notified."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            serializer = PropertyCreateSerializer(data=payload)
            if serializer.is_valid():
                try:
                    with transaction.atomic():
                        property_obj = serializer.save(owner=request.user)
                except IntegrityError as error:
                    database_error = str(error).lower()
                    if "house_number" in database_error and "unique" in database_error:
                        return Response(
                            {
                                "house_number": (
                                    "A property with this house number is "
                                    "already registered."
                                )
                            },
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    if "preferred_contact_method" in database_error:
                        return Response(
                            {
                                "error": (
                                    "A server update is required before "
                                    "properties can be created. Please try "
                                    "again later."
                                )
                            },
                            status=status.HTTP_503_SERVICE_UNAVAILABLE,
                        )
                    logger.error("Database constraint prevented property creation")
                    return Response(
                        {
                            "error": (
                                "Unable to save property because of a database "
                                "constraint. Please try again."
                            )
                        },
                        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    )
                return Response(
                    PropertyDetailSerializer(property_obj).data,
                    status=status.HTTP_201_CREATED,
                )
            logger.error("Serializer errors: %s", serializer.errors)
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception:
            logger.exception("Unexpected error creating property")
            return Response(
                {"error": "Failed to create property. Please try again."},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    def _upload_qr_code(self, qr_file) -> str:
        """Upload an owner's payment QR code and return its public URL."""
        try:
            file_extension = qr_file.name.split(".")[-1]
            unique_filename = f"qr-codes/{uuid.uuid4()}.{file_extension}"
            saved_path = R2_Uploader.save(unique_filename, qr_file)
            return R2_Uploader.url(saved_path)
        except Exception as error:
            logger.exception("QR code upload error")
            raise Exception(f"Failed to upload QR code: {error}") from error

    def retrieve(self, request, *args, **kwargs):
        """Return one property belonging to the requesting owner."""
        try:
            property_obj = self.get_object()
        except Exception:
            logger.exception("Error retrieving property")
            return Response(
                {"error": "Property not found"},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(self.get_serializer(property_obj).data)

    def list(self, request, *args, **kwargs):
        """Return property details or a compact owner dashboard summary."""
        try:
            if str(request.query_params.get("summary", "")).lower() in {"1", "true"}:
                summaries = (
                    Property.objects.filter(owner=request.user)
                    .annotate(
                        city=F("location__city"),
                        latitude=F("location__latitude"),
                        longitude=F("location__longitude"),
                        room_count=Count("rooms"),
                    )
                    .order_by("-created_at")
                    .values(
                        "id",
                        "house_name",
                        "house_number",
                        "city",
                        "latitude",
                        "longitude",
                        "room_count",
                    )
                )
                return Response(list(summaries))
            queryset = self.get_queryset()
            return Response(self.get_serializer(queryset, many=True).data)
        except Exception as error:
            logger.exception("Error listing properties")
            return Response(
                {"error": f"Failed to retrieve properties: {error}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @action(detail=True, methods=["post"], url_path="add-room")
    @transaction.atomic
    def add_room(self, request, pk=None):
        """Create an owner's room from JSON or multipart data and store images."""
        kyc_obj = getattr(request.user, "owner_kyc", None)
        if not kyc_obj or kyc_obj.status != "verified":
            status_name = kyc_obj.status if kyc_obj else "not submitted"
            return Response(
                {
                    "error": (
                        "Only verified owner accounts can add rooms. Submit "
                        "KYC as owner and wait for approval before adding "
                        f"rooms. Current KYC status: {status_name}"
                    )
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        property_obj = self.get_object()
        try:
            room_data_value = request.data.get("data")
            if room_data_value:
                try:
                    room_data = (
                        json.loads(room_data_value)
                        if isinstance(room_data_value, str)
                        else room_data_value
                    )
                except json.JSONDecodeError:
                    return Response(
                        {"error": "Invalid JSON in 'data' field"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            else:
                if isinstance(request.data, dict):
                    room_data = request.data.copy()
                else:
                    try:
                        room_data = request.data.dict()
                    except Exception:
                        room_data = {}
                room_data.pop("data", None)
            if not isinstance(room_data, dict):
                return Response(
                    {"error": "Room data must be a JSON object."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            image_urls = room_data.get("images")
            room_data.pop("images", None)
            if isinstance(image_urls, str):
                try:
                    image_urls = json.loads(image_urls)
                except json.JSONDecodeError:
                    return Response(
                        {"error": "Room images must be a JSON array."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            if image_urls is None:
                image_urls = []
            if not isinstance(image_urls, list):
                return Response(
                    {"error": "Room images must be a JSON array."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if not room_data:
                return Response(
                    {"error": "Missing room data in request"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            image_plan = room_data.get("image_plan", "free")
            try:
                get_image_plan(image_plan)
            except ValueError as error:
                return Response(
                    {"error": str(error)},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            uploaded_images = request.FILES.getlist("images")
            image_count = len(image_urls) + len(uploaded_images)
            if image_count < 1:
                return Response(
                    {
                        "error": "A cover image is required for each room.",
                        "code": "ROOM_IMAGE_REQUIRED",
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                self._ensure_image_plan_capacity(image_plan, image_count)
            except ValueError as error:
                return Response(
                    {"error": str(error), "code": "PLAN_LIMIT_EXCEEDED"},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            invalid_urls = [
                image_url
                for image_url in image_urls
                if not _is_configured_room_image_url(image_url)
            ]
            if invalid_urls:
                return Response(
                    {
                        "error": (
                            "Room image URLs must be from the configured "
                            "Cloudflare R2 public URL."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            room_serializer = RoomSerializer(data=room_data)
            if not room_serializer.is_valid():
                return Response(
                    room_serializer.errors,
                    status=status.HTTP_400_BAD_REQUEST,
                )
            room = room_serializer.save(property=property_obj)
            for index, image_url in enumerate(image_urls):
                RoomImage.objects.create(
                    room=room,
                    image=image_url.strip(),
                    order=index,
                )
            for index, image_file in enumerate(
                uploaded_images,
                start=len(image_urls),
            ):
                try:
                    image_data, content_type, file_name = self._read_room_image(
                        image_file
                    )
                    RoomImage.objects.create(
                        room=room,
                        image_blob=image_data,
                        image_content_type=content_type,
                        image_name=file_name,
                        order=index,
                    )
                except Exception as error:
                    logger.exception("Image upload failed")
                    return Response(
                        {"error": f"Failed to upload image: {error}"},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            property_obj.refresh_from_db()
            return Response(
                PropertyDetailSerializer(property_obj).data,
                status=status.HTTP_201_CREATED,
            )
        except Exception as error:
            logger.exception("Error adding room")
            return Response(
                {"error": f"Failed to add room: {error}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @staticmethod
    def _read_room_image(image_file):
        """Validate and read a compressed room image into the database."""
        try:
            allowed_types = {"image/jpeg", "image/png", "image/webp"}
            if getattr(image_file, "content_type", None) not in allowed_types:
                raise ValueError("Room images must be JPEG, PNG, or WebP files")
            if image_file.size > 200 * 1024:
                raise ValueError(
                    f"Image size ({image_file.size / 1024:.2f}KB) exceeds 200KB limit"
                )
            return (
                read_uploaded_file(image_file),
                image_file.content_type,
                image_file.name,
            )
        except Exception as error:
            logger.exception("Room image upload error")
            raise Exception(f"Failed to upload image: {error}") from error

    @action(detail=False, methods=["get"])
    def check_status(self, request):
        """Return whether the signed-in owner has created a property."""
        try:
            has_property = Property.objects.filter(owner=request.user).exists()
            return Response({
                "needs_basic": not has_property,
                "has_property": has_property,
            })
        except Exception:
            logger.exception("Error checking property status")
            return Response(
                {"error": "Failed to check status"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @action(detail=False, methods=["get"], url_path="image-plans")
    def image_plans(self, request):
        """Return image-plan limits and charges for the owner interface."""
        return Response([
            {
                "name": name,
                "max_images": plan["max_images"],
                "daily_commission": str(plan["daily_commission"]),
                "monthly_fixed": str(plan["monthly_fixed"]),
            }
            for name, plan in get_image_plans().items()
        ])


__all__ = ["PropertyViewSet"]
