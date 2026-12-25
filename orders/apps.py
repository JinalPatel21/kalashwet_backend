from django.apps import AppConfig


class OrdersConfig(AppConfig):
    name = 'orders'

    def ready(self):
        from . import signals  # noqa: F401  (website ↔ ERP order sync)
