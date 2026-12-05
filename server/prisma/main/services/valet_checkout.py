"""
Pay for one valet slot, then write the booking only if the slot is still free.

The quote is recomputed at checkout and again when Stripe confirms. A mismatch,
a taken slot, or a closed day refunds the charge and does not create a booking.
"""
from __future__ import annotations

import logging
import secrets
import time
import uuid
from datetime import datetime, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.utils import timezone

from main.models import BookedAppointment, PaymentTransaction, PendingBooking, ValetDay, ValetType
from main.services.gift_voucher import (
    compute_gift_discount,
    gift_voucher_matches_email,
    gift_voucher_validity_issue,
    gift_voucher_validity_user_message,
)
from main.services.guest import (
    GUEST_CHECKOUT_TTL_SECONDS,
    GuestEmailInUse,
    GuestPlateBlocked,
    canonical_guest_country,
    canonical_guest_registration,
    guest_vehicle_fields_for_checkout,
    open_guest_account_for_booking,
    sanitize_guest_phone,
)
from main.services.valet_day_schedule import ValetScheduleError, build_slot_starts
from main.services.valet_public import (
    GENERIC_CODE_ERROR,
    ValetBookingError,
    open_day_payload,
    quote_for_day,
    terms_snapshot,
)
from main.services.winner_voucher import (
    amount_due_cents,
    compute_winner_discount,
    normalize_winner_code,
    winner_voucher_matches_email,
    winner_voucher_validity_issue,
    winner_voucher_validity_user_message,
)

REFUND_CACHE_PREFIX = "valet_refund:"

logger = logging.getLogger(__name__)


def _money_to_cents(value) -> int:
    return int(round(float(value) * 100))


def refund_cache_key(payment_intent_id: str) -> str:
    return f"{REFUND_CACHE_PREFIX}{payment_intent_id}"


def checkout_cache_key(checkout_id: str) -> str:
    return f"valet_checkout:{checkout_id}"


def _parse_slot(value: str):
    text = str(value or "").strip()
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).time().replace(second=0, microsecond=0)
        except ValueError:
            continue
    raise ValetBookingError("Choose a slot.")


def _slot_is_open(day: ValetDay, start) -> bool:
    try:
        starts = build_slot_starts(day.start_time, day.end_time, day.slot_minutes)
    except ValetScheduleError:
        return False
    if start not in starts:
        return False
    return not BookedAppointment.objects.filter(valet_day=day, start_time=start).exclude(status="cancelled").exists()


def _voucher_discount(email: str, code: str, pre_total: Decimal) -> tuple[Decimal, str, str]:
    """Return discount, gift id, winner id. One code, or none."""
    cleaned = normalize_winner_code(code or "")
    if not cleaned:
        return Decimal("0.00"), "", ""
    from main.models import GiftVoucher, WinnerVoucher

    gift = GiftVoucher.objects.filter(code=cleaned).first()
    if gift is not None:
        issue = gift_voucher_validity_issue(gift)
        if issue:
            raise ValetBookingError(gift_voucher_validity_user_message(issue))
        if not gift_voucher_matches_email(gift, email):
            raise ValetBookingError("This code cannot be used with this email.")
        return compute_gift_discount(gift, pre_total), str(gift.id), ""
    winner = WinnerVoucher.objects.filter(code=cleaned).first()
    if winner is None:
        raise ValetBookingError("Invalid code")
    issue = winner_voucher_validity_issue(winner)
    if issue:
        raise ValetBookingError(winner_voucher_validity_user_message(issue))
    if not winner_voucher_matches_email(winner, email):
        raise ValetBookingError("This code cannot be used with this email.")
    return compute_winner_discount(winner, pre_total), "", str(winner.id)


