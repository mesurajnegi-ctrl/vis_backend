import re
from datetime import date

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.bookings.models import Booking
from apps.common.permissions import IsApplicationAdmin, RentPaymentRestrictionPermission
from apps.properties.models import Property
from apps.users.admin_audit import record_admin_action

from .models import PoliceVerification, PoliceVerificationOwnerProfile
from .police_verification_documents import address_document_metadata
from .services import police_verification_missing_fields


ADDRESS_FIELDS = frozenset(
    {
        "house_number",
        "street",
        "colony",
        "village",
        "tehsil",
        "country",
        "state",
        "district",
        "police_station",
        "pincode",
    }
)
OWNER_FIELDS = frozenset(
    {
        "first_name",
        "middle_name",
        "last_name",
        "email",
        "mobile_country_code",
        "mobile",
        "landline_country_code",
        "landline_std_code",
        "landline",
        "occupation",
        "address",
    }
)
OWNER_FIELD_LENGTHS = {
    "first_name": (2, 30),
    "middle_name": (2, 30),
    "last_name": (2, 30),
    "email": (0, 100),
    "mobile_country_code": (0, 3),
    "mobile": (0, 10),
    "landline_country_code": (0, 3),
    "landline_std_code": (0, 5),
    "landline": (0, 8),
    "occupation": (0, 100),
}
OWNER_ADDRESS_FIELD_LENGTHS = {
    "house_number": (2, 10),
    "street": (2, 30),
    "colony": (3, 30),
    "village": (3, 30),
    "tehsil": (3, 30),
    "country": (0, 100),
    "state": (0, 100),
    "district": (0, 100),
    "police_station": (0, 100),
    "pincode": (0, 6),
}
TENANT_FIELDS = frozenset(
    {
        "first_name",
        "middle_name",
        "last_name",
        "mobile_country_code",
        "mobile",
        "landline_country_code",
        "landline_std_code",
        "landline",
        "relation_type",
        "relative_name",
        "occupation",
        "tenancy_purpose",
        "gender",
        "details",
        "date_of_birth",
        "year_of_birth",
        "age_entry_mode",
        "age_years",
        "age_months",
        "age_range_from",
        "age_range_to",
        "present_address",
        "previous_address",
        "previous_occupancy_from",
        "previous_occupancy_to",
        "permanent_address",
        "family_first_name",
        "family_middle_name",
        "family_last_name",
        "family_landline_country_code",
        "family_landline_std_code",
        "family_landline",
        "family_mobile_country_code",
        "family_mobile",
        "family_alt_mobile_country_code",
        "family_alt_mobile",
        "address_verification_document",
        "address_verification_document_number",
        "family_relation",
        "application_submission_date",
        "family_date_of_birth",
        "family_year_of_birth",
        "family_age_entry_mode",
        "family_age_years",
        "family_age_months",
        "family_age_range_from",
        "family_age_range_to",
        "criminal_record",
        "criminal_record_details",
        "information_true",
    }
)
BOOLEAN_FIELDS = frozenset({"criminal_record", "information_true"})
TENANT_FIELD_LENGTHS = {
    "first_name": (2, 30),
    "middle_name": (2, 30),
    "last_name": (2, 30),
    "mobile_country_code": (0, 2),
    "mobile": (0, 10),
    "landline_country_code": (0, 2),
    "landline_std_code": (0, 5),
    "landline": (0, 8),
    "relation_type": (0, 100),
    "relative_name": (2, 30),
    "occupation": (0, 100),
    "tenancy_purpose": (0, 20),
    "gender": (0, 50),
    "details": (0, 500),
    "date_of_birth": (0, 10),
    "year_of_birth": (0, 4),
    "age_entry_mode": (0, 20),
    "age_years": (0, 3),
    "age_months": (0, 2),
    "age_range_from": (0, 3),
    "age_range_to": (0, 3),
    "previous_occupancy_from": (0, 10),
    "previous_occupancy_to": (0, 10),
    "family_first_name": (2, 30),
    "family_middle_name": (2, 30),
    "family_last_name": (2, 30),
    "family_landline_country_code": (0, 3),
    "family_landline_std_code": (0, 5),
    "family_landline": (0, 8),
    "family_mobile_country_code": (0, 3),
    "family_mobile": (0, 10),
    "family_alt_mobile_country_code": (0, 3),
    "family_alt_mobile": (0, 10),
    "address_verification_document": (0, 100),
    "address_verification_document_number": (2, 30),
    "family_relation": (0, 100),
    "application_submission_date": (0, 10),
    "family_date_of_birth": (0, 10),
    "family_year_of_birth": (0, 4),
    "family_age_entry_mode": (0, 20),
    "family_age_years": (0, 3),
    "family_age_months": (0, 2),
    "family_age_range_from": (0, 3),
    "family_age_range_to": (0, 3),
    "criminal_record_details": (0, 500),
}
TENANT_ADDRESS_FIELD_LENGTHS = OWNER_ADDRESS_FIELD_LENGTHS
TENANT_SELECT_OPTIONS = {
    "relation_type": {"5", "6", "7", "8", "9", "father", "mother", "guardian", "husband", "wife"},
    "family_relation": {"5", "6", "7", "8", "9", "father", "mother", "guardian", "husband", "wife"},
    "gender": {"1", "2", "3", "4", "transgender", "female", "male", "unknown"},
    "tenancy_purpose": {"1", "2", "residential", "commercial"},
    "address_verification_document": {
        "1", "2", "3", "4", "5", "6", "8", "other",
        "passport", "driving licence", "ration card", "arms licence",
        "voter id card", "pan card", "aadhaar number",
    },
}
AGE_ENTRY_MODES = {"date_of_birth", "year_of_birth", "age", "range"}


