"""Registration, login, password-reset, and token lifecycle endpoints."""

import logging
import smtplib

from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import DatabaseError
from django.middleware.csrf import get_token
from django.utils.decorators import method_decorator
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenRefreshView

from apps.common.permissions import RentPaymentRestrictionPermission
from apps.properties.services.r2_upload import R2_Uploader
from apps.users.models import User
from apps.users.serializers import (
    ForgotPasswordSerializer,
    LoginSerializer,
    RegisterSerializer,
    RegisterOtpVerifySerializer,
    ResetPasswordSerializer,
)
from apps.users.otp import OtpError, issue_otp_challenge, verify_otp_challenge

logger = logging.getLogger(__name__)


def _set_refresh_cookie(response, token):
    """Store the refresh token using the configured secure cookie settings."""
    lifetime = settings.SIMPLE_JWT["REFRESH_TOKEN_LIFETIME"]
    response.set_cookie(
        key=settings.JWT_REFRESH_COOKIE_NAME,
        value=token,
        max_age=int(lifetime.total_seconds()),
        path=settings.JWT_REFRESH_COOKIE_PATH,
        secure=settings.JWT_REFRESH_COOKIE_SECURE,
        httponly=True,
        samesite=settings.JWT_REFRESH_COOKIE_SAMESITE,
    )


def _clear_refresh_cookie(response):
    """Expire the refresh cookie on logout and invalid refresh tokens."""
    response.set_cookie(
        key=settings.JWT_REFRESH_COOKIE_NAME,
        value="",
        max_age=0,
        path=settings.JWT_REFRESH_COOKIE_PATH,
        secure=settings.JWT_REFRESH_COOKIE_SECURE,
        httponly=True,
        samesite=settings.JWT_REFRESH_COOKIE_SAMESITE,
    )


@ensure_csrf_cookie
@api_view(["GET"])
@permission_classes([AllowAny])
def csrf_cookie_view(request):
    """Issue a CSRF cookie and return the matching request token."""
    return Response(
        {"csrfToken": get_token(request)},
        status=status.HTTP_200_OK,
    )


@method_decorator(csrf_protect, name="dispatch")
class SafeTokenRefreshView(TokenRefreshView):
    """Refresh access tokens from the HttpOnly cookie, never request JSON."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        refresh_token = request.COOKIES.get(settings.JWT_REFRESH_COOKIE_NAME)
        if not refresh_token:
            return Response(
                {"detail": "Refresh cookie is missing."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        try:
            refresh = RefreshToken(refresh_token)
        except TokenError:
            response = Response(
                {
                    "detail": (
                        "Refresh token is no longer valid. Please log in again."
                    )
                },
                status=status.HTTP_401_UNAUTHORIZED,
            )
            _clear_refresh_cookie(response)
            return response

        user_id_claim = settings.SIMPLE_JWT.get("USER_ID_CLAIM", "user_id")
        user = User.objects.filter(pk=refresh.get(user_id_claim)).only("is_active").first()
        if not user:
            response = Response(
                {"detail": "Refresh token is no longer valid. Please log in again."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
            _clear_refresh_cookie(response)
            return response
        if not user.is_active:
            response = Response(
                {
                    "code": "account_suspended",
                    "detail": (
                        "Your account has been suspended by an administrator. "
                        "Please contact Rooista support for assistance."
                    ),
                    "contact_email": "rooistateam@gmail.com",
                },
                status=status.HTTP_403_FORBIDDEN,
            )
            _clear_refresh_cookie(response)
            return response

        serializer = self.get_serializer(data={"refresh": refresh_token})
        if not serializer.is_valid():
            response = Response(
                {
                    "detail": (
                        "Refresh token is no longer valid. Please log in again."
                    )
                },
                status=status.HTTP_401_UNAUTHORIZED,
            )
            _clear_refresh_cookie(response)
            return response

        token_data = serializer.validated_data
        response = Response(
            {"access": token_data["access"]},
            status=status.HTTP_200_OK,
        )
        rotated_refresh = token_data.get("refresh")
        if rotated_refresh:
            _set_refresh_cookie(response, rotated_refresh)
        return response


@method_decorator(csrf_protect, name="dispatch")
class LogoutView(APIView):
    """Blacklist a presented refresh token and clear the refresh cookie."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        refresh_token = request.COOKIES.get(settings.JWT_REFRESH_COOKIE_NAME)
        if refresh_token:
            try:
                RefreshToken(refresh_token).blacklist()
            except TokenError:
                # Invalid or already-expired tokens are still logged out locally.
                pass

        response = Response(status=status.HTTP_204_NO_CONTENT)
        _clear_refresh_cookie(response)
        return response


