from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.core"
    label = "core"

    def ready(self) -> None:
        # Importing the module connects its Celery signal handlers.
        from apps.core import celery_signals  # noqa: F401
