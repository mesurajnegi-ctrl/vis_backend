import re
from decimal import Decimal

from rest_framework import serializers

from apps.properties.location_bounds import is_within_property_area
from apps.properties.models import PaymentDetail, Property, PropertyContact, PropertyLocation


class PropertyLocationSerializer(serializers.ModelSerializer):
    city = serializers.CharField()
    state = serializers.CharField()

    class Meta:
        model = PropertyLocation
        fields = [
            "address",
            "landmark",
            "area",
            "city",
            "state",
            "pincode",
            "latitude",
            "longitude",
        ]

    def validate(self, attrs):
        landmark = attrs.get("landmark", getattr(self.instance, "landmark", "")) or ""
        if len(landmark.split()) > 15:
            raise serializers.ValidationError({"landmark": "Use 15 words or fewer for the nearest landmark."})
        if "landmark" in attrs:
            attrs["landmark"] = landmark.strip()

        latitude = attrs.get("latitude", getattr(self.instance, "latitude", None))
        longitude = attrs.get("longitude", getattr(self.instance, "longitude", None))
        if (latitude is None) != (longitude is None):
            raise serializers.ValidationError("Choose both latitude and longitude for a map location.")
        if latitude is not None and not Decimal("-90") <= latitude <= Decimal("90"):
            raise serializers.ValidationError({"latitude": "Latitude must be between -90 and 90."})
        if longitude is not None and not Decimal("-180") <= longitude <= Decimal("180"):
            raise serializers.ValidationError({"longitude": "Longitude must be between -180 and 180."})
        if latitude is not None and not is_within_property_area(
            float(latitude),
            float(longitude),
        ):
            raise serializers.ValidationError(
                {"latitude": "Choose a map location inside the supported area."}
            )
        return attrs

    def validate_city(self, value):
        city = value.strip()
        if city not in dict(PropertyLocation.CITY_CHOICES):
            raise serializers.ValidationError("Choose one of the supported property cities.")
        return city

    def validate_state(self, value):
        state = value.strip()
        if state != "Uttarakhand":
            raise serializers.ValidationError("Property state must be Uttarakhand.")
        return state


class PropertyContactSerializer(serializers.ModelSerializer):
    owner_name = serializers.CharField(required=False, allow_blank=True)
    phone = serializers.CharField(required=False)
    email = serializers.EmailField(required=False, allow_blank=True)

    class Meta:
        model = PropertyContact
        fields = [
            "owner_name",
            "phone",
            "email",
            "alternate_phone",
        ]
        extra_kwargs = {
            "alternate_phone": {"required": False, "allow_blank": True, "allow_null": True},
        }


class PaymentDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentDetail
        fields = [
            "id",
            "bank_name",
            "branch_name",
            "account_holder",
            "account_number",
            "ifsc_code",
            "upi_id",
            "is_verified",
        ]
        read_only_fields = ["id", "is_verified"]
        extra_kwargs = {
            "bank_name": {"required": False, "allow_blank": True},
            "branch_name": {"required": False, "allow_blank": True},
            "account_holder": {"required": False, "allow_blank": True},
            "account_number": {"required": False, "allow_blank": True},
            "ifsc_code": {"required": False, "allow_blank": True},
            "upi_id": {"required": False, "allow_blank": True, "allow_null": True},
        }

    def validate_account_holder(self, value):
        account_holder = value.strip()
        if not account_holder:
            raise serializers.ValidationError("Enter the account holder name as it appears on the bank account.")
        return account_holder

    def validate_upi_id(self, value):
        upi_id = (value or "").strip()
        if upi_id and not re.fullmatch(r"[A-Za-z0-9._-]{2,100}@[A-Za-z][A-Za-z0-9.-]{1,49}", upi_id):
            raise serializers.ValidationError("Enter a valid UPI ID, such as name@bank.")
        return upi_id or None


class PropertyCreateSerializer(serializers.Serializer):
    """Serializer for creating properties with nested data"""
    house_name = serializers.CharField(max_length=255)
    house_number = serializers.CharField(max_length=100, required=False, allow_blank=True, allow_null=True)
    property_type = serializers.ChoiceField(choices=Property.PROPERTY_TYPE_CHOICES, default="apartment")
    total_floors = serializers.IntegerField(min_value=1, required=True, allow_null=False)
    total_rooms = serializers.IntegerField(min_value=1, required=False, allow_null=True)
    preferred_payment_method = serializers.ChoiceField(choices=Property.PAYMENT_METHOD_CHOICES, default="bank_transfer")
    location = PropertyLocationSerializer()
    contact = PropertyContactSerializer(required=False)
    payment = PaymentDetailSerializer(required=False)

    def validate_house_number(self, value):
        house_number = (value or "").strip()
        if not house_number:
            return None
        duplicates = Property.objects.filter(house_number=house_number)
        if self.instance is not None:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise serializers.ValidationError("This house number is already registered. Please enter a different house number.")
        return house_number

    def validate(self, attrs):
        payment_method = attrs.get(
            "preferred_payment_method",
            getattr(self.instance, "preferred_payment_method", "bank_transfer"),
        )
        payment_data = attrs.get("payment", {})
        if payment_method == "bank_transfer" and (self.instance is None or "payment" in attrs):
            required_fields = ("bank_name", "branch_name", "account_holder", "account_number", "ifsc_code")
            missing_fields = [field for field in required_fields if not str(payment_data.get(field, "")).strip()]
            if missing_fields:
                raise serializers.ValidationError({"payment": {field: "Required for bank transfer." for field in missing_fields}})
        location_data = attrs.get("location")
        if location_data is not None:
            has_coordinates = location_data.get("latitude") is not None and location_data.get("longitude") is not None
            if self.instance is None and not has_coordinates:
                raise serializers.ValidationError({"location": "Choose a map location inside the supported area."})
            if self.instance is not None and ("latitude" in location_data or "longitude" in location_data) and not has_coordinates:
                raise serializers.ValidationError({"location": "Choose both map coordinates or leave the saved pin unchanged."})
        return attrs

    def create(self, validated_data):
        owner = validated_data.pop("owner", None)
        if owner is None:
            raise serializers.ValidationError("Owner is required to create a property")

        location_data = validated_data.pop("location", {})
        contact_data = validated_data.pop("contact", {})
        payment_data = validated_data.pop("payment", {})

        # Create property
        property_obj = Property.objects.create(owner=owner, **validated_data)

        # Create related objects - only if data is provided
        if location_data:
            PropertyLocation.objects.create(property=property_obj, **location_data)
        contact_data.update(
            owner_name=(owner.name or "").strip(),
            phone=owner.phone,
            email=(owner.email or "").strip(),
        )
        PropertyContact.objects.create(property=property_obj, **contact_data)
        if payment_data:
            PaymentDetail.objects.create(property=property_obj, **payment_data)

        return property_obj

    def update(self, instance, validated_data):
        location_data = validated_data.pop("location", None)
        contact_data = validated_data.pop("contact", None)
        payment_data = validated_data.pop("payment", None)
        validated_data.pop("owner", None)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()
        if location_data:
            PropertyLocation.objects.update_or_create(property=instance, defaults=location_data)
        if contact_data is not None:
            contact_data.update(
                owner_name=(instance.owner.name or "").strip(),
                phone=instance.owner.phone,
                email=(instance.owner.email or "").strip(),
            )
            PropertyContact.objects.update_or_create(property=instance, defaults=contact_data)
        if payment_data:
            PaymentDetail.objects.update_or_create(property=instance, defaults=payment_data)
        return instance
