from io import BytesIO

from django.http import HttpResponse
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.permissions import IsApplicationAdmin

from .models import PoliceVerification, PoliceVerificationOwnerProfile


def _flatten_form_data(data, prefix=""):
    flattened = []
    if isinstance(data, dict):
        for key, value in data.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            flattened.extend(_flatten_form_data(value, path))
    elif isinstance(data, list):
        for index, value in enumerate(data):
            flattened.extend(_flatten_form_data(value, f"{prefix}[{index}]"))
    else:
        flattened.append((prefix, data))
    return flattened


def _excel_safe(value):
    if isinstance(value, str) and value.lstrip()[:1] in {"=", "+", "-", "@"}:
        return f"'{value}"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return value


class PoliceVerificationExcelExportAPIView(APIView):
    permission_classes = [IsAuthenticated, IsApplicationAdmin]

    def get(self, request):
        try:
            from openpyxl import Workbook
            from openpyxl.cell import WriteOnlyCell
            from openpyxl.styles import Font
        except ImportError:
            return Response(
                {"detail": "Excel export is unavailable because openpyxl is missing."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        verifications = (
            PoliceVerification.objects.select_related(
                "user",
                "booking__room__property__owner",
                "booking__room__property__police_verification_owner_profile",
            )
            .only(
                "id",
                "user__name",
                "user__email",
                "booking_id",
                "booking__id",
                "booking__room__room_name",
                "booking__room__room_number",
                "booking__room__property__id",
                "booking__room__property__house_name",
                "booking__room__property__owner_id",
                "booking__room__property__owner__name",
                "booking__room__property__police_verification_owner_profile__owner_id",
                "booking__room__property__police_verification_owner_profile__form_data",
                "tenant_data",
                "owner_data",
                "address_document_key",
                "address_document_name",
                "address_document_content_type",
                "address_document_size",
                "created_at",
            )
            .order_by("-created_at", "-id")
            .iterator(chunk_size=200)
        )

        workbook = Workbook(write_only=True)
        applications_sheet = workbook.create_sheet("Applications")
        owner_sheet = workbook.create_sheet("Owner form fields")
        renter_sheet = workbook.create_sheet("Renter form fields")

        rows = [
            (
                applications_sheet,
                (
                    "Verification ID",
                    "Applicant",
                    "Applicant email",
                    "Booking ID",
                    "Property",
                    "Owner",
                    "Created at",
                ),
            ),
            (owner_sheet, ("Verification ID", "Field", "Value")),
            (renter_sheet, ("Verification ID", "Field", "Value")),
        ]
        for sheet, headers in rows:
            header_cells = []
            for header in headers:
                cell = WriteOnlyCell(sheet, value=header)
                cell.font = Font(bold=True)
                header_cells.append(cell)
            sheet.append(header_cells)

        for verification in verifications:
            booking = verification.booking
            property_obj = booking.room.property if booking else None
            try:
                profile = property_obj.police_verification_owner_profile if property_obj else None
            except PoliceVerificationOwnerProfile.DoesNotExist:
                profile = None
            if profile and profile.owner_id == property_obj.owner_id:
                owner_data = profile.form_data
            elif booking is None:
                owner_data = verification.owner_data
            else:
                owner_data = {}

            applications_sheet.append(
                [
                    verification.id,
                    _excel_safe(verification.user.name or ""),
                    _excel_safe(verification.user.email),
                    booking.id if booking else None,
                    _excel_safe(property_obj.house_name if property_obj else ""),
                    _excel_safe(
                        (property_obj.owner.name or "") if property_obj else ""
                    ),
                    verification.created_at.isoformat(),
                ]
            )
            renter_data = dict(verification.tenant_data)
            if verification.address_document_key:
                renter_data["uploaded_address_document"] = {
                    "file_name": verification.address_document_name,
                    "content_type": verification.address_document_content_type,
                    "size_bytes": verification.address_document_size,
                }
            for field, value in _flatten_form_data(owner_data):
                owner_sheet.append(
                    [verification.id, _excel_safe(field), _excel_safe(value)]
                )
            for field, value in _flatten_form_data(renter_data):
                renter_sheet.append(
                    [verification.id, _excel_safe(field), _excel_safe(value)]
                )

        output = BytesIO()
        workbook.save(output)
        response = HttpResponse(
            output.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )
        response["Content-Disposition"] = (
            'attachment; filename="police-verification-forms.xlsx"'
        )
        response["Cache-Control"] = "private, no-store"
        response["Pragma"] = "no-cache"
        return response
