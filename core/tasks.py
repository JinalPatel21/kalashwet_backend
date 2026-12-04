from celery import shared_task
from core.services.system import export_backup_payload, write_backup_file


@shared_task(name="core.tasks.run_scheduled_erp_backup")
def run_scheduled_erp_backup():
    return str(write_backup_file(export_backup_payload(kind="scheduled")))
