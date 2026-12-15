"""Admin dashboards, account listing, image plans, and KYC moderation."""

from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.api_cache import cache_api_get
from apps.bookings.models import Booking
from apps.properties.models import ImagePlan, PaymentDetail, Property
from apps.users.models import KYC, User, UserKYC
from apps.users.admin_audit import record_admin_action
from apps.users.serializers import AdminKYCSerializer, AdminUserKYCSerializer
from apps.users.userkyc import delete_user_kyc, user_kyc_url


def _is_application_admin(user):
    """Return whether the authenticated user has the application admin role."""
    return bool(
        user
        and user.is_authenticated
        and user.is_staff
        and user.role == "admin"
    )


class AdminDashboardView(APIView):
    """Summarize registered accounts, properties, bookings, and pending KYC."""

    permission_classes = [IsAuthenticated]

    @cache_api_get(
        key_prefix="admin-dashboard",
        allowed_roles=frozenset({"admin"}),
        staff_admin=True,
    )
    def get(self, request):
        if not _is_application_admin(request.user):
            return Response(
                {"detail": "Forbidden"},
                status=status.HTTP_403_FORBIDDEN,
            )

        total_users = User.objects.count()
        total_owners = User.objects.filter(role="owner").count()
        total_admins = User.objects.filter(role="admin").count()
        total_properties = Property.objects.count()
        total_bookings = Booking.objects.count()
        pending_owner_kyc = User.objects.filter(
            role="owner",
            owner_kyc__status="pending",
        ).count()
        pending_user_kyc = UserKYC.objects.filter(status="pending").count()
        return Response(
            {
                "total_users": total_users,
                "total_owners": total_owners,
                "total_admins": total_admins,
                "total_properties": total_properties,
                "total_bookings": total_bookings,
                "pending_kyc": pending_owner_kyc + pending_user_kyc,
                "pending_owner_kyc": pending_owner_kyc,
                "pending_user_kyc": pending_user_kyc,
            },
            status=status.HTTP_200_OK,
        )


