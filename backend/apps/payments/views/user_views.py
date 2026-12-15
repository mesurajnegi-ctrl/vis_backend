"""Renter checkout and payment status endpoints."""

import base64
import hashlib
import hmac
import json
import time
import uuid
import urllib.error
import urllib.request
from datetime import date, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.http import HttpResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from apps.bookings.models import Booking
from apps.bookings.monthlyRentLogic import (
    RENT_PAYMENT_WINDOW_DAYS,
    rent_payment_window_start_date,
)
from apps.bookings.rent_payment_access import can_pay_rent_request
from apps.common.permissions import RentPaymentRestrictionPermission
from apps.properties.models import Room
from apps.payments.models import OwnerSettlement, PaymentOrder, PaymentRequest
from apps.achievements.models import PoliceVerification, PoliceVerificationOwnerProfile
from apps.achievements.services import (
    complete_police_verification,
    police_verification_missing_fields,
)
from apps.users.admin_audit import record_admin_action
from apps.payments.cashfree import (
    CashfreeOrderCancellationError,
    cancel_open_payment_orders,
    CashfreeOrderStatusError,
    fetch_cashfree_order,
    terminate_cashfree_order,
)
from apps.properties.services.image_plans import commission_for_days

from ._shared import (
    create_booking_for_room,
    is_admin,
    payment_request_data,
    reconcile_payment_order,
    validate_provider_order_details,
)


@api_view(["GET"])
@permission_classes([AllowAny])
def payment_health(request):
    """Expose a lightweight status endpoint for the configured payment service."""
    return Response({"status": "ok", "provider": "cashfree"})


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated, RentPaymentRestrictionPermission])
@transaction.atomic
def payment_request_list_create(request):
    """Create renter payment requests and return requests visible to each role."""
    if request.method == "POST":
        payment_type = str(request.data.get("payment_type", "generated"))
        if payment_type not in {choice[0] for choice in PaymentRequest.PAYMENT_TYPE_CHOICES}:
            return Response({"detail": "Invalid payment type."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            start_date = date.fromisoformat(str(request.data.get("start_date")))
            end_date = date.fromisoformat(str(request.data.get("end_date")))
            booking = create_booking_for_room(
                request.user,
                request.data.get("room_id"),
                start_date,
                end_date,
            )
        except (TypeError, ValueError) as error:
            return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
        payment_request = PaymentRequest.objects.create(
            user=request.user,
            room=booking.room,
            booking=booking,
            amount=booking.total_amount,
            commission_amount=commission_for_days(
                booking.room.image_plan,
                (end_date - start_date).days,
            ),
            note=str(request.data.get("note", ""))[:2000],
            payment_type=payment_type,
        )
        return Response(payment_request_data(payment_request), status=status.HTTP_201_CREATED)

    queryset = PaymentRequest.objects.select_related("user", "room", "room__property", "booking")
    if is_admin(request.user):
        pass
    elif request.user.role == "owner":
        queryset = queryset.filter(room__property__owner=request.user)
    else:
        queryset = queryset.filter(user=request.user)
        queryset = queryset.filter(
            Q(
                payment_type="rent",
                due_date=F("booking__next_payment_date"),
            )
            & (
                Q(
                    due_date__lte=timezone.localdate()
                    + timedelta(days=RENT_PAYMENT_WINDOW_DAYS - 1),
                )
                | Q(status="paid")
                | Q(payment_order__status="paid")
            )
            | ~Q(payment_type="rent")
        )
    return Response([payment_request_data(item) for item in queryset])


@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated, RentPaymentRestrictionPermission])
@transaction.atomic
def payment_request_detail(request, request_id):
    """Return or update one payment request under role-based access checks."""
    payment_request = PaymentRequest.objects.select_related(
        "user", "room", "room__property", "booking"
    ).filter(id=request_id).first()
    if not payment_request:
        return Response({"detail": "Payment request not found."}, status=status.HTTP_404_NOT_FOUND)
    if request.method == "PATCH":
        Booking.objects.select_for_update().filter(
            id=payment_request.booking_id,
        ).first()
        payment_request = PaymentRequest.objects.select_for_update().select_related(
            "user", "room", "room__property", "booking"
        ).get(id=request_id)
    can_manage = is_admin(request.user) or (
        request.user.role == "owner" and payment_request.room.property.owner_id == request.user.id
    )
    if request.method == "PATCH":
        if not can_manage:
            return Response({"detail": "Only the room owner or an admin can manage this request."}, status=status.HTTP_403_FORBIDDEN)
        next_status = request.data.get("status")
        if next_status not in {"approved", "rejected", "cancelled"}:
            return Response({"detail": "Status must be approved, rejected, or cancelled."}, status=status.HTTP_400_BAD_REQUEST)
        if next_status in {"rejected", "cancelled"}:
            try:
                cancel_open_payment_orders(payment_request.booking)
            except CashfreeOrderCancellationError as error:
                return Response({"detail": str(error)}, status=error.http_status)
        previous_status = payment_request.status
        previous_booking_status = payment_request.booking.status
        payment_request.status = next_status
        payment_request.review_note = str(request.data.get("review_note", ""))[:2000]
        payment_request.reviewed_at = timezone.now()
        payment_request.save(update_fields=["status", "review_note", "reviewed_at", "updated_at"])
        if next_status in {"rejected", "cancelled"} and payment_request.booking.status == "pending":
            payment_request.booking.status = "cancelled"
            payment_request.booking.save(update_fields=["status"])
        if is_admin(request.user):
            record_admin_action(
                actor=request.user,
                action="payment_request.status_updated",
                target_type="payment_request",
                target_id=payment_request.id,
                changes={
                    "status": {
                        "from": previous_status,
                        "to": payment_request.status,
                    },
                    "booking_id": payment_request.booking_id,
                    "booking_status": {
                        "from": previous_booking_status,
                        "to": payment_request.booking.status,
                    },
                },
            )
        return Response(payment_request_data(payment_request))
    if not (is_admin(request.user) or request.user == payment_request.user or can_manage):
        return Response({"detail": "You cannot view this payment request."}, status=status.HTTP_403_FORBIDDEN)
    return Response(payment_request_data(payment_request))


