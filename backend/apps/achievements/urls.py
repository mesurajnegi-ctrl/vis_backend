from django.urls import path

from .views import (
    AdminLeaderboardControlAPIView,
    AchievementLeaderboardAPIView,
    AchievementSummaryAPIView,
    AdminAchievementPointsRecalculationAPIView,
    LeaderboardControlAPIView,
    PoliceVerificationApplicationAPIView,
    RevealBookingRewardAPIView,
)
from .police_verification_views import (
    AdminPoliceVerificationAPIView,
    PoliceVerificationFormsAPIView,
    PoliceVerificationOwnerProfileDetailAPIView,
    PoliceVerificationOwnerProfileSearchAPIView,
    PoliceVerificationOwnerProfilesAPIView,
)
from .police_verification_documents import PoliceVerificationDocumentAPIView
from .police_verification_exports import PoliceVerificationExcelExportAPIView

app_name = "achievements"

urlpatterns = [
    path("", AchievementSummaryAPIView.as_view(), name="summary"),
    path("leaderboard/", AchievementLeaderboardAPIView.as_view(), name="leaderboard"),
    path("leaderboard-control/", LeaderboardControlAPIView.as_view(), name="leaderboard-control"),
    path("admin/leaderboard-control/", AdminLeaderboardControlAPIView.as_view(), name="admin-leaderboard-control"),
    path("admin/recalculate-points/", AdminAchievementPointsRecalculationAPIView.as_view(), name="admin-recalculate-points"),
    path("police-verifications/", PoliceVerificationApplicationAPIView.as_view(), name="police-verification"),
    path("police-verifications/forms/", PoliceVerificationFormsAPIView.as_view(), name="police-verification-forms"),
    path("police-verifications/forms/<int:verification_id>/document/", PoliceVerificationDocumentAPIView.as_view(), name="police-verification-document"),
    path("police-verifications/owner-properties/", PoliceVerificationOwnerProfilesAPIView.as_view(), name="police-verification-owner-properties"),
    path("police-verifications/owner-properties/<int:property_id>/", PoliceVerificationOwnerProfilesAPIView.as_view(), name="police-verification-owner-property"),
    path("police-verifications/owner-profiles/", PoliceVerificationOwnerProfileSearchAPIView.as_view(), name="police-verification-owner-profiles"),
    path("police-verifications/owner-profiles/<int:profile_id>/", PoliceVerificationOwnerProfileDetailAPIView.as_view(), name="police-verification-owner-profile"),
    path("police-verifications/owner-profiles/<int:profile_id>/link/", PoliceVerificationOwnerProfileDetailAPIView.as_view(), name="police-verification-owner-profile-link"),
    path("admin/police-verifications/", AdminPoliceVerificationAPIView.as_view(), name="admin-police-verifications"),
    path("admin/police-verifications/export/", PoliceVerificationExcelExportAPIView.as_view(), name="admin-police-verification-export"),
    path("admin/police-verifications/<int:verification_id>/", AdminPoliceVerificationAPIView.as_view(), name="admin-police-verification"),
    path("rewards/<int:reward_id>/reveal/", RevealBookingRewardAPIView.as_view(), name="reveal-reward"),
]
