from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from apps.bookings.models import Booking
from apps.properties.models import Room

from .services import award_booking_success, award_room_published


@receiver(pre_save, sender=Booking)
def remember_booking_status(sender, instance, **kwargs):
    instance._achievement_previous_status = (
        sender.objects.filter(pk=instance.pk)
        .values_list("status", flat=True)
        .first()
        if instance.pk
        else None
    )


@receiver(post_save, sender=Booking)
def award_confirmed_booking(sender, instance, created, **kwargs):
    if instance.status == "confirmed" and (
        created or getattr(instance, "_achievement_previous_status", None) != "confirmed"
    ):
        award_booking_success(instance)


@receiver(post_save, sender=Room)
def award_active_room_publish(sender, instance, created, **kwargs):
    previously_active = getattr(instance, "_achievement_previously_active", False)
    if instance.is_active and (created or not previously_active):
        award_room_published(instance)


@receiver(pre_save, sender=Room)
def remember_room_publish_state(sender, instance, **kwargs):
    instance._achievement_previously_active = (
        sender.objects.filter(pk=instance.pk)
        .values_list("is_active", flat=True)
        .first()
        if instance.pk
        else False
    )