class AdminUsersView(APIView):
    """Search and list accounts for the admin interface."""

    permission_classes = [IsAuthenticated]

    def get(self, request, user_id=None):
        if not _is_application_admin(request.user):
            return Response(
                {"detail": "Forbidden"},
                status=status.HTTP_403_FORBIDDEN,
            )

        if user_id is not None:
            user = (
                User.objects.filter(role__in=("user", "owner"))
                .select_related("owner_kyc", "user_kyc")
                .filter(pk=user_id)
                .first()
            )
            if user is None:
                return Response(
                    {"detail": "User not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            return Response(
                {
                    "id": user.id,
                    "name": user.name or user.email,
                    "email": user.email,
                    "phone": user.phone,
                    "role": user.role,
                    "is_active": user.is_active,
                    "suspension_reason": user.suspension_reason,
                    "created_at": user.created_at,
                    "owner_kyc_status": getattr(
                        getattr(user, "owner_kyc", None),
                        "status",
                        None,
                    ),
                    "user_kyc_status": getattr(
                        getattr(user, "user_kyc", None),
                        "status",
                        None,
                    ),
                    "property_count": user.properties.count(),
                    "booking_count": user.bookings.count(),
                }
            )

        query = str(request.query_params.get("q", "")).strip()
        users = User.objects.filter(role__in=("user", "owner")).select_related(
            "owner_kyc",
            "user_kyc",
        ).order_by("-created_at")
        if query:
            from django.db.models import Q

            users = users.filter(
                Q(name__icontains=query)
                | Q(email__icontains=query)
                | Q(phone__icontains=query)
            )
        return Response([
            {
                "id": user.id,
                "name": user.name or user.email,
                "email": user.email,
                "phone": user.phone,
                "role": user.role,
                "is_active": user.is_active,
                "owner_kyc_status": getattr(
                    getattr(user, "owner_kyc", None),
                    "status",
                    None,
                ),
                "user_kyc_status": getattr(
                    getattr(user, "user_kyc", None),
                    "status",
                    None,
                ),
                "created_at": user.created_at,
            }
            for user in users[:200]
        ])

    @transaction.atomic
    def patch(self, request, user_id=None):
        if not _is_application_admin(request.user):
            return Response(
                {"detail": "Forbidden"},
                status=status.HTTP_403_FORBIDDEN,
            )

        user = get_object_or_404(
            User.objects.filter(role__in=("user", "owner")),
            pk=user_id,
        )
        previous_role = user.role
        previous_is_active = user.is_active
        allowed_fields = {"role", "is_active"}
        provided_fields = set(request.data.keys())
        if not provided_fields or provided_fields - allowed_fields:
            return Response(
                {
                    "detail": (
                        "Provide one or both of role and is_active; "
                        "other account fields cannot be changed here."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        update_fields = []
        if "role" in request.data:
            role = request.data["role"]
            if not isinstance(role, str) or role not in {"user", "owner"}:
                return Response(
                    {"detail": "role must be either 'user' or 'owner'."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if role == "owner" and getattr(
                getattr(user, "owner_kyc", None),
                "status",
                None,
            ) != "verified":
                return Response(
                    {
                        "detail": (
                            "Only users with verified owner KYC can be "
                            "assigned the owner role."
                        )
                    },
                    status=status.HTTP_409_CONFLICT,
                )
            user.role = role
            update_fields.append("role")

        if "is_active" in request.data:
            is_active = request.data["is_active"]
            if not isinstance(is_active, bool):
                return Response(
                    {"detail": "is_active must be a boolean."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            user.is_active = is_active
            update_fields.append("is_active")
            if is_active and user.suspension_reason:
                user.suspension_reason = ""
                update_fields.append("suspension_reason")

        user.save(update_fields=update_fields)
        changes = {}
        if previous_role != user.role:
            changes["role"] = {"from": previous_role, "to": user.role}
        if previous_is_active != user.is_active:
            changes["is_active"] = {
                "from": previous_is_active,
                "to": user.is_active,
            }
        if changes:
            record_admin_action(
                actor=request.user,
                action="user.account_updated",
                target_type="user",
                target_id=user.id,
                changes=changes,
            )
        return Response(
            {
                "id": user.id,
                "name": user.name or user.email,
                "email": user.email,
                "phone": user.phone,
                "role": user.role,
                "is_active": user.is_active,
                "owner_kyc_status": getattr(
                    getattr(user, "owner_kyc", None),
                    "status",
                    None,
                ),
                "user_kyc_status": getattr(
                    getattr(user, "user_kyc", None),
                    "status",
                    None,
                ),
                "created_at": user.created_at,
            },
            status=status.HTTP_200_OK,
        )


class AdminUserStatusAPIView(APIView):
    """Suspend or reactivate a user or owner with a recorded reason."""

    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def patch(self, request, user_id):
        if not _is_application_admin(request.user):
            return Response(
                {"detail": "Forbidden"},
                status=status.HTTP_403_FORBIDDEN,
            )
        allowed_fields = {"is_active", "suspension_reason"}
        provided_fields = set(request.data.keys())
        if (
            "is_active" not in provided_fields
            or provided_fields - allowed_fields
        ):
            return Response(
                {"detail": "Provide is_active and an optional suspension_reason."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        is_active = request.data["is_active"]
        if not isinstance(is_active, bool):
            return Response(
                {"detail": "is_active must be a boolean."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        reason = request.data.get("suspension_reason", "")
        if not isinstance(reason, str) or len(reason.strip()) > 500:
            return Response(
                {
                    "detail": (
                        "suspension_reason must be text of 500 characters "
                        "or fewer."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        reason = reason.strip()
        if not is_active and not reason:
            return Response(
                {"detail": "A suspension_reason is required to suspend an account."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        user = (
            User.objects.select_for_update()
            .filter(role__in=("user", "owner"), pk=user_id)
            .first()
        )
        if user is None:
            return Response(
                {"detail": "User not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        previous_is_active = user.is_active
        previous_reason = user.suspension_reason
        user.is_active = is_active
        user.suspension_reason = "" if is_active else reason
        user.save(update_fields=["is_active", "suspension_reason"])
        record_admin_action(
            actor=request.user,
            action="user.status_updated",
            target_type="user",
            target_id=user.id,
            changes={
                "is_active": {
                    "from": previous_is_active,
                    "to": user.is_active,
                },
                "suspension_reason": {
                    "from": previous_reason,
                    "to": user.suspension_reason,
                },
            },
        )
        return Response(
            {
                "id": user.id,
                "role": user.role,
                "is_active": user.is_active,
                "suspension_reason": user.suspension_reason,
            }
        )


class AdminOwnerOnboardingAPIView(APIView):
    """Show an owner's KYC, property moderation, and room-readiness state."""

    permission_classes = [IsAuthenticated]

    def get(self, request, owner_id):
        if not _is_application_admin(request.user):
            return Response(
                {"detail": "Forbidden"},
                status=status.HTTP_403_FORBIDDEN,
            )
        owner = (
            User.objects.filter(role="owner", pk=owner_id)
            .select_related("owner_kyc")
            .prefetch_related("properties__rooms", "properties__payment")
            .first()
        )
        if owner is None:
            return Response(
                {"detail": "Owner not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        owner_kyc = getattr(owner, "owner_kyc", None)
        properties = []
        for property_obj in owner.properties.all():
            try:
                payment_details_verified = property_obj.payment.is_verified
            except PaymentDetail.DoesNotExist:
                payment_details_verified = False
            rooms = list(property_obj.rooms.all())
            properties.append(
                {
                    "id": property_obj.id,
                    "house_name": property_obj.house_name,
                    "house_number": property_obj.house_number,
                    "moderation_status": property_obj.moderation_status,
                    "moderation_note": property_obj.moderation_note,
                    "room_count": len(rooms),
                    "active_room_count": sum(room.is_active for room in rooms),
                    "payment_details_verified": payment_details_verified,
                }
            )

        kyc_verified = bool(owner_kyc and owner_kyc.status == "verified")
        has_approved_property = any(
            item["moderation_status"] == "approved" for item in properties
        )
        has_active_room = any(item["active_room_count"] for item in properties)
        return Response(
            {
                "owner": {
                    "id": owner.id,
                    "name": owner.name or owner.email,
                    "email": owner.email,
                    "phone": owner.phone,
                    "is_active": owner.is_active,
                    "suspension_reason": owner.suspension_reason,
                    "created_at": owner.created_at,
                },
                "kyc": (
                    {
                        "id": owner_kyc.id,
                        "status": owner_kyc.status,
                        "rejection_reason": owner_kyc.rejection_reason,
                    }
                    if owner_kyc
                    else None
                ),
                "properties": properties,
                "readiness": {
                    "account_active": owner.is_active,
                    "kyc_verified": kyc_verified,
                    "has_property": bool(properties),
                    "has_approved_property": has_approved_property,
                    "has_active_room": has_active_room,
                    "ready_for_renters": bool(
                        owner.is_active
                        and kyc_verified
                        and has_approved_property
                        and has_active_room
                    ),
                },
            }
        )


class AdminImagePlansView(APIView):
    """Inspect and update supported image plans."""

    permission_classes = [IsAuthenticated]

    def _is_admin(self, request):
        return _is_application_admin(request.user)

    def get(self, request, plan_id=None):
        if not self._is_admin(request):
            return Response(
                {"detail": "Forbidden"},
                status=status.HTTP_403_FORBIDDEN,
            )
        plans = ImagePlan.objects.all()
        if plan_id is not None:
            plan = plans.filter(pk=plan_id).first()
            if plan is None:
                return Response(
                    {"detail": "Image plan not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            plans = [plan]

        serialized_plans = [
            {
                "id": plan.id,
                "code": plan.code,
                "name": plan.name,
                "max_images": plan.max_images,
                "daily_commission": str(plan.daily_commission),
                "monthly_fixed": str(plan.monthly_fixed),
                "is_active": plan.is_active,
            }
            for plan in plans
        ]
        if plan_id is not None:
            return Response(serialized_plans[0], status=status.HTTP_200_OK)
        return Response(serialized_plans, status=status.HTTP_200_OK)

    @transaction.atomic
    def patch(self, request, plan_id):
        if not self._is_admin(request):
            return Response(
                {"detail": "Forbidden"},
                status=status.HTTP_403_FORBIDDEN,
            )
        plan = ImagePlan.objects.filter(id=plan_id).first()
        if not plan:
            return Response(
                {"detail": "Image plan not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        previous_values = {
            "name": plan.name,
            "max_images": plan.max_images,
            "daily_commission": str(plan.daily_commission),
            "monthly_fixed": str(plan.monthly_fixed),
            "is_active": plan.is_active,
        }

        if "name" in request.data:
            name = str(request.data["name"]).strip()
            if not name:
                return Response(
                    {"detail": "Plan name cannot be empty."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            plan.name = name

        try:
            if "max_images" in request.data:
                plan.max_images = int(request.data["max_images"])
            if "daily_commission" in request.data:
                plan.daily_commission = Decimal(
                    str(request.data["daily_commission"])
                )
            if "monthly_fixed" in request.data:
                plan.monthly_fixed = Decimal(
                    str(request.data["monthly_fixed"])
                )
        except (TypeError, ValueError, InvalidOperation):
            return Response(
                {"detail": "Image limit and prices must be valid numbers."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if "is_active" in request.data:
            raw_active = request.data["is_active"]
            if isinstance(raw_active, bool):
                plan.is_active = raw_active
            elif str(raw_active).lower() in {"true", "1", "yes"}:
                plan.is_active = True
            elif str(raw_active).lower() in {"false", "0", "no"}:
                plan.is_active = False
            else:
                return Response(
                    {"detail": "is_active must be true or false."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        if (
            plan.max_images < 1
            or plan.daily_commission < 0
            or plan.monthly_fixed < 0
        ):
            return Response(
                {"detail": "Image limits and prices cannot be negative."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        plan.save()
        record_admin_action(
            actor=request.user,
            action="image_plan.updated",
            target_type="image_plan",
            target_id=plan.id,
            changes={
                "before": previous_values,
                "after": {
                    "name": plan.name,
                    "max_images": plan.max_images,
                    "daily_commission": str(plan.daily_commission),
                    "monthly_fixed": str(plan.monthly_fixed),
                    "is_active": plan.is_active,
                },
            },
        )
        return self.get(request)


class AdminKYCManagementView(APIView):
    """Review owner and renter KYC submissions and update their status."""

    permission_classes = [IsAuthenticated]

    def get(self, request, user_id=None):
        if not _is_application_admin(request.user):
            return Response(
                {"error": "Unauthorized. Only admins can access this."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if user_id is not None and not User.objects.filter(
            pk=user_id,
            role__in=("user", "owner"),
        ).exists():
            return Response(
                {"error": "User not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        owner_kyc = KYC.objects.filter(
            user__role__in=("user", "owner"),
        ).select_related("user").order_by("-id")
        user_kyc = UserKYC.objects.filter(
            user__role__in=("user", "owner"),
        ).select_related("user").order_by("-id")
        if user_id is not None:
            owner_kyc = owner_kyc.filter(user_id=user_id)
            user_kyc = user_kyc.filter(user_id=user_id)
        return Response(
            {
                "owner_kyc": AdminKYCSerializer(owner_kyc, many=True).data,
                "user_kyc": AdminUserKYCSerializer(user_kyc, many=True).data,
            },
            status=status.HTTP_200_OK,
        )

    @transaction.atomic
    def patch(self, request, user_id=None):
        if not _is_application_admin(request.user):
            return Response(
                {"error": "Unauthorized. Only admins can access this."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not user_id:
            return Response(
                {"error": "Missing user_id parameter"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        kyc_type = request.data.get("kyc_type", "owner")
        if not isinstance(kyc_type, str) or kyc_type not in {"owner", "user"}:
            return Response(
                {"error": "Invalid KYC type."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        model = UserKYC if kyc_type == "user" else KYC
        try:
            kyc = model.objects.select_related("user").get(
                user_id=user_id,
                user__role__in=("user", "owner"),
            )
        except model.DoesNotExist:
            return Response(
                {"error": f"KYC record not found for user {user_id}"},
                status=status.HTTP_404_NOT_FOUND,
            )
        previous_status = kyc.status
        previous_role = kyc.user.role

        new_status = request.data.get("status")
        if not isinstance(new_status, str) or new_status not in (
            "pending",
            "verified",
            "failed",
        ):
            return Response(
                {
                    "error": (
                        "Status field is required"
                        if not new_status
                        else "Invalid status. Must be one of: pending, verified, failed"
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        rejection_reason = str(
            request.data.get("rejection_reason", "")
        ).strip()
        if new_status == "failed" and not rejection_reason:
            return Response(
                {
                    "error": (
                        "A rejection reason is required when KYC is rejected."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        kyc.status = new_status
        kyc.rejection_reason = rejection_reason if new_status == "failed" else ""
        kyc.save()

        # Only verified owner KYC can grant the owner role.
        if isinstance(kyc, KYC):
            kyc.user.role = "owner" if new_status == "verified" else "user"
        else:
            kyc.user.role = "user"
        kyc.user.save(update_fields=["role"])
        record_admin_action(
            actor=request.user,
            action="kyc.moderated",
            target_type="owner_kyc" if isinstance(kyc, KYC) else "user_kyc",
            target_id=kyc.id,
            changes={
                "status": {"from": previous_status, "to": kyc.status},
                "user_id": kyc.user_id,
                "role": {"from": previous_role, "to": kyc.user.role},
            },
        )
        serializer = (
            AdminKYCSerializer(kyc)
            if isinstance(kyc, KYC)
            else AdminUserKYCSerializer(kyc)
        )
        return Response(
            {
                "message": f"KYC status updated to '{new_status}'",
                "kyc": serializer.data,
            },
            status=status.HTTP_200_OK,
        )


class AdminKYCDocumentView(APIView):
    """Generate authorized download URLs for KYC documents."""

    permission_classes = [IsAuthenticated]

    def get(self, request, kyc_type, user_id, field):
        if not _is_application_admin(request.user):
            return Response(
                {"error": "Only admins can access KYC documents."},
                status=status.HTTP_403_FORBIDDEN,
            )
        model = UserKYC if kyc_type == "user" else KYC if kyc_type == "owner" else None
        if model is None or field not in {
            "aadhaar_file",
            "pan_file",
            "selfie_file",
        }:
            return Response(
                {"error": "Invalid KYC document request."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            kyc = model.objects.select_related("user").get(
                user_id=user_id,
                user__role__in=("user", "owner"),
            )
        except model.DoesNotExist:
            return Response(
                {"error": "KYC record not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        object_key = getattr(kyc, field)
        if not object_key:
            return Response(
                {"error": "Document not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(
            {"download_url": user_kyc_url(object_key)},
            status=status.HTTP_200_OK,
        )


class AdminKYCDocumentDeleteView(APIView):
    """Delete an existing owner or renter KYC document from storage."""

    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def delete(self, request, kyc_type, user_id, field):
        if not _is_application_admin(request.user):
            return Response(
                {"error": "Only admins can delete KYC documents."},
                status=status.HTTP_403_FORBIDDEN,
            )
        model = UserKYC if kyc_type == "user" else KYC if kyc_type == "owner" else None
        if model is None or field not in {
            "aadhaar_file",
            "pan_file",
            "selfie_file",
        }:
            return Response(
                {"error": "Invalid KYC document request."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            kyc = model.objects.select_related("user").get(
                user_id=user_id,
                user__role__in=("user", "owner"),
            )
        except model.DoesNotExist:
            return Response(
                {"error": "KYC record not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        object_key = getattr(kyc, field)
        if not object_key:
            return Response(
                {"error": "Document not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        delete_user_kyc(object_key)
        setattr(kyc, field, None)
        kyc.save(update_fields=[field])
        record_admin_action(
            actor=request.user,
            action="kyc.document_deleted",
            target_type="owner_kyc" if isinstance(kyc, KYC) else "user_kyc",
            target_id=kyc.id,
            changes={"field": field, "user_id": kyc.user_id},
        )
        return Response(
            {"message": "KYC document deleted."},
            status=status.HTTP_200_OK,
        )

__all__ = [
    "AdminDashboardView",
    "AdminImagePlansView",
    "AdminKYCDocumentDeleteView",
    "AdminKYCDocumentView",
    "AdminKYCManagementView",
    "AdminUsersView",
]
