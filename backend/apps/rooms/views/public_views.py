"""Public room browsing, detail, and review endpoints."""

from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.shortcuts import get_object_or_404
from django.db import connection
from django.db.models import Avg, Case, CharField, DecimalField, F, Func, Q, Value, When
from django.db.models.functions import Cast, Coalesce
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from apps.properties.serializers import (
    PublicRoomListSerializer,
    ReviewSerializer,
    RoomDetailSerializer,
)
from apps.properties.selectors.room_queries import bookable_room_queryset, public_room_queryset
from apps.properties.services.reviews import review_creation_error
from apps.common.api_cache import get_redis_client


def neon_only_response():
    """Return a service error when room listing is not using PostgreSQL."""
    if connection.vendor != "postgresql":
        return Response(
            {
                "code": "ROOM_RENDER_REQUIRES_NEON",
                "detail": "Room rendering is available only from the configured Neon/PostgreSQL database.",
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    return None


class RoomPagination(PageNumberPagination):
    """Cap public room-list pages while allowing a bounded page size override."""

    page_size = 12
    page_size_query_param = "page_size"
    max_page_size = 50


def filter_public_rooms(request, rooms, *, scheduled_only=False):
    """Apply validated search, price, rating, availability, and sort filters."""
    search = request.query_params.get("search", "").strip()[:100]
    location = request.query_params.get("location", "").strip()[:100]
    availability = request.query_params.get("availability", "available")
    ordering = request.query_params.get("ordering", "")

    if search:
        rooms = rooms.annotate(filter_room_id=Cast("id", output_field=CharField())).filter(
            Q(property__house_name__icontains=search)
            | Q(property__house_number__icontains=search)
            | Q(room_number__icontains=search)
            | Q(room_name__icontains=search)
            | Q(room_type__icontains=search)
            | Q(filter_room_id__icontains=search)
        )
    if location:
        rooms = rooms.filter(
            Q(property__location__city__icontains=location)
            | Q(property__location__area__icontains=location)
            | Q(property__location__state__icontains=location)
        )

    if not scheduled_only:
        if availability not in {"all", "available", "unavailable"}:
            return None, Response({"detail": "availability must be all, available, or unavailable."}, status=status.HTTP_400_BAD_REQUEST)
        if availability == "unavailable":
            rooms = rooms.none()

    try:
        min_price = Decimal(request.query_params["min_price"]) if request.query_params.get("min_price") else None
        max_price = Decimal(request.query_params["max_price"]) if request.query_params.get("max_price") else None
        min_rating = Decimal(request.query_params.get("min_rating", "0"))
    except (InvalidOperation, TypeError, ValueError):
        return None, Response({"detail": "Price and rating filters must be valid numbers."}, status=status.HTTP_400_BAD_REQUEST)
    if min_price is not None and min_price < 0 or max_price is not None and max_price < 0:
        return None, Response({"detail": "Price filters cannot be negative."}, status=status.HTTP_400_BAD_REQUEST)
    if min_price is not None and max_price is not None and min_price > max_price:
        return None, Response({"detail": "Minimum price cannot be greater than maximum price."}, status=status.HTTP_400_BAD_REQUEST)
    if not Decimal("0") <= min_rating <= Decimal("5"):
        return None, Response({"detail": "Minimum rating must be between 0 and 5."}, status=status.HTTP_400_BAD_REQUEST)

    if min_price is not None or max_price is not None:
        rooms = rooms.annotate(filter_price=Coalesce("monthly_rent", Value(Decimal("0"))))
        if min_price is not None:
            rooms = rooms.filter(filter_price__gte=min_price)
        if max_price is not None:
            rooms = rooms.filter(filter_price__lte=max_price)
    if min_rating > 0:
        rooms = rooms.annotate(filter_rating=Avg("reviews__rating")).filter(filter_rating__gte=min_rating)

    sort_options = {
        "room_number_asc": ("room_number_sort", "room_number", "property__house_name", "id"),
        "rating_desc": ("-filter_rating", "id"),
        "rating_asc": ("filter_rating", "id"),
        "price_asc": ("filter_price", "id"),
        "price_desc": ("-filter_price", "id"),
        "move_in_asc": ("scheduled_move_in_at", "id"),
    }
    if not ordering or ordering == "room_number_asc":
        number_sort_type = DecimalField(max_digits=40, decimal_places=0)
        room_number_digits = Func(
            F("room_number"),
            Value(r"\D"),
            Value(""),
            Value("g"),
            function="REGEXP_REPLACE",
            output_field=CharField(max_length=40),
        )
        rooms = rooms.annotate(
            room_number_sort=Case(
                When(
                    room_number__regex=r"\d",
                    then=Cast(room_number_digits, output_field=number_sort_type),
                ),
                default=Value(None, output_field=number_sort_type),
                output_field=number_sort_type,
            )
        )
    if ordering:
        if ordering not in sort_options:
            return None, Response({"detail": "Unsupported room sort order."}, status=status.HTTP_400_BAD_REQUEST)
        if ordering.startswith("rating") and min_rating == 0:
            rooms = rooms.annotate(filter_rating=Avg("reviews__rating"))
        if ordering.startswith("price") and min_price is None and max_price is None:
            rooms = rooms.annotate(filter_price=Coalesce("monthly_rent", Value(Decimal("0"))))
        rooms = rooms.order_by(*sort_options[ordering])

    if scheduled_only:
        move_in_from = request.query_params.get("move_in_from")
        move_in_to = request.query_params.get("move_in_to")
        try:
            if move_in_from:
                rooms = rooms.filter(scheduled_move_in_at__date__gte=date.fromisoformat(move_in_from))
            if move_in_to:
                rooms = rooms.filter(scheduled_move_in_at__date__lte=date.fromisoformat(move_in_to))
        except ValueError:
            return None, Response({"detail": "Move-in date filters must use YYYY-MM-DD."}, status=status.HTTP_400_BAD_REQUEST)

    return rooms, None


@api_view(["GET"])
@permission_classes([AllowAny])
def room_list(request):
    """List currently bookable rooms with pagination and public filters."""
    cache_key = None
    try:
        query_key = hashlib.sha256(request.get_full_path().encode("utf-8")).hexdigest()
        cache_key = f"{settings.REDIS_KEY_PREFIX}:public-rooms:{query_key}"
        cached = get_redis_client().get(cache_key)
        if cached:
            return Response(json.loads(cached), status=status.HTTP_200_OK)
    except Exception:
        cache_key = None
    database_error = neon_only_response()
    if database_error:
        return database_error
    paginator = RoomPagination()
    filtered_rooms, error = filter_public_rooms(
        request,
        bookable_room_queryset(request.user, include_reviews=False),
    )
    if error:
        return error
    rooms = paginator.paginate_queryset(
        filtered_rooms.order_by("room_number_sort", "room_number", "property__house_name", "id")
        if not request.query_params.get("ordering")
        else filtered_rooms,
        request,
    )
    serializer = PublicRoomListSerializer(rooms, many=True)
    response = paginator.get_paginated_response(serializer.data)
    if cache_key:
        try:
            get_redis_client().setex(cache_key, 15, json.dumps(response.data, cls=DjangoJSONEncoder))
        except Exception:
            pass
    return response


@api_view(["GET"])
@permission_classes([AllowAny])
def room_detail(request, room_id):
    """Return one currently bookable room or a not-available response."""
    database_error = neon_only_response()
    if database_error:
        return database_error
    room = bookable_room_queryset(request.user).filter(pk=room_id).first()
    if room is None:
        return Response(
            {
                "code": "ROOM_UNAVAILABLE",
                "detail": "This room no longer exists or is not currently available.",
            },
            status=status.HTTP_404_NOT_FOUND,
        )
    serializer = RoomDetailSerializer(room)
    return Response(serializer.data, status=status.HTTP_200_OK)


@api_view(["GET"])
@permission_classes([AllowAny])
def upcoming_room_detail(request, room_id):
    """Return the public detail for a scheduled room."""
    database_error = neon_only_response()
    if database_error:
        return database_error
    room = get_object_or_404(
        public_room_queryset(request.user, include_reviews=False).filter(is_scheduled=True),
        pk=room_id,
    )
    serializer = RoomDetailSerializer(room)
    return Response(serializer.data, status=status.HTTP_200_OK)


@api_view(["GET", "POST"])
@permission_classes([AllowAny])
def room_reviews(request, room_id):
    """List visible room reviews or accept one review from an eligible renter."""
    database_error = neon_only_response()
    if database_error:
        return database_error
    room = get_object_or_404(public_room_queryset(request.user), pk=room_id)

    if request.method == "GET":
        reviews = getattr(room, "prefetched_reviews", None)
        if reviews is None:
            reviews = room.reviews.filter(is_visible=True).select_related("reviewer", "room__property").all()
        serializer = ReviewSerializer(reviews, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    if not request.user.is_authenticated:
        return Response({"detail": "Authentication required."}, status=status.HTTP_401_UNAUTHORIZED)

    access_error = review_creation_error(request.user, room)
    if access_error:
        error_status, message = access_error
        return Response({"detail": message}, status=error_status)

    if room.reviews.filter(reviewer=request.user).exists():
        return Response(
            {"detail": "You can write only one review for a purchased room."},
            status=status.HTTP_409_CONFLICT,
        )

    payload = request.data.copy()
    payload["room"] = room.id
    payload["reviewer"] = request.user.id

    serializer = ReviewSerializer(data=payload)
    if serializer.is_valid():
        serializer.save(room=room, reviewer=request.user)
        return Response(serializer.data, status=status.HTTP_201_CREATED)
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET"])
@permission_classes([AllowAny])
def upcoming_rooms(request):
    """List scheduled rooms with optional move-in date filtering."""
    database_error = neon_only_response()
    if database_error:
        return database_error
    filtered_rooms, error = filter_public_rooms(
        request,
        public_room_queryset(request.user, include_reviews=False).filter(is_scheduled=True),
        scheduled_only=True,
    )
    if error:
        return error
    if not request.query_params.get("ordering"):
        filtered_rooms = filtered_rooms.order_by("room_number_sort", "room_number", "property__house_name", "id")
    paginator = RoomPagination()
    page = paginator.paginate_queryset(filtered_rooms, request)
    serializer = PublicRoomListSerializer(page, many=True)
    return paginator.get_paginated_response(serializer.data)