def _validate_form_data(data, allowed_fields, *, form_name):
    if not isinstance(data, dict):
        raise ValueError(f"{form_name} must be an object.")
    unknown_fields = set(data) - allowed_fields
    if unknown_fields:
        raise ValueError(f"Unknown {form_name} fields: {', '.join(sorted(unknown_fields))}.")

    cleaned = {}
    for key, value in data.items():
        if key == "address" or key in {
            "present_address",
            "previous_address",
            "permanent_address",
        }:
            if not isinstance(value, dict):
                raise ValueError(f"{key} must be an address object.")
            if set(value) - ADDRESS_FIELDS:
                raise ValueError(f"{key} contains an unsupported field.")
            address = {}
            for address_key, address_value in value.items():
                if not isinstance(address_value, str):
                    raise ValueError(f"{key}.{address_key} must be text.")
                address_value = address_value.strip()
                if len(address_value) > 200:
                    raise ValueError(f"{key}.{address_key} must be 200 characters or fewer.")
                address[address_key] = address_value
            cleaned[key] = address
        elif key in BOOLEAN_FIELDS:
            if value is not None and not isinstance(value, bool):
                raise ValueError(f"{key} must be true or false.")
            cleaned[key] = value
        else:
            if not isinstance(value, str):
                raise ValueError(f"{key} must be text.")
            value = value.strip()
            if len(value) > 500:
                raise ValueError(f"{key} must be 500 characters or fewer.")
            cleaned[key] = value

    email = cleaned.get("email", "")
    if email:
        try:
            validate_email(email)
        except ValidationError as error:
            raise ValueError("Enter a valid owner email address.") from error

    for key in ("mobile", "family_mobile"):
        phone = cleaned.get(key, "")
        if phone and not re.fullmatch(r"[0-9+() -]{6,20}", phone):
            raise ValueError(f"Enter a valid {key.replace('_', ' ')}.")
    return cleaned


def _validate_owner_form_data(data, *, form_name="owner_data"):
    cleaned = _validate_form_data(data, OWNER_FIELDS, form_name=form_name)
    cleaned["mobile_country_code"] = cleaned.get("mobile_country_code") or "91"
    cleaned["landline_country_code"] = cleaned.get("landline_country_code") or "91"
    address = cleaned.setdefault("address", {})
    address["country"] = address.get("country") or "India"
    if address["country"].strip().lower() in {"80", "india", "भारत"}:
        address["country"] = "India"
    else:
        for key in ("state", "district", "police_station"):
            address[key] = ""

    for key, (minimum, maximum) in OWNER_FIELD_LENGTHS.items():
        value = cleaned.get(key, "")
        if value and not minimum <= len(value) <= maximum:
            raise ValueError(
                f"{form_name}.{key} must be between {minimum} and {maximum} characters."
            )
    for key, (minimum, maximum) in OWNER_ADDRESS_FIELD_LENGTHS.items():
        value = address.get(key, "")
        if value and not minimum <= len(value) <= maximum:
            raise ValueError(
                f"{form_name}.address.{key} must be between {minimum} and {maximum} characters."
            )

    patterns = {
        "mobile_country_code": (r"[1-9]\d{0,2}", "a valid mobile country code"),
        "mobile": (r"[1-9]\d{9}", "a 10-digit mobile number"),
        "landline_country_code": (r"[1-9]\d{0,2}", "a valid landline country code"),
        "landline_std_code": (r"[1-9]\d{1,4}", "a 2-to-5-digit landline STD code"),
        "landline": (r"[1-9]\d{5,7}", "a 6-to-8-digit landline number"),
    }
    for key, (pattern, message) in patterns.items():
        value = cleaned.get(key, "")
        if value and not re.fullmatch(pattern, value):
            raise ValueError(f"Enter {message} for {form_name}.{key}.")
    pincode = address.get("pincode", "")
    if pincode and not re.fullmatch(r"[1-9]\d{5}", pincode):
        raise ValueError(f"Enter a valid 6-digit {form_name}.address.pincode.")
    return cleaned


