"""Invalidate approved dashboard caches after committed model changes."""

from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from apps.achievements.models import AchievementPoint, BookingReward
from apps.bookings.models import Booking
from apps.common.api_cache import invalidate_api_cache
from apps.payments.models import OwnerSettlement, PaymentOrder, PaymentRequest
from apps.properties.models import Property, PropertyLocation, Room
from apps.users.models import KYC, User, UserKYC

USER_DASHBOARD = "user-dashboard"
OWNER_DASHBOARD = "owner-dashboard"
BOOKING_CALENDAR = "booking-calendar"
ADMIN_DASHBOARD = "admin-dashboard"
ACHIEVEMENT_SUMMARY = "achievement-summary"
RENT_PAYMENT_ACCESS = "rent-payment-access"


def _invalidate_after_commit(
    endpoints: tuple[str, ...],
    *,
    user_ids: tuple[int, ...] | None = None,
) -> None:
    transaction.on_commit(
        lambda: invalidate_api_cache(endpoints, user_ids=user_ids)
    )


def _user_endpoints(user_id: int | None) -> None:
    if user_id is not None:
        _invalidate_after_commit(
            (
                USER_DASHBOARD,
                OWNER_DASHBOARD,
                BOOKING_CALENDAR,
                ACHIEVEMENT_SUMMARY,
                RENT_PAYMENT_ACCESS,
            ),
            user_ids=(user_id,),
        )


def _invalidate_owner_dashboard(owner_id: int | None) -> None:
    if owner_id is None:
        _invalidate_after_commit((OWNER_DASHBOARD,))
        return
    _invalidate_after_commit(
        (OWNER_DASHBOARD,),
        user_ids=(owner_id,),
    )


def _owner_id_for_property(property_id: int | None) -> int | None:
    if property_id is None:
        return None
    return (
        Property.objects.filter(pk=property_id)
        .values_list("owner_id", flat=True)
        .first()
    )


def _owner_id_for_room(room_id: int | None) -> int | None:
    if room_id is None:
        return None
    return (
        Room.objects.filter(pk=room_id)
        .values_list("property__owner_id", flat=True)
        .first()
    )


def _renter_ids_for_property(property_id: int) -> tuple[int, ...]:
    return tuple(
        Booking.objects.filter(room__property_id=property_id)
        .values_list("user_id", flat=True)
        .distinct()
    )


def _renter_ids_for_room(room_id: int) -> tuple[int, ...]:
    return tuple(
        Booking.objects.filter(room_id=room_id)
        .values_list("user_id", flat=True)
        .distinct()
    )


@receiver(pre_save, sender=User)
def remember_user_cache_state(sender, instance, **kwargs):
    instance._api_cache_previous_state = (
        sender.objects.filter(pk=instance.pk)
        .values_list("role", "is_active", "is_staff", "name", "email")
        .first()
        if instance.pk
        else None
    )


@receiver(post_save, sender=User)
def invalidate_user_changes(sender, instance, created, **kwargs):
    previous = getattr(instance, "_api_cache_previous_state", None)
    current_access_state = (instance.role, instance.is_active, instance.is_staff)
    if created or previous is None:
        _invalidate_after_commit((ADMIN_DASHBOARD,))
        _user_endpoints(instance.pk)
        return

    if previous[:3] != current_access_state:
        _invalidate_after_commit((ADMIN_DASHBOARD,))
        _user_endpoints(instance.pk)

    if previous[3:] != (instance.name, instance.email):
        _user_endpoints(instance.pk)
        affected_owners = tuple(
            Booking.objects.filter(user_id=instance.pk)
            .values_list("room__property__owner_id", flat=True)
            .distinct()
        )
        if affected_owners:
            _invalidate_after_commit(
                (OWNER_DASHBOARD,),
                user_ids=affected_owners,
            )

        affected_renters = tuple(
            Booking.objects.filter(room__property__owner_id=instance.pk)
            .values_list("user_id", flat=True)
            .distinct()
        )
        if affected_renters:
            _invalidate_after_commit(
                (ACHIEVEMENT_SUMMARY,),
                user_ids=affected_renters,
            )


