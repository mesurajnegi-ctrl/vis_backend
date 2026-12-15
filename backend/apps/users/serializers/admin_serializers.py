"""Administrative verification-review serializers."""

from rest_framework import serializers

from apps.users.models import KYC, UserKYC


class AdminKYCSerializer(serializers.ModelSerializer):
    user_id = serializers.IntegerField(source="user.id", read_only=True)

    class Meta:
        model = KYC
        fields = ["id", "user_id", "status", "rejection_reason"]
        read_only_fields = fields


class AdminUserKYCSerializer(AdminKYCSerializer):
    class Meta(AdminKYCSerializer.Meta):
        model = UserKYC
        fields = ["id", "user_id", "status", "rejection_reason"]


__all__ = ["AdminKYCSerializer", "AdminUserKYCSerializer"]
