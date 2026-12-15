from rest_framework import serializers

from apps.properties.models import Review
from apps.properties.services.reviews import REVIEW_COMMENT_MAX_WORDS, REVIEW_TITLE_MAX_WORDS, word_count


class ReviewSerializer(serializers.ModelSerializer):
    reviewer_name = serializers.CharField(source="reviewer.name", read_only=True)
    reviewer_id = serializers.IntegerField(source="reviewer.id", read_only=True)
    room_number = serializers.CharField(source="room.room_number", read_only=True)
    property_name = serializers.CharField(source="room.property.house_name", read_only=True)

    class Meta:
        model = Review
        fields = [
            "id",
            "reviewer_id",
            "reviewer_name",
            "rating",
            "title",
            "comment",
            "owner_reply",
            "owner_replied_at",
            "room_number",
            "property_name",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id", "owner_reply", "owner_replied_at", "room_number",
            "property_name", "created_at", "updated_at",
        ]

    def validate_title(self, value):
        if word_count(value) > REVIEW_TITLE_MAX_WORDS:
            raise serializers.ValidationError(
                f"Review title must be {REVIEW_TITLE_MAX_WORDS} words or fewer."
            )
        return value.strip()

    def validate_comment(self, value):
        if word_count(value) > REVIEW_COMMENT_MAX_WORDS:
            raise serializers.ValidationError(
                f"Review comment must be {REVIEW_COMMENT_MAX_WORDS} words or fewer."
            )
        return value.strip()


class ReviewPanelSerializer(serializers.ModelSerializer):
    reviewer_name = serializers.CharField(source="reviewer.name", read_only=True)
    reviewer_id = serializers.IntegerField(source="reviewer.id", read_only=True)
    room_id = serializers.IntegerField(source="room.id", read_only=True)
    room_number = serializers.CharField(source="room.room_number", read_only=True)
    room_type = serializers.CharField(source="room.room_type", read_only=True)
    property_name = serializers.CharField(source="room.property.house_name", read_only=True)
    owner_name = serializers.CharField(source="room.property.owner.name", read_only=True)

    class Meta:
        model = Review
        fields = [
            "id", "room_id", "room_number", "room_type", "property_name",
            "reviewer_id", "reviewer_name", "owner_name", "rating", "title",
            "comment", "owner_reply", "owner_replied_at", "is_visible",
            "created_at", "updated_at",
        ]
        read_only_fields = fields


class AdminReviewPanelSerializer(ReviewPanelSerializer):
    class Meta(ReviewPanelSerializer.Meta):
        fields = ReviewPanelSerializer.Meta.fields + ["moderation_note", "moderated_at"]
        read_only_fields = fields


class OwnerReplySerializer(serializers.Serializer):
    owner_reply = serializers.CharField(max_length=5000, allow_blank=True)

    def validate_owner_reply(self, value):
        if word_count(value) > REVIEW_COMMENT_MAX_WORDS:
            raise serializers.ValidationError(
                f"Owner reply must be {REVIEW_COMMENT_MAX_WORDS} words or fewer."
            )
        return value.strip()


class ReviewModerationSerializer(serializers.Serializer):
    is_visible = serializers.BooleanField(required=False)
    moderation_note = serializers.CharField(max_length=500, required=False, allow_blank=True)
