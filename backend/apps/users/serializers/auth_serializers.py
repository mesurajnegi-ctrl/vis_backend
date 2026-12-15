"""Authentication and account-recovery serializers."""

import re

from django.contrib.auth import authenticate
from rest_framework import serializers

from apps.users.models import User


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8, max_length=128)

    class Meta:
        model = User
        fields = ["name", "email", "phone", "password"]

    def validate_email(self, value):
        return value.strip().lower()

    def validate_name(self, value):
        name = value.strip()
        if len(name) < 2:
            raise serializers.ValidationError("Name must contain at least 2 characters")
        if len(name) > 100:
            raise serializers.ValidationError("Name cannot exceed 100 characters")
        if any(character.isdigit() for character in name):
            raise serializers.ValidationError("Name cannot contain numbers")
        if re.search(r"[<>{};]|https?://", name, re.IGNORECASE):
            raise serializers.ValidationError("Name contains unsupported characters")
        return name

    def validate_password(self, value):
        if not re.search(r"[A-Z]", value):
            raise serializers.ValidationError("Password must contain an uppercase letter")
        if not re.search(r"[a-z]", value):
            raise serializers.ValidationError("Password must contain a lowercase letter")
        if not re.search(r"[0-9]", value):
            raise serializers.ValidationError("Password must contain a number")
        if not re.search(r"[@$!%*?&]", value):
            raise serializers.ValidationError("Password must contain a special character")
        return value

    def validate_phone(self, value):
        phone = value.strip()
        if not phone.isdigit():
            raise serializers.ValidationError("Phone must be numeric")
        if len(phone) != 10:
            raise serializers.ValidationError("Phone must be 10 digits")
        return phone

    def create(self, validated_data):
        return User.objects.create_user(
            name=validated_data.get("name", "").strip(),
            email=validated_data["email"],
            phone=validated_data["phone"],
            password=validated_data["password"],
        )


class RegisterOtpVerifySerializer(RegisterSerializer):
    challenge_id = serializers.RegexField(r"^[0-9a-f]{32}$")
    otp = serializers.RegexField(r"^\d{6}$")

    class Meta(RegisterSerializer.Meta):
        fields = RegisterSerializer.Meta.fields + ["challenge_id", "otp"]


class LoginSerializer(serializers.Serializer):
    email_or_phone = serializers.CharField(required=True)
    password = serializers.CharField(write_only=True, required=True)

    def _normalize_identifier(self, value):
        identifier = (value or "").strip()
        if not identifier:
            return ""

        if "@" in identifier:
            return identifier.lower()

        digits = re.sub(r"\D", "", identifier)
        if len(digits) == 12 and digits.startswith("91"):
            return digits[2:]
        if len(digits) > 10:
            return digits[-10:]
        return digits

    def validate(self, data):
        raw_identifier = data.get("email_or_phone", "")
        password = data.get("password", "")
        identifier = self._normalize_identifier(raw_identifier)

        if not identifier or not password:
            raise serializers.ValidationError("Email/phone and password are required")

        if "@" in raw_identifier.strip():
            user_obj = User.objects.filter(email__iexact=identifier).first()
        else:
            user_obj = User.objects.filter(phone__iexact=identifier).first()

        if not user_obj:
            raise serializers.ValidationError("Invalid credentials")

        if not user_obj.is_active:
            if user_obj.check_password(password):
                raise serializers.ValidationError(
                    "This account has been suspended by an administrator.",
                    code="account_suspended",
                )
            raise serializers.ValidationError("Invalid credentials")

        user = authenticate(username=user_obj.email, password=password)
        if not user:
            raise serializers.ValidationError("Invalid credentials")

        data["user"] = user
        return data


class ForgotPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=254)

    def validate_email(self, value):
        return value.strip().lower()


class ResetPasswordSerializer(serializers.Serializer):
    uid = serializers.CharField(max_length=100)
    token = serializers.CharField(max_length=256)
    password = serializers.CharField(write_only=True, min_length=8, max_length=128)

    def validate_password(self, value):
        if not re.search(r"[A-Z]", value):
            raise serializers.ValidationError("Password must contain an uppercase letter")
        if not re.search(r"[a-z]", value):
            raise serializers.ValidationError("Password must contain a lowercase letter")
        if not re.search(r"[0-9]", value):
            raise serializers.ValidationError("Password must contain a number")
        if not re.search(r"[@$!%*?&]", value):
            raise serializers.ValidationError("Password must contain a special character")
        return value


__all__ = [
    "ForgotPasswordSerializer",
    "LoginSerializer",
    "RegisterSerializer",
    "RegisterOtpVerifySerializer",
    "ResetPasswordSerializer",
]