def prepare_checkout(body: dict) -> dict:
    """
    Validate the slot and price, and cache the checkout until Stripe confirms.

    Returns the cache id, booking reference, cents due, and quote. Does not
    create a user.
    """
    name = str(body.get("name") or "").strip()
    email = str(body.get("email") or "").strip().lower()
    phone = sanitize_guest_phone(body.get("phone") or "")
    if not name or "@" not in email:
        raise ValetBookingError("Name and a valid email are required.")
    if len("".join(ch for ch in phone if ch.isdigit())) < 7:
        raise ValetBookingError("A phone number is required so the crew can reach you.")
    slot = _parse_slot(body.get("slot") or body.get("start_time"))
    typed = body.get("vehicle") if isinstance(body.get("vehicle"), dict) else {}
    vehicle = guest_vehicle_fields_for_checkout(email=email, typed=typed)
    priced = quote_for_day(
        valet_day_id=str(body.get("valet_day_id") or ""),
        service_name=str(body.get("service_name") or ""),
        is_suv=bool(body.get("is_suv")),
        registration=vehicle["registration_number"],
        slot=slot.strftime("%H:%M"),
    )
    try:
        day = ValetDay.objects.select_related("venue").get(pk=body.get("valet_day_id"), status=ValetDay.STATUS_OPEN)
    except (ValetDay.DoesNotExist, ValueError, TypeError) as exc:
        raise ValetBookingError("That valet day is not open for booking.") from exc
    if open_day_payload(day) is None or not _slot_is_open(day, slot):
        raise ValetBookingError("That slot is no longer available.")
    if not day.detailer_id:
        raise ValetBookingError("That valet day is not open for booking.")
    quote = priced["quote"]
    pre_total = Decimal(str(quote["total_inc_vat"]))
    discount, gift_id, winner_id = _voucher_discount(email, str(body.get("voucher_code") or ""), pre_total)
    due_cents = amount_due_cents(pre_total, discount)
    reference = f"APT{int(time.time() * 1000)}{str(uuid.uuid4())[:8].upper()}"
    checkout_id = secrets.token_urlsafe(32)
    venue = day.venue
    end_min = slot.hour * 60 + slot.minute + day.slot_minutes
    snapshot = {
        "name": name,
        "email": email,
        "phone": phone,
        "referral_code": "",
        "vehicle": vehicle,
        "booking_reference": reference,
        "valet_day_id": str(day.id),
        "detailer_id": str(day.detailer_id),
        "slot": slot.strftime("%H:%M:%S"),
        "slot_minutes": day.slot_minutes,
        "service_name": quote["service_name"],
        "is_suv": bool(body.get("is_suv")),
        "location_note": str(body.get("location_note") or "").strip(),
        "terms_id": priced["termsId"],
        "due_cents": due_cents,
        "pre_total": str(pre_total),
        "gift_voucher_id": gift_id,
        "winner_voucher_id": winner_id,
        "quote": quote,
        "address": {
            "address": venue.address,
            "city": (venue.name or "Venue")[:100],
            "country": canonical_guest_country("Ireland"),
            "post_code": "",
            "latitude": float(venue.latitude),
            "longitude": float(venue.longitude),
        },
        "end_time": f"{end_min // 60:02d}:{end_min % 60:02d}:00",
    }
    cache.set(checkout_cache_key(checkout_id), snapshot, timeout=GUEST_CHECKOUT_TTL_SECONDS)
    sticker_cents = _money_to_cents(quote.get("sticker_inc_vat", 0))
    discount_cents = _money_to_cents(quote.get("venue_discount_inc_vat", 0))
    vat_cents = _money_to_cents(quote.get("vat_amount", 0))
    travel_cents = _money_to_cents(quote.get("travel_surcharge_inc_vat", 0))
    total_cents = _money_to_cents(quote.get("total_inc_vat", 0))
    logger.info(
        "valet_checkout_pricing ref=%s subtotal_cents=%s discount_cents=%s vat_cents=%s travel_cents=%s total_cents=%s due_cents=%s",
        reference,
        sticker_cents,
        discount_cents,
        vat_cents,
        travel_cents,
        total_cents,
        due_cents,
    )
    return {
        "checkout_id": checkout_id,
        "booking_reference": reference,
        "amount_cents": due_cents,
        "currency": "eur",
        "quote": quote,
        "voucher_discount": str(discount),
    }


def _crew_note(snapshot: dict, venue) -> str:
    parts = ["Leave the car parked. No keys needed."]
    if venue.bay_instructions:
        parts.append(venue.bay_instructions.strip())
    if snapshot.get("location_note"):
        parts.append(f"Where the car is: {snapshot['location_note'].strip()}")
    return "\n".join(parts)


