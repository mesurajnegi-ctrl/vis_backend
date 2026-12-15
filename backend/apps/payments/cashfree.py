"""Cashfree order operations shared by booking and payment endpoints."""

import json
import urllib.error
import urllib.parse
import urllib.request

from django.conf import settings

from apps.payments.models import OwnerSettlement, PaymentOrder
from apps.properties.services.image_plans import commission_for_days


class CashfreeOrderCancellationError(Exception):
    """A provider order could not be safely cancelled with its booking."""

    def __init__(self, detail, http_status):
        self.http_status = http_status
        super().__init__(detail)


class CashfreeOrderStatusError(Exception):
    """Cashfree order status could not be safely retrieved."""

    def __init__(self, detail, http_status):
        self.http_status = http_status
        super().__init__(detail)


def _decode_order_response(response):
    payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Cashfree order response must be a JSON object.")
    return payload


def _cashfree_order_request(method, order_id, payload=None):
    if not settings.CASHFREE_CLIENT_ID or not settings.CASHFREE_CLIENT_SECRET:
        raise CashfreeOrderCancellationError(
            "Payment provider is not configured; the booking was not cancelled.",
            503,
        )

    encoded_order_id = urllib.parse.quote(order_id, safe="")
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        f"{settings.CASHFREE_API_BASE_URL.rstrip('/')}/orders/{encoded_order_id}",
        data=body,
        headers={
            "Content-Type": "application/json",
            "x-client-id": settings.CASHFREE_CLIENT_ID,
            "x-client-secret": settings.CASHFREE_CLIENT_SECRET,
            "x-api-version": settings.CASHFREE_API_VERSION,
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return _decode_order_response(response)
    except urllib.error.HTTPError as error:
        if method == "PATCH":
            try:
                with urllib.request.urlopen(
                    _order_status_request(order_id),
                    timeout=10,
                ) as response:
                    return _decode_order_response(response)
            except (
                urllib.error.HTTPError,
                urllib.error.URLError,
                TimeoutError,
                UnicodeDecodeError,
                ValueError,
            ) as status_error:
                raise CashfreeOrderCancellationError(
                    "Cashfree could not verify the order status; the booking was not cancelled.",
                    502,
                ) from status_error
        raise CashfreeOrderCancellationError(
            "Cashfree could not confirm the order cancellation; the booking was not cancelled.",
            502,
        ) from error
    except (
        urllib.error.URLError,
        TimeoutError,
        UnicodeDecodeError,
        ValueError,
    ) as error:
        raise CashfreeOrderCancellationError(
            "Cashfree is unavailable; the booking was not cancelled.",
            502,
        ) from error


def _order_status_request(order_id):
    encoded_order_id = urllib.parse.quote(order_id, safe="")
    return urllib.request.Request(
        f"{settings.CASHFREE_API_BASE_URL.rstrip('/')}/orders/{encoded_order_id}",
        headers={
            "x-client-id": settings.CASHFREE_CLIENT_ID,
            "x-client-secret": settings.CASHFREE_CLIENT_SECRET,
            "x-api-version": settings.CASHFREE_API_VERSION,
        },
        method="GET",
    )


def fetch_cashfree_order(order_id):
    if not settings.CASHFREE_CLIENT_ID or not settings.CASHFREE_CLIENT_SECRET:
        raise CashfreeOrderStatusError("Payment provider is not configured.", 503)
    try:
        with urllib.request.urlopen(_order_status_request(order_id), timeout=10) as response:
            return _decode_order_response(response)
    except (
        urllib.error.HTTPError,
        urllib.error.URLError,
        TimeoutError,
        UnicodeDecodeError,
        ValueError,
    ) as error:
        raise CashfreeOrderStatusError(
            "Payment provider order status is unavailable.",
            502,
        ) from error


def terminate_cashfree_order(payment_order):
    """Terminate a stale verification checkout before issuing a corrected fee."""
    if not payment_order.police_verification_id:
        raise ValueError("Only police verification orders can be replaced this way.")
    try:
        provider_order = _cashfree_order_request(
            "PATCH",
            payment_order.provider_order_id,
            {"order_status": "TERMINATED"},
        )
    except CashfreeOrderCancellationError as error:
        raise CashfreeOrderCancellationError(
            "Cashfree could not safely replace the previous verification checkout.",
            error.http_status,
        ) from error
    from apps.payments.views._shared import validate_provider_order_details

    validate_provider_order_details(
        payment_order,
        provider_order,
        require_amount_and_currency=True,
    )
    return provider_order


def _record_provider_paid_order_for_review(payment_order, provider_order):
    from apps.payments.views._shared import reconcile_payment_order

    try:
        reconcile_payment_order(payment_order, provider_order)
    except ValueError as error:
        raise CashfreeOrderCancellationError(
            "Cashfree order details did not match the local payment; admin review is required.",
            502,
        ) from error

    payment_order.provider_payload = {
        **payment_order.provider_payload,
        "latest_order": provider_order,
        "cancellation_review_required": True,
    }
    payment_order.save(
        update_fields=["status", "paid_at", "provider_payload", "updated_at"],
    )

    if payment_order.status != "paid":
        return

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
            "status": "pending",
            "provider_payload": provider_order,
        },
    )


def cancel_open_payment_orders(booking, *, allow_paid_cancellation=False):
    """Terminate open orders and optionally allow paid cancellation for review."""
    payment_orders = PaymentOrder.objects.select_for_update().filter(
        booking=booking,
    ).order_by("id")
    termination_pending = False
    for payment_order in payment_orders.filter(status="created"):
        provider_order = _cashfree_order_request(
            "PATCH",
            payment_order.provider_order_id,
            {"order_status": "TERMINATED"},
        )
        provider_status = str(provider_order.get("order_status", "")).upper()
        payment_order.provider_payload = {
            **payment_order.provider_payload,
            "latest_order": provider_order,
        }
        if provider_status == "TERMINATED":
            payment_order.status = "cancelled"
        elif provider_status == "EXPIRED":
            payment_order.status = "failed"
        elif provider_status == "PAID":
            _record_provider_paid_order_for_review(payment_order, provider_order)
        else:
            payment_order.save(update_fields=["provider_payload", "updated_at"])
            termination_pending = True
            continue
        payment_order.save(update_fields=["status", "provider_payload", "updated_at"])

    paid_orders = list(payment_orders.filter(status="paid"))
    if paid_orders:
        for payment_order in paid_orders:
            if payment_order.provider_payload.get("cancellation_review_required"):
                continue
            payment_order.provider_payload = {
                **payment_order.provider_payload,
                "cancellation_review_required": True,
            }
            payment_order.save(update_fields=["provider_payload", "updated_at"])
        OwnerSettlement.objects.filter(
            payment_order__in=paid_orders,
            status="ready",
        ).update(status="pending")
        if not allow_paid_cancellation:
            raise CashfreeOrderCancellationError(
                "This booking has a successful payment and requires admin review before cancellation.",
                409,
            )
    if termination_pending:
        raise CashfreeOrderCancellationError(
            "Cashfree has not confirmed order termination; retry cancellation after checking payment status.",
            409,
        )
