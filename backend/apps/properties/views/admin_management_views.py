"""Admin property review and moderation APIs."""

from django.core.paginator import Paginator
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.permissions import IsApplicationAdmin
from apps.properties.models import Property, Room
from apps.properties.serializers import PropertyDetailSerializer
from apps.users.admin_audit import record_admin_action


class AdminPropertyManagementAPIView(APIView):
    """List and inspect properties, then approve or suspend public listings."""

    permission_classes = [IsAuthenticated, IsApplicationAdmin]

    def get(self, request, property_id=None):
        properties = Property.objects.select_related(
            "owner",
            "location",
        ).prefetch_related("rooms").filter(owner__role__in=("user", "owner"))
        if property_id is not None:
            property_obj = properties.filter(pk=property_id).first()
            if property_obj is None:
                return Response(
                    {"detail": "Property not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            data = PropertyDetailSerializer(property_obj).data
            data.update(
                {
                    "owner_id": property_obj.owner_id,
                    "owner_name": property_obj.owner.name or property_obj.owner.email,
                    "owner_email": property_obj.owner.email,
                    "owner_role": property_obj.owner.role,
                    "owner_is_active": property_obj.owner.is_active,
                    "moderation_status": property_obj.moderation_status,
                    "moderation_note": property_obj.moderation_note,
                    "moderated_at": property_obj.moderated_at,
                    "moderated_by_id": property_obj.moderated_by_id,
                }
            )
            return Response(data)

        query = str(request.query_params.get("q", "")).strip()[:100]
        moderation_status = request.query_params.get("status")
        if moderation_status:
            if moderation_status not in {"approved", "suspended"}:
                return Response(
                    {"detail": "status must be approved or suspended."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            properties = properties.filter(moderation_status=moderation_status)
        if query:
            from django.db.models import Q

            properties = properties.filter(
                Q(house_name__icontains=query)
                | Q(house_number__icontains=query)
                | Q(owner__name__icontains=query)
                | Q(owner__email__icontains=query)
                | Q(owner__phone__icontains=query)
            )

        try:
            page_number = max(int(request.query_params.get("page", 1)), 1)
            page_size = min(
                max(int(request.query_params.get("page_size", 20)), 1),
                100,
            )
        except (TypeError, ValueError):
            return Response(
                {"detail": "page and page_size must be valid integers."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        page = Paginator(properties.order_by("-created_at", "-id"), page_size).get_page(
            page_number
        )
        return Response(
            {
                "results": [
                    {
                        "id": item.id,
                        "house_name": item.house_name,
                        "house_number": item.house_number,
                        "property_type": item.property_type,
                        "moderation_status": item.moderation_status,
                        "moderation_note": item.moderation_note,
                        "moderated_at": item.moderated_at,
                        "owner": {
                            "id": item.owner_id,
                            "name": item.owner.name or item.owner.email,
                            "email": item.owner.email,
                            "role": item.owner.role,
                            "is_active": item.owner.is_active,
                        },
                        "city": getattr(
                            getattr(item, "location", None),
                            "city",
                            None,
                        ),
                        "room_count": item.rooms.count(),
                        "created_at": item.created_at,
                    }
                    for item in page.object_list
                ],
                "pagination": {
                    "page": page.number,
                    "pages": page.paginator.num_pages,
                    "total": page.paginator.count,
                    "page_size": page_size,
                },
            }
        )

    @transaction.atomic
    def patch(self, request, property_id):
        allowed_fields = {"status", "moderation_note"}
        provided_fields = set(request.data.keys())
        if not provided_fields or provided_fields - allowed_fields:
            return Response(
                {
                    "detail": (
                        "Provide status and an optional moderation_note only."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        next_status = request.data.get("status")
        if not isinstance(next_status, str) or next_status not in {
            "approved",
            "suspended",
        }:
            return Response(
                {"detail": "status must be approved or suspended."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        note = request.data.get("moderation_note", "")
        if not isinstance(note, str) or len(note.strip()) > 500:
            return Response(
                {"detail": "moderation_note must be text of 500 characters or fewer."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        note = note.strip()
        if next_status == "suspended" and not note:
            return Response(
                {"detail": "A moderation_note is required to suspend a property."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        property_obj = (
            Property.objects.select_for_update()
            .filter(pk=property_id, owner__role__in=("user", "owner"))
            .first()
        )
        if property_obj is None:
            return Response(
                {"detail": "Property not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        previous_status = property_obj.moderation_status
        property_obj.moderation_status = next_status
        property_obj.moderation_note = note if next_status == "suspended" else ""
        property_obj.moderated_at = timezone.now()
        property_obj.moderated_by = request.user
        property_obj.save(
            update_fields=[
                "moderation_status",
                "moderation_note",
                "moderated_at",
                "moderated_by",
            ]
        )
        record_admin_action(
            actor=request.user,
            action="property.moderation_updated",
            target_type="property",
            target_id=property_obj.id,
            changes={
                "moderation_status": {
                    "from": previous_status,
                    "to": property_obj.moderation_status,
                },
                "moderation_note": property_obj.moderation_note,
            },
        )
        return Response(
            {
                "id": property_obj.id,
                "moderation_status": property_obj.moderation_status,
                "moderation_note": property_obj.moderation_note,
                "moderated_at": property_obj.moderated_at,
                "moderated_by_id": property_obj.moderated_by_id,
            }
        )


class AdminRoomManagementAPIView(APIView):
    """List rooms across owners and enable or disable a room for booking."""

    permission_classes = [IsAuthenticated, IsApplicationAdmin]

    def get(self, request):
        rooms = Room.objects.select_related(
            "property",
            "property__owner",
        ).filter(property__owner__role__in=("user", "owner"))
        query = str(request.query_params.get("q", "")).strip()[:100]
        if query:
            from django.db.models import Q

            rooms = rooms.filter(
                Q(room_number__icontains=query)
                | Q(room_name__icontains=query)
                | Q(room_type__icontains=query)
                | Q(property__house_name__icontains=query)
                | Q(property__owner__name__icontains=query)
                | Q(property__owner__email__icontains=query)
            )
        is_active = request.query_params.get("is_active")
        if is_active is not None:
            if is_active not in {"true", "false"}:
                return Response(
                    {"detail": "is_active must be true or false."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            rooms = rooms.filter(is_active=(is_active == "true"))
        try:
            page_number = max(int(request.query_params.get("page", 1)), 1)
            page_size = min(
                max(int(request.query_params.get("page_size", 20)), 1),
                100,
            )
        except (TypeError, ValueError):
            return Response(
                {"detail": "page and page_size must be valid integers."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        page = Paginator(rooms.order_by("property__house_name", "id"), page_size).get_page(
            page_number
        )
        return Response(
            {
                "results": [
                    {
                        "id": room.id,
                        "property_id": room.property_id,
                        "property_name": room.property.house_name,
                        "property_status": room.property.moderation_status,
                        "owner": {
                            "id": room.property.owner_id,
                            "name": (
                                room.property.owner.name
                                or room.property.owner.email
                            ),
                            "email": room.property.owner.email,
                        },
                        "room_number": room.room_number,
                        "room_name": room.room_name,
                        "room_type": room.room_type,
                        "capacity": room.capacity,
                        "current_tenants": room.current_tenants,
                        "status": room.status,
                        "is_active": room.is_active,
                        "monthly_rent": room.monthly_rent,
                        "active_bookings": room.bookings.filter(
                            status__in=("pending", "confirmed"),
                        ).count(),
                    }
                    for room in page.object_list
                ],
                "pagination": {
                    "page": page.number,
                    "pages": page.paginator.num_pages,
                    "total": page.paginator.count,
                    "page_size": page_size,
                },
            }
        )

    @transaction.atomic
    def patch(self, request, room_id):
        if set(request.data.keys()) != {"is_active"}:
            return Response(
                {"detail": "Provide only is_active."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        is_active = request.data.get("is_active")
        if not isinstance(is_active, bool):
            return Response(
                {"detail": "is_active must be a boolean."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        room = (
            Room.objects.select_for_update()
            .select_related("property")
            .filter(
                pk=room_id,
                property__owner__role__in=("user", "owner"),
            )
            .first()
        )
        if room is None:
            return Response(
                {"detail": "Room not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        previous_is_active = room.is_active
        previous_status = room.status
        room.is_active = is_active
        room.status = (
            "inactive"
            if not is_active
            else "full"
            if room.current_tenants >= room.capacity
            else "available"
        )
        room.save(update_fields=["is_active", "status"])
        record_admin_action(
            actor=request.user,
            action="room.status_updated",
            target_type="room",
            target_id=room.id,
            changes={
                "is_active": {"from": previous_is_active, "to": room.is_active},
                "status": {"from": previous_status, "to": room.status},
            },
        )
        return Response(
            {
                "id": room.id,
                "property_id": room.property_id,
                "is_active": room.is_active,
                "status": room.status,
                "current_tenants": room.current_tenants,
                "capacity": room.capacity,
                "active_bookings": room.bookings.filter(
                    status__in=("pending", "confirmed"),
                ).count(),
            }
        )
