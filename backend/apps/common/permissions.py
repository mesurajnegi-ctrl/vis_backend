from rest_framework.permissions import BasePermission
from rest_framework.permissions import SAFE_METHODS


class IsOwnerRole(BasePermission):
    """Allow access only to authenticated accounts assigned the owner role."""

    message = "Owner access required."

    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.role == "owner"
        )


class IsApplicationAdmin(BasePermission):
    """Allow only authenticated staff users with the application admin role."""

    message = "Admin access required."

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.is_staff
            and user.role == "admin"
        )


class RentPaymentRestrictionPermission(BasePermission):
    """Limit overdue renters to rent checkout, booking cancellation, and reads."""

    message = (
        "Rent is overdue. Pay the current rent or cancel the booking to restore access."
    )
    code = "rent_payment_required"

    def has_permission(self, request, view):
        user = request.user
        if (
            not user
            or not user.is_authenticated
            or user.role != "user"
            or request.method in SAFE_METHODS
        ):
            return True

        from apps.bookings.rent_payment_access import (
            can_pay_rent_request,
            is_rent_payment_restricted,
        )

        if not is_rent_payment_restricted(user):
            return True

        route_name = getattr(request.resolver_match, "url_name", None)
        if route_name == "cancel-booking":
            return True
        if route_name == "cashfree-checkout":
            return can_pay_rent_request(
                user,
                request.data.get("payment_request_id"),
            )
        return False
