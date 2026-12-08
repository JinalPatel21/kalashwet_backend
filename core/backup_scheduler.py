"""Automatic backup without Celery (#8).

The desktop app runs only Django, so the Celery beat schedule never fires
there. This module runs a small timer thread inside the Django server:

* Every few minutes it checks the schedule saved in settings
  (``backupSchedule``: enabled, DAILY / WEEKLY, hour, minute).
* If the backup time has passed and no backup was taken since, it writes one.
  So if the PC was off at 11 pm, the backup is taken soon after the next start.
* It keeps the newest ``keepLast`` files and can also copy each backup to a
  second folder (pen drive, other disk, Google Drive folder).
* A Postgres lock makes sure only one server takes the backup, even with two
  PCs or a Celery worker running at the same time.
"""
import logging
import os
import shutil
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings as django_settings
from django.db import close_old_connections, connection, transaction
from django.utils import timezone

log = logging.getLogger(__name__)

LOCK_KEY = 72_610_801  # any fixed number; used for pg_try_advisory_xact_lock
FILE_PREFIX = "kalashwet-erp-auto-"
CHECK_EVERY_SECONDS = 5 * 60
FIRST_CHECK_AFTER_SECONDS = 90
DEFAULT_KEEP = 30
KEEP_IN_DATABASE = 3  # full copies kept inside the database (files are the real backups)

_started = False


# ------------------------------------------------------------- settings ----

def schedule_config():
    from core.services.settings import get_settings_data

    cfg = dict(get_settings_data().get("backupSchedule") or {})
    frequency = str(cfg.get("frequency") or "DAILY").upper()
    return {
        **cfg,
        "enabled": bool(cfg.get("enabled", False)),
        "frequency": frequency if frequency in ("DAILY", "WEEKLY") else "DAILY",
        "hour": min(23, max(0, int(cfg.get("hour", 23) or 0))),
        "minute": min(59, max(0, int(cfg.get("minute", 0) or 0))),
        "weekday": min(6, max(0, int(cfg.get("weekday", 6) or 0))),  # 0 = Monday ... 6 = Sunday
        "keepLast": max(1, int(cfg.get("keepLast", DEFAULT_KEEP) or DEFAULT_KEEP)),
        "copyToFolder": str(cfg.get("copyToFolder") or "").strip(),
    }


def _save_status(**changes):
    from core.services.settings import get_settings_record
    from core.base import now_iso

    record = get_settings_record()
    data = dict(record.data or {})
    status = dict(data.get("backupSchedule") or {})
    status.update(changes, updatedAt=now_iso())
    data["backupSchedule"] = status
    record.data = data
    record.save(update_fields=["data", "updated_at"])
    return status


def _parse(value):
    if not value:
        return None
    try:
        when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if timezone.is_aware(when) else timezone.make_aware(when)


def last_slot(cfg, now=None):
    """The most recent planned backup time at or before now."""
    now = timezone.localtime(now or timezone.now())
    slot = now.replace(hour=cfg["hour"], minute=cfg["minute"], second=0, microsecond=0)
    if cfg["frequency"] == "WEEKLY":
        slot -= timedelta(days=(slot.weekday() - cfg["weekday"]) % 7)
    if slot > now:
        slot -= timedelta(days=7 if cfg["frequency"] == "WEEKLY" else 1)
    return slot


def next_slot(cfg, now=None):
    return last_slot(cfg, now) + timedelta(days=7 if cfg["frequency"] == "WEEKLY" else 1)


def is_due(cfg, now=None):
    if not cfg["enabled"]:
        return False
    last_run = _parse(cfg.get("lastRunAt"))
    return last_run is None or last_run < last_slot(cfg, now)


# --------------------------------------------------------------- backup ----

def _prune(folder, keep):
    files = sorted(Path(folder).glob(f"{FILE_PREFIX}*.json"), key=lambda p: p.name, reverse=True)
    for old in files[keep:]:
        try:
            old.unlink()
        except OSError:
            log.warning("Could not delete old backup %s", old)


def _prune_database_copies():
    """Each backup also stores a full copy in the database; keep only the newest few."""
    from core.models import SystemBackupSnapshot

    keep = list(SystemBackupSnapshot.objects.filter(kind="scheduled")
                .order_by("-created_at").values_list("pk", flat=True)[:KEEP_IN_DATABASE])
    SystemBackupSnapshot.objects.filter(kind="scheduled").exclude(pk__in=keep).delete()


