"""
Valet day admin for Support.

**Auth:** ``SupportPermissionAccess``.

**GET:** ``list_valet_days``, ``get_valet_day_detail``.

**POST:** ``create_valet_day``.

**PATCH:** ``update_valet_day``, ``open_valet_day``, ``cancel_valet_day``, ``reassign_valet_day``.

Opening creates the detailer block first. If that call fails, the day stays draft.
Cancelling an open day releases the block. Refunds are a later step.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime
from django.db import IntegrityError
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from main.models import ValetDay, Venue, VenueTerms
from main.services.valet_day_block_client import open_valet_block, reassign_valet_block, release_valet_block
from main.services.valet_day_schedule import (
    ValetScheduleError,
    aware_window,
    build_slot_starts,
    resolve_slot_minutes,
)
from main.services.venue_terms import VenueTermsError, normalize_services, parse_money
from main.views.support.support_permission_access import SupportPermissionAccess

ACTOR_HEADER = "X-Support-Actor-Email"

logger = logging.getLogger(__name__)


def _actor(request) -> str:
    return (request.headers.get(ACTOR_HEADER) or "").strip()


def _parse_time(raw, field: str):
    text = str(raw or "").strip()
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    raise VenueTermsError(f"{field} must be HH:MM.")


def _active_terms(venue: Venue) -> VenueTerms | None:
    return venue.terms.filter(superseded_at__isnull=True).first()


def _services_for_venue(venue: Venue, raw) -> list[str]:
    terms = _active_terms(venue)
    if terms is None:
        raise VenueTermsError("This venue has no active terms.")
    chosen = normalize_services(raw)
    allowed = set(terms.allowed_service_types or [])
    rejected = [name for name in chosen if name not in allowed]
    if rejected:
        raise VenueTermsError("Those services are not allowed by the venue terms.")
    return chosen


def _optional_fee(raw):
    if raw in (None, ""):
        return None
    return parse_money(raw, "Concession fee override")


def _positive_int(raw, field: str, default: int) -> int:
    if raw in (None, ""):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise VenueTermsError(f"{field} must be a whole number.") from exc
    if value < 0:
        raise VenueTermsError(f"{field} cannot be negative.")
    return value


def _schedule_payload(day: ValetDay) -> dict:
    try:
        slots = build_slot_starts(day.start_time, day.end_time, day.slot_minutes)
    except ValetScheduleError:
        slots = []
    from main.models import BookedAppointment

    taken_times = BookedAppointment.objects.filter(valet_day=day).exclude(status="cancelled").values_list(
        "start_time", flat=True
    )
    taken_keys = {(item.hour, item.minute) for item in taken_times if item is not None}
    taken = sum(1 for slot in slots if (slot.hour, slot.minute) in taken_keys)
    return {
        "slotMinutes": day.slot_minutes,
        "driveMinutes": 30,
        "capacity": len(slots),
        "slotsRemaining": len(slots) - taken,
        "bookingCount": taken,
        "slots": [slot.strftime("%H:%M") for slot in slots],
    }


def _serialize(day: ValetDay, conflict: bool = False, include_report: bool = False) -> dict:
    venue = day.venue
    payload = {
        "id": str(day.id),
        "venueId": str(venue.id),
        "venueName": venue.name,
        "venueStatus": venue.status,
        "date": day.date.isoformat(),
        "startTime": day.start_time.strftime("%H:%M"),
        "endTime": day.end_time.strftime("%H:%M"),
        "serviceTypes": list(day.service_types or []),
        "detailerId": str(day.detailer_id),
        "status": day.status,
        "bookingCutoffHours": day.booking_cutoff_hours,
        "minBookings": day.min_bookings,
        "forceRun": day.force_run,
        "concessionFeeOverride": None if day.concession_fee_override is None else str(day.concession_fee_override),
        "cancelReason": day.cancel_reason,
        "internalNotes": day.internal_notes,
        "conflict": conflict,
        "createdBy": day.created_by,
        "createdAt": day.created_at.isoformat(),
        "updatedAt": day.updated_at.isoformat(),
    }
    payload.update(_schedule_payload(day))
    if include_report:
        from main.services.valet_lifecycle import day_report

        payload.update(day_report(day))
    return payload


def _windows_overlap(left: ValetDay, right: ValetDay) -> bool:
    return left.start_time < right.end_time and right.start_time < left.end_time


def _conflict_ids(days) -> set:
    live = [day for day in days if day.status != ValetDay.STATUS_CANCELLED]
    found = set()
    for index, day in enumerate(live):
        for other in live[index + 1 :]:
            if day.detailer_id != other.detailer_id or day.date != other.date:
                continue
            if _windows_overlap(day, other):
                found.add(day.id)
                found.add(other.id)
    return found


def _day_conflicts(day: ValetDay) -> bool:
    if day.status == ValetDay.STATUS_CANCELLED:
        return False
    others = ValetDay.objects.filter(detailer_id=day.detailer_id, date=day.date).exclude(pk=day.pk).exclude(
        status=ValetDay.STATUS_CANCELLED
    )
    return any(_windows_overlap(day, other) for other in others)


def _clean_structure(data: dict, *, venue: Venue) -> dict:
    on_date = parse_date(str(data.get("date") or "").strip())
    if on_date is None:
        raise VenueTermsError("Date is required (YYYY-MM-DD).")
    if on_date < timezone.localdate():
        raise VenueTermsError("Date cannot be in the past.")
    start_time = _parse_time(data.get("start_time"), "Start time")
    end_time = _parse_time(data.get("end_time"), "End time")
    services = _services_for_venue(venue, data.get("service_types"))
    slot_minutes = resolve_slot_minutes(services)
    build_slot_starts(start_time, end_time, slot_minutes)
    try:
        detailer_id = uuid.UUID(str(data.get("detailer_id") or "").strip())
    except (ValueError, AttributeError) as exc:
        raise VenueTermsError("Choose a detailer.") from exc
    return {
        "date": on_date,
        "start_time": start_time,
        "end_time": end_time,
        "service_types": services,
        "slot_minutes": slot_minutes,
        "detailer_id": detailer_id,
        "booking_cutoff_hours": _positive_int(data.get("booking_cutoff_hours"), "Booking cut-off hours", 48),
        "min_bookings": _positive_int(data.get("min_bookings"), "Minimum bookings", 4),
        "force_run": bool(data.get("force_run")),
        "concession_fee_override": _optional_fee(data.get("concession_fee_override")),
        "internal_notes": str(data.get("internal_notes") or "").strip(),
    }


class SupportValetDaysView(APIView):
    """Internal CRUD and open/cancel/reassign for valet days."""

    permission_classes = [SupportPermissionAccess]

    get_action_handler = {
        "list_valet_days": "_list",
        "get_valet_day_detail": "_detail",
        "earnings_csv": "_earnings",
    }
    post_action_handler = {"create_valet_day": "_create", "redeem_free_wash": "_redeem"}
    patch_action_handler = {
        "update_valet_day": "_update",
        "open_valet_day": "_open",
        "cancel_valet_day": "_cancel",
        "reassign_valet_day": "_reassign",
        "mark_earning_paid": "_mark_paid",
    }

    def get(self, request, *args, **kwargs):
        action = kwargs.get("action")
        if action not in self.get_action_handler:
            return Response({"error": "Invalid action"}, status=status.HTTP_400_BAD_REQUEST)
        return getattr(self, self.get_action_handler[action])(request)

    def post(self, request, *args, **kwargs):
        action = kwargs.get("action")
        if action not in self.post_action_handler:
            return Response({"error": "Invalid action"}, status=status.HTTP_400_BAD_REQUEST)
        return getattr(self, self.post_action_handler[action])(request)

    def patch(self, request, *args, **kwargs):
        action = kwargs.get("action")
        if action not in self.patch_action_handler:
            return Response({"error": "Invalid action"}, status=status.HTTP_400_BAD_REQUEST)
        return getattr(self, self.patch_action_handler[action])(request)

    def _day_or_404(self, raw):
        if not raw:
            return Response({"error": "valet_day_id required"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            return ValetDay.objects.select_related("venue").get(pk=raw)
        except (ValetDay.DoesNotExist, ValueError, TypeError):
            return Response({"error": "Valet day not found"}, status=status.HTTP_404_NOT_FOUND)

    def _list(self, request):
        rows = list(ValetDay.objects.select_related("venue").order_by("date", "start_time"))
        conflicts = _conflict_ids(rows)
        return Response({"data": {"valetDays": [_serialize(day, day.id in conflicts) for day in rows]}})

    def _detail(self, request):
        found = self._day_or_404(request.query_params.get("valet_day_id"))
        if isinstance(found, Response):
            return found
        return Response({"data": {"valetDay": _serialize(found, _day_conflicts(found), include_report=True)}})

    def _create(self, request):
        venue_id = str(request.data.get("venue_id") or "").strip()
        try:
            venue = Venue.objects.get(pk=venue_id)
        except (Venue.DoesNotExist, ValueError, TypeError):
            return Response({"error": "Venue not found"}, status=status.HTTP_404_NOT_FOUND)
        try:
            fields = _clean_structure(request.data, venue=venue)
        except (VenueTermsError, ValetScheduleError) as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        try:
            day = ValetDay.objects.create(venue=venue, created_by=_actor(request), **fields)
        except IntegrityError:
            return Response(
                {"error": "This venue already has a valet day on that date."},
                status=status.HTTP_409_CONFLICT,
            )
        return Response({"data": {"valetDay": _serialize(day)}}, status=status.HTTP_201_CREATED)

    def _update(self, request):
        found = self._day_or_404(str(request.data.get("valet_day_id") or ""))
        if isinstance(found, Response):
            return found
        if found.status in (ValetDay.STATUS_CANCELLED, ValetDay.STATUS_COMPLETED):
            return Response({"error": "This valet day can no longer be edited."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            if found.status == ValetDay.STATUS_DRAFT:
                venue_id = str(request.data.get("venue_id") or found.venue_id)
                try:
                    venue = Venue.objects.get(pk=venue_id)
                except (Venue.DoesNotExist, ValueError, TypeError):
                    return Response({"error": "Venue not found"}, status=status.HTTP_404_NOT_FOUND)
                fields = _clean_structure(request.data, venue=venue)
                found.venue = venue
                for key, value in fields.items():
                    setattr(found, key, value)
            else:
                found.booking_cutoff_hours = _positive_int(
                    request.data.get("booking_cutoff_hours"), "Booking cut-off hours", found.booking_cutoff_hours
                )
                found.min_bookings = _positive_int(request.data.get("min_bookings"), "Minimum bookings", found.min_bookings)
                if "force_run" in request.data:
                    found.force_run = bool(request.data.get("force_run"))
                if "concession_fee_override" in request.data:
                    found.concession_fee_override = _optional_fee(request.data.get("concession_fee_override"))
                if "internal_notes" in request.data:
                    found.internal_notes = str(request.data.get("internal_notes") or "").strip()
        except (VenueTermsError, ValetScheduleError) as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        try:
            found.save()
        except IntegrityError:
            return Response(
                {"error": "This venue already has a valet day on that date."},
                status=status.HTTP_409_CONFLICT,
            )
        return Response({"data": {"valetDay": _serialize(found)}})

    def _open(self, request):
        found = self._day_or_404(str(request.data.get("valet_day_id") or ""))
        if isinstance(found, Response):
            return found
        if found.status != ValetDay.STATUS_DRAFT:
            return Response({"error": "Only a draft valet day can be opened."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            starts_at, ends_at = aware_window(found.date, found.start_time, found.end_time)
        except ValetScheduleError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        ok, error = open_valet_block(found.id, found.detailer_id, starts_at, ends_at)
        if not ok:
            return Response({"error": error}, status=status.HTTP_409_CONFLICT)
        updated = ValetDay.objects.filter(pk=found.pk, status=ValetDay.STATUS_DRAFT).update(status=ValetDay.STATUS_OPEN)
        if not updated:
            release_valet_block(found.id)
            return Response({"error": "This valet day was already opened."}, status=status.HTTP_409_CONFLICT)
        found.status = ValetDay.STATUS_OPEN
        return Response({"data": {"valetDay": _serialize(found)}})

    def _cancel(self, request):
        found = self._day_or_404(str(request.data.get("valet_day_id") or ""))
        if isinstance(found, Response):
            return found
        if found.status in (ValetDay.STATUS_CANCELLED, ValetDay.STATUS_COMPLETED):
            return Response({"error": "This valet day is already finished."}, status=status.HTTP_400_BAD_REQUEST)
        reason = str(request.data.get("cancel_reason") or "").strip()
        if not reason:
            return Response({"error": "A cancel reason is required."}, status=status.HTTP_400_BAD_REQUEST)
        from main.services.valet_lifecycle import cancel_valet_day

        try:
            result = cancel_valet_day(found, reason)
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        found.refresh_from_db()
        return Response({"data": {"valetDay": _serialize(found), "refunds": result["refunds"]}})

    def _reassign(self, request):
        found = self._day_or_404(str(request.data.get("valet_day_id") or ""))
        if isinstance(found, Response):
            return found
        if found.status not in (ValetDay.STATUS_OPEN, ValetDay.STATUS_CONFIRMED):
            return Response(
                {"error": "Reassign a detailer after the day is open."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            detailer_id = uuid.UUID(str(request.data.get("detailer_id") or "").strip())
        except (ValueError, AttributeError):
            return Response({"error": "Choose a detailer."}, status=status.HTTP_400_BAD_REQUEST)
        if detailer_id == found.detailer_id:
            return Response({"data": {"valetDay": _serialize(found)}})
        ok, error = reassign_valet_block(found.id, detailer_id)
        if not ok:
            return Response({"error": error}, status=status.HTTP_409_CONFLICT)
        found.detailer_id = detailer_id
        found.save(update_fields=["detailer_id", "updated_at"])
        return Response({"data": {"valetDay": _serialize(found)}})

    def _earnings(self, request):
        from main.services.valet_lifecycle import earnings_rows

        raw = str(request.query_params.get("month") or "").strip()
        try:
            year_text, month_text = raw.split("-")
            year, month = int(year_text), int(month_text)
            if not 1 <= month <= 12:
                raise ValueError
        except ValueError:
            return Response({"error": "month must be YYYY-MM."}, status=status.HTTP_400_BAD_REQUEST)
        venue_id = str(request.query_params.get("venue_id") or "").strip()
        return Response({"data": {"rows": earnings_rows(year, month, venue_id)}})

    def _redeem(self, request):
        from django.db import transaction

        from main.models import Venue
        from main.services.valet_lifecycle import redeem_free_wash

        venue_id = str(request.data.get("venue_id") or "").strip()
        try:
            venue = Venue.objects.get(pk=venue_id)
        except (Venue.DoesNotExist, ValueError, TypeError):
            logger.warning("valet_redeem_free_wash_failed reason=venue_not_found venue_id=%s", venue_id or "-")
            return Response({"error": "Venue not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            with transaction.atomic():
                row = redeem_free_wash(venue)
        except ValueError as exc:
            logger.warning(
                "valet_redeem_free_wash_failed reason=%s venue_id=%s",
                str(exc),
                venue_id,
            )
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        logger.info(
            "valet_redeem_free_wash_ok venue_id=%s earning_id=%s amount=%s",
            venue_id,
            str(row.id),
            str(row.amount),
        )
        return Response({"data": {"code": row.redeemed_code, "amount": str(row.amount)}})

    def _mark_paid(self, request):
        from main.models import VenueEarning
        from main.services.valet_lifecycle import mark_earning_paid

        raw = str(request.data.get("earning_id") or "").strip()
        try:
            row = VenueEarning.objects.select_related("valet_day").get(pk=raw)
        except (VenueEarning.DoesNotExist, ValueError, TypeError):
            return Response({"error": "Earning not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            mark_earning_paid(row, _actor(request))
        except ValueError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if row.valet_day_id is None:
            return Response({"data": {"earningId": str(row.id)}})
        day = ValetDay.objects.select_related("venue").get(pk=row.valet_day_id)
        return Response({"data": {"valetDay": _serialize(day, _day_conflicts(day), include_report=True)}})
