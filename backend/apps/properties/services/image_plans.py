from decimal import Decimal

from apps.properties.models import ImagePlan


IMAGE_PLANS = {
    "free": {
        "max_images": 2,
        "daily_commission": Decimal("0.00"),
        "monthly_fixed": Decimal("0.00"),
    },
    "standard": {
        "max_images": 4,
        "daily_commission": Decimal("2.00"),
        "monthly_fixed": Decimal("60.00"),
    },
    "plus": {
        "max_images": 8,
        "daily_commission": Decimal("3.30"),
        "monthly_fixed": Decimal("100.00"),
    },
    "premium": {
        "max_images": 13,
        "daily_commission": Decimal("5.00"),
        "monthly_fixed": Decimal("150.00"),
    },
}


def _plan_values(plan):
    return {
        "max_images": plan.max_images,
        "daily_commission": plan.daily_commission,
        "monthly_fixed": plan.monthly_fixed,
    }


def get_image_plans():
    database_plans = list(ImagePlan.objects.filter(is_active=True))
    if database_plans:
        return {plan.code: _plan_values(plan) for plan in database_plans}
    return IMAGE_PLANS


def get_image_plan(plan_name):
    try:
        return get_image_plans()[plan_name]
    except KeyError:
        raise ValueError("Unsupported image plan.")


def commission_for_days(plan_name, days):
    """Return the one-time image-plan commission for a booking.

    The daily values are display equivalents only. The platform collects the
    corresponding fixed monthly image charge once per booked room.
    """
    return get_image_plan(plan_name)["monthly_fixed"]
