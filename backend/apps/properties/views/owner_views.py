"""Owner-managed property rooms and room-image delivery endpoints."""

import json

from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.db_media import read_uploaded_file
from apps.common.permissions import IsOwnerRole
from apps.properties.models import Room, RoomImage
from apps.properties.serializers import RoomImageSerializer, RoomSerializer
from apps.properties.services.image_plans import get_image_plan


class RoomImageView(APIView):
    """Serve public room images without requiring a browser bearer token."""

    permission_classes = [AllowAny]

    def get(self, request, image_id):
        image = get_object_or_404(RoomImage, id=image_id)
        if not image.image_blob:
            return Response(
                {"error": "Image data is not stored in the database."},
                status=status.HTTP_404_NOT_FOUND,
            )
        response = HttpResponse(
            image.image_blob,
            content_type=image.image_content_type or "application/octet-stream",
        )
        response["Cache-Control"] = "public, max-age=60"
        response["Content-Disposition"] = (
            f'inline; filename="{image.image_name or "room-image"}"'
        )
        return response


class OwnerRoomListAPIView(APIView):
    """List room details belonging only to the authenticated property owner."""

    permission_classes = [IsAuthenticated, IsOwnerRole]

    def get(self, request):
        rooms = Room.objects.filter(
            property__owner=request.user,
        ).select_related("property").prefetch_related("images")
        property_id = request.query_params.get("property_id")
        if property_id:
            rooms = rooms.filter(property_id=property_id)
        return Response([
            {
                "id": room.id,
                "property_id": room.property_id,
                "property_name": room.property.house_name,
                "room_type": room.room_type,
                "room_number": room.room_number,
                "room_name": room.room_name,
                "capacity": room.capacity,
                "current_tenants": room.current_tenants,
                "status": room.status,
                "monthly_rent": room.monthly_rent,
                "deposit": room.deposit,
                "maintenance_fee": room.maintenance_fee,
                "image_plan": room.image_plan,
                "amenities": room.amenities,
                "included_services": room.included_services,
                "billable_services": room.billable_services,
                "why_love": room.why_love,
                "rules": room.rules,
                "floor": room.floor,
                "available_from": room.available_from,
                "gender_preference": room.gender_preference,
                "is_active": room.is_active,
                "image_count": room.images.count(),
                "images": RoomImageSerializer(
                    room.images.all(),
                    many=True,
                    context={"request": request},
                ).data,
            }
            for room in rooms
        ])


