"""Every CELERY_BEAT_SCHEDULE entry must name a registered Celery task."""
from __future__ import annotations

from django.conf import settings
from django.test import SimpleTestCase


class CeleryBeatScheduleTests(SimpleTestCase):
    def test_every_beat_schedule_task_is_registered(self):
        # Import the app package so shared_task registrations are loaded.
        import main.tasks  # noqa: F401
        from prisma.celery import app

        app.loader.import_default_modules()
        registered = set(app.tasks.keys())

        schedule = getattr(settings, "CELERY_BEAT_SCHEDULE", None) or {}
        self.assertTrue(schedule, "CELERY_BEAT_SCHEDULE should not be empty")

        missing = []
        for entry_name, entry in schedule.items():
            task_name = entry.get("task")
            self.assertTrue(task_name, f"Beat entry {entry_name!r} has no task name")
            if task_name not in registered:
                missing.append(f"{entry_name} -> {task_name}")

        self.assertEqual(
            missing,
            [],
            "Beat schedule references unregistered task names:\n  " + "\n  ".join(missing),
        )
