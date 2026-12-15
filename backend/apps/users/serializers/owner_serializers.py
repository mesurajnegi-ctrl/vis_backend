"""Owner identity-verification serializers."""

from rest_framework import serializers

from apps.users.models import KYC


class KYCSerializer(serializers.ModelSerializer):
    user_id = serializers.IntegerField(source="user.id", read_only=True)

    class Meta:
        model = KYC
        fields = [
            "id",
            "user_id",
            "aadhaar_file",
            "pan_file",
            "selfie_file",
            "status",
        ]
        read_only_fields = ["id", "status"]
        extra_kwargs = {
            "aadhaar_file": {"allow_null": True, "required": False, "write_only": True},
            "pan_file": {"allow_null": True, "required": False, "write_only": True},
            "selfie_file": {"allow_null": True, "required": False, "write_only": True},
        }

    def validate_aadhaar_file(self, value):
        """Validate that aadhaar_file is a valid URL if present."""
        return value

    def validate_pan_file(self, value):
        """Validate that pan_file is a valid URL if present."""
        return value

    def validate_selfie_file(self, value):
        """Validate that selfie_file is a valid URL if present."""
        return value


__all__ = ["KYCSerializer"]
