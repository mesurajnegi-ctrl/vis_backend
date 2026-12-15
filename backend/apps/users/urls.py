from django.urls import path
from .views.admin_views import (
    AdminDashboardView,
    AdminImagePlansView,
    AdminKYCDocumentDeleteView,
    AdminKYCDocumentView,
    AdminKYCManagementView,
    AdminOwnerOnboardingAPIView,
    AdminUsersView,
    AdminUserStatusAPIView,
)
from .views.auth_views import (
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
from .views.kyc_views import KYCUploadProxyView, KYCUploadURLView
from .views.owner_views import KYCSubmitView, OwnerOnboardingStatusView
from .views.user_views import (
    ContactOtpRequestView,
    ContactOtpVerifyView,
    UserKYCSubmitView,
    UserProfileView,
)
from apps.properties.views.admin_management_views import (
    AdminPropertyManagementAPIView,
    AdminRoomManagementAPIView,
)
from apps.bookings.views.admin_management_views import AdminBookingManagementAPIView
from apps.common.views import DashboardCacheRevisionAPIView
from .views.admin_audit_views import AdminAuditLogAPIView

urlpatterns = [
    path("register/", RegisterView.as_view(), name="register"),
    path("register/verify/", RegisterOtpVerifyView.as_view(), name="register-verify"),
    path("login/", LoginView.as_view(), name="login"),
    path("csrf/", csrf_cookie_view, name="csrf-cookie"),
    path("token/refresh/", SafeTokenRefreshView.as_view(), name="token_refresh"),
    path("token/logout/", LogoutView.as_view(), name="token_logout"),
    path("kyc/upload-url/", KYCUploadURLView.as_view(), name="kyc-upload-url"),
    path("kyc/upload/", KYCUploadProxyView.as_view(), name="kyc-upload-proxy"),
    path("forgot-password/", ForgotPasswordView.as_view(), name="forgot-password"),
    path("reset-password/", ResetPasswordView.as_view(), name="reset-password"),
    path("me/", UserProfileView.as_view(), name="profile"),
    path("me/contact/otp/", ContactOtpRequestView.as_view(), name="contact-otp"),
    path("me/contact/verify/", ContactOtpVerifyView.as_view(), name="contact-verify"),
    path("kyc/", KYCSubmitView.as_view(), name="owner-kyc"),
    path("kyc/user/", UserKYCSubmitView.as_view(), name="user-kyc"),
    path("owner/onboarding/status/", OwnerOnboardingStatusView.as_view(), name="owner-onboarding-status"),
    path("cache-revision/", DashboardCacheRevisionAPIView.as_view(), name="dashboard-cache-revision"),
    path("admin-dashboard/", AdminDashboardView.as_view(), name="admin-dashboard"),
    path(
        "admin/users/",
        AdminUsersView.as_view(http_method_names=["get", "head", "options"]),
        name="admin-users",
    ),
    path(
        "admin/users/<int:user_id>/",
        AdminUsersView.as_view(http_method_names=["get", "head", "patch", "options"]),
        name="admin-user",
    ),
    path("admin/users/<int:user_id>/status/", AdminUserStatusAPIView.as_view(), name="admin-user-status"),
    path("admin/owners/<int:owner_id>/onboarding/", AdminOwnerOnboardingAPIView.as_view(), name="admin-owner-onboarding"),
    path("admin/audit-log/", AdminAuditLogAPIView.as_view(), name="admin-audit-log"),
    path(
        "admin/properties/",
        AdminPropertyManagementAPIView.as_view(http_method_names=["get", "head", "options"]),
        name="admin-properties",
    ),
    path(
        "admin/properties/<int:property_id>/",
        AdminPropertyManagementAPIView.as_view(http_method_names=["get", "head", "options"]),
        name="admin-property",
    ),
    path(
        "admin/properties/<int:property_id>/status/",
        AdminPropertyManagementAPIView.as_view(http_method_names=["patch", "options"]),
        name="admin-property-status",
    ),
    path(
        "admin/rooms/",
        AdminRoomManagementAPIView.as_view(http_method_names=["get", "head", "options"]),
        name="admin-rooms",
    ),
    path(
        "admin/rooms/<int:room_id>/status/",
        AdminRoomManagementAPIView.as_view(http_method_names=["patch", "options"]),
        name="admin-room-status",
    ),
    path(
        "admin/bookings/",
        AdminBookingManagementAPIView.as_view(http_method_names=["get", "head", "options"]),
        name="admin-bookings",
    ),
    path(
        "admin/bookings/<int:booking_id>/",
        AdminBookingManagementAPIView.as_view(http_method_names=["get", "head", "options"]),
        name="admin-booking",
    ),
    path(
        "admin/bookings/<int:booking_id>/status/",
        AdminBookingManagementAPIView.as_view(http_method_names=["patch", "options"]),
        name="admin-booking-status",
    ),
    path(
        "admin/kyc/",
        AdminKYCManagementView.as_view(http_method_names=["get", "head", "options"]),
        name="admin-kyc",
    ),
    path(
        "admin/kyc/<int:user_id>/",
        AdminKYCManagementView.as_view(http_method_names=["get", "head", "patch", "options"]),
        name="admin-kyc-user",
    ),
    path("admin/kyc/<str:kyc_type>/<int:user_id>/<str:field>/", AdminKYCDocumentView.as_view(), name="admin-kyc-document"),
    path("admin/kyc/<str:kyc_type>/<int:user_id>/<str:field>/delete/", AdminKYCDocumentDeleteView.as_view(), name="admin-kyc-document-delete"),
    path(
        "admin/image-plans/",
        AdminImagePlansView.as_view(http_method_names=["get", "head", "options"]),
        name="admin-image-plans",
    ),
    path(
        "admin/image-plans/<int:plan_id>/",
        AdminImagePlansView.as_view(http_method_names=["get", "head", "patch", "options"]),
        name="admin-image-plan",
    ),
    path("upload-url/", UploadUrlView.as_view(), name="upload-url"),
] 