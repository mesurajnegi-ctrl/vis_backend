"""KYC upload URL generation and authenticated upload fallback endpoints."""

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.permissions import RentPaymentRestrictionPermission
from apps.users.userkyc import generate_kyc_upload, upload_user_kyc


class KYCUploadURLView(APIView):
    """Generate a short-lived upload URL for a validated KYC document."""

    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def post(self, request):
        try:
            upload_url, upload_fields = generate_kyc_upload(
                str(request.data.get("filename", "")),
                str(request.data.get("content_type", "")),
                request.user.id,
                str(request.data.get("kyc_type", "")),
                str(request.data.get("field", "")),
            )
        except Exception as error:
            return Response(
                {"error": str(error)},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(
            {
                "upload_url": upload_url,
                "fields": upload_fields,
                "file_path": upload_fields["key"],
                "expires_in": 900,
            }
        )


class KYCUploadProxyView(APIView):
    """Upload a document through the API when bucket CORS blocks the browser."""

    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def post(self, request):
        field = str(request.data.get("field", ""))
        kyc_type = str(request.data.get("kyc_type", ""))
        upload_file = request.FILES.get("file")
        if not upload_file:
            return Response(
                {
                    "error": "A KYC file is required.",
                    "received_fields": list(request.data.keys()),
                    "received_files": list(request.FILES.keys()),
                    "content_type": request.content_type,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            allowed_types = {
                "aadhaar_file": {"application/pdf"},
                "pan_file": {"application/pdf", "image/*"},
                "selfie_file": {"image/*"},
            }
            is_image = upload_file.content_type.startswith("image/")
            if field not in allowed_types or kyc_type not in {"owner", "user"}:
                raise ValueError("Invalid KYC upload target")
            accepted = allowed_types[field]
            if upload_file.content_type not in accepted and not (
                "image/*" in accepted and is_image
            ):
                raise ValueError("Invalid file type for this KYC document")
            if upload_file.size > 50 * 1024:
                raise ValueError("KYC documents must be 50 KB or smaller")

            key = upload_user_kyc(
                upload_file,
                request.user.id,
                field,
                kyc_type,
            )
            return Response(
                {
                    "file_path": key,
                    "content_type": upload_file.content_type,
                }
            )
        except Exception as error:
            return Response(
                {"error": str(error)},
                status=status.HTTP_400_BAD_REQUEST,
            )


__all__ = ["KYCUploadProxyView", "KYCUploadURLView"]