def _recheck_locked(snapshot: dict) -> tuple[ValetDay, dict]:
    """Re-price under a row lock. Raises ValetBookingError when the charge cannot be kept."""
    try:
        day = (
            ValetDay.objects.select_for_update()
            .select_related("venue")
            .get(pk=snapshot["valet_day_id"])
        )
    except (ValetDay.DoesNotExist, ValueError, TypeError) as exc:
        raise ValetBookingError("That valet day is not open for booking.") from exc
    if day.status != ValetDay.STATUS_OPEN or day.venue.status != "active":
        raise ValetBookingError(GENERIC_CODE_ERROR)
    if str(day.detailer_id) != snapshot["detailer_id"]:
        raise ValetBookingError("That valet day is no longer staffed.")
    slot = _parse_slot(snapshot["slot"])
    if open_day_payload(day) is None or not _slot_is_open(day, slot):
        raise ValetBookingError("That slot is no longer available.")
    plate = canonical_guest_registration(snapshot["vehicle"].get("registration_number"))
    existing = BookedAppointment.objects.filter(valet_day=day).exclude(status="cancelled").values_list(
        "vehicle__registration_number", flat=True
    )
    if plate and any(canonical_guest_registration(reg or "") == plate for reg in existing):
        raise ValetBookingError("This car already has a booking on this valet day.")
    priced = quote_for_day(
        valet_day_id=str(day.id),
        service_name=snapshot["service_name"],
        is_suv=bool(snapshot.get("is_suv")),
        registration="",
    )
    if priced["termsId"] != snapshot["terms_id"]:
        raise ValetBookingError("The venue price changed. Your payment will be refunded.")
    pre_total = Decimal(str(priced["quote"]["total_inc_vat"]))
    if pre_total != Decimal(snapshot["pre_total"]):
        raise ValetBookingError("The venue price changed. Your payment will be refunded.")
    return day, priced


def write_paid_valet_booking(snapshot: dict, *, payment_intent_id: str, payment_intent: dict | None):
    """
    Create the guest, booking, and payment row after the locked re-check passes.

    Returns (pending, booking). Caller enqueues the direct-assign job.
    """
    from main.services.gift_voucher import redeem_gift_voucher_for_booking
    from main.services.winner_voucher import redeem_winner_voucher_for_booking
    from main.views.payment import build_detailer_payload_from_booking_data, create_booking_from_pending

    day, priced = _recheck_locked(snapshot)
    venue = day.venue
    quote = priced["quote"]
    user, booking_data = open_guest_account_for_booking(
        {
            "name": snapshot["name"],
            "email": snapshot["email"],
            "phone": snapshot["phone"],
            "referral_code": "",
            "vehicle": snapshot["vehicle"],
            "booking_data": {"address": snapshot["address"]},
        }
    )
    valet_type, _created = ValetType.objects.get_or_create(
        name="Venue",
        defaults={"description": "Car left at a partner venue. No keys."},
    )
    from main.models import ServiceType

    service = ServiceType.objects.filter(name=snapshot["service_name"]).first()
    if service is None:
        raise ValetBookingError("That service is not available.")
    due = Decimal(snapshot["due_cents"]) / Decimal("100")
    booking_data.update(
        {
            "booking_reference": snapshot["booking_reference"],
            "valet_type": {"id": str(valet_type.id), "name": valet_type.name},
            "service_type": {"id": str(service.id), "name": service.name, "duration": day.slot_minutes},
            "date": day.date.isoformat(),
            "appointment_date": day.date.isoformat(),
            "start_time": snapshot["slot"],
            "duration": day.slot_minutes,
            "subtotal_amount": quote["subtotal_ex_vat"],
            "vat_amount": quote["vat_amount"],
            "vat_rate": quote["vat_rate_percent"],
            "pre_voucher_total_amount": float(quote["total_inc_vat"]),
            "total_amount": float(due),
            "special_instructions": _crew_note(snapshot, venue),
            "winner_voucher_id": snapshot.get("winner_voucher_id") or None,
            "gift_voucher_id": snapshot.get("gift_voucher_id") or None,
            "is_suv": bool(snapshot.get("is_suv")),
        }
    )
    detailer_payload = build_detailer_payload_from_booking_data(
        booking_data, user, snapshot["booking_reference"]
    )
    detailer_payload.update(
        {
            "direct_assign": True,
            "detailer_id": snapshot["detailer_id"],
            "valet_day_id": str(day.id),
            "status": "accepted",
            "special_instructions": booking_data["special_instructions"],
            "venue_name": venue.name,
            "bay_instructions": venue.bay_instructions,
            "window_label": f"{day.start_time.strftime('%H:%M')}–{day.end_time.strftime('%H:%M')}",
            "location_note": snapshot.get("location_note") or "",
        }
    )
    pending = PendingBooking.objects.create(
        booking_reference=snapshot["booking_reference"],
        user=user,
        booking_data=booking_data,
        detailer_booking_data=detailer_payload,
        stripe_payment_intent_id=payment_intent_id or None,
        payment_status="succeeded",
        expires_at=timezone.now() + timedelta(hours=24),
    )
    booking = create_booking_from_pending(pending)
    terms = day.venue.terms.filter(superseded_at__isnull=True).first()
    booking.valet_day = day
    booking.venue = venue
    booking.venue_code_used = venue.code
    booking.venue_terms_snapshot = terms_snapshot(terms) if terms is not None else {}
    booking.vehicle_location_note = snapshot.get("location_note") or ""
    booking.save(
        update_fields=[
            "valet_day",
            "venue",
            "venue_code_used",
            "venue_terms_snapshot",
            "vehicle_location_note",
        ]
    )
    if snapshot.get("winner_voucher_id"):
        if not redeem_winner_voucher_for_booking(snapshot["winner_voucher_id"], user, booking):
            raise ValetBookingError("This voucher can no longer be used. Your payment will be refunded.")
    if snapshot.get("gift_voucher_id"):
        if not redeem_gift_voucher_for_booking(snapshot["gift_voucher_id"], user, booking):
            raise ValetBookingError("This voucher can no longer be used. Your payment will be refunded.")
    if payment_intent_id and payment_intent is not None:
        card = (payment_intent.get("payment_method_details") or {}).get("card") or {}
        PaymentTransaction.objects.create(
            booking=booking,
            user=user,
            booking_reference=snapshot["booking_reference"],
            stripe_payment_intent_id=payment_intent_id,
            transaction_type="payment",
            amount=Decimal(payment_intent.get("amount", snapshot["due_cents"])) / Decimal("100"),
            currency=payment_intent.get("currency", "eur"),
            last_4_digits=card.get("last4"),
            card_brand=card.get("brand"),
            status="succeeded",
        )
    return pending, booking


