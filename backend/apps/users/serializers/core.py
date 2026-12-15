"""Compatibility exports for legacy serializer imports."""

from .admin_serializers import AdminKYCSerializer, AdminUserKYCSerializer
from .auth_serializers import (
    ForgotPasswordSerializer,
    LoginSerializer,
    RegisterSerializer,
    ResetPasswordSerializer,
)
from .owner_serializers import KYCSerializer
from .user_serializers import UserKYCSerializer, UserProfileSerializer

__all__ = [
    "AdminKYCSerializer",
    "AdminUserKYCSerializer",
    "ForgotPasswordSerializer",
    "KYCSerializer",
    "LoginSerializer",
    "RegisterSerializer",
    "ResetPasswordSerializer",
    "UserKYCSerializer",
    "UserProfileSerializer",
]
