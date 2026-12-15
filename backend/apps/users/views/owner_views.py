"""Owner verification and onboarding endpoints."""

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.properties.services.image_plans import get_image_plans
from apps.users.models import KYC
from apps.users.serializers import UserProfileSerializer
from apps.users.userkyc import delete_user_kyc, validate_kyc_object


class KYCSubmitView(APIView):
    """Submit owner identity document object keys for admin verification."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        user = request.user
        existing_kyc = KYC.objects.filter(user=user).first()
        if existing_kyc and existing_kyc.status == "verified":
            return Response(
                {
                    "error": (
                        "KYC submission is locked. Your KYC status is "
                        f"'{existing_kyc.status}'. Contact admin to modify "
                        "your KYC status."
                    ),
                    "kyc_status": existing_kyc.status,
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        kyc, _ = KYC.objects.get_or_create(user=user)
        file_fields = {
            field: request.data.get(field)
            for field in ("aadhaar_file", "pan_file", "selfie_file")
        }
        if not file_fields["aadhaar_file"] or not file_fields["selfie_file"]:
            return Response(
                {"error": "Aadhaar and selfie uploads are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        for field, object_key in file_fields.items():
            if not object_key:
                continue
            try:
                normalized_key = validate_kyc_object(
                    object_key,
                    user.id,
                    "owner",
                    field,
                    str(request.data.get(f"{field}_content_type", "")),
                )
                previous_key = getattr(kyc, field)
                if previous_key and previous_key != normalized_key:
                    delete_user_kyc(previous_key)
                setattr(kyc, field, normalized_key)
            except Exception as error:
                return Response(
                    {"error": str(error)},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        kyc.status = "pending"
        kyc.save(
            update_fields=[
                "aadhaar_file",
                "pan_file",
                "selfie_file",
                "status",
            ]
        )
        user.refresh_from_db()
        return Response(
            UserProfileSerializer(user).data,
            status=status.HTTP_200_OK,
        )


class OwnerOnboardingStatusView(APIView):
    """Return KYC status, available image plans, and the next onboarding step."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        owner_kyc = getattr(request.user, "owner_kyc", None)
        status_name = owner_kyc.status if owner_kyc else "not_submitted"
        return Response(
            {
                "kyc_type": "owner",
                "kyc_status": status_name,
                "is_owner": bool(owner_kyc and status_name == "verified"),
                "can_create_properties": bool(
                    owner_kyc and status_name == "verified"
                ),
                "can_add_rooms": bool(owner_kyc and status_name == "verified"),
                "image_plans": [
                    {
                        "code": name,
                        "name": name,
                        "max_images": plan["max_images"],
                        "daily_commission": str(plan["daily_commission"]),
                        "monthly_fixed": str(plan["monthly_fixed"]),
                    }
                    for name, plan in get_image_plans().items()
                ],
                "next_action": (
                    "create_property"
                    if status_name == "verified"
                    else "submit_kyc"
                    if status_name in {"not_submitted", "failed"}
                    else "await_review"
                ),
            },
            status=status.HTTP_200_OK,
        )


__all__ = ["KYCSubmitView", "OwnerOnboardingStatusView"]