def mark_refunded(payment_intent_id: str, message: str) -> None:
    cache.set(refund_cache_key(payment_intent_id), message, timeout=GUEST_CHECKOUT_TTL_SECONDS)


def load_checkout(checkout_id: str) -> dict | None:
    return cache.get(checkout_cache_key(checkout_id))


def drop_checkout(checkout_id: str) -> None:
    cache.delete(checkout_cache_key(checkout_id))


def assign_valet_job_now(pending, booking) -> None:
    """Direct-assign when nothing was charged, so there is no Stripe refund to retry."""
    from main.tasks.bookings.events import notify_client_booking_confirmed
    from main.views.payment import assign_detailers_to_booking, try_create_booking_on_detailer

    success, result = try_create_booking_on_detailer(pending)
    detailer_id = (pending.detailer_booking_data or {}).get("detailer_id", "")
    if not success:
        logger.warning(
            "valet_assign_failed booking_ref=%s detailer_id=%s reason=%s",
            pending.booking_reference,
            detailer_id or "-",
            str(result) or "unavailable",
        )
        booking.status = "cancelled"
        booking.save(update_fields=["status"])
        raise ValetBookingError(str(result) or "That slot is no longer available.")
    logger.info(
        "valet_assign_ok booking_ref=%s detailer_id=%s",
        pending.booking_reference,
        detailer_id or "-",
    )
    assign_detailers_to_booking(booking, result if isinstance(result, list) else [])
    notify_client_booking_confirmed(booking)
    pending.delete()


def open_confirmed_checkout(snapshot: dict, payment_intent_id: str, payment_intent: dict | None):
    """
    Write the booking inside a lock.

    Returns ``(pending, booking)``. Raises ``ValetBookingError`` when the charge
    must be refunded, or ``IntegrityError`` when this reference was already saved.
    """
    with transaction.atomic():
        return write_paid_valet_booking(
            snapshot,
            payment_intent_id=payment_intent_id,
            payment_intent=payment_intent,
        )


