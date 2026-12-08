from celery import shared_task


@shared_task(name="core.tasks.run_scheduled_erp_backup")
def run_scheduled_erp_backup():
    # Same path as the built-in timer: prunes old files, copies to the second
    # folder and records lastRunAt, so the timer won't take it a second time.
    from core.backup_scheduler import run_backup

    return run_backup(reason="celery").get("lastFile", "")
