"""Periodic valet-day cut-off, reminders, end-of-day alerts, and refund retries."""
from celery import shared_task


@shared_task(name="main.tasks.run_valet_day_maintenance")
def run_valet_day_maintenance():
    """Confirm or cancel days at cut-off, remind customers, alert support, retry refunds."""
    from main.services.valet_lifecycle import (
        process_cutoffs,
        retry_failed_refunds,
        send_end_of_day_alerts,
        send_valet_reminders,
    )

    return {
        "cutoffs": process_cutoffs(),
        "reminders": send_valet_reminders(),
        "alerts": send_end_of_day_alerts(),
        "refunds": retry_failed_refunds(),
    }