@receiver((post_save, post_delete), sender=Booking)
def invalidate_booking_changes(sender, instance, **kwargs):
    _invalidate_after_commit(
        (BOOKING_CALENDAR, ADMIN_DASHBOARD)
    )
    _invalidate_owner_dashboard(_owner_id_for_room(instance.room_id))
    _user_endpoints(instance.user_id)


@receiver((post_save, post_delete), sender=Property)
def invalidate_property_changes(sender, instance, **kwargs):
    _invalidate_after_commit(
        (BOOKING_CALENDAR, ADMIN_DASHBOARD)
    )
    _invalidate_owner_dashboard(instance.owner_id)
    affected_renters = _renter_ids_for_property(instance.pk)
    if affected_renters:
        _invalidate_after_commit(
            (USER_DASHBOARD, RENT_PAYMENT_ACCESS),
            user_ids=affected_renters,
        )


@receiver((post_save, post_delete), sender=PropertyLocation)
def invalidate_property_location_changes(sender, instance, **kwargs):
    _invalidate_owner_dashboard(
        _owner_id_for_property(instance.property_id)
    )


@receiver((post_save, post_delete), sender=Room)
def invalidate_room_changes(sender, instance, **kwargs):
    _invalidate_after_commit((BOOKING_CALENDAR, "house-previews", "public-rooms"))
    def invalidate_public_room_cache() -> None:
        try:
            from django.conf import settings
            from apps.common.api_cache import get_redis_client
            client = get_redis_client()
            pattern = f"{settings.REDIS_KEY_PREFIX}:public-rooms:*"
            keys = list(client.scan_iter(match=pattern, count=200))
            if keys:
                client.delete(*keys)
        except Exception:
            pass
    transaction.on_commit(invalidate_public_room_cache)
    _invalidate_owner_dashboard(_owner_id_for_property(instance.property_id))
    affected_renters = _renter_ids_for_room(instance.pk)
    if affected_renters:
        _invalidate_after_commit(
            (USER_DASHBOARD, RENT_PAYMENT_ACCESS),
            user_ids=affected_renters,
        )


@receiver((post_save, post_delete), sender=PaymentOrder)
def invalidate_payment_order_changes(sender, instance, **kwargs):
    _invalidate_after_commit(
        (USER_DASHBOARD, BOOKING_CALENDAR, RENT_PAYMENT_ACCESS),
        user_ids=(instance.user_id,),
    )


@receiver((post_save, post_delete), sender=PaymentRequest)
def invalidate_payment_request_changes(sender, instance, **kwargs):
    _invalidate_after_commit(
        (USER_DASHBOARD, BOOKING_CALENDAR, RENT_PAYMENT_ACCESS),
        user_ids=(instance.user_id,),
    )


@receiver((post_save, post_delete), sender=OwnerSettlement)
def invalidate_settlement_changes(sender, instance, **kwargs):
    _invalidate_owner_dashboard(instance.owner_id)


@receiver((post_save, post_delete), sender=AchievementPoint)
def invalidate_achievement_changes(sender, instance, **kwargs):
    _invalidate_after_commit(
        (ACHIEVEMENT_SUMMARY,),
        user_ids=(instance.user_id,),
    )


@receiver((post_save, post_delete), sender=BookingReward)
def invalidate_booking_reward_changes(sender, instance, **kwargs):
    _invalidate_after_commit(
        (ACHIEVEMENT_SUMMARY, USER_DASHBOARD, OWNER_DASHBOARD),
        user_ids=(instance.user_id,),
    )


@receiver((post_save, post_delete), sender=KYC)
@receiver((post_save, post_delete), sender=UserKYC)
def invalidate_verification_changes(sender, instance, **kwargs):
    _invalidate_after_commit((ADMIN_DASHBOARD,))
    _user_endpoints(instance.user_id)


@receiver(post_delete, sender=User)
def invalidate_deleted_user(sender, instance, **kwargs):
    _invalidate_after_commit((ADMIN_DASHBOARD,))
    _user_endpoints(instance.pk)
