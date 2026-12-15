"""Authenticated user profile, KYC, and booking endpoints."""

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.permissions import RentPaymentRestrictionPermission
from apps.properties.models import Property, PropertyContact
from apps.users.models import User, UserKYC
from apps.users.otp import OtpError, issue_otp_challenge, verify_otp_challenge
from apps.users.serializers import (
    ContactOtpRequestSerializer,
    ContactOtpVerifySerializer,
    UserProfileSerializer,
)
from apps.users.userkyc import (
    delete_user_kyc,
    validate_kyc_object,
)


def _sync_owner_property_contacts(user: User) -> None:
    contact = {
        "owner_name": (user.name or "").strip(),
        "phone": user.phone,
        "email": (user.email or "").strip(),
    }
    property_ids = Property.objects.filter(owner=user).values_list("id", flat=True)
    for property_id in property_ids:
        PropertyContact.objects.update_or_create(
            property_id=property_id,
            defaults=contact,
        )


class UserProfileView(APIView):
    """Read and update the authenticated user's account profile."""

    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def get(self, request):
        serializer = UserProfileSerializer(request.user)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def patch(self, request):
        if "name" in request.data:
            new_name = str(request.data.get("name") or "").strip()
            old_name = (request.user.name or "").strip()
            if new_name != old_name:
                last_change = request.user.name_changed_at
                if last_change:
                    available_at = last_change + timedelta(days=60)
                    if timezone.now() < available_at:
                        return Response(
                            {
                                "detail": "You can change your name again after 60 days.",
                                "name_change_available_at": available_at.isoformat(),
                            },
                            status=status.HTTP_429_TOO_MANY_REQUESTS,
                        )
        serializer = UserProfileSerializer(
            request.user,
            data=request.data,
            partial=True,
        )
        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )
        with transaction.atomic():
            user = User.objects.select_for_update().get(pk=request.user.pk)
            name_changed = "name" in serializer.validated_data and serializer.validated_data["name"] != (user.name or "").strip()
            if name_changed:
                last_change = user.name_changed_at
                if last_change:
                    available_at = last_change + timedelta(days=60)
                    if timezone.now() < available_at:
                        return Response(
                            {
                                "detail": "You can change your name again after 60 days.",
                                "name_change_available_at": available_at.isoformat(),
                            },
                            status=status.HTTP_429_TOO_MANY_REQUESTS,
                        )
                user.name = serializer.validated_data["name"]
                user.name_changed_at = timezone.now()
                user.save(update_fields=["name", "name_changed_at"])
                request.user.name = user.name
                request.user.name_changed_at = user.name_changed_at
            _sync_owner_property_contacts(user)
        return Response(
            UserProfileSerializer(user).data,
            status=status.HTTP_200_OK,
        )


class ContactOtpRequestView(APIView):
    """Email a verification code to the user's registered email address."""

    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def post(self, request):
        serializer = ContactOtpRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )

        email = serializer.validated_data["email"]
        phone = serializer.validated_data["phone"]
        current_email = request.user.email.strip().lower()
        current_phone = request.user.phone
        if email == current_email and phone == request.user.phone:
            return Response(
                {"detail": "No contact details have changed."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if User.objects.filter(email__iexact=email).exclude(pk=request.user.pk).exists():
            return Response(
                {"email": ["This email address is already in use."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if User.objects.filter(phone=phone).exclude(pk=request.user.pk).exists():
            return Response(
                {"phone": ["This phone number is already in use."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            challenge_id = issue_otp_challenge(
                purpose="contact_change",
                owner=f"user:{request.user.pk}",
                context={
                    "user_id": request.user.pk,
                    "registered_email": current_email,
                    "registered_phone": current_phone,
                    "email": email,
                    "phone": phone,
                },
                destinations={"registered_email": current_email},
            )
        except OtpError as error:
            return Response(
                {"detail": error.detail},
                status=error.status_code,
            )

        return Response(
            {
                "challenge_id": challenge_id,
                "expires_in": 600,
            },
            status=status.HTTP_200_OK,
        )


class ContactOtpVerifyView(APIView):
    """Atomically update verified profile contacts and owner property contacts."""

    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def post(self, request):
        serializer = ContactOtpVerifySerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )

        data = serializer.validated_data
        current_email = request.user.email.strip().lower()
        current_phone = request.user.phone
        email = data["email"]
        phone = data["phone"]
        try:
            verify_otp_challenge(
                challenge_id=data["challenge_id"],
                purpose="contact_change",
                owner=f"user:{request.user.pk}",
                context={
                    "user_id": request.user.pk,
                    "registered_email": current_email,
                    "registered_phone": current_phone,
                    "email": email,
                    "phone": phone,
                },
                codes={"registered_email": data["registered_email_otp"]},
            )
        except OtpError as error:
            return Response(
                {"detail": error.detail},
                status=error.status_code,
            )

        try:
            with transaction.atomic():
                user = User.objects.select_for_update().get(pk=request.user.pk)
                if (
                    user.email.strip().lower() != current_email
                    or user.phone != current_phone
                ):
                    return Response(
                        {"detail": "Your contact details changed. Request new codes."},
                        status=status.HTTP_409_CONFLICT,
                    )
                if User.objects.filter(email__iexact=email).exclude(pk=user.pk).exists():
                    return Response(
                        {"email": ["This email address is already in use."]},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if User.objects.filter(phone=phone).exclude(pk=user.pk).exists():
                    return Response(
                        {"phone": ["This phone number is already in use."]},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                user.email = email
                user.phone = phone
                name_changed = "name" in data and data["name"] != (user.name or "").strip()
                if name_changed:
                    last_change = user.name_changed_at
                    if last_change:
                        available_at = last_change + timedelta(days=60)
                        if timezone.now() < available_at:
                            return Response(
                                {
                                    "detail": "You can change your name again after 60 days.",
                                    "name_change_available_at": available_at.isoformat(),
                                },
                                status=status.HTTP_429_TOO_MANY_REQUESTS,
                            )
                    user.name = data["name"].strip()
                    user.name_changed_at = timezone.now()
                user.save(update_fields=["email", "phone", "name", "name_changed_at"])
                _sync_owner_property_contacts(user)
        except (IntegrityError, ValidationError) as error:
            return Response(
                {"detail": str(error)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            UserProfileSerializer(user).data,
            status=status.HTTP_200_OK,
        )


class UserKYCSubmitView(APIView):
    """Save the authenticated renter's submitted KYC object references."""

    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def post(self, request):
        user = request.user
        existing_kyc = UserKYC.objects.filter(user=user).first()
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

        user_kyc, _ = UserKYC.objects.get_or_create(user=user)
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
                    "user",
                    field,
                    str(request.data.get(f"{field}_content_type", "")),
                )
                previous_key = getattr(user_kyc, field)
                if previous_key and previous_key != normalized_key:
                    delete_user_kyc(previous_key)
                setattr(user_kyc, field, normalized_key)
            except Exception as error:
                return Response(
                    {"error": str(error)},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        user_kyc.status = "pending"
        user_kyc.save(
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


class MyBookingsView(APIView):
    """List bookings for the currently authenticated user."""

    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]

    def get(self, request):
        from apps.bookings.serializers import BookingSerializer

        bookings = request.user.bookings.select_related(
            "room",
            "room__property",
        ).all()
        return Response(
            BookingSerializer(bookings, many=True).data,
            status=status.HTTP_200_OK,
        )


__all__ = [
    "ContactOtpRequestView",
    "ContactOtpVerifyView",
    "MyBookingsView",
    "UserKYCSubmitView",
    "UserProfileView",
]
