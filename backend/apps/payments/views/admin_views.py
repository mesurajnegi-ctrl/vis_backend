"""Administrative payment review, invoice, bonus, and payout endpoints."""

from decimal import Decimal
from io import BytesIO

from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.bookings.models import Booking
from apps.payments.models import (
    OwnerChargeInvoice,
    OwnerSettlement,
    PaymentOrder,
    PaymentRequest,
)
from apps.payments.ownerBonusReport import (
    build_owner_bonus_report,
    get_or_create_owner_bonus,
)
from apps.users.models import User
from apps.users.admin_audit import record_admin_action

from ._shared import (
    bonus_month_response,
    is_admin,
    owner_charge_invoice_data,
    owner_settlement_data,
    payment_request_data,
)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def admin_payment_generation_control(request):
    """Search and paginate payment requests for administrative review."""
    if not is_admin(request.user):
        return Response({"detail": "Admin access required."}, status=status.HTTP_403_FORBIDDEN)

    try:
        page_number = max(int(request.query_params.get("page", 1)), 1)
        page_size = min(max(int(request.query_params.get("page_size", 20)), 1), 100)
    except (TypeError, ValueError):
        return Response({"detail": "Page values must be valid integers."}, status=status.HTTP_400_BAD_REQUEST)

    query = str(request.query_params.get("q", "")).strip()
    queryset = PaymentRequest.objects.select_related(
        "user", "room", "room__property", "booking"
    ).order_by("-created_at")
    if query:
        queryset = queryset.filter(
            Q(user__name__icontains=query)
            | Q(user__email__icontains=query)
            | Q(user__phone__icontains=query)
            | Q(room__room_type__icontains=query)
            | Q(room__property__house_name__icontains=query)
            | Q(payment_type__icontains=query)
        )
    if request.query_params.get("status"):
        queryset = queryset.filter(status=request.query_params["status"])
    if request.query_params.get("payment_type"):
        queryset = queryset.filter(payment_type=request.query_params["payment_type"])

    page = Paginator(queryset, page_size).get_page(page_number)
    return Response({
        "results": [payment_request_data(item) for item in page.object_list],
        "pagination": {
            "page": page.number,
            "pages": page.paginator.num_pages,
            "total": page.paginator.count,
            "page_size": page_size,
        },
    })


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def admin_pending_payment_orders(request):
    """List unpaid provider orders for the admin operations panel."""
    if not is_admin(request.user):
        return Response({"detail": "Admin access required."}, status=status.HTTP_403_FORBIDDEN)
    orders = PaymentOrder.objects.filter(status="created").select_related(
        "user", "booking", "booking__room", "booking__room__property", "payment_request"
    ).order_by("created_at", "id")
    return Response([
        {
            "id": order.id,
            "order_id": order.provider_order_id,
            "user_name": order.user.name or order.user.email,
            "user_email": order.user.email,
            "booking_id": order.booking_id,
            "property_name": order.booking.room.property.house_name if order.booking_id else None,
            "room_number": order.booking.room.room_number if order.booking_id else None,
            "payment_type": (
                order.payment_request.payment_type
                if order.payment_request_id
                else "police_verification"
                if order.police_verification_id
                else "rent"
            ),
            "amount": order.amount,
            "currency": order.currency,
            "status": order.status,
            "created_at": order.created_at,
        }
        for order in orders
    ])