def _validate_tenant_form_data(data, *, form_name="tenant_data"):
    cleaned = _validate_form_data(data, TENANT_FIELDS, form_name=form_name)
    for key in (
        "mobile_country_code",
        "landline_country_code",
        "family_mobile_country_code",
        "family_landline_country_code",
    ):
        cleaned[key] = cleaned.get(key) or "91"

    addresses = ("present_address", "previous_address", "permanent_address")
    for key in addresses:
        address = cleaned.setdefault(key, {})
        address["country"] = address.get("country") or "India"
        if address["country"].strip().lower() in {"80", "india", "भारत"}:
            address["country"] = "India"
        else:
            for location_field in ("state", "district", "police_station"):
                address[location_field] = ""

    for key, (minimum, maximum) in TENANT_FIELD_LENGTHS.items():
        value = cleaned.get(key, "")
        if value and not minimum <= len(value) <= maximum:
            raise ValueError(
                f"{form_name}.{key} must be between {minimum} and {maximum} characters."
            )
    for key, choices in TENANT_SELECT_OPTIONS.items():
        value = cleaned.get(key, "")
        if value and value.strip().casefold() not in choices:
            raise ValueError(f"{form_name}.{key} is not a valid selection.")
    for key in ("age_entry_mode", "family_age_entry_mode"):
        value = cleaned.get(key, "")
        if value and value not in AGE_ENTRY_MODES:
            raise ValueError(f"{form_name}.{key} is not a valid age mode.")
    for address_key in addresses:
        address = cleaned[address_key]
        for key, (minimum, maximum) in TENANT_ADDRESS_FIELD_LENGTHS.items():
            value = address.get(key, "")
            if value and not minimum <= len(value) <= maximum:
                raise ValueError(
                    f"{form_name}.{address_key}.{key} must be between "
                    f"{minimum} and {maximum} characters."
                )

    numeric_patterns = {
        "mobile_country_code": r"[1-9]\d?",
        "mobile": r"[1-9]\d{9}",
        "landline_country_code": r"[1-9]\d?",
        "landline_std_code": r"[1-9]\d{1,4}",
        "landline": r"[1-9]\d{5,7}",
        "family_mobile_country_code": r"[1-9]\d{0,2}",
        "family_mobile": r"[1-9]\d{9}",
        "family_landline_country_code": r"[1-9]\d{0,2}",
        "family_landline_std_code": r"[1-9]\d{1,4}",
        "family_landline": r"[1-9]\d{5,7}",
        "family_alt_mobile_country_code": r"[1-9]\d{0,2}",
        "family_alt_mobile": r"[1-9]\d{9}",
        "year_of_birth": r"\d{4}",
        "age_years": r"\d{1,3}",
        "age_months": r"\d{1,2}",
        "age_range_from": r"\d{1,3}",
        "age_range_to": r"\d{1,3}",
        "family_year_of_birth": r"\d{4}",
        "family_age_years": r"\d{1,3}",
        "family_age_months": r"\d{1,2}",
        "family_age_range_from": r"\d{1,3}",
        "family_age_range_to": r"\d{1,3}",
    }
    for key, pattern in numeric_patterns.items():
        value = cleaned.get(key, "")
        if value and not re.fullmatch(pattern, value):
            raise ValueError(f"{form_name}.{key} contains an invalid value.")
    today = timezone.localdate()
    for key in ("date_of_birth", "family_date_of_birth"):
        value = cleaned.get(key, "")
        if value:
            try:
                parsed_date = date.fromisoformat(value)
            except ValueError as error:
                raise ValueError(f"{form_name}.{key} must be a valid, non-future date.") from error
            if (
                not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)
                or parsed_date > today
            ):
                raise ValueError(f"{form_name}.{key} must be a valid, non-future date.")
            years = today.year - parsed_date.year
            if (today.month, today.day) < (parsed_date.month, parsed_date.day):
                years -= 1
            if years >= 150:
                raise ValueError(f"{form_name}.{key} cannot be more than 149 years ago.")
    for key in ("previous_occupancy_from", "previous_occupancy_to", "application_submission_date"):
        value = cleaned.get(key, "")
        if value:
            try:
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                    raise ValueError
                date.fromisoformat(value)
            except ValueError as error:
                raise ValueError(f"{form_name}.{key} must be a valid date.") from error

    for address_key in addresses:
        pincode = cleaned[address_key].get("pincode", "")
        if pincode and not re.fullmatch(r"[1-9]\d{5}", pincode):
            raise ValueError(f"Enter a valid 6-digit {form_name}.{address_key}.pincode.")
    bounded_age_fields = (
        "age_years",
        "family_age_years",
        "age_range_from",
        "age_range_to",
        "family_age_range_from",
        "family_age_range_to",
    )
    for key in bounded_age_fields:
        value = cleaned.get(key, "")
        if value and int(value) > 149:
            raise ValueError(f"{form_name}.{key} cannot be greater than 149.")
    for key in ("year_of_birth", "family_year_of_birth"):
        value = cleaned.get(key, "")
        if value and not 1 <= today.year - int(value) <= 149:
            raise ValueError(f"{form_name}.{key} must represent an age below 150.")
    for key, maximum in (("age_months", 12), ("family_age_months", 11)):
        value = cleaned.get(key, "")
        if value and int(value) > maximum:
            raise ValueError(f"{form_name}.{key} cannot be greater than {maximum}.")
    for prefix in ("", "family_"):
        age_years = cleaned.get(f"{prefix}age_years", "")
        age_months = cleaned.get(f"{prefix}age_months", "")
        if age_years and age_months and int(age_years) * 12 + int(age_months) >= 150 * 12:
            raise ValueError(f"{form_name}.{prefix}age details cannot exceed 149 years.")
        lower = cleaned.get(f"{prefix}age_range_from", "")
        upper = cleaned.get(f"{prefix}age_range_to", "")
        if lower and upper and int(upper) < int(lower):
            raise ValueError(
                f"{form_name}.{prefix}age range upper bound cannot be below its lower bound."
            )
    occupancy_from = cleaned.get("previous_occupancy_from", "")
    occupancy_to = cleaned.get("previous_occupancy_to", "")
    if occupancy_from and occupancy_to and occupancy_to < occupancy_from:
        raise ValueError(f"{form_name}.previous_occupancy_to cannot precede occupancy from.")
    return cleaned


