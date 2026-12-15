from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation

from django.db.models import Q
from django.utils import timezone

from apps.properties.models import Property
from apps.users.models import User
from .models import OwnerMonthlyBonus, OwnerSettlement


def parse_bonus_month(value):
    if not value:
        today = timezone.localdate()
        return date(today.year, today.month, 1)
    try:
        year, month = (int(part) for part in value.split("-", maxsplit=1))
        return date(year, month, 1)
    except (AttributeError, TypeError, ValueError) as error:
        raise ValueError("month must be a valid YYYY-MM value.") from error


def _month_interval(month):
    next_month = date(
        month.year + (month.month == 12),
        1 if month.month == 12 else month.month + 1,
        1,
    )
    start = timezone.make_aware(
        datetime.combine(month, time.min),
        timezone.get_current_timezone(),
    )
    end = timezone.make_aware(
        datetime.combine(next_month, time.min),
        timezone.get_current_timezone(),
    )
    return start, end


def get_owner_payment_details(owner_id):
    return get_owner_payment_details_by_owner([owner_id]).get(owner_id, [])


def get_owner_payment_details_by_owner(owner_ids):
    details_by_owner = {owner_id: [] for owner_id in owner_ids}
    properties = Property.objects.filter(
        owner_id__in=details_by_owner,
    ).select_related("payment", "contact").order_by("owner_id", "id")
    for property_obj in properties:
        payment = getattr(property_obj, "payment", None)
        contact = getattr(property_obj, "contact", None)
        if not payment:
            details_by_owner[property_obj.owner_id].append({
                "property_name": property_obj.house_name,
                "bank_name": "",
                "branch_name": "",
                "account_holder": "",
                "account_number": "",
                "ifsc_code": "",
                "upi_id": "",
                "property_contact_phone": contact.phone if contact else "",
                "alternate_phone": contact.alternate_phone if contact else "",
                "is_verified": False,
            })
            continue
        details_by_owner[property_obj.owner_id].append({
            "property_name": property_obj.house_name,
            "bank_name": payment.bank_name,
            "branch_name": payment.branch_name,
            "account_holder": payment.account_holder,
            "account_number": payment.account_number,
            "ifsc_code": payment.ifsc_code,
            "upi_id": payment.upi_id or "",
            "property_contact_phone": contact.phone if contact else "",
            "alternate_phone": contact.alternate_phone if contact else "",
            "is_verified": payment.is_verified,
        })
    return details_by_owner


def build_owner_bonus_report(
    month,
    query="",
    minimum_collected=None,
    maximum_collected=None,
    owner_id=None,
):
    start, end = _month_interval(month)
    settlements = OwnerSettlement.objects.filter(
        status__in=("ready", "paid"),
        payment_order__status="paid",
        payment_order__paid_at__gte=start,
        payment_order__paid_at__lt=end,
    ).filter(
        Q(payment_order__payment_request__isnull=True)
        | Q(payment_order__payment_request__payment_type="rent")
    ).select_related(
        "owner",
        "payment_order",
        "payment_order__booking",
        "payment_order__booking__room",
        "payment_order__booking__room__property",
    ).order_by("owner_id", "payment_order__booking__room_id", "id")
    if owner_id is not None:
        settlements = settlements.filter(owner_id=owner_id)

    owners = {}
    room_totals = {}
    for settlement in settlements:
        owner = settlement.owner
        booking = settlement.payment_order.booking
        room = booking.room
        prop = room.property
        row = owners.get(owner.id)
        if row is None:
            row = {
                "owner_id": owner.id,
                "owner_name": owner.name or owner.email,
                "owner_email": owner.email,
                "owner_phone": owner.phone,
                "online_rent_collected": Decimal("0.00"),
                "platform_commission_collected": Decimal("0.00"),
                "bonus_amount": Decimal("0.00"),
                "admin_note": "",
                "month": month.isoformat(),
                "_property_names": "",
                "payout_account_count": 0,
                "room_breakdown": [],
            }
            owners[owner.id] = row
        row["online_rent_collected"] += settlement.gross_amount
        row["platform_commission_collected"] += settlement.commission_amount
        room_key = (owner.id, room.id)
        room_row = room_totals.setdefault(room_key, {
            "owner_id": owner.id,
            "property_name": prop.house_name,
            "room_number": room.room_number,
            "room_id": room.id,
            "online_rent_collected": Decimal("0.00"),
            "platform_commission_collected": Decimal("0.00"),
            "paid_order_count": 0,
        })
        room_row["online_rent_collected"] += settlement.gross_amount
        room_row["platform_commission_collected"] += settlement.commission_amount
        room_row["paid_order_count"] += 1

    properties_by_owner = Property.objects.filter(
        owner_id__in=owners,
    ).values_list("owner_id", "house_name", "payment__id").order_by("owner_id", "id")
    property_names = {owner_key: [] for owner_key in owners}
    payout_account_counts = {owner_key: 0 for owner_key in owners}
    for property_owner_id, house_name, payment_id in properties_by_owner:
        property_names[property_owner_id].append(house_name)
        if payment_id is not None:
            payout_account_counts[property_owner_id] += 1
    for owner_key, row in owners.items():
        row["_property_names"] = " ".join(property_names[owner_key])
        row["payout_account_count"] = payout_account_counts[owner_key]

    bonuses = OwnerMonthlyBonus.objects.filter(month=month, owner_id__in=owners)
    bonuses_by_owner = {bonus.owner_id: bonus for bonus in bonuses}
    room_rows_by_owner = {}
    for (room_owner_id, _), room_row in room_totals.items():
        room_rows_by_owner.setdefault(room_owner_id, []).append(room_row)
    for owner_id, row in owners.items():
        bonus = bonuses_by_owner.get(owner_id)
        if bonus:
            row["bonus_amount"] = bonus.bonus_amount
            row["admin_note"] = bonus.admin_note
        row["room_breakdown"] = room_rows_by_owner.get(owner_id, [])

    q = query.strip().casefold()
    report = []
    for row in owners.values():
        searchable = " ".join((
            row["owner_name"],
            row["owner_email"],
            row["owner_phone"],
            row["_property_names"],
        )).casefold()
        if q and q not in searchable:
            continue
        collected = row["online_rent_collected"]
        if minimum_collected is not None and collected < minimum_collected:
            continue
        if maximum_collected is not None and collected > maximum_collected:
            continue
        row.pop("_property_names")
        report.append(row)

    return sorted(report, key=lambda row: row["online_rent_collected"], reverse=True)


def parse_collection_range(value, field_name):
    if value in (None, ""):
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise ValueError(f"{field_name} must be a valid amount.") from error
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"{field_name} must be a non-negative amount.")
    return amount


def get_or_create_owner_bonus(owner, month, updated_by):
    return OwnerMonthlyBonus.objects.get_or_create(
        owner=owner,
        month=month,
        defaults={"updated_by": updated_by},
    )


def snapshot_monthly_owner_bonuses(month):
    """Ensure a monthly bonus record exists for every owner with online rent collections."""
    report = build_owner_bonus_report(month)
    created = 0
    for row in report:
        _, was_created = OwnerMonthlyBonus.objects.get_or_create(
            owner_id=row["owner_id"],
            month=month,
            defaults={"bonus_amount": Decimal("0.00")},
        )
        created += int(was_created)
    return created
