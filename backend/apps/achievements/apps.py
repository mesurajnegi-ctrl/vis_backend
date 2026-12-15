from django.apps import AppConfig


class AchievementsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.achievements"
    verbose_name = "Achievements"

    def ready(self):
        from . import signals  # noqa: F401
        from apps.common import cache_invalidation_signals  # noqa: F401
