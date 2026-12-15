import logging
from pathlib import PurePosixPath
from uuid import uuid4

from botocore.exceptions import BotoCoreError, ClientError
from django.db import DatabaseError
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.permissions import RentPaymentRestrictionPermission
from apps.users.userkyc import delete_user_kyc, upload_user_kyc, user_kyc_url

from .models import PoliceVerification


logger = logging.getLogger(__name__)
MAX_ADDRESS_DOCUMENT_SIZE = 10 * 1024 * 1024
ADDRESS_DOCUMENT_TYPES = {
    "application/pdf": (b"%PDF-", ".pdf"),
    "image/jpeg": (b"\xff\xd8\xff", ".jpg"),
    "image/png": (b"\x89PNG\r\n\x1a\n", ".png"),
}
ADDRESS_DOCUMENT_EXTENSIONS = {
    "application/pdf": {".pdf"},
    "image/jpeg": {".jpg", ".jpeg"},
    "image/png": {".png"},
}


def _private_document_response(data):
    response = Response(data)
    response["Cache-Control"] = "private, no-store"
    response["Pragma"] = "no-cache"
    return response


def address_document_metadata(verification):
    if not verification or not verification.address_document_key:
        return None
    return {
        "name": verification.address_document_name,
        "content_type": verification.address_document_content_type,
        "size": verification.address_document_size,
    }


def _validate_address_document(upload):
    if upload.size <= 0:
        raise ValueError("The address-proof file is empty.")
    if upload.size > MAX_ADDRESS_DOCUMENT_SIZE:
        raise ValueError("Address-proof files must be 10 MB or smaller.")

    content_type = upload.content_type or ""
    signature, extension = ADDRESS_DOCUMENT_TYPES.get(content_type, (None, None))
    if signature is None:
        raise ValueError("Upload a PDF, JPEG, or PNG address-proof document.")

    upload.seek(0)
    header = upload.read(len(signature))
    upload.seek(0)
    if not header.startswith(signature):
        raise ValueError("The file contents do not match the selected document type.")

    filename = str(upload.name or "").replace("\\", "/")
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix not in ADDRESS_DOCUMENT_EXTENSIONS[content_type]:
        raise ValueError("The file extension does not match the document type.")

    upload.content_type = content_type
    safe_name = PurePosixPath(filename).name[:255] or f"address-proof{extension}"
    return content_type, safe_name, extension


class PoliceVerificationDocumentAPIView(APIView):
    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def _verification(self, request, verification_id):
        if request.user.role != "user":
            return None
        return PoliceVerification.objects.filter(
            pk=verification_id,
            user=request.user,
        ).first()

    def get(self, request, verification_id):
        verification = self._verification(request, verification_id)
        if verification is None:
            return Response(
                {"detail": "Police verification document not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        if not verification.address_document_key:
            return Response(
                {"detail": "No address-proof document has been uploaded."},
                status=status.HTTP_404_NOT_FOUND,
            )
        try:
            download_url = user_kyc_url(verification.address_document_key)
        except (BotoCoreError, ClientError, ValueError):
            logger.exception(
                "Could not create a private address-document URL for verification %s",
                verification.id,
            )
            return Response(
                {"detail": "Private document storage is temporarily unavailable."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if not download_url:
            return Response(
                {"detail": "Private document storage is not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return _private_document_response(
            {
                **address_document_metadata(verification),
                "download_url": download_url,
            }
        )

    def post(self, request, verification_id):
        verification = self._verification(request, verification_id)
        if verification is None:
            return Response(
                {"detail": "Police verification form not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        upload = request.FILES.get("file")
        if upload is None:
            return Response(
                {"detail": "Choose an address-proof document to upload."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            content_type, file_name, extension = _validate_address_document(upload)
        except ValueError as error:
            return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)

        old_key = verification.address_document_key
        field_name = (
            f"police-verification/{verification.id}/address-proof/"
            f"{uuid4().hex}{extension}"
        )
        try:
            key = upload_user_kyc(upload, request.user.id, field_name)
        except (BotoCoreError, ClientError, ValueError):
            logger.exception(
                "Could not upload address-proof document for verification %s",
                verification.id,
            )
            return Response(
                {"detail": "Private document storage is temporarily unavailable."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        verification.address_document_key = key
        verification.address_document_name = file_name
        verification.address_document_content_type = content_type
        verification.address_document_size = upload.size
        try:
            verification.save(
                update_fields=[
                    "address_document_key",
                    "address_document_name",
                    "address_document_content_type",
                    "address_document_size",
                ]
            )
        except DatabaseError:
            try:
                delete_user_kyc(key)
            except (BotoCoreError, ClientError, ValueError):
                logger.exception(
                    "Could not remove orphaned address-proof document for verification %s",
                    verification.id,
                )
            raise

        if old_key and old_key != key:
            try:
                delete_user_kyc(old_key)
            except (BotoCoreError, ClientError, ValueError):
                logger.exception(
                    "Could not remove replaced address-proof document for verification %s",
                    verification.id,
                )
        return _private_document_response(address_document_metadata(verification))