class RegisterView(APIView):
    """Send an email verification code before creating a new account."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )
        email = serializer.validated_data["email"]
        if User.objects.filter(email__iexact=email).exists():
            return Response(
                {"email": ["This email address is already in use."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if User.objects.filter(phone=serializer.validated_data["phone"]).exists():
            return Response(
                {"phone": ["This phone number is already in use."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            challenge_id = issue_otp_challenge(
                purpose="registration",
                owner=email,
                context={
                    "email": email,
                    "phone": serializer.validated_data["phone"],
                },
                destinations={"registration_email": email},
            )
        except OtpError as error:
            return Response(
                {"detail": error.detail},
                status=error.status_code,
            )

        return Response(
            {
                "message": "The verification email was accepted for delivery.",
                "challenge_id": challenge_id,
                "expires_in": 600,
            },
            status=status.HTTP_200_OK,
        )


class RegisterOtpVerifyView(APIView):
    """Create an account only after its registration email code is verified."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        otp_serializer = RegisterOtpVerifySerializer(data=request.data)
        if not otp_serializer.is_valid():
            return Response(
                otp_serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )

        data = otp_serializer.validated_data
        registration_data = {
            key: data[key]
            for key in ("name", "email", "phone", "password")
        }
        serializer = RegisterSerializer(data=registration_data)
        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )
        email = serializer.validated_data["email"]
        phone = serializer.validated_data["phone"]
        if User.objects.filter(email__iexact=email).exists():
            return Response(
                {"email": ["This email address is already in use."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if User.objects.filter(phone=phone).exists():
            return Response(
                {"phone": ["This phone number is already in use."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            verify_otp_challenge(
                challenge_id=data["challenge_id"],
                purpose="registration",
                owner=email,
                context={
                    "email": email,
                    "phone": phone,
                },
                codes={"registration_email": data["otp"]},
            )
        except OtpError as error:
            return Response(
                {"detail": error.detail},
                status=error.status_code,
            )

        try:
            user = serializer.save()
        except (DatabaseError, ValidationError, ValueError) as error:
            logger.exception("User registration failed after email verification")
            return Response(
                {"detail": str(error)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        frontend_url = settings.FRONTEND_URL.rstrip("/")
        try:
            send_mail(
                "Welcome to Rooista",
                (
                    f"Hello {user.email},\n\n"
                    "Welcome to Rooista! Your account has been created.\n\n"
                    f"Login here: {frontend_url}/login\n\n"
                    "Best regards,\nRooista Team"
                ),
                settings.DEFAULT_FROM_EMAIL,
                [user.email],
                fail_silently=False,
            )
        except (OSError, smtplib.SMTPException, ValueError) as error:
            logger.error(
                "Welcome email could not be sent for user id %s (%s)",
                user.pk,
                type(error).__name__,
            )

        return Response(
            {
                "message": "User registered successfully",
                "user": {
                    "id": user.id,
                    "name": user.name,
                    "email": user.email,
                    "phone": user.phone,
                    "role": user.role,
                },
            },
            status=status.HTTP_201_CREATED,
        )


class LoginView(APIView):
    """Authenticate with email or phone and issue access/refresh tokens."""

    authentication_classes = []
    permission_classes = [AllowAny]

    @method_decorator(csrf_protect)
    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        if not serializer.is_valid():
            suspended_errors = serializer.errors.get("non_field_errors", [])
            if any(
                getattr(error, "code", None) == "account_suspended"
                for error in suspended_errors
            ):
                return Response(
                    {
                        "code": "account_suspended",
                        "detail": (
                            "Your account has been suspended by an administrator. "
                            "Please contact Rooista support for assistance."
                        ),
                        "contact_email": "rooistateam@gmail.com",
                    },
                    status=status.HTTP_403_FORBIDDEN,
                )
            return Response(
                {"detail": serializer.errors},
                status=status.HTTP_400_BAD_REQUEST,
            )
        user = serializer.validated_data.get("user")
        if not user:
            return Response(
                {"detail": "Invalid credentials"},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        refresh = RefreshToken.for_user(user)
        kyc = getattr(user, "owner_kyc", None) if user.role == "owner" else getattr(user, "user_kyc", None)
        response = Response(
            {
                "access": str(refresh.access_token),
                "user": {
                    "id": user.id,
                    "email": user.email,
                    "phone": user.phone,
                    "name": user.name,
                    "role": user.role,
                    "kyc": {"status": kyc.status} if kyc else None,
                },
            },
            status=status.HTTP_200_OK,
        )
        _set_refresh_cookie(response, str(refresh))
        return response


class ForgotPasswordView(APIView):
    """Send password-reset links without disclosing whether an account exists."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = ForgotPasswordSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )
        if settings.EMAIL_BACKEND.endswith(".console.EmailBackend"):
            return Response(
                {
                    "detail": (
                        "Password reset email is not configured on this server. "
                        "Please contact support."
                    )
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        email = serializer.validated_data["email"].strip().lower()
        try:
            user = User.objects.get(email__iexact=email)
        except User.DoesNotExist:
            user = None
        if user:
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            token = default_token_generator.make_token(user)
            frontend_url = settings.FRONTEND_URL.rstrip("/")
            reset_link = f"{frontend_url}/reset-password/{uid}/{token}"
            message = (
                f"Hello {user.email},\n\n"
                "We received a request to reset your password.\n\n"
                f"Use this link to create a new password:\n{reset_link}\n\n"
                "If you did not request this change, you can ignore this email."
            )
            try:
                sent_count = send_mail(
                    "Reset Your Password",
                    message,
                    settings.DEFAULT_FROM_EMAIL,
                    [email],
                    fail_silently=False,
                )
            except Exception as error:
                logger.error(
                    "Unable to send password reset email for user id %s (%s)",
                    user.pk,
                    type(error).__name__,
                )
                return Response(
                    {
                        "detail": (
                            "We couldn't send your reset email right now. "
                            "Please try again later."
                        )
                    },
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            if sent_count != 1:
                logger.error(
                    "Password reset email was not accepted for user id %s",
                    user.pk,
                )
                return Response(
                    {
                        "detail": (
                            "We couldn't send your reset email right now. "
                            "Please try again later."
                        )
                    },
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
        return Response(
            {"message": "If the email exists, a reset link has been sent."},
            status=status.HTTP_200_OK,
        )


class ResetPasswordView(APIView):
    """Validate a time-limited token and replace the account password."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = ResetPasswordSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )
        uid = serializer.validated_data["uid"]
        token = serializer.validated_data["token"]
        password = serializer.validated_data["password"]
        try:
            user_id = urlsafe_base64_decode(uid).decode()
            user = User.objects.get(pk=user_id)
        except (ValueError, UnicodeDecodeError, User.DoesNotExist):
            return Response(
                {"error": "Invalid reset link"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not default_token_generator.check_token(user, token):
            return Response(
                {"error": "Token expired or invalid"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        user.set_password(password)
        user.save(update_fields=["password"])
        return Response(
            {"message": "Password reset successful"},
            status=status.HTTP_200_OK,
        )


class UploadUrlView(APIView):
    """Generate a pre-signed object-storage upload URL for image content."""

    permission_classes = [IsAuthenticated, RentPaymentRestrictionPermission]
    ALLOWED_IMAGE_TYPES = frozenset(R2_Uploader.ROOM_IMAGE_EXTENSIONS)

    def post(self, request):
        file_name = request.data.get("file_name")
        file_type = request.data.get("file_type")
        if not file_name and not file_type:
            return Response(
                {"error": "file_name and file_type are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not file_type:
            return Response(
                {"error": "file_type is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not file_name:
            return Response(
                {"error": "file_name is required"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if (
            not isinstance(file_name, str)
            or not file_name.strip()
            or len(file_name) > 255
        ):
            return Response(
                {"error": "file_name must be a non-empty string of at most 255 characters."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not isinstance(file_type, str):
            return Response(
                {"error": "file_type must be a supported raster image MIME type."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        file_type = file_type.strip().lower()
        if file_type not in self.ALLOWED_IMAGE_TYPES:
            return Response(
                {"error": "Only JPEG, PNG, GIF, and WebP image uploads are allowed."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            upload_url, public_url = R2_Uploader.generate_presigned_url(
                file_name,
                file_type,
            )
        except Exception:
            logger.exception("Failed to generate image upload URL")
            return Response(
                {"error": "Failed to generate upload URL. Please try again."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response(
            {
                "upload_url": upload_url,
                "public_url": public_url,
                "file_type": file_type,
            },
            status=status.HTTP_200_OK,
        )


__all__ = [
    "ForgotPasswordView",
    "LoginView",
    "LogoutView",
    "RegisterView",
    "RegisterOtpVerifyView",
    "ResetPasswordView",
    "SafeTokenRefreshView",
    "UploadUrlView",
    "csrf_cookie_view",
]
