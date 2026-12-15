from decimal import Decimal, InvalidOperation

from django.utils import timezone
from rest_framework import serializers

from apps.properties.models import Property, PropertyContact, PropertyLocation, Room, RoomImage
from .review_serializers import ReviewSerializer
from .property_serializers import PropertyContactSerializer, PropertyLocationSerializer


class RoomImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = RoomImage
        fields = ["id", "image", "order"]
        read_only_fields = ["id"]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if instance.image_blob:
            request = self.context.get("request")
            path = f"/api/properties/room-images/{instance.pk}/"
            data["image"] = request.build_absolute_uri(path) if request else path
        return data


class RoomSerializer(serializers.ModelSerializer):
    deposit = serializers.DecimalField(max_digits=10, decimal_places=2, required=False, allow_null=True)
    images = RoomImageSerializer(many=True, read_only=True)
    reviews = serializers.SerializerMethodField()
    average_rating = serializers.SerializerMethodField()
    is_scheduled = serializers.SerializerMethodField()
    scheduled_move_in_at = serializers.SerializerMethodField()
    is_saved = serializers.SerializerMethodField()
    remaining_capacity = serializers.SerializerMethodField()
    is_available = serializers.SerializerMethodField()
    property_id = serializers.IntegerField(source="property.id", read_only=True)
    location = serializers.JSONField(required=False, allow_null=True, write_only=True)

    class Meta:
        model = Room
        fields = [
            "id",
            "property_id",
            "room_number",
            "room_name",
            "room_type",
            "capacity",
            "current_tenants",
            "status",
            "monthly_rent",
            "deposit",
            "maintenance_fee",
            "image_plan",
            "is_active",
            "amenities",
            "included_services",
            "billable_services",
            "why_love",
            "rules",
            "floor",
            "available_from",
            "gender_preference",
            "location",
            "images",
            "reviews",
            "average_rating",
            "is_scheduled",
            "scheduled_move_in_at",
            "is_saved",
            "remaining_capacity",
            "is_available",
        ]

    def validate_location(self, value):
        if value is None:
            return value
        if not isinstance(value, dict):
            raise serializers.ValidationError("Location must be an object with address, area, city, state and pincode.")
        serializer = PropertyLocationSerializer(data=value)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    def create(self, validated_data):
        location_data = validated_data.pop("location", None)
        property_obj = validated_data.get("property")
        room = Room.objects.create(**validated_data)
        if property_obj is not None and location_data:
            PropertyLocation.objects.update_or_create(
                property=property_obj,
                defaults=location_data,
            )
        return room

    def update(self, instance, validated_data):
        location_data = validated_data.pop("location", None)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        if location_data:
            PropertyLocation.objects.update_or_create(
                property=instance.property,
                defaults=location_data,
            )
        return instance

    def validate_room_number(self, value):
        room_number = value.strip()
        if not room_number:
            raise serializers.ValidationError("Room number is required.")
        return room_number

    def validate(self, attrs):
        capacity = attrs.get("capacity", getattr(self.instance, "capacity", None))
        current_tenants = attrs.get("current_tenants", getattr(self.instance, "current_tenants", 0))
        rules = attrs.get("rules", getattr(self.instance, "rules", [])) or []
        available_from = attrs.get("available_from", getattr(self.instance, "available_from", None))
        gender_preference = attrs.get("gender_preference", getattr(self.instance, "gender_preference", "anyone"))
        included_services = attrs.get("included_services", getattr(self.instance, "included_services", [])) or []
        billable_services = attrs.get("billable_services", getattr(self.instance, "billable_services", [])) or []
        monthly_rent = attrs.get("monthly_rent", getattr(self.instance, "monthly_rent", None))
        deposit = attrs.get("deposit", getattr(self.instance, "deposit", None))
        maintenance_fee = attrs.get("maintenance_fee", getattr(self.instance, "maintenance_fee", None))
        if current_tenants < 0 or current_tenants > capacity:
            raise serializers.ValidationError({"current_tenants": "Current tenants must be between 0 and capacity."})
        if monthly_rent is None or monthly_rent <= 0:
            raise serializers.ValidationError({"monthly_rent": "Monthly rent must be greater than zero."})
        if deposit is not None and deposit < 0:
            raise serializers.ValidationError({"deposit": "Security deposit cannot be negative."})
        if maintenance_fee is not None and maintenance_fee < 0:
            raise serializers.ValidationError({"maintenance_fee": "Maintenance fee cannot be negative."})
        if isinstance(rules, dict):
            rules = [f"{key}: {value}" for key, value in rules.items()]
        if not isinstance(rules, list):
            raise serializers.ValidationError({"rules": "House rules must be a list of text lines."})
        cleaned_rules = []
        rules_size_bytes = 0
        for rule in rules:
            if not isinstance(rule, str) or not rule.strip():
                raise serializers.ValidationError({"rules": "Each house rule must contain text."})
            cleaned_rule = rule.strip()
            rules_size_bytes += len(cleaned_rule.encode("utf-8")) + (1 if rules_size_bytes else 0)
            if rules_size_bytes > 50 * 1024:
                raise serializers.ValidationError({"rules": "House rules must be 50 KB or smaller."})
            if cleaned_rule.lower() not in [item.lower() for item in cleaned_rules]:
                cleaned_rules.append(cleaned_rule)
        attrs["rules"] = cleaned_rules
        if available_from and available_from < timezone.localdate():
            raise serializers.ValidationError({"available_from": "Availability date cannot be in the past."})
        if gender_preference not in {"male", "female", "family", "anyone"}:
            raise serializers.ValidationError({"gender_preference": "Choose a valid gender preference."})
        if not isinstance(included_services, list) or any(not isinstance(item, str) or not item.strip() for item in included_services):
            raise serializers.ValidationError({"included_services": "Included services must be a list of names."})
        if not isinstance(billable_services, list) or len(billable_services) > 20:
            raise serializers.ValidationError({"billable_services": "Provide no more than 20 billable services."})
        billable_names = set()
        for service in billable_services:
            if not isinstance(service, dict):
                raise serializers.ValidationError({"billable_services": "Each billable service must include a name and amount."})
            name = service.get("name")
            if not isinstance(name, str) or not name.strip():
                raise serializers.ValidationError({"billable_services": "Each billable service needs a name."})
            try:
                amount = Decimal(str(service.get("amount")))
            except (InvalidOperation, TypeError, ValueError):
                raise serializers.ValidationError({"billable_services": "Service amounts must be valid numbers."})
            if not amount.is_finite() or amount <= 0 or amount > Decimal("999999.99"):
                raise serializers.ValidationError({"billable_services": "Service amounts must be greater than zero and no more than 999999.99."})
            unit = service.get("unit", "month")
            if not isinstance(unit, str) or unit not in {"unit", "month", "user"}:
                raise serializers.ValidationError({"billable_services": "Service units must be unit, month, or user."})
            billable_names.add(name.strip().casefold())
        included_names = {item.strip().casefold() for item in included_services}
        if included_names & billable_names:
            raise serializers.ValidationError({"billable_services": "A service cannot be both included and billable."})
        requested_status = attrs.get("status", getattr(self.instance, "status", "available"))
        attrs["status"] = "inactive" if requested_status == "inactive" else "full" if current_tenants == capacity else "available"
        return attrs

    def get_reviews(self, obj):
        reviews = getattr(obj, "prefetched_reviews", None)
        if reviews is None:
            reviews = obj.reviews.filter(is_visible=True).select_related("reviewer", "room__property").all()
        return ReviewSerializer(reviews, many=True).data

    def get_average_rating(self, obj):
        annotated_rating = getattr(obj, "average_rating", None)
        if annotated_rating is not None:
            return annotated_rating
        reviews = getattr(obj, "prefetched_reviews", None)
        if reviews is None:
            reviews = obj.reviews.filter(is_visible=True).all()
        ratings = [review.rating for review in reviews]
        return sum(ratings) / len(ratings) if ratings else None

    def get_scheduled_move_in_at(self, obj):
        return getattr(obj, "scheduled_move_in_at", None)

    def get_is_scheduled(self, obj):
        return bool(getattr(obj, "is_scheduled", False))

    def get_is_saved(self, obj):
        return bool(getattr(obj, "is_saved", False))

    def get_remaining_capacity(self, obj):
        return max(obj.capacity - obj.current_tenants, 0)

    def get_is_available(self, obj):
        return bool(
            obj.monthly_rent
            and not self.get_is_scheduled(obj)
            and obj.is_active
            and obj.status == "available"
            and obj.current_tenants < obj.capacity
        )