def _booking_for_user(request, booking_id, *, lock=False):
    queryset = Booking.objects.select_related("room__property__owner")
    if lock:
        queryset = queryset.select_for_update()
    return queryset.filter(pk=booking_id, user=request.user).first()


def _current_owner_profile(property_obj, *, lock=False):
    queryset = PoliceVerificationOwnerProfile.objects
    if lock:
        queryset = queryset.select_for_update()
    return queryset.filter(property=property_obj, owner_id=property_obj.owner_id).first()


def _normalized_phone(value):
    return re.sub(r"\D", "", str(value or ""))


def _owner_phone(form_data):
    return _normalized_phone(
        f"{form_data.get('mobile_country_code', '')}{form_data.get('mobile', '')}"
    )


def _owner_account_form_data(owner):
    name_parts = (owner.name or "").split()
    first_name = name_parts[0] if name_parts and len(name_parts[0]) <= 30 else ""
    last_name = " ".join(name_parts[1:])
    if len(last_name) > 30:
        last_name = ""
    email = owner.email or ""
    if len(email) > 100:
        email = ""
    return {
        "first_name": first_name,
        "middle_name": "",
        "last_name": last_name,
        "email": email,
        "mobile_country_code": "91",
        "mobile": owner.phone or "",
        "landline_country_code": "91",
        "address": {"country": "India"},
    }


def _owner_form_data_for_property(owner, submitted_data):
    form_data = _owner_account_form_data(owner)
    if submitted_data is not None:
        form_data.update({
            key: value
            for key, value in submitted_data.items()
            if value != ""
        })
    return _validate_owner_form_data(form_data)


def _private_response(data, *, response_status=status.HTTP_200_OK):
    response = Response(data, status=response_status)
    response["Cache-Control"] = "private, no-store"
    response["Pragma"] = "no-cache"
    return response


def _serialize_booking_form(booking):
    verification = (
        PoliceVerification.objects.filter(
            booking=booking,
            user_id=booking.user_id,
        )
        .order_by("-created_at", "-id")
        .first()
    )
    owner_profile = _current_owner_profile(booking.room.property)
    owner = booking.room.property.owner
    return {
        "booking": {
            "id": booking.id,
            "status": booking.status,
            "property_id": booking.room.property_id,
            "property_name": booking.room.property.house_name,
            "room_name": booking.room.room_name or f"Room {booking.room.room_number}",
            "owner_name": owner.name or "",
            "owner_email": owner.email,
            "owner_phone": owner.phone,
        },
        "tenant_data": verification.tenant_data if verification else {},
        "owner_data": (
            owner_profile.form_data
            if owner_profile
            else _owner_account_form_data(owner)
        ),
        "address_document": address_document_metadata(verification),
        "owner_data_exists": owner_profile is not None,
        "owner_data_editable": owner_profile is None,
        "amount": str(
            verification.amount
            if verification and verification.status == "paid"
            else settings.POLICE_VERIFICATION_BOOKED_FEE
        ),
        "payment_status": verification.status if verification else None,
        "paid_at": verification.paid_at if verification else None,
        "verification_id": verification.id if verification else None,
        "standalone": False,
    }


def _serialize_standalone_form(verification):
    return {
        "booking": None,
        "tenant_data": verification.tenant_data,
        "owner_data": verification.owner_data,
        "address_document": address_document_metadata(verification),
        "owner_data_exists": bool(verification.owner_data),
        "owner_data_editable": True,
        "amount": str(
            verification.amount
            if verification.status == "paid"
            else settings.POLICE_VERIFICATION_STANDALONE_FEE
        ),
        "payment_status": verification.status,
        "paid_at": verification.paid_at,
        "verification_id": verification.id,
        "standalone": True,
    }


def _serialize_owner_profile(profile):
    property_obj = profile.property
    return {
        "id": profile.id,
        "property_id": profile.property_id,
        "property_name": property_obj.house_name if property_obj else None,
        "phone_number": profile.phone_number,
        "form_data": profile.form_data,
        "connected": property_obj is not None,
    }


