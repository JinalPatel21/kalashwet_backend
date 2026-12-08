from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "core"

    def ready(self):
        # Automatic backup timer (#8): runs only inside a web server process.
        from core.backup_scheduler import start_timer

        start_timer()