def respond_to_valet_payment(payment_intent, metadata):
    """Stripe ``payment_intent.succeeded`` for a venue booking. Refunds instead of booking when the slot is gone."""
    from rest_framework import status
    from rest_framework.response import Response

    from main.models import BookedAppointment, PaymentTransaction
    from main.tasks.bookings.events import fulfill_paid_booking_on_detailer
    from main.utils.observability import new_request_id
    from main.views.payment import try_refund_payment_intent

    checkout_id = (metadata.get("valet_checkout_id") or "").strip()
    booking_reference = (metadata.get("booking_reference") or "").strip()
    payment_intent_id = payment_intent.get("id")
    logger.info(
        "valet_payment_webhook payment_intent_id=%s checkout_id=%s booking_ref=%s",
        payment_intent_id or "-",
        checkout_id or "-",
        booking_reference or "-",
    )
    if not checkout_id or not booking_reference or not payment_intent_id:
        logger.warning(
            "valet_payment_webhook_incomplete payment_intent_id=%s checkout_id=%s booking_ref=%s",
            payment_intent_id or "-",
            checkout_id or "-",
            booking_reference or "-",
        )
        return Response({"error": "Valet checkout metadata is incomplete"}, status=status.HTTP_400_BAD_REQUEST)

    existing = PaymentTransaction.objects.filter(
        stripe_payment_intent_id=payment_intent_id,
        status="succeeded",
    ).select_related("booking").first()
    if existing and existing.booking_id:
        pending = PendingBooking.objects.filter(stripe_payment_intent_id=payment_intent_id).first()
        if pending:
            fulfill_paid_booking_on_detailer.delay(
                str(pending.id),
                payment_intent_id,
                booking_id=str(existing.booking_id),
                request_id=new_request_id(),
            )
        logger.info(
            "valet_payment_webhook_idempotent payment_intent_id=%s booking_ref=%s",
            payment_intent_id,
            booking_reference,
        )
        return Response({"status": "booking already created"}, status=status.HTTP_200_OK)

    snapshot = load_checkout(checkout_id)
    if not snapshot:
        if BookedAppointment.objects.filter(booking_reference=booking_reference).exists():
            return Response({"status": "booking already created"}, status=status.HTTP_200_OK)
        if cache.get(refund_cache_key(payment_intent_id)):
            return Response({"status": "valet checkout refunded"}, status=status.HTTP_200_OK)
        logger.warning(
            "valet_payment_checkout_expired payment_intent_id=%s checkout_id=%s booking_ref=%s",
            payment_intent_id,
            checkout_id,
            booking_reference,
        )
        return Response({"error": "Valet checkout expired"}, status=status.HTTP_400_BAD_REQUEST)

    charged = int(payment_intent.get("amount") or 0)
    if abs(charged - int(snapshot.get("due_cents") or 0)) > 2:
        logger.warning(
            "valet_payment_amount_mismatch payment_intent_id=%s checkout_id=%s booking_ref=%s charged=%s due=%s",
            payment_intent_id,
            checkout_id,
            booking_reference,
            charged,
            snapshot.get("due_cents"),
        )
        if not try_refund_payment_intent(payment_intent_id, booking_reference, "valet_amount_mismatch"):
            return Response({"error": "Refund failed"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        mark_refunded(payment_intent_id, "The price changed. Your payment has been refunded.")
        drop_checkout(checkout_id)
        logger.info(
            "valet_payment_refunded reason=amount_mismatch payment_intent_id=%s booking_ref=%s",
            payment_intent_id,
            booking_reference,
        )
        return Response({"status": "valet checkout refunded"}, status=status.HTTP_200_OK)

    try:
        pending, booking = open_confirmed_checkout(snapshot, payment_intent_id, payment_intent)
    except (ValetBookingError, GuestEmailInUse, GuestPlateBlocked, ValueError) as exc:
        if not try_refund_payment_intent(payment_intent_id, booking_reference, "valet_unfulfillable"):
            return Response({"error": str(exc)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        mark_refunded(payment_intent_id, str(exc))
        drop_checkout(checkout_id)
        logger.info(
            "valet_payment_refunded reason=%s payment_intent_id=%s booking_ref=%s",
            type(exc).__name__,
            payment_intent_id,
            booking_reference,
        )
        return Response({"status": "valet checkout refunded"}, status=status.HTTP_200_OK)
    except IntegrityError:
        drop_checkout(checkout_id)
        logger.info(
            "valet_payment_webhook_idempotent reason=IntegrityError payment_intent_id=%s booking_ref=%s",
            payment_intent_id,
            booking_reference,
        )
        return Response({"status": "booking already created"}, status=status.HTTP_200_OK)

    drop_checkout(checkout_id)
    logger.info(
        "valet_booking_created booking_ref=%s payment_intent_id=%s amount_cents=%s",
        booking_reference,
        payment_intent_id,
        charged,
    )
    fulfill_paid_booking_on_detailer.delay(
        str(pending.id),
        payment_intent_id,
        booking_id=str(booking.id),
        request_id=new_request_id(),
    )
    return Response({"status": "booking created successfully"}, status=status.HTTP_200_OK)