@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
@transaction.atomic
def admin_owner_charge_invoices(request, invoice_id=None):
    """List invoices or mark one as paid/waived with an audit note."""
    if not is_admin(request.user):
        return Response({"detail": "Admin access required."}, status=status.HTTP_403_FORBIDDEN)
    queryset = OwnerChargeInvoice.objects.select_related("owner").prefetch_related("line_items")
    if request.method == "GET":
        if request.query_params.get("status"):
            queryset = queryset.filter(status=request.query_params["status"])
        query = str(request.query_params.get("q", "")).strip()
        if query:
            queryset = queryset.filter(
                Q(owner__name__icontains=query)
                | Q(owner__email__icontains=query)
                | Q(invoice_number__icontains=query)
            )
        return Response([owner_charge_invoice_data(invoice) for invoice in queryset])

    invoice = queryset.select_for_update().filter(id=invoice_id).first()
    if not invoice:
        return Response({"detail": "Owner charge invoice not found."}, status=status.HTTP_404_NOT_FOUND)
    previous_status = invoice.status
    next_status = str(request.data.get("status", "")).strip().lower()
    if next_status == "paid":
        payment_reference = str(request.data.get("payment_reference", "")).strip()
        if not payment_reference:
            return Response(
                {"detail": "A payment reference is required to mark this invoice paid."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        invoice.payment_reference = payment_reference[:120]
        invoice.paid_at = timezone.now()
    elif next_status == "waived":
        admin_note = str(request.data.get("admin_note", "")).strip()
        if not admin_note:
            return Response(
                {"detail": "A reason is required to waive this invoice."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        invoice.admin_note = admin_note[:2000]
        invoice.paid_at = None
    else:
        return Response(
            {"detail": "Status must be paid or waived."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    invoice.status = next_status
    invoice.save(
        update_fields=[
            "status",
            "payment_reference",
            "admin_note",
            "paid_at",
            "updated_at",
        ]
    )
    record_admin_action(
        actor=request.user,
        action="owner_charge_invoice.status_updated",
        target_type="owner_charge_invoice",
        target_id=invoice.id,
        changes={
            "status": {"from": previous_status, "to": invoice.status},
            "payment_reference_provided": bool(invoice.payment_reference),
        },
    )
    return Response(owner_charge_invoice_data(invoice))


@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
@transaction.atomic
def admin_monthly_owner_bonuses(request, owner_id=None):
    """Read bonus reports and update a specific owner's approved bonus."""
    if not is_admin(request.user):
        return Response({"detail": "Admin access required."}, status=status.HTTP_403_FORBIDDEN)
    parsed, error = bonus_month_response(request)
    if error:
        return error
    month, minimum, maximum = parsed

    if request.method == "PATCH":
        if owner_id is None:
            return Response({"detail": "Owner ID is required."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            amount = Decimal(str(request.data.get("bonus_amount", "")))
        except (ArithmeticError, TypeError, ValueError):
            return Response({"detail": "bonus_amount must be a valid amount."}, status=status.HTTP_400_BAD_REQUEST)
        if not amount.is_finite() or amount < 0:
            return Response({"detail": "bonus_amount must be a non-negative amount."}, status=status.HTTP_400_BAD_REQUEST)
        if amount > Decimal("9999999999.99") or amount.quantize(Decimal("0.01")) != amount:
            return Response(
                {"detail": "bonus_amount must be at most 9,999,999,999.99 with no more than two decimal places."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        note = str(request.data.get("admin_note", "")).strip()
        if len(note) > 500:
            return Response({"detail": "admin_note must be 500 characters or fewer."}, status=status.HTTP_400_BAD_REQUEST)
        report = build_owner_bonus_report(month, owner_id=owner_id)
        owner_report = next((row for row in report if row["owner_id"] == owner_id), None)
        if owner_report is None:
            return Response(
                {"detail": "Owner has no online rent collections for the selected month."},
                status=status.HTTP_404_NOT_FOUND,
            )
        owner = User.objects.filter(pk=owner_id, role="owner").first()
        if not owner:
            return Response({"detail": "Owner was not found."}, status=status.HTTP_404_NOT_FOUND)
        bonus, created = get_or_create_owner_bonus(owner, month, request.user)
        previous_amount = str(bonus.bonus_amount) if not created else "0.00"
        bonus.bonus_amount = amount
        bonus.admin_note = note
        bonus.updated_by = request.user
        bonus.save(update_fields=["bonus_amount", "admin_note", "updated_by", "updated_at"])
        record_admin_action(
            actor=request.user,
            action="owner_monthly_bonus.updated",
            target_type="owner_monthly_bonus",
            target_id=bonus.id,
            changes={
                "owner_id": owner.id,
                "month": month.isoformat(),
                "bonus_amount": {
                    "from": previous_amount,
                    "to": str(bonus.bonus_amount),
                },
            },
        )
        owner_report["bonus_amount"] = bonus.bonus_amount
        owner_report["admin_note"] = bonus.admin_note
        return Response(owner_report)

    query = str(request.query_params.get("q", ""))
    return Response(
        build_owner_bonus_report(
            month,
            query=query,
            minimum_collected=minimum,
            maximum_collected=maximum,
        )
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def admin_monthly_owner_bonus_excel(request):
    """Export bonus, payout-account, and room-collection reports to Excel."""
    if not is_admin(request.user):
        return Response({"detail": "Admin access required."}, status=status.HTTP_403_FORBIDDEN)
    parsed, error = bonus_month_response(request)
    if error:
        return error
    month, minimum, maximum = parsed
    report = build_owner_bonus_report(
        month,
        query=str(request.query_params.get("q", "")),
        minimum_collected=minimum,
        maximum_collected=maximum,
    )

    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
    except ImportError:
        return Response(
            {"detail": "Excel export is unavailable because the openpyxl dependency is missing."},
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
        )

    def append_row(sheet, values):
        row = []
        for value in values:
            if isinstance(value, str) and value.lstrip()[:1] in {"=", "+", "-", "@"}:
                value = f"'{value}"
            row.append(value)
        sheet.append(row)

    workbook = Workbook()
    owners_sheet = workbook.active
    owners_sheet.title = "Owner bonuses"
    append_row(owners_sheet, [
        "Owner ID", "Owner name", "Owner phone", "Owner email", "Month",
        "Online rent collected (INR)", "Platform commission collected (INR)",
        "Bonus amount (INR)", "Admin note",
    ])

    accounts_sheet = workbook.create_sheet("Payout account details")
    append_row(accounts_sheet, [
        "Owner ID", "Owner name", "Owner phone", "Owner email", "Property",
        "Property contact phone", "Alternate phone", "Account holder", "Bank name",
        "Branch", "Account number", "IFSC", "UPI ID", "Payment details verified",
    ])

    rooms_sheet = workbook.create_sheet("Room collections")
    append_row(rooms_sheet, [
        "Owner ID", "Owner name", "Month", "Property", "Room number", "Room ID",
        "Online rent collected (INR)", "Platform commission collected (INR)",
        "Paid orders",
    ])

    from apps.payments.ownerBonusReport import get_owner_payment_details_by_owner

    payment_details_by_owner = get_owner_payment_details_by_owner(
        [owner["owner_id"] for owner in report]
    )

    for owner in report:
        append_row(owners_sheet, [
            owner["owner_id"], owner["owner_name"], owner["owner_phone"],
            owner["owner_email"], month, float(owner["online_rent_collected"]),
            float(owner["platform_commission_collected"]), float(owner["bonus_amount"]),
            owner["admin_note"],
        ])
        for detail in payment_details_by_owner.get(owner["owner_id"], []):
            append_row(accounts_sheet, [
                owner["owner_id"], owner["owner_name"], owner["owner_phone"],
                owner["owner_email"], detail["property_name"],
                detail["property_contact_phone"], detail["alternate_phone"],
                detail["account_holder"], detail["bank_name"], detail["branch_name"],
                detail["account_number"], detail["ifsc_code"], detail["upi_id"],
                "Yes" if detail["is_verified"] else "No",
            ])
        for room in owner["room_breakdown"]:
            append_row(rooms_sheet, [
                owner["owner_id"], owner["owner_name"], month,
                room["property_name"], room["room_number"], room["room_id"],
                float(room["online_rent_collected"]),
                float(room["platform_commission_collected"]), room["paid_order_count"],
            ])

    header_fill = PatternFill("solid", fgColor="172033")
    for sheet in workbook.worksheets:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell in sheet[1]:
            cell.font = Font(color="FFFFFF", bold=True)
            cell.fill = header_fill
        for column in sheet.columns:
            width = min(max(max(len(str(cell.value or "")) for cell in column) + 2, 12), 38)
            sheet.column_dimensions[column[0].column_letter].width = width

    output = BytesIO()
    workbook.save(output)
    response = HttpResponse(
        output.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="owner-bonus-{month:%Y-%m}.xlsx"'
    response["Cache-Control"] = "no-store"
    return response


@api_view(["GET", "PATCH"])
@permission_classes([IsAuthenticated])
@transaction.atomic
def admin_owner_pay_status(request, settlement_id=None):
    """List owner settlements or update one settlement's payout status."""
    if not is_admin(request.user):
        return Response({"detail": "Admin access required."}, status=status.HTTP_403_FORBIDDEN)

    queryset = OwnerSettlement.objects.select_related(
        "payment_order", "payment_order__booking", "payment_order__booking__user",
        "payment_order__booking__room__property",
    )
    if request.method == "GET":
        query = str(request.query_params.get("q", "")).strip()
        if query:
            queryset = queryset.filter(
                Q(owner__name__icontains=query)
                | Q(owner__email__icontains=query)
                | Q(payment_order__booking__room__property__house_name__icontains=query)
                | Q(payment_order__provider_order_id__icontains=query)
            )
        if request.query_params.get("status"):
            queryset = queryset.filter(status=request.query_params["status"])
        return Response([owner_settlement_data(item) for item in queryset[:200]])

    settlement_reference = OwnerSettlement.objects.filter(
        id=settlement_id,
    ).values("payment_order_id", "payment_order__booking_id").first()
    if not settlement_reference:
        return Response({"detail": "Owner settlement not found."}, status=status.HTTP_404_NOT_FOUND)
    Booking.objects.select_for_update().get(
        pk=settlement_reference["payment_order__booking_id"],
    )
    payment_order = PaymentOrder.objects.select_for_update().get(
        pk=settlement_reference["payment_order_id"],
    )
    settlement = OwnerSettlement.objects.select_for_update().filter(
        id=settlement_id,
    ).first()
    if not settlement:
        return Response({"detail": "Owner settlement not found."}, status=status.HTTP_404_NOT_FOUND)
    previous_status = settlement.status
    next_status = str(request.data.get("status", "")).strip().lower()
    if next_status not in {"ready", "paid", "failed", "refunded"}:
        return Response(
            {"detail": "Status must be ready, paid, failed, or refunded."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    cancellation_review = payment_order.provider_payload.get(
        "cancellation_review",
        {},
    )
    requires_admin_review = bool(
        payment_order.provider_payload.get("cancellation_review_required")
        and not cancellation_review.get("resolved_at")
    )
    review_action = str(request.data.get("review_action", "")).strip()
    review_note = str(request.data.get("review_note", "")).strip()
    refund_reference = str(request.data.get("refund_reference", "")).strip()
    if requires_admin_review:
        if next_status == "ready" and review_action != "retain_booking":
            return Response(
                {
                    "detail": (
                        "Use review_action='retain_booking' with a review_note "
                        "only after confirming the booking remains active."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if next_status == "refunded" and (
            review_action != "refund_confirmed" or not refund_reference
        ):
            return Response(
                {
                    "detail": (
                        "Use review_action='refund_confirmed' and provide "
                        "refund_reference after completing the refund in Cashfree."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if next_status not in {"ready", "refunded"}:
            return Response(
                {
                    "detail": (
                        "Resolve this settlement as ready after retaining the "
                        "booking, or refunded after confirming a Cashfree refund."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(review_note) > 500 or len(refund_reference) > 120:
            return Response(
                {"detail": "Review note or refund reference exceeds its maximum length."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if next_status == "ready" and not review_note:
            return Response(
                {"detail": "A review_note is required when retaining the booking."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if (
            next_status == "ready"
            and payment_order.booking.status == "cancelled"
        ):
            return Response(
                {
                    "detail": (
                        "A cancelled booking cannot be released for owner payout. "
                        "Complete and record the refund instead."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )
    elif next_status == "refunded":
        return Response(
            {"detail": "Only settlements requiring cancellation review can be marked refunded."},
            status=status.HTTP_400_BAD_REQUEST,
        )
    settlement.status = next_status
    if next_status == "paid":
        settlement.paid_at = timezone.now()
    elif next_status != "refunded":
        settlement.paid_at = None
    settlement.provider_payload = {
        **settlement.provider_payload,
        "admin_update": {
            "status": next_status,
            "admin_id": request.user.id,
            "updated_at": timezone.now().isoformat(),
        },
    }
    settlement.save(update_fields=["status", "paid_at", "provider_payload", "updated_at"])
    if requires_admin_review:
        payment_order.provider_payload = {
            **payment_order.provider_payload,
            "cancellation_review": {
                "action": review_action,
                "review_note": review_note,
                "refund_reference": refund_reference,
                "admin_id": request.user.id,
                "resolved_at": timezone.now().isoformat(),
            },
        }
        payment_order.save(update_fields=["provider_payload", "updated_at"])
    record_admin_action(
        actor=request.user,
        action="owner_settlement.status_updated",
        target_type="owner_settlement",
        target_id=settlement.id,
        changes={
            "status": {"from": previous_status, "to": settlement.status},
            "review_action": review_action or None,
            "booking_id": payment_order.booking_id,
        },
    )
    return Response(owner_settlement_data(settlement))
