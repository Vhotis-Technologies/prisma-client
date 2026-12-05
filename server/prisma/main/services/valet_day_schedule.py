"""
Slot math for a valet day.

The window start is when the detailer begins the drive. The first customer slot
is 30 minutes later. Further slots step by ``slot_minutes`` only. The window
must sit inside the 09:00–21:00 business day.
"""
from __future__ import annotations

from datetime import datetime, time

from django.utils import timezone

DRIVE_MINUTES = 30
BUSINESS_OPEN = time(9, 0)
BUSINESS_CLOSE = time(21, 0)


class ValetScheduleError(ValueError):
    """The window cannot hold the opening drive and at least one slot."""


def _minutes(value: time) -> int:
    return value.hour * 60 + value.minute


def _as_time(minutes: int) -> time:
    return time(minutes // 60, minutes % 60)


def build_slot_starts(start_time: time, end_time: time, slot_minutes: int) -> list[time]:
    """Customer slot start times inside the window, after the opening drive."""
    if slot_minutes < 1:
        raise ValetScheduleError("Service duration must be at least 1 minute.")
    start_min = _minutes(start_time)
    end_min = _minutes(end_time)
    open_min = _minutes(BUSINESS_OPEN)
    close_min = _minutes(BUSINESS_CLOSE)
    if start_min < open_min or end_min > close_min or end_min <= start_min:
        raise ValetScheduleError("The window must sit inside 09:00–21:00 and end after it starts.")
    first = start_min + DRIVE_MINUTES
    if first + slot_minutes > end_min:
        raise ValetScheduleError("The window is too short for the drive and one service.")
    slots: list[time] = []
    cursor = first
    while cursor + slot_minutes <= end_min:
        slots.append(_as_time(cursor))
        cursor += slot_minutes
    return slots


def aware_window(day, start_time: time, end_time: time) -> tuple[datetime, datetime]:
    """Local wall-clock window as aware datetimes. Django stores them in UTC."""
    tz = timezone.get_current_timezone()
    starts = timezone.make_aware(datetime.combine(day, start_time), tz)
    ends = timezone.make_aware(datetime.combine(day, end_time), tz)
    if ends <= starts:
        raise ValetScheduleError("The window must end after it starts.")
    return starts, ends


def window_label(start_time: time, end_time: time) -> str:
    return f"{start_time.strftime('%H:%M')}–{end_time.strftime('%H:%M')}"


def resolve_slot_minutes(service_names: list[str]) -> int:
    """Longest selected catalog duration, so either service fits one slot. Falls back to 60."""
    from main.models import ServiceType

    found: list[int] = []
    for name in service_names:
        duration = ServiceType.objects.filter(name__iexact=name).values_list("duration", flat=True).first()
        try:
            minutes = int(duration or 0)
        except (TypeError, ValueError):
            minutes = 0
        if minutes > 0:
            found.append(minutes)
    return max(found) if found else 60
