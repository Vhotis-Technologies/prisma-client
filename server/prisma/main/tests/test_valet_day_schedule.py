"""Slot starts for a valet window: 30 minutes of drive, then back-to-back services."""
from datetime import time

from django.test import SimpleTestCase

from main.services.valet_day_schedule import ValetScheduleError, build_slot_starts


class ValetSlotTests(SimpleTestCase):
    def test_first_slot_is_thirty_minutes_after_the_window_opens(self):
        slots = build_slot_starts(time(10, 0), time(16, 0), 60)
        self.assertEqual(
            slots,
            [time(10, 30), time(11, 30), time(12, 30), time(13, 30), time(14, 30)],
        )

    def test_shorter_service_packs_more_slots_with_no_gap(self):
        slots = build_slot_starts(time(9, 0), time(12, 0), 30)
        self.assertEqual(slots, [time(9, 30), time(10, 0), time(10, 30), time(11, 0), time(11, 30)])

    def test_window_outside_business_hours_is_rejected(self):
        with self.assertRaises(ValetScheduleError):
            build_slot_starts(time(8, 0), time(12, 0), 60)

    def test_window_too_short_for_the_drive_is_rejected(self):
        with self.assertRaises(ValetScheduleError):
            build_slot_starts(time(10, 0), time(10, 45), 60)