class OwnerRoomDetailAPIView(APIView):
    """Update an owner's room and append validated image uploads."""

    permission_classes = [IsAuthenticated, IsOwnerRole]

    @transaction.atomic
    def patch(self, request, room_id):
        room = get_object_or_404(
            Room.objects.select_for_update(),
            id=room_id,
            property__owner=request.user,
        )
        raw_room_data = request.data.get("data")
        if raw_room_data is not None:
            try:
                room_data = (
                    json.loads(raw_room_data)
                    if isinstance(raw_room_data, str)
                    else raw_room_data
                )
            except json.JSONDecodeError:
                return Response(
                    {"detail": "Invalid JSON in 'data' field."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        else:
            room_data = request.data.copy()
            room_data.pop("data", None)

        if not isinstance(room_data, dict):
            return Response(
                {"detail": "Room data must be a JSON object."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        uploaded_images = request.FILES.getlist("images")
        replacement_ids = room_data.pop("image_replacement_ids", None)
        if replacement_ids is None:
            replacement_ids = [None] * len(uploaded_images)
        if (
            not isinstance(replacement_ids, list)
            or len(replacement_ids) != len(uploaded_images)
            or any(
                image_id is not None
                and (
                    isinstance(image_id, bool)
                    or not isinstance(image_id, int)
                    or image_id < 1
                )
                for image_id in replacement_ids
            )
        ):
            return Response(
                {
                    "detail": (
                        "image_replacement_ids must contain one image ID or null "
                        "for each uploaded image."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        non_null_replacement_ids = [
            image_id for image_id in replacement_ids if image_id is not None
        ]
        if len(non_null_replacement_ids) != len(set(non_null_replacement_ids)):
            return Response(
                {"detail": "An existing image can only be replaced once per update."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        existing_images = {
            image.id: image
            for image in room.images.select_for_update().filter(
                id__in=non_null_replacement_ids
            )
        }
        if len(existing_images) != len(non_null_replacement_ids):
            return Response(
                {"detail": "One or more images do not belong to this room."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        new_image_plan = room_data.get("image_plan")
        if new_image_plan is not None and str(new_image_plan) != str(room.image_plan):
            try:
                plan = get_image_plan(str(new_image_plan))
                current_plan = get_image_plan(str(room.image_plan))
            except ValueError:
                return Response(
                    {"detail": "Unsupported image plan."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if plan["max_images"] < current_plan["max_images"]:
                return Response(
                    {
                        "detail": (
                            "Image plan capacity cannot be downgraded because it "
                            "contributes to the owner leaderboard rules."
                        ),
                        "code": "IMAGE_PLAN_DOWNGRADE_BLOCKED",
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if room.images.count() > plan["max_images"]:
                return Response(
                    {
                        "detail": (
                            "Security policy violation: The selected plan allows "
                            f"at most {plan['max_images']} room images. Current "
                            f"room has {room.images.count()} images and upload "
                            "is blocked."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
        if uploaded_images:
            try:
                plan = get_image_plan(str(new_image_plan or room.image_plan))
            except ValueError:
                return Response(
                    {"detail": "Unsupported image plan."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            added_image_count = sum(
                image_id is None for image_id in replacement_ids
            )
            if room.images.count() + added_image_count > plan["max_images"]:
                return Response(
                    {
                        "detail": (
                            f"The selected plan allows at most "
                            f"{plan['max_images']} room images."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        image_data = []
        for image_file in uploaded_images:
            try:
                if image_file.content_type not in {
                    "image/jpeg",
                    "image/png",
                    "image/webp",
                }:
                    raise ValueError("Room images must be JPEG, PNG, or WebP files.")
                if image_file.size > 200 * 1024:
                    raise ValueError("Room images must be 200 KB or smaller.")
                image_data.append(
                    (
                        read_uploaded_file(image_file),
                        image_file.content_type,
                        image_file.name,
                    )
                )
            except ValueError as error:
                return Response(
                    {"detail": str(error)},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        serializer = RoomSerializer(room, data=room_data, partial=True)
        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )
        serializer.save()
        try:
            room.full_clean()
        except Exception as error:
            return Response(
                {"detail": str(error)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not room.is_active:
            room.status = "inactive"
        else:
            room.status = (
                "full" if room.current_tenants >= room.capacity else "available"
            )
        room.save()

        next_order = (
            room.images.order_by("-order")
            .values_list("order", flat=True)
            .first()
        )
        next_order = 0 if next_order is None else next_order + 1
        for replacement_id, (image_blob, content_type, file_name) in zip(
            replacement_ids,
            image_data,
        ):
            if replacement_id is None:
                RoomImage.objects.create(
                    room=room,
                    image="",
                    image_blob=image_blob,
                    image_content_type=content_type,
                    image_name=file_name,
                    order=next_order,
                )
                next_order += 1
                continue
            image = existing_images[replacement_id]
            image.image = ""
            image.image_blob = image_blob
            image.image_content_type = content_type
            image.image_name = file_name
            image.save(
                update_fields=[
                    "image",
                    "image_blob",
                    "image_content_type",
                    "image_name",
                ]
            )
        return Response(
            RoomSerializer(room, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )


__all__ = [
    "OwnerRoomDetailAPIView",
    "OwnerRoomListAPIView",
    "RoomImageView",
]
