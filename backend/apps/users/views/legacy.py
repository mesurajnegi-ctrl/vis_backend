"""Compatibility exports for imports from the former consolidated views file."""

from .admin_views import (
    AdminDashboardView,
    AdminImagePlansView,
    AdminKYCDocumentDeleteView,
    AdminKYCDocumentView,
    AdminKYCManagementView,
    AdminUsersView,
)
from .auth_views import (
    ForgotPasswordView,
    LoginView,
    LogoutView,
    RegisterView,
    RegisterOtpVerifyView,
    ResetPasswordView,
    SafeTokenRefreshView,
    UploadUrlView,
    csrf_cookie_view,
)
from .kyc_views import KYCUploadProxyView, KYCUploadURLView
from .owner_views import KYCSubmitView, OwnerOnboardingStatusView
from .user_views import MyBookingsView, UserKYCSubmitView, UserProfileView

__all__ = [
    "AdminDashboardView",
    "AdminImagePlansView",
    "AdminKYCDocumentDeleteView",
    "AdminKYCDocumentView",
    "AdminKYCManagementView",
    "AdminUsersView",
    "ForgotPasswordView",
    "KYCSubmitView",
    "KYCUploadProxyView",
    "KYCUploadURLView",
    "LoginView",
    "LogoutView",
    "MyBookingsView",
    "OwnerOnboardingStatusView",
    "RegisterView",
    "RegisterOtpVerifyView",
    "ResetPasswordView",
    "SafeTokenRefreshView",
    "UploadUrlView",
    "UserKYCSubmitView",
    "UserProfileView",
    "csrf_cookie_view",
]