class PoliceVerificationFormsAPIView(APIView):
    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def get(self, request):
        if request.user.role != "user":
            return Response({"detail": "Only renters can access this form."}, status=status.HTTP_403_FORBIDDEN)
        booking_id_value = request.query_params.get("booking_id")
        verification_id_value = request.query_params.get("verification_id")
        if booking_id_value is None and verification_id_value is None:
            bookings = (
                Booking.objects.filter(user=request.user)
                .filter(
                    Q(status="confirmed")
                    | Q(police_verifications__user=request.user)
                )
                .select_related("room__property__owner")
                .distinct()
                .order_by("-created_at")[:100]
            )
            standalone_forms = PoliceVerification.objects.filter(
                user=request.user,
                booking__isnull=True,
            ).order_by("-created_at", "-id")[:100]
            return _private_response(
                {
                    "booked_fee": str(settings.POLICE_VERIFICATION_BOOKED_FEE),
                    "standalone_fee": str(settings.POLICE_VERIFICATION_STANDALONE_FEE),
                    "bookings": [
                        {
                            "id": booking.id,
                            "status": booking.status,
                            "property_id": booking.room.property_id,
                            "property_name": booking.room.property.house_name,
                            "room_name": booking.room.room_name or f"Room {booking.room.room_number}",
                            "owner_name": booking.room.property.owner.name or "",
                            "owner_email": booking.room.property.owner.email,
                            "owner_phone": booking.room.property.owner.phone,
                        }
                        for booking in bookings
                    ],
                    "standalone_forms": [
                        {
                            **_serialize_standalone_form(verification),
                            "created_at": verification.created_at,
                        }
                        for verification in standalone_forms
                    ],
                }
            )
        if verification_id_value is not None:
            try:
                verification_id = int(verification_id_value)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "A valid verification_id is required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            verification = PoliceVerification.objects.filter(
                pk=verification_id,
                user=request.user,
                booking__isnull=True,
            ).first()
            if verification is None:
                return Response(
                    {"detail": "Standalone police verification not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            return _private_response(_serialize_standalone_form(verification))
        try:
            booking_id = int(booking_id_value)
        except (TypeError, ValueError):
            return Response({"detail": "A valid booking_id is required."}, status=status.HTTP_400_BAD_REQUEST)
        booking = _booking_for_user(request, booking_id)
        if booking is None:
            return Response({"detail": "Booking not found."}, status=status.HTTP_404_NOT_FOUND)
        if booking.status != "confirmed" and not PoliceVerification.objects.filter(
            booking=booking,
            user=request.user,
        ).exists():
            return Response({"detail": "A confirmed booking is required."}, status=status.HTTP_409_CONFLICT)
        return _private_response(_serialize_booking_form(booking))

    @transaction.atomic
    def put(self, request):
        if request.user.role != "user":
            return Response({"detail": "Only renters can edit this form."}, status=status.HTTP_403_FORBIDDEN)
        if request.data.get("standalone") is True:
            if request.data.get("booking_id"):
                return Response(
                    {"detail": "Choose either a booking form or a standalone form."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                verification_id = request.data.get("verification_id")
                verification_id = int(verification_id) if verification_id not in (None, "") else None
                tenant_data = _validate_tenant_form_data(request.data.get("tenant_data"))
                owner_data = (
                    _validate_owner_form_data(request.data["owner_data"])
                    if "owner_data" in request.data
                    else None
                )
            except (TypeError, ValueError) as error:
                return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)

            verification = None
            if verification_id is not None:
                verification = PoliceVerification.objects.select_for_update().filter(
                    pk=verification_id,
                    user=request.user,
                    booking__isnull=True,
                ).first()
                if verification is None:
                    return Response(
                        {"detail": "Standalone police verification not found."},
                        status=status.HTTP_404_NOT_FOUND,
                    )
            else:
                if Booking.objects.filter(user=request.user, status="confirmed").exists():
                    return Response(
                        {"detail": "Use your confirmed booking form to apply at the renter rate."},
                        status=status.HTTP_409_CONFLICT,
                    )
                verification = PoliceVerification.objects.select_for_update().filter(
                    user=request.user,
                    booking__isnull=True,
                    status="pending",
                ).first()
                if verification is None:
                    try:
                        with transaction.atomic():
                            verification = PoliceVerification.objects.create(
                                user=request.user,
                                tenant_data=tenant_data,
                                owner_data=owner_data or {},
                                amount=settings.POLICE_VERIFICATION_STANDALONE_FEE,
                            )
                    except IntegrityError:
                        verification = PoliceVerification.objects.select_for_update().filter(
                            user=request.user,
                            booking__isnull=True,
                            status="pending",
                        ).first()
                        if verification is None:
                            raise

            verification.tenant_data = tenant_data
            update_fields = ["tenant_data"]
            if owner_data is not None:
                verification.owner_data = owner_data
                update_fields.append("owner_data")
            if verification.status == "pending":
                verification.amount = settings.POLICE_VERIFICATION_STANDALONE_FEE
                update_fields.append("amount")
            verification.save(update_fields=update_fields)
            return _private_response(_serialize_standalone_form(verification))

        try:
            booking_id = int(request.data.get("booking_id"))
            tenant_data = _validate_tenant_form_data(request.data.get("tenant_data"))
            has_owner_data = "owner_data" in request.data
            owner_data = (
                _validate_owner_form_data(request.data["owner_data"])
                if has_owner_data
                else None
            )
        except (TypeError, ValueError) as error:
            return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)

        booking = _booking_for_user(request, booking_id, lock=True)
        if booking is None:
            return Response({"detail": "Booking not found."}, status=status.HTTP_404_NOT_FOUND)
        property_obj = Property.objects.select_for_update().select_related("owner").get(
            pk=booking.room.property_id,
        )
        booking.room.property = property_obj
        profile = _current_owner_profile(property_obj, lock=True)
        verification = (
            PoliceVerification.objects.select_for_update()
            .filter(booking=booking, user=request.user)
            .order_by("-created_at", "-id")
            .first()
        )
        if booking.status != "confirmed" and verification is None:
            return Response({"detail": "A confirmed booking is required."}, status=status.HTTP_409_CONFLICT)

        if profile is not None and has_owner_data:
            return Response(
                {"detail": "Owner details are already shared for this property and cannot be changed by renters."},
                status=status.HTTP_409_CONFLICT,
            )
        if profile is None:
            existing_profile = (
                PoliceVerificationOwnerProfile.objects.select_for_update()
                .filter(property=property_obj)
                .first()
            )
            if existing_profile is not None and has_owner_data:
                return Response(
                    {"detail": "Owner details already exist for this property and cannot be changed by renters."},
                    status=status.HTTP_409_CONFLICT,
                )
            if existing_profile is None:
                owner_data_to_store = _owner_form_data_for_property(
                    property_obj.owner,
                    owner_data if has_owner_data else None,
                )
                try:
                    with transaction.atomic():
                        PoliceVerificationOwnerProfile.objects.create(
                            property=property_obj,
                            owner=property_obj.owner,
                            form_data=owner_data_to_store,
                            phone_number=_owner_phone(owner_data_to_store),
                        )
                except IntegrityError:
                    return Response(
                        {"detail": "Owner details were saved by another user. Refresh the form to continue."},
                        status=status.HTTP_409_CONFLICT,
                    )

        if verification is None:
            verification = PoliceVerification.objects.create(
                user=request.user,
                booking=booking,
                tenant_data=tenant_data,
                amount=settings.POLICE_VERIFICATION_BOOKED_FEE,
            )
        else:
            verification.tenant_data = tenant_data
            verification.save(update_fields=["tenant_data"])
        return _private_response(_serialize_booking_form(booking))


class PoliceVerificationOwnerProfilesAPIView(APIView):
    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def get(self, request):
        if request.user.role != "owner":
            return Response({"detail": "Only property owners can access this form."}, status=status.HTTP_403_FORBIDDEN)
        properties = Property.objects.filter(owner=request.user).select_related("location").order_by("id")
        profiles = {
            profile.property_id: profile
            for profile in PoliceVerificationOwnerProfile.objects.filter(
                property__in=properties,
                owner=request.user,
            )
        }
        return _private_response(
            [
                {
                    "property_id": property_obj.id,
                    "property_name": property_obj.house_name,
                    "house_number": property_obj.house_number or "",
                    "city": getattr(getattr(property_obj, "location", None), "city", ""),
                    "form_data": (
                        profiles[property_obj.id].form_data
                        if property_obj.id in profiles
                        else _owner_account_form_data(request.user)
                    ),
                    "exists": property_obj.id in profiles,
                    "profile_id": profiles[property_obj.id].id if property_obj.id in profiles else None,
                    "connected": property_obj.id in profiles,
                    "phone_number": profiles[property_obj.id].phone_number if property_obj.id in profiles else "",
                }
                for property_obj in properties
            ]
        )

    @transaction.atomic
    def put(self, request, property_id):
        if request.user.role != "owner":
            return Response({"detail": "Only property owners can edit this form."}, status=status.HTTP_403_FORBIDDEN)
        try:
            form_data = _validate_owner_form_data(
                request.data.get("form_data"),
                form_name="form_data",
            )
        except ValueError as error:
            return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
        property_obj = Property.objects.select_for_update().filter(
            pk=property_id,
            owner=request.user,
        ).first()
        if property_obj is None:
            return Response({"detail": "Property not found."}, status=status.HTTP_404_NOT_FOUND)
        profile, _ = PoliceVerificationOwnerProfile.objects.update_or_create(
            property=property_obj,
            defaults={
                "owner": request.user,
                "form_data": form_data,
                "phone_number": _owner_phone(form_data),
            },
        )
        return _private_response(
            {
                "id": profile.id,
                "property_id": property_obj.id,
                "property_name": property_obj.house_name,
                "form_data": profile.form_data,
                "phone_number": profile.phone_number,
                "exists": True,
                "connected": True,
            }
        )


class PoliceVerificationOwnerProfileSearchAPIView(APIView):
    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def get(self, request):
        if request.user.role != "owner":
            return Response({"detail": "Only property owners can search these forms."}, status=status.HTTP_403_FORBIDDEN)
        query = str(
            request.query_params.get("q", request.query_params.get("phone", ""))
        ).strip()
        phone = _normalized_phone(query)
        phone_search = bool(re.fullmatch(r"[0-9+() -]+", query)) and len(phone) >= 6
        text_search = len(query) >= 3
        if not phone_search and not text_search:
            return Response(
                {"detail": "Enter at least six phone digits, three name characters, or an email to search."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        search_filters = Q()
        if phone_search:
            search_filters |= Q(phone_number__icontains=phone)
        if text_search:
            search_filters |= (
                Q(form_data__first_name__icontains=query)
                | Q(form_data__middle_name__icontains=query)
                | Q(form_data__last_name__icontains=query)
                | Q(form_data__email__icontains=query)
                | Q(property__house_name__icontains=query)
                | Q(property__house_number__icontains=query)
            )
        profiles = PoliceVerificationOwnerProfile.objects.filter(
            owner=request.user,
        ).filter(
            search_filters,
        ).select_related("property").order_by("-updated_at", "-id")[:50]
        return _private_response([_serialize_owner_profile(profile) for profile in profiles])

class PoliceVerificationOwnerProfileDetailAPIView(APIView):
    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    @transaction.atomic
    def put(self, request, profile_id):
        if request.user.role != "owner":
            return Response({"detail": "Only property owners can edit these forms."}, status=status.HTTP_403_FORBIDDEN)
        try:
            form_data = _validate_owner_form_data(
                request.data.get("form_data"),
                form_name="form_data",
            )
        except ValueError as error:
            return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
        profile = PoliceVerificationOwnerProfile.objects.select_for_update().select_related(
            "property",
        ).filter(owner=request.user, pk=profile_id).first()
        if profile is None or (
            profile.property_id is not None
            and profile.property.owner_id != request.user.id
        ):
            return Response({"detail": "Owner form not found."}, status=status.HTTP_404_NOT_FOUND)
        if profile.property_id is None:
            return Response(
                {"detail": "Save unlinked drafts locally and connect them to a property to store them."},
                status=status.HTTP_409_CONFLICT,
            )
        phone = _owner_phone(form_data)
        profile.form_data = form_data
        profile.phone_number = phone
        try:
            with transaction.atomic():
                profile.save(update_fields=["form_data", "phone_number", "updated_at"])
        except IntegrityError:
            return Response(
                {"detail": "An owner form with this phone number could not be updated."},
                status=status.HTTP_409_CONFLICT,
            )
        return _private_response(_serialize_owner_profile(profile))

    @transaction.atomic
    def post(self, request, profile_id):
        if request.user.role != "owner":
            return Response({"detail": "Only property owners can link these forms."}, status=status.HTTP_403_FORBIDDEN)
        try:
            property_id = int(request.data.get("property_id"))
        except (TypeError, ValueError):
            return Response({"detail": "A valid property_id is required."}, status=status.HTTP_400_BAD_REQUEST)
        profile = PoliceVerificationOwnerProfile.objects.select_for_update().filter(
            owner=request.user,
            pk=profile_id,
        ).first()
        if profile is None:
            return Response({"detail": "Owner form not found."}, status=status.HTTP_404_NOT_FOUND)
        if profile.property_id is not None:
            return Response({"detail": "This form is already connected to a property."}, status=status.HTTP_409_CONFLICT)
        property_obj = Property.objects.select_for_update().filter(
            pk=property_id,
            owner=request.user,
        ).first()
        if property_obj is None:
            return Response({"detail": "Property not found."}, status=status.HTTP_404_NOT_FOUND)
        if PoliceVerificationOwnerProfile.objects.filter(property=property_obj).exists():
            return Response(
                {"detail": "This property already has owner verification details."},
                status=status.HTTP_409_CONFLICT,
            )
        try:
            form_data = _validate_owner_form_data(
                request.data["form_data"],
                form_name="form_data",
            ) if "form_data" in request.data else None
        except ValueError as error:
            return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
        if form_data is not None:
            profile.form_data = form_data
            profile.phone_number = _owner_phone(form_data)
        profile.property = property_obj
        try:
            with transaction.atomic():
                update_fields = ["property", "updated_at"]
                if form_data is not None:
                    update_fields.extend(["form_data", "phone_number"])
                profile.save(update_fields=update_fields)
        except IntegrityError:
            return Response(
                {"detail": "This property already has owner verification details."},
                status=status.HTTP_409_CONFLICT,
            )
        return _private_response(_serialize_owner_profile(profile))


class PoliceVerificationApplicationAPIView(APIView):
    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    @transaction.atomic
    def post(self, request):
        if request.user.role != "user":
            return Response({"detail": "Only renters can apply for police verification."}, status=status.HTTP_403_FORBIDDEN)
        verification_id = request.data.get("verification_id")
        if verification_id not in (None, "") and request.data.get("booking_id"):
            return Response(
                {"detail": "Choose either a booking application or a standalone application."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        booking = None
        if verification_id not in (None, ""):
            try:
                verification_id = int(verification_id)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "A valid verification_id is required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            verification = PoliceVerification.objects.select_for_update().filter(
                pk=verification_id,
                user=request.user,
                booking__isnull=True,
            ).first()
            if verification is None:
                return Response(
                    {"detail": "Standalone police verification not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            if Booking.objects.filter(user=request.user, status="confirmed").exists():
                return Response(
                    {"detail": "Choose your confirmed booking to apply at the renter rate."},
                    status=status.HTTP_409_CONFLICT,
                )
            owner_data = verification.owner_data
            fee = settings.POLICE_VERIFICATION_STANDALONE_FEE
        else:
            try:
                booking_id = int(request.data.get("booking_id"))
            except (TypeError, ValueError):
                return Response({"detail": "A valid booking_id is required."}, status=status.HTTP_400_BAD_REQUEST)
            booking = _booking_for_user(request, booking_id, lock=True)
            if booking is None or booking.status != "confirmed":
                return Response(
                    {"detail": "Only your confirmed bookings can be used for police verification."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            owner_profile = _current_owner_profile(booking.room.property)
            if owner_profile is None:
                return Response(
                    {"detail": "Complete the shared owner section before applying."},
                    status=status.HTTP_409_CONFLICT,
                )
            verification = (
                PoliceVerification.objects.select_for_update()
                .filter(booking=booking, user=request.user)
                .order_by("-created_at", "-id")
                .first()
            )
            if verification is None:
                return Response(
                    {"detail": "Save your renter form before applying."},
                    status=status.HTTP_409_CONFLICT,
                )
            owner_data = owner_profile.form_data
            fee = settings.POLICE_VERIFICATION_BOOKED_FEE
        if fee <= 0:
            return Response(
                {"detail": "Police verification payments are not configured."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        try:
            owner_data = _validate_owner_form_data(owner_data)
            tenant_data = _validate_tenant_form_data(verification.tenant_data)
        except ValueError as error:
            return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
        missing_fields = police_verification_missing_fields(
            owner_data,
            tenant_data,
        )
        if not verification.address_document_key:
            missing_fields.append("tenant.address_document_file")
        if missing_fields:
            return Response(
                {
                    "detail": "Complete all required fields before applying.",
                    "missing_fields": missing_fields,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if verification.status == "paid":
            return Response(
                {
                    "id": verification.id,
                    "booking_id": booking.id if booking else None,
                    "standalone": booking is None,
                    "status": verification.status,
                    "amount": str(verification.amount),
                }
            )
        verification.amount = fee
        verification.save(update_fields=["amount"])
        return Response(
            {
                "id": verification.id,
                "booking_id": booking.id if booking else None,
                "standalone": booking is None,
                "status": verification.status,
                "amount": str(verification.amount),
            },
            status=status.HTTP_201_CREATED,
        )


class AdminPoliceVerificationAPIView(APIView):
    permission_classes = [IsAuthenticated, IsApplicationAdmin]

    def get(self, request):
        query = str(request.query_params.get("q", "")).strip()
        verifications = PoliceVerification.objects.select_related(
            "user",
            "booking__room__property__owner",
        )
        if query:
            filters = (
                Q(user__name__icontains=query)
                | Q(user__email__icontains=query)
                | Q(owner_data__mobile__icontains=query)
                | Q(booking__room__property__house_name__icontains=query)
                | Q(booking__room__property__house_number__icontains=query)
                | Q(booking__room__property__owner__name__icontains=query)
                | Q(booking__room__property__owner__email__icontains=query)
            )
            normalized_phone = _normalized_phone(query)
            if normalized_phone:
                filters |= Q(
                    booking__room__property__police_verification_owner_profile__phone_number__icontains=normalized_phone,
                )
            if query.isdigit():
                filters |= (
                    Q(pk=int(query))
                    | Q(booking_id=int(query))
                    | Q(user_id=int(query))
                    | Q(booking__room__property_id=int(query))
                )
            verifications = verifications.filter(filters)
        verifications = verifications.order_by("-created_at", "-id")
        records = list(verifications[:100])
        profiles = {
            profile.property_id: profile
            for profile in PoliceVerificationOwnerProfile.objects.filter(
                property_id__in=[
                    verification.booking.room.property_id
                    for verification in records
                    if verification.booking_id is not None
                ],
            )
        }
        results = []
        for verification in records:
            booking = verification.booking
            property_obj = booking.room.property if booking else None
            profile = profiles.get(property_obj.id) if property_obj else None
            owner_data = (
                profile.form_data
                if profile and profile.owner_id == property_obj.owner_id
                else verification.owner_data
                if booking is None
                else {}
            )
            if booking:
                owner_name = property_obj.owner.name or property_obj.owner.email
                room_name = booking.room.room_name or f"Room {booking.room.room_number}"
            else:
                owner_name = " ".join(
                    value
                    for value in (
                        owner_data.get("first_name", ""),
                        owner_data.get("middle_name", ""),
                        owner_data.get("last_name", ""),
                    )
                    if value
                ) or owner_data.get("email", "")
                room_name = None
            results.append(
                {
                    "id": verification.id,
                    "user_id": verification.user_id,
                    "user_name": verification.user.name or verification.user.email,
                    "user_email": verification.user.email,
                    "booking_id": verification.booking_id,
                    "property_id": property_obj.id if property_obj else None,
                    "property_name": property_obj.house_name if property_obj else None,
                    "room_name": room_name,
                    "owner_name": owner_name,
                    "status": verification.status,
                    "amount": str(verification.amount),
                    "paid_at": verification.paid_at,
                    "tenant_data": verification.tenant_data,
                    "owner_data": owner_data,
                }
            )
        return Response(
            {
                "results": results,
                "has_more": verifications.count() > len(records),
            }
        )

    @transaction.atomic
    def patch(self, request, verification_id):
        verification = (
            PoliceVerification.objects.select_for_update()
            .select_related("booking__room__property__owner")
            .filter(pk=verification_id)
            .first()
        )
        if verification is None:
            return Response({"detail": "Police verification not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            tenant_data = (
                _validate_tenant_form_data(request.data["tenant_data"])
                if "tenant_data" in request.data
                else None
            )
            owner_data = (
                _validate_owner_form_data(
                    request.data["owner_data"],
                    form_name="owner_data",
                )
                if "owner_data" in request.data
                else None
            )
        except ValueError as error:
            return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
        if tenant_data is None and owner_data is None:
            return Response({"detail": "Provide tenant_data, owner_data, or both."}, status=status.HTTP_400_BAD_REQUEST)
        changes = {}
        if tenant_data is not None:
            verification.tenant_data = tenant_data
            verification.save(update_fields=["tenant_data"])
            changes["tenant_data_fields"] = sorted(tenant_data)
        if owner_data is not None:
            if verification.booking_id is None:
                verification.owner_data = owner_data
                verification.save(update_fields=["owner_data"])
                changes["owner_data_fields"] = sorted(verification.owner_data)
            else:
                profile, _ = PoliceVerificationOwnerProfile.objects.update_or_create(
                    property=verification.booking.room.property,
                    defaults={
                        "owner": verification.booking.room.property.owner,
                        "form_data": owner_data,
                        "phone_number": _owner_phone(owner_data),
                    },
                )
                changes["owner_data_fields"] = sorted(profile.form_data)
        record_admin_action(
            actor=request.user,
            action="police_verification_form_updated",
            target_type="police_verification",
            target_id=verification.id,
            changes=changes,
        )
        return Response({"id": verification.id, "updated": sorted(changes)})