@api_view(["POST"])
@permission_classes([IsAuthenticated, RentPaymentRestrictionPermission])
@transaction.atomic
def create_cashfree_order(request):
    """Create or reuse a Cashfree order for an eligible booking or request."""
    if not request.user.is_active or request.user.role != "user":
        return Response(
            {"detail": "Only renter accounts can start checkout."},
            status=status.HTTP_403_FORBIDDEN,
        )

    booking_id = request.data.get("booking_id")
    payment_request_id = request.data.get("payment_request_id")
    police_verification_id = request.data.get("police_verification_id")
    if police_verification_id and (booking_id or payment_request_id):
        return Response(
            {"detail": "Choose one payment type for checkout."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    payment_request = None
    police_verification = None
    if police_verification_id:
        try:
            police_verification_id = int(police_verification_id)
        except (TypeError, ValueError):
            return Response(
                {"detail": "police_verification_id must be a valid integer."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        police_verification = PoliceVerification.objects.select_for_update().filter(
            id=police_verification_id,
            user=request.user,
            status="pending",
        ).first()
        if not police_verification:
            return Response({"detail": "Pending police verification application not found."}, status=status.HTTP_404_NOT_FOUND)
        booking_id = police_verification.booking_id
    if payment_request_id:
        payment_request = PaymentRequest.objects.filter(
            id=payment_request_id, user=request.user, status="approved"
        ).select_related("booking").first()
        if not payment_request:
            return Response({"detail": "Approved payment request not found."}, status=status.HTTP_404_NOT_FOUND)
        if (
            payment_request.payment_type == "rent"
            and payment_request.due_date
            and not can_pay_rent_request(request.user, payment_request.id)
        ):
            window_opens_on = rent_payment_window_start_date(
                payment_request.due_date,
            )
            return Response(
                {
                    "detail": (
                        "This rent payment is not available until "
                        f"{window_opens_on:%d %B %Y}."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )
        booking_id = payment_request.booking_id
    if not booking_id and not police_verification:
        return Response({"detail": "payment_request_id or booking_id is required."}, status=status.HTTP_400_BAD_REQUEST)

    booking = None
    if booking_id:
        booking = Booking.objects.select_for_update().select_related(
            "user",
            "room__property",
        ).filter(
            id=booking_id,
            user=request.user,
            status__in=["pending", "confirmed"],
            room__property__owner__owner_kyc__status="verified",
        ).first()
        if not booking:
            return Response({"detail": "Bookable room booking not found."}, status=status.HTTP_404_NOT_FOUND)
    if payment_request and payment_request.status != "approved":
        return Response({"detail": "This payment request is not available for checkout."}, status=status.HTTP_409_CONFLICT)
    if police_verification:
        if booking:
            owner_profile = PoliceVerificationOwnerProfile.objects.filter(
                property=booking.room.property,
                owner_id=booking.room.property.owner_id,
            ).first()
            owner_data = owner_profile.form_data if owner_profile else {}
            if owner_profile is None:
                return Response(
                    {"detail": "Complete the shared owner section before checkout."},
                    status=status.HTTP_409_CONFLICT,
                )
            fee = settings.POLICE_VERIFICATION_BOOKED_FEE
        else:
            if Booking.objects.filter(user=request.user, status="confirmed").exists():
                return Response(
                    {"detail": "Choose your confirmed booking to apply at the renter rate."},
                    status=status.HTTP_409_CONFLICT,
                )
            owner_data = police_verification.owner_data
            fee = settings.POLICE_VERIFICATION_STANDALONE_FEE
        missing_fields = police_verification_missing_fields(
            owner_data,
            police_verification.tenant_data,
        )
        if not police_verification.address_document_key:
            missing_fields.append("tenant.address_document_file")
        if missing_fields:
            return Response(
                {
                    "detail": "Complete the police verification form before checkout.",
                    "missing_fields": missing_fields,
                },
                status=status.HTTP_409_CONFLICT,
            )
        if police_verification.amount != fee:
            police_verification.amount = fee
            police_verification.save(update_fields=["amount"])
    if booking and booking.status == "pending" and not payment_request and not police_verification:
        room = Room.objects.select_for_update().get(pk=booking.room_id)
        occupied = Booking.objects.filter(
            room_id=room.id,
            status__in=["pending", "confirmed"],
            start_date__lt=booking.end_date,
            end_date__gt=booking.start_date,
        ).exclude(pk=booking.id).count()
        if (
            not room.is_active
            or room.status != "available"
            or room.current_tenants >= room.capacity
            or occupied >= room.capacity
        ):
            return Response(
                {"detail": "This room is no longer available for the selected dates. Choose another room or contact the owner."},
                status=status.HTTP_409_CONFLICT,
            )
    checkout_amount = (
        payment_request.amount
        if payment_request
        else police_verification.amount
        if police_verification
        else booking.total_amount
    )
    if checkout_amount <= 0:
        return Response({"detail": "Payment amount must be greater than zero."}, status=status.HTTP_400_BAD_REQUEST)
    paid_orders = PaymentOrder.objects.filter(booking=booking, status="paid")
    if payment_request:
        paid_orders = paid_orders.filter(payment_request=payment_request)
    elif police_verification:
        paid_orders = paid_orders.filter(police_verification=police_verification)
    else:
        paid_orders = paid_orders.filter(payment_request__isnull=True)
    if paid_orders.exists():
        return Response({"detail": "This payment has already been completed."}, status=status.HTTP_409_CONFLICT)
    existing_order = PaymentOrder.objects.select_for_update().filter(
        booking=booking,
        payment_request=payment_request,
        police_verification=police_verification,
        status="created",
    ).order_by("-created_at").first()
    if existing_order:
        session_id = existing_order.provider_payload.get("payment_session_id")
        if session_id:
            try:
                provider_order = fetch_cashfree_order(existing_order.provider_order_id)
                validate_provider_order_details(
                    existing_order,
                    provider_order,
                    require_amount_and_currency=True,
                )
            except CashfreeOrderStatusError as error:
                return Response({"detail": str(error)}, status=error.http_status)
            except ValueError as error:
                return Response({"detail": str(error)}, status=status.HTTP_502_BAD_GATEWAY)

            provider_status = str(provider_order.get("order_status") or "").upper()
            existing_order.provider_payload = {
                **existing_order.provider_payload,
                "latest_order": provider_order,
            }
            replaced_order = False
            if provider_status in {"ACTIVE", "CREATED"}:
                if existing_order.amount == checkout_amount:
                    existing_order.save(update_fields=["provider_payload", "updated_at"])
                    return Response({
                        "status": existing_order.status,
                        "provider": "cashfree",
                        "payment_session_id": session_id,
                        "order_id": existing_order.provider_order_id,
                        "amount": str(existing_order.amount),
                        "currency": existing_order.currency,
                    })
                if not police_verification:
                    return Response(
                        {"detail": "The existing checkout amount changed. Contact support before retrying."},
                        status=status.HTTP_409_CONFLICT,
                    )
                try:
                    provider_order = terminate_cashfree_order(existing_order)
                except CashfreeOrderCancellationError as error:
                    return Response({"detail": str(error)}, status=error.http_status)
                except ValueError as error:
                    return Response({"detail": str(error)}, status=status.HTTP_502_BAD_GATEWAY)
                provider_status = str(provider_order.get("order_status") or "").upper()
                existing_order.provider_payload = {
                    **existing_order.provider_payload,
                    "latest_order": provider_order,
                }
                if provider_status == "PAID":
                    existing_order.save(update_fields=["provider_payload", "updated_at"])
                    return Response(
                        {
                            "detail": "This payment is already complete. Refresh its payment status before retrying.",
                            "order_id": existing_order.provider_order_id,
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
                if provider_status not in {"TERMINATED", "EXPIRED"}:
                    existing_order.save(update_fields=["provider_payload", "updated_at"])
                    return Response(
                        {"detail": "Cashfree has not confirmed the previous checkout was closed."},
                        status=status.HTTP_409_CONFLICT,
                    )
                existing_order.status = "cancelled" if provider_status == "TERMINATED" else "failed"
                existing_order.save(
                    update_fields=["status", "provider_payload", "updated_at"],
                )
                replaced_order = True
            if not replaced_order:
                if provider_status == "PAID":
                    existing_order.save(update_fields=["provider_payload", "updated_at"])
                    return Response(
                        {
                            "detail": "This payment is already complete. Refresh its payment status before retrying.",
                            "order_id": existing_order.provider_order_id,
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
                if provider_status not in {"EXPIRED", "TERMINATED"}:
                    return Response(
                        {"detail": "Cashfree returned an unsupported order status."},
                        status=status.HTTP_502_BAD_GATEWAY,
                    )
                existing_order.status = "failed"
                existing_order.save(
                    update_fields=["status", "provider_payload", "updated_at"],
                )
        else:
            return Response(
                {"detail": "An order already exists but has no payment session. Please contact support before retrying."},
                status=status.HTTP_409_CONFLICT,
            )
    retry_order = PaymentOrder.objects.filter(
        booking=booking,
        payment_request=payment_request,
        police_verification=police_verification,
        status="failed",
    ).order_by("-created_at").first()
    if payment_request and PaymentOrder.objects.filter(payment_request=payment_request).exists() and not retry_order:
        return Response(
            {"detail": "A checkout order already exists for this payment request. Please contact support before retrying."},
            status=status.HTTP_409_CONFLICT,
        )
    if not settings.CASHFREE_CLIENT_ID or not settings.CASHFREE_CLIENT_SECRET:
        return Response({"detail": "Payment provider is not configured."}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

    order_attempt = PaymentOrder.objects.filter(
        booking=booking,
        payment_request=payment_request,
        police_verification=police_verification,
    ).count() + 1
    if retry_order:
        order_attempt = int(retry_order.provider_payload.get("checkout_attempt", 1)) + 1
    payment_reference = (
        f"verification_{police_verification.id}"
        if police_verification
        else payment_request.id
        if payment_request
        else "room"
    )
    order_owner = booking.id if booking else f"pv{police_verification.id}"
    order_id = f"rooista_{order_owner}_{payment_reference}_{order_attempt}"
    order_meta = {
        "return_url": f"{settings.FRONTEND_URL.rstrip('/')}/payment/success?order_id={order_id}",
    }
    if settings.BACKEND_URL:
        order_meta["notify_url"] = f"{settings.BACKEND_URL}/api/payments/webhook/"

    payload = {
        "order_id": order_id,
        "order_amount": float(checkout_amount),
        "order_currency": "INR",
        "customer_details": {
            "customer_id": str(request.user.id),
            "customer_name": request.user.name or request.user.email,
            "customer_email": request.user.email,
            "customer_phone": request.user.phone,
        },
        "order_meta": order_meta,
    }
    request_data = urllib.request.Request(
        f"{settings.CASHFREE_API_BASE_URL.rstrip('/')}/orders",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-client-id": settings.CASHFREE_CLIENT_ID,
            "x-client-secret": settings.CASHFREE_CLIENT_SECRET,
            "x-api-version": settings.CASHFREE_API_VERSION,
            "x-idempotency-key": str(
                uuid.uuid5(uuid.NAMESPACE_URL, f"cashfree-order:{order_id}")
            ),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request_data, timeout=10) as provider_response:
            provider_payload = json.loads(provider_response.read().decode("utf-8"))
    except (
        urllib.error.HTTPError,
        urllib.error.URLError,
        TimeoutError,
        ValueError,
    ):
        return Response({"detail": "Payment provider order creation failed."}, status=status.HTTP_502_BAD_GATEWAY)
    if not isinstance(provider_payload, dict):
        return Response(
            {"detail": "Payment provider returned an invalid order response."},
            status=status.HTTP_502_BAD_GATEWAY,
        )
    try:
        validate_provider_order_details(
            PaymentOrder(
                provider_order_id=order_id,
                amount=checkout_amount,
                currency="INR",
            ),
            provider_payload,
            require_amount_and_currency=True,
        )
    except ValueError as error:
        return Response({"detail": str(error)}, status=status.HTTP_502_BAD_GATEWAY)
    if not provider_payload.get("payment_session_id"):
        return Response(
            {"detail": "Payment provider returned an invalid order response."},
            status=status.HTTP_502_BAD_GATEWAY,
        )

    provider_payload["checkout_attempt"] = order_attempt
    if retry_order:
        previous_orders = retry_order.provider_payload.get("previous_orders", [])
        if not isinstance(previous_orders, list):
            previous_orders = []
        previous_orders = [
            *previous_orders,
            {
                "order_id": retry_order.provider_order_id,
                "status": retry_order.status,
            },
        ][-10:]
        provider_payload["previous_orders"] = previous_orders
        retry_order.provider_order_id = order_id
        retry_order.amount = checkout_amount
        retry_order.currency = "INR"
        retry_order.status = "created"
        retry_order.provider_payload = provider_payload
        retry_order.paid_at = None
        retry_order.save(
            update_fields=[
                "provider_order_id",
                "amount",
                "currency",
                "status",
                "provider_payload",
                "paid_at",
                "updated_at",
            ],
        )
        payment_order = retry_order
    else:
        payment_order = PaymentOrder.objects.create(
            user=request.user,
            booking=booking,
            payment_request=payment_request,
            police_verification=police_verification,
            provider_order_id=order_id,
            amount=checkout_amount,
            provider_payload=provider_payload,
        )
    return Response({
        "status": payment_order.status,
        "provider": "cashfree",
        "payment_session_id": provider_payload.get("payment_session_id"),
        "order_id": order_id,
        "amount": str(payment_order.amount),
        "currency": payment_order.currency,
    }, status=status.HTTP_201_CREATED)


@api_view(["GET"])
@permission_classes([IsAuthenticated, RentPaymentRestrictionPermission])
def payment_order_status(request, order_id):
    """Reconcile a local order with Cashfree and update its booking settlement."""
    payment_order = PaymentOrder.objects.filter(provider_order_id=order_id).select_related("booking").first()
    if not payment_order or (payment_order.user_id != request.user.id and not is_admin(request.user)):
        return Response({"detail": "Payment order not found."}, status=status.HTTP_404_NOT_FOUND)
    if not payment_order.booking_id and not payment_order.police_verification_id:
        return Response(
            {"detail": "Payment order is missing its payment purpose."},
            status=status.HTTP_409_CONFLICT,
        )
    if payment_order.status in {"paid", "failed"}:
        return Response(_payment_order_status_data(payment_order))
    try:
        provider_payload = fetch_cashfree_order(order_id)
    except CashfreeOrderStatusError as error:
        if (
            payment_order.status == "created"
            and payment_order.provider_payload.get("latest_payment_attempt_status") == "FAILED"
        ):
            return Response(_payment_order_status_data(payment_order))
        return Response({"detail": str(error)}, status=error.http_status)
    try:
        with transaction.atomic():
            if payment_order.booking_id:
                Booking.objects.select_for_update().get(
                    pk=payment_order.booking_id,
                )
            payment_order = PaymentOrder.objects.select_for_update().select_related(
                "booking",
            ).get(id=payment_order.id)
            reconcile_payment_order(payment_order, provider_payload)
            payment_order.provider_payload = {**payment_order.provider_payload, "latest_order": provider_payload}
            payment_order.save(update_fields=["status", "paid_at", "provider_payload", "updated_at"])
            if payment_order.status == "paid":
                if payment_order.police_verification_id:
                    complete_police_verification(payment_order)
                else:
                    commission = (
                        payment_order.payment_request.commission_amount
                        if payment_order.payment_request_id
                        else commission_for_days(payment_order.booking.room.image_plan, 30)
                    )
                    OwnerSettlement.objects.update_or_create(
                        payment_order=payment_order,
                        defaults={
                            "owner": payment_order.booking.room.property.owner,
                            "gross_amount": payment_order.amount,
                            "commission_amount": max(commission, 0),
                            "owner_amount": payment_order.amount - max(commission, 0),
                            "status": (
                                "pending"
                                if (
                                    payment_order.booking.status == "cancelled"
                                    or payment_order.provider_payload.get(
                                        "cancellation_review_required",
                                    )
                                    or payment_order.provider_payload.get(
                                        "booking_capacity_review_required",
                                    )
                                )
                                else "ready"
                            ),
                            "provider_payload": provider_payload,
                        },
                    )
    except ValueError as error:
        return Response({"detail": str(error)}, status=status.HTTP_502_BAD_GATEWAY)
    return Response(_payment_order_status_data(payment_order))


def _payment_order_status_data(payment_order):
    return {
        "order_id": payment_order.provider_order_id,
        "status": payment_order.status,
        "payment_type": (
            "police_verification"
            if payment_order.police_verification_id
            else "booking"
        ),
        "booking_status": payment_order.booking.status if payment_order.booking_id else None,
        "amount": str(payment_order.amount),
        "currency": payment_order.currency,
        "paid_at": payment_order.paid_at,
        "payment_attempt_status": payment_order.provider_payload.get(
            "latest_payment_attempt_status",
        ),
    }


@csrf_exempt
@api_view(["POST"])
@permission_classes([AllowAny])
def cashfree_webhook(request):
    """Verify and process signed Cashfree payment events."""
    signature = request.headers.get("x-webhook-signature", "")
    timestamp = request.headers.get("x-webhook-timestamp", "")
    secret = settings.CASHFREE_WEBHOOK_SECRET
    if not signature or not timestamp or not secret:
        return Response({"detail": "Invalid webhook configuration."}, status=status.HTTP_401_UNAUTHORIZED)
    try:
        if abs(int(time.time()) - int(timestamp)) > 300:
            return Response({"detail": "Stale webhook."}, status=status.HTTP_401_UNAUTHORIZED)
    except ValueError:
        return Response({"detail": "Invalid webhook timestamp."}, status=status.HTTP_401_UNAUTHORIZED)
    signed_payload = f"{timestamp}{request.body.decode('utf-8')}".encode("utf-8")
    expected_signature = base64.b64encode(hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).digest()).decode("ascii")
    if not hmac.compare_digest(signature, expected_signature):
        return Response({"detail": "Invalid webhook signature."}, status=status.HTTP_401_UNAUTHORIZED)
    try:
        event = json.loads(request.body.decode("utf-8"))
        if not isinstance(event, dict):
            raise ValueError("Webhook payload must be an object.")
        order_id = event["data"]["order"]["order_id"]
        event_type = event.get("type", "")
    except (KeyError, TypeError, ValueError):
        return Response({"detail": "Invalid webhook payload."}, status=status.HTTP_400_BAD_REQUEST)
    if event_type in {"PAYMENT_SUCCESS_WEBHOOK", "PAYMENT_FAILED_WEBHOOK", "PAYMENT_FAILED"}:
        payment_data = event.get("data", {}).get("payment", {})
        if not isinstance(payment_data, dict):
            return Response(
                {"detail": "Invalid webhook payment data."},
                status=status.HTTP_400_BAD_REQUEST,
            )

    with transaction.atomic():
        order_reference = PaymentOrder.objects.filter(
            provider_order_id=order_id,
        ).values("id", "booking_id", "police_verification_id").first()
        if order_reference is None:
            return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)
        if order_reference["booking_id"]:
            Booking.objects.select_for_update().get(pk=order_reference["booking_id"])
        payment_order = PaymentOrder.objects.select_for_update().select_related(
            "booking", "booking__room", "booking__room__property",
        ).filter(pk=order_reference["id"]).first()
        if not payment_order:
            return Response({"detail": "Order not found."}, status=status.HTTP_404_NOT_FOUND)
        if not payment_order.booking_id and not payment_order.police_verification_id:
            return Response({"detail": "Order is missing its payment purpose."}, status=status.HTTP_409_CONFLICT)
        if event_type == "PAYMENT_SUCCESS_WEBHOOK":
            payment_data = event.get("data", {}).get("payment", {})
            provider_payload = {
                "order_id": order_id,
                "order_amount": payment_data.get("payment_amount"),
                "order_currency": payment_data.get("payment_currency"),
                "order_status": "PAID",
                "payment_time": payment_data.get("payment_time"),
            }
            try:
                reconcile_payment_order(payment_order, provider_payload)
            except ValueError as error:
                return Response({"detail": str(error)}, status=status.HTTP_400_BAD_REQUEST)
            if payment_order.status == "paid":
                if payment_order.police_verification_id:
                    complete_police_verification(payment_order)
                else:
                    booking = payment_order.booking
                    commission = (
                        payment_order.payment_request.commission_amount
                        if payment_order.payment_request_id
                        else commission_for_days(booking.room.image_plan, 30)
                    )
                    commission = max(commission, 0)
                    OwnerSettlement.objects.update_or_create(
                        payment_order=payment_order,
                        defaults={
                            "owner": booking.room.property.owner,
                            "gross_amount": payment_order.amount,
                            "commission_amount": commission,
                            "owner_amount": payment_order.amount - commission,
                            "status": (
                                "pending"
                                if (
                                    booking.status == "cancelled"
                                    or payment_order.provider_payload.get(
                                        "cancellation_review_required",
                                    )
                                    or payment_order.provider_payload.get(
                                        "booking_capacity_review_required",
                                    )
                                )
                                else "ready"
                            ),
                            "provider_payload": event,
                        },
                    )
        elif event_type in {"PAYMENT_FAILED_WEBHOOK", "PAYMENT_FAILED"}:
            order_status = str(
                event.get("data", {}).get("order", {}).get("order_status", "")
            ).upper()
            payment_data = event.get("data", {}).get("payment", {})
            payment_order.provider_payload = {
                **payment_order.provider_payload,
                "latest_payment_attempt_status": str(
                    payment_data.get("payment_status") or "FAILED"
                ).upper(),
            }
            if (
                payment_order.status not in {"paid", "cancelled"}
                and order_status != "PAID"
            ):
                payment_order.status = (
                    "failed"
                    if order_status in {"FAILED", "EXPIRED", "TERMINATED"}
                    else "created"
                )
        payment_order.provider_payload = {
            **payment_order.provider_payload,
            "latest_webhook": event,
        }
        payment_order.save(update_fields=["status", "paid_at", "provider_payload", "updated_at"])
    return Response({"status": "processed", "provider": "cashfree", "order_id": order_id})
