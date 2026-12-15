from rest_framework import serializers

from apps.properties.models import PaymentDetail, Property, PropertyContact, PropertyLocation
from .room_serializers import RoomSerializer
from .property_serializers import (
    PaymentDetailSerializer,
    PropertyContactSerializer,
    PropertyLocationSerializer,
)


class PropertyDetailSerializer(serializers.ModelSerializer):
    location = PropertyLocationSerializer(read_only=True)
    contact = PropertyContactSerializer(read_only=True)
    payment = PaymentDetailSerializer(read_only=True, required=False, allow_null=True)
    rooms = RoomSerializer(many=True, read_only=True)

    class Meta:
        model = Property
        fields = [
            "id",
            "house_name",
            "house_number",
            "property_type",
            "total_floors",
            "total_rooms",
            "preferred_payment_method",
            "house_image",
            "location",
            "contact",
            "payment",
            "rooms",
            "moderation_status",
            "moderation_note",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "moderation_status",
            "moderation_note",
            "created_at",
            "updated_at",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # Handle missing related objects safely
        try:
            location = instance.location
        except PropertyLocation.DoesNotExist:
            data['location'] = None
        
        try:
            contact = instance.contact
        except PropertyContact.DoesNotExist:
            data['contact'] = None
        
        try:
            payment = instance.payment
        except PaymentDetail.DoesNotExist:
            data['payment'] = None
        
        return data