class PublicRoomListSerializer(RoomSerializer):
    property_name = serializers.CharField(source="property.house_name", read_only=True)
    house_number = serializers.CharField(source="property.house_number", read_only=True)
    location = PropertyLocationSerializer(source="property.location", read_only=True, allow_null=True)

    class Meta(RoomSerializer.Meta):
        fields = [
            "id",
            "property_id",
            "property_name",
            "house_number",
            "room_number",
            "room_name",
            "room_type",
            "capacity",
            "current_tenants",
            "status",
            "monthly_rent",
            "deposit",
            "maintenance_fee",
            "images",
            "location",
            "average_rating",
            "is_scheduled",
            "scheduled_move_in_at",
            "is_saved",
            "remaining_capacity",
            "is_available",
        ]


class RoomDetailSerializer(RoomSerializer):
    property_name = serializers.CharField(source="property.house_name", read_only=True)
    house_number = serializers.CharField(source="property.house_number", read_only=True)
    owner_name = serializers.CharField(source="property.owner.name", read_only=True, allow_null=True)
    location = PropertyLocationSerializer(source="property.location", read_only=True, allow_null=True)
    contact = PropertyContactSerializer(source="property.contact", read_only=True, allow_null=True)

    class Meta(RoomSerializer.Meta):
        fields = RoomSerializer.Meta.fields + [
            "property_name",
            "house_number",
            "owner_name",
            "location",
            "contact",
        ]
