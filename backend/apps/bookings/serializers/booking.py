"""Booking request and response serializers."""

from rest_framework import serializers
from apps.bookings.models import Booking

class BookingSerializer(serializers.ModelSerializer):
    property = serializers.SerializerMethodField()
    room_type = serializers.CharField(source="room.room_type", read_only=True)
    room_capacity = serializers.IntegerField(source="room.capacity", read_only=True)

    class Meta:
        model = Booking
        fields = [
            "id",
            "room",
            "room_type",
            "property",
            "start_date",
            "end_date",
            "next_payment_date",
            "rent_reminder_date",
            "requested_move_in_at",
            "total_amount",
            "status",
            "created_at",
            "room_capacity",
        ]
        read_only_fields = ["next_payment_date", "rent_reminder_date"]

    def get_property(self, obj):
        return {
            "id": obj.room.property.id,
            "house_name": obj.room.property.house_name,
            "house_number": obj.room.property.house_number,
        }
