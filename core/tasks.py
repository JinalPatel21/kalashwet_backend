from pathlib import Path
import json
from celery import shared_task
from django.conf import settings as django_settings
from core.services.system import export_backup_payload


@shared_task(name="core.tasks.run_scheduled_erp_backup")
def run_scheduled_erp_backup():
    payload = export_backup_payload(kind="scheduled")
    backup_dir = Path(django_settings.MEDIA_ROOT) / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"kalashwet-erp-auto-{payload['exportedAt'][:10]}.json"
    target.write_text(json.dumps(payload, default=str), encoding="utf-8")
    return str(target)
