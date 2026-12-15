"""Renter identity-verification and user-profile serializers."""

import re

from rest_framework import serializers

from apps.users.models import User, UserKYC
from .owner_serializers import KYCSerializer


class UserKYCSerializer(KYCSerializer):
    class Meta(KYCSerializer.Meta):
        model = UserKYC


class UserProfileSerializer(serializers.ModelSerializer):
    kyc = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "name",
            "email",
            "phone",
            "role",
            "created_at",
            "name_changed_at",
            "kyc",
        ]
        read_only_fields = ["id", "email", "phone", "role", "created_at", "name_changed_at"]

    def validate_name(self, value: str) -> str:
        name = value.strip()
        if len(name) < 2:
            raise serializers.ValidationError("Name must contain at least 2 characters.")
        if len(name) > 100:
            raise serializers.ValidationError("Name cannot exceed 100 characters.")
        if any(character.isdigit() for character in name):
            raise serializers.ValidationError("Name cannot contain numbers.")
        if re.search(r"[<>{};]|https?://", name, re.IGNORECASE):
            raise serializers.ValidationError("Name contains unsupported characters.")
        if re.search(r"\s{2,}", name):
            raise serializers.ValidationError("Name cannot contain repeated spaces.")
        return name

    def get_kyc(self, obj):
        if obj.role == "owner":
            kyc = getattr(obj, "owner_kyc", None)
        else:
            kyc = getattr(obj, "user_kyc", None)
        if not kyc:
            return None
        return {"status": kyc.status}


class ContactOtpRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()
    phone = serializers.CharField(min_length=10, max_length=10)

    def validate_email(self, value: str) -> str:
        return value.strip().lower()

    def validate_phone(self, value: str) -> str:
        phone = value.strip()
        if not phone.isdigit() or len(phone) != 10:
            raise serializers.ValidationError("Phone must be 10 digits.")
        return phone


class ContactOtpVerifySerializer(ContactOtpRequestSerializer):
    name = serializers.CharField(max_length=100, required=False, allow_blank=False)
    challenge_id = serializers.RegexField(r"^[0-9a-f]{32}$")
    registered_email_otp = serializers.RegexField(r"^\d{6}$")


__all__ = [
    "ContactOtpRequestSerializer",
    "ContactOtpVerifySerializer",
    "UserKYCSerializer",
    "UserProfileSerializer",
]
