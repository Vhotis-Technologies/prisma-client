"""
Customer entry for a valet day: code or slug lookup, and a venue-only quote.

The quote is tier price plus the body-type surcharge, then the venue discount.
Loyalty, promotion, subscription, and partner discounts are not applied.
Travel surcharge is always zero. Concession fees are never included.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.db.models import Count
from django.utils import timezone

from main.models import BookedAppointment, ServiceType, ValetDay, Venue, VenueTerms
from main.services.booking_quote import (
    float_money,
    line_total_inc_vat_to_parts,
    money,
    suv_surcharge_rate,
)
from main.services.valet_day_schedule import ValetScheduleError, aware_window, build_slot_starts
from main.services.venue_terms import normalize_code
from main.services.guest import canonical_guest_registration

GENERIC_CODE_ERROR = "That code is not valid."


class ValetBookingError(ValueError):
    """A customer-facing valet lookup or quote failed."""


def terms_snapshot(terms: VenueTerms) -> dict:
    """Pricing snapshot stored on a booking. Concession fee is intentionally absent."""
    return {
        "terms_id": str(terms.id),
        "discount_percent": str(terms.discount_percent),
        "allowed_service_types": list(terms.allowed_service_types or []),
        "commission_type": terms.commission_type,
        "commission_percent": None if terms.commission_percent is None else str(terms.commission_percent),
        "free_wash_every_n": terms.free_wash_every_n,
        "captured_at": timezone.now().isoformat(),
    }


def quote_valet_booking(*, service, is_suv: bool, discount_percent: Decimal) -> dict:
    """VAT-inclusive valet price. No travel, no other percent discounts, no add-ons."""
    base = money(Decimal(str(service.price)))
    suv = money(base * suv_surcharge_rate()) if is_suv else Decimal("0.00")
    sticker = money(base + suv)
    percent = money(Decimal(discount_percent))
    discount = money(sticker * percent / Decimal("100"))
    total = money(sticker - discount)
    sub_ex, vat_amt, total_inc = line_total_inc_vat_to_parts(total)
    return {
        "service_name": service.name,
        "sticker_inc_vat": float_money(sticker),
        "suv_surcharge_inc_vat": float_money(suv),
        "venue_discount_percent": float_money(percent),
        "venue_discount_inc_vat": float_money(discount),
        "travel_surcharge_inc_vat": 0.0,
        "subtotal_ex_vat": float_money(sub_ex),
        "vat_amount": float_money(vat_amt),
        "total_inc_vat": float_money(total_inc),
        "vat_rate_percent": 13.5,
    }


def _active_terms(venue: Venue) -> VenueTerms:
    terms = venue.terms.filter(superseded_at__isnull=True).first()
    if terms is None:
        raise ValetBookingError(GENERIC_CODE_ERROR)
    return terms


def _active_venue(*, code: str = "", slug: str = "") -> Venue:
    venue = None
    if code:
        venue = Venue.objects.filter(code=normalize_code(code), status="active").first()
    elif slug:
        venue = Venue.objects.filter(slug=str(slug).strip().lower(), status="active").first()
    if venue is None:
        raise ValetBookingError(GENERIC_CODE_ERROR)
    return venue


def _booked_starts(day: ValetDay) -> dict:
    rows = (
        BookedAppointment.objects.filter(valet_day=day)
        .exclude(status="cancelled")
        .values("start_time")
        .annotate(taken=Count("id"))
    )
    return {row["start_time"]: row["taken"] for row in rows}


def open_day_payload(day: ValetDay, now=None) -> dict | None:
    """One open day still before cut-off, or None when booking has closed."""
    now = now or timezone.now()
    try:
        starts_at, _ends_at = aware_window(day.date, day.start_time, day.end_time)
        slot_starts = build_slot_starts(day.start_time, day.end_time, day.slot_minutes)
    except ValetScheduleError:
        return None
    if now >= starts_at - timedelta(hours=day.booking_cutoff_hours):
        return None
    taken = _booked_starts(day)
    slots = []
    for start in slot_starts:
        end_min = start.hour * 60 + start.minute + day.slot_minutes
        end = f"{end_min // 60:02d}:{end_min % 60:02d}"
        free = taken.get(start, 0) == 0
        slots.append({"start": start.strftime("%H:%M"), "end": end, "available": free})
    remaining = sum(1 for slot in slots if slot["available"])
    return {
        "id": str(day.id),
        "date": day.date.isoformat(),
        "startTime": day.start_time.strftime("%H:%M"),
        "endTime": day.end_time.strftime("%H:%M"),
        "serviceTypes": list(day.service_types or []),
        "slotMinutes": day.slot_minutes,
        "capacity": len(slots),
        "slotsRemaining": remaining,
        "slots": slots,
    }


def timeslots_for_day(valet_day_id: str) -> dict:
    """Bookable starts for one open valet day, in the same shape as crew get_timeslots."""
    try:
        day = ValetDay.objects.select_related("venue").get(pk=valet_day_id, status=ValetDay.STATUS_OPEN)
    except (ValetDay.DoesNotExist, ValueError, TypeError) as exc:
        raise ValetBookingError("That valet day is not open for booking.") from exc
    if day.venue.status != "active":
        raise ValetBookingError(GENERIC_CODE_ERROR)
    payload = open_day_payload(day)
    if payload is None:
        raise ValetBookingError("Booking for this valet day has closed.")
    return {
        "slots": [
            {
                "start_time": slot["start"],
                "end_time": slot["end"],
                "is_available": slot["available"],
            }
            for slot in payload["slots"]
        ]
    }


def lookup_venue(*, code: str = "", slug: str = "") -> dict:
    """Public venue card. Paused and unknown codes raise the same error."""
    venue = _active_venue(code=code, slug=slug)
    terms = _active_terms(venue)
    allowed = list(terms.allowed_service_types or [])
    catalog = {
        row.name: row
        for row in ServiceType.objects.filter(name__in=allowed)
    }
    services = []
    for name in allowed:
        row = catalog.get(name)
        services.append(
            {
                "name": name,
                "durationMinutes": int(row.duration) if row else None,
                "priceIncVat": None if row is None else str(row.price),
            }
        )
    days = []
    for day in venue.valet_days.filter(status=ValetDay.STATUS_OPEN).order_by("date", "start_time"):
        payload = open_day_payload(day)
        if payload is not None:
            days.append(payload)
    return {
        "name": venue.name,
        "bayInstructions": venue.bay_instructions,
        "slug": venue.slug,
        "discountPercent": str(terms.discount_percent),
        "discountSummary": f"{terms.discount_percent}% off",
        "allowedServices": services,
        "valetDays": days,
    }


def quote_for_day(*, valet_day_id: str, service_name: str, is_suv: bool, registration: str = "", slot: str = "") -> dict:
    """Re-check the open day, the chosen start, and price one service from the active terms."""
    try:
        day = ValetDay.objects.select_related("venue").get(pk=valet_day_id, status=ValetDay.STATUS_OPEN)
    except (ValetDay.DoesNotExist, ValueError, TypeError) as exc:
        raise ValetBookingError("That valet day is not open for booking.") from exc
    if day.venue.status != "active":
        raise ValetBookingError(GENERIC_CODE_ERROR)
    if open_day_payload(day) is None:
        raise ValetBookingError("Booking for this valet day has closed.")
    from main.services.valet_checkout import _parse_slot, _slot_is_open

    start = _parse_slot(slot)
    if not _slot_is_open(day, start):
        raise ValetBookingError("That slot is no longer available.")
    name = str(service_name or "").strip()
    if name not in (day.service_types or []):
        raise ValetBookingError("That service is not available on this valet day.")
    terms = _active_terms(day.venue)
    if name not in (terms.allowed_service_types or []):
        raise ValetBookingError("That service is not available at this venue.")
    service = ServiceType.objects.filter(name__iexact=name).first()
    if service is None:
        raise ValetBookingError("That service is not available.")
    plate = canonical_guest_registration(registration)
    if plate:
        existing = BookedAppointment.objects.filter(valet_day=day).exclude(status="cancelled").values_list(
            "vehicle__registration_number", flat=True
        )
        if any(canonical_guest_registration(reg or "") == plate for reg in existing):
            raise ValetBookingError("This car already has a booking on this valet day.")
    quote = quote_valet_booking(service=service, is_suv=is_suv, discount_percent=terms.discount_percent)
    return {"quote": quote, "termsId": str(terms.id)}
