from django.apps import AppConfig


class OperationsConfig(AppConfig):
    name = 'operations'

    def ready(self):
        from operations.supplier_sync import connect

        connect()