def run_backup(reason="scheduled"):
    """Take a backup now, copy it to the second folder, prune old ones and save the status."""
    from core.services.system import export_backup_payload, write_backup_file
    from core.base import now_iso

    cfg = schedule_config()
    started = now_iso()
    try:
        target = write_backup_file(export_backup_payload(kind="scheduled"))
        _prune(target.parent, cfg["keepLast"])
        _prune_database_copies()
    except Exception as exc:  # noqa: BLE001 - record the failure for the screen
        log.exception("Automatic backup failed")
        return _save_status(lastAttemptAt=started, lastError=f"Backup failed: {exc}"[:300])

    copy_error, copied_to = "", ""
    if cfg["copyToFolder"]:
        try:
            folder = Path(cfg["copyToFolder"])
            if not folder.is_dir():
                raise OSError(f"folder {folder} not found (is the pen drive / disk connected?)")
            shutil.copy2(target, folder / target.name)
            _prune(folder, cfg["keepLast"])
            copied_to = str(folder / target.name)
        except OSError as exc:
            copy_error = f"Saved on this PC, but the copy failed: {exc}"[:300]
            log.warning(copy_error)
    return _save_status(lastRunAt=started, lastAttemptAt=started, lastFile=target.name,
                        lastFileSize=target.stat().st_size, lastCopy=copied_to, lastReason=reason,
                        lastError=copy_error)


def run_if_due(now=None):
    """Take the backup if it is due. Returns the new status, or None when nothing was done."""
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cur:
                cur.execute("SELECT pg_try_advisory_xact_lock(%s)", [LOCK_KEY])
                if not cur.fetchone()[0]:
                    return None  # another server is taking it right now
        cfg = schedule_config()
        if not is_due(cfg, now):
            return None
        return run_backup()


def backup_status():
    """Schedule plus the facts the screen shows: next time, files on disk, warnings."""
    cfg = schedule_config()
    folder = Path(django_settings.BACKUP_ROOT)
    files = sorted(folder.glob(f"{FILE_PREFIX}*.json"), key=lambda p: p.name, reverse=True) if folder.is_dir() else []
    last_run = _parse(cfg.get("lastRunAt"))
    stale = cfg["enabled"] and (last_run is None or timezone.now() - last_run > timedelta(days=8 if cfg["frequency"] == "WEEKLY" else 2))
    return {
        **cfg,
        "folder": str(folder),
        "nextRunAt": next_slot(cfg).isoformat() if cfg["enabled"] else "",
        "timerRunning": _started,
        "files": [{"name": f.name, "size": f.stat().st_size,
                   "modifiedAt": timezone.make_aware(datetime.fromtimestamp(f.stat().st_mtime)).isoformat()}
                  for f in files[:10]],
        "fileCount": len(files),
        "stale": bool(stale),
    }


def backup_file_path(name):
    """Full path of one backup file, refusing anything outside the backup folder."""
    folder = Path(django_settings.BACKUP_ROOT).resolve()
    target = (folder / str(name)).resolve()
    if target.parent != folder or not target.name.startswith(FILE_PREFIX) or not target.is_file():
        return None
    return target


# ---------------------------------------------------------------- timer ----

def _loop():
    import time

    time.sleep(FIRST_CHECK_AFTER_SECONDS)
    while True:
        try:
            close_old_connections()
            run_if_due()
        except Exception:  # noqa: BLE001 - never let the timer die
            log.exception("Backup timer check failed")
        finally:
            close_old_connections()
        time.sleep(CHECK_EVERY_SECONDS)


def should_start():
    """Only inside a running web server, never in tests, migrate or shell."""
    flag = os.environ.get("ERP_BACKUP_TIMER", "").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return False
    if flag in ("1", "true", "yes", "on"):
        return True
    argv = " ".join(sys.argv).lower()
    if "runserver" in argv:
        # With the auto-reloader Django runs twice; only the child serves.
        return "--noreload" in argv or os.environ.get("RUN_MAIN") == "true"
    return any(name in argv for name in ("kalashwet-server", "waitress", "gunicorn", "uvicorn", "daphne"))


def start_timer():
    global _started
    if _started or not should_start():
        return False
    _started = True
    threading.Thread(target=_loop, name="erp-backup-timer", daemon=True).start()
    log.info("Automatic backup timer started")
    return True
