"""
Cut-off, full refunds, reminders, and the venue ledger.

Support or the cut-off task cancels a valet day and refunds every booking in full.
A customer who cancels their own booking still uses the normal 12/24-hour tiers.
"""
from __future__ import annotations

import logging
import secrets
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from main.models import BookedAppointment, PaymentTransaction, RefundRecord, ValetDay, Venue, VenueEarning, WinnerVoucher
from main.services.booking_quote import VAT_RATE, money
from main.services.valet_day_schedule import ValetScheduleError, aware_window, build_slot_starts

logger = logging.getLogger(__name__)


def _live_bookings(day: ValetDay):
    return BookedAppointment.objects.filter(valet_day=day).exclude(status="cancelled").select_related(
        "user", "service_type", "venue"
    )


def refund_booking_in_full(booking: BookedAppointment) -> dict:
    """Full Stripe refund. A failed attempt stays on RefundRecord for the retry task."""
    from main.views.events import EventsView

    existing = PaymentTransaction.objects.filter(
        booking=booking,
        transaction_type="refund",
        status="succeeded",
    ).exists()
    if existing:
        return {"processed": True, "amount": 0, "already": True}
    return EventsView()._process_refund(booking)


def cancel_valet_day(day: ValetDay, reason: str) -> dict:
    """Release the block, cancel every live booking, and refund each one in full."""
    from main.services.NotificationServices import NotificationService
    from main.services.valet_day_block_client import release_valet_block
    from main.tasks import publish_booking_cancelled

    if day.status in (ValetDay.STATUS_CANCELLED, ValetDay.STATUS_COMPLETED):
        raise ValueError("This valet day is already finished.")
    if day.status in (ValetDay.STATUS_OPEN, ValetDay.STATUS_CONFIRMED):
        ok, error = release_valet_block(day.id)
        if not ok:
            raise ValueError(error or "The detailer block could not be released.")
    day.status = ValetDay.STATUS_CANCELLED
    day.cancel_reason = reason
    day.save(update_fields=["status", "cancel_reason", "updated_at"])
    refunds = []
    bookings = list(_live_bookings(day))
    for booking in bookings:
        booking.status = "cancelled"
        booking.save(update_fields=["status", "updated_at"])
        try:
            publish_booking_cancelled.delay(booking.booking_reference)
        except Exception:
            logger.exception("valet cancel publish failed for %s", booking.booking_reference)
        try:
            result = refund_booking_in_full(booking)
        except Exception as exc:
            logger.exception("valet full refund failed for %s", booking.booking_reference)
            result = {"processed": False, "error": str(exc)}
        refunds.append({"booking_reference": booking.booking_reference, **result})
        message = (
            f"Your valet booking {booking.booking_reference} on {booking.appointment_date} was cancelled. "
            "The full amount will be refunded."
        )
        try:
            NotificationService().send_booking_cancelled(booking.user, booking, message)
        except Exception:
            logger.exception("valet cancel notice failed for %s", booking.booking_reference)
    return {"cancelled": True, "refunds": refunds}


def process_cutoffs(now=None) -> int:
    """Confirm a day that met its minimum. Otherwise cancel it and refund in full."""
    now = now or timezone.now()
    handled = 0
    for day in ValetDay.objects.filter(status=ValetDay.STATUS_OPEN, cutoff_processed_at__isnull=True).select_related("venue"):
        try:
            starts_at, _ends_at = aware_window(day.date, day.start_time, day.end_time)
        except ValetScheduleError:
            continue
        if now < starts_at - timedelta(hours=day.booking_cutoff_hours):
            continue
        count = _live_bookings(day).count()
        if count >= day.min_bookings or day.force_run:
            day.status = ValetDay.STATUS_CONFIRMED
            day.cutoff_processed_at = now
            day.save(update_fields=["status", "cutoff_processed_at", "updated_at"])
        else:
            try:
                cancel_valet_day(day, "Below the minimum bookings at cut-off.")
            except ValueError:
                logger.exception("cut-off cancel failed for valet day %s", day.id)
                continue
            day.cutoff_processed_at = now
            day.save(update_fields=["cutoff_processed_at", "updated_at"])
        handled += 1
    return handled


def _appointment_aware(booking: BookedAppointment):
    start = booking.start_time or time(0, 0)
    return timezone.make_aware(datetime.combine(booking.appointment_date, start), timezone.get_current_timezone())


def _send_reminder(booking: BookedAppointment, when_label: str) -> None:
    from django.template.loader import render_to_string

    from main.utils.graph_mail import send_mail as graph_send_mail
    from main.utils.legal_urls import email_legal_context

    user = booking.user
    if not user or not user.email or not user.allow_email_notifications:
        return
    venue = booking.venue
    context = email_legal_context(
        customer_name=user.name,
        when_label=when_label,
        appointment_date=booking.appointment_date.strftime("%B %d, %Y") if booking.appointment_date else "",
        start_time=booking.start_time.strftime("%I:%M %p") if booking.start_time else "",
        venue_name=venue.name if venue else "your venue",
        bay_instructions=(venue.bay_instructions if venue else "") or "",
        booking_reference=booking.booking_reference,
    )
    html_message = render_to_string("valet_reminder.html", context)
    graph_send_mail(f"Valet reminder – #{booking.booking_reference}", html_message, user.email)


def send_valet_reminders(now=None) -> int:
    """One email a day ahead, and one on the morning of the valet day."""
    now = now or timezone.now()
    local_now = timezone.localtime(now)
    sent = 0
    bookings = BookedAppointment.objects.filter(valet_day__isnull=False).exclude(
        status__in=["cancelled", "completed"]
    ).select_related("user", "venue")
    for booking in bookings:
        start = _appointment_aware(booking)
        local_start = timezone.localtime(start)
        day_before = local_start.date() - timedelta(days=1)
        if (
            booking.valet_reminder_24h_sent_at is None
            and local_now.date() == day_before
            and now >= start - timedelta(hours=24)
        ):
            _send_reminder(booking, "tomorrow")
            booking.valet_reminder_24h_sent_at = now
            booking.save(update_fields=["valet_reminder_24h_sent_at"])
            sent += 1
        morning = booking.valet_reminder_morning_sent_at is None and local_now.date() == booking.appointment_date
        if morning and local_now.time() >= time(8, 0) and now < start:
            _send_reminder(booking, "this morning")
            booking.valet_reminder_morning_sent_at = now
            booking.save(update_fields=["valet_reminder_morning_sent_at"])
            sent += 1
    return sent


def send_end_of_day_alerts(now=None) -> int:
    """Email support when a valet job is still open an hour after the window."""
    from django.template.loader import render_to_string

    from main.utils.graph_mail import send_mail as graph_send_mail

    now = now or timezone.now()
    sent = 0
    days = ValetDay.objects.filter(
        status__in=(ValetDay.STATUS_OPEN, ValetDay.STATUS_CONFIRMED),
        eod_alert_sent_at__isnull=True,
    ).select_related("venue")
    support = getattr(settings, "SUPPORT_EMAIL", "") or "support@prismavalet.com"
    for day in days:
        try:
            _starts, ends_at = aware_window(day.date, day.start_time, day.end_time)
        except ValetScheduleError:
            continue
        if now < ends_at + timedelta(minutes=60):
            continue
        open_refs = list(
            _live_bookings(day).exclude(status="completed").values_list("booking_reference", flat=True)
        )
        day.eod_alert_sent_at = now
        day.save(update_fields=["eod_alert_sent_at", "updated_at"])
        if not open_refs:
            continue
        html_message = render_to_string(
            "valet_eod_alert.html",
            {
                "venue_name": day.venue.name,
                "on_date": day.date.isoformat(),
                "references": open_refs,
            },
        )
        graph_send_mail(
            f"Valet day still open – {day.venue.name} {day.date.isoformat()}",
            html_message,
            support,
        )
        sent += 1
    return sent


def retry_failed_refunds(limit: int = 20) -> int:
    """Retry Stripe refunds that failed. An already-refunded charge counts as success."""
    import stripe

    stripe.api_key = settings.STRIPE_SECRET_KEY
    retried = 0
    rows = RefundRecord.objects.filter(status="failed").select_related("original_transaction", "booking")[:limit]
    for record in rows:
        original = record.original_transaction
        if original is None or not original.stripe_payment_intent_id:
            continue
        cents = int(round(float(record.requested_amount) * 100))
        if cents <= 0:
            continue
        try:
            refund = stripe.Refund.create(
                payment_intent=original.stripe_payment_intent_id,
                amount=cents,
                reason="requested_by_customer",
                metadata={"booking_reference": record.booking.booking_reference, "refund_record_id": str(record.id)},
            )
        except stripe.error.InvalidRequestError as exc:
            text = str(exc).lower()
            if "already" in text and "refund" in text:
                record.status = "succeeded"
                record.processed_at = timezone.now()
                record.save(update_fields=["status", "processed_at"])
                if record.booking_id and record.booking.valet_day_id:
                    void_booking_earnings(record.booking)
                retried += 1
            else:
                record.failure_reason = str(exc)
                record.save(update_fields=["failure_reason"])
            continue
        except stripe.error.StripeError as exc:
            record.failure_reason = str(exc)
            record.save(update_fields=["failure_reason"])
            continue
        record.stripe_refund_id = refund.id
        record.status = "succeeded"
        record.processed_at = timezone.now()
        record.save(update_fields=["stripe_refund_id", "status", "processed_at"])
        PaymentTransaction.objects.get_or_create(
            stripe_refund_id=refund.id,
            defaults={
                "booking": record.booking,
                "user": record.user,
                "stripe_payment_intent_id": refund.id,
                "transaction_type": "refund",
                "amount": record.requested_amount,
                "currency": original.currency,
                "status": "succeeded",
            },
        )
        if record.booking_id and record.booking.valet_day_id:
            void_booking_earnings(record.booking)
        retried += 1
    return retried


def _paid_amount(booking: BookedAppointment) -> Decimal:
    payment = PaymentTransaction.objects.filter(
        booking=booking,
        transaction_type="payment",
        status="succeeded",
    ).first()
    if payment is not None:
        return money(payment.amount)
    return money(booking.total_amount or 0)


def record_venue_earning(booking: BookedAppointment) -> None:
    """Write commission, a free-wash credit, and any concession once the job is completed."""
    if not booking.valet_day_id or not booking.venue_id:
        return
    day = booking.valet_day
    venue = booking.venue
    snapshot = booking.venue_terms_snapshot or {}
    paid = _paid_amount(booking)
    commission_type = snapshot.get("commission_type") or "none"
    with transaction.atomic():
        if not VenueEarning.objects.filter(booking=booking).exists():
            if commission_type == "percent":
                percent = Decimal(str(snapshot.get("commission_percent") or "0"))
                VenueEarning.objects.create(
                    venue=venue,
                    valet_day=day,
                    booking=booking,
                    booking_reference=booking.booking_reference,
                    service_name=getattr(booking.service_type, "name", "") or "",
                    kind=VenueEarning.KIND_COMMISSION,
                    amount=money(paid * percent / Decimal("100")),
                )
            elif commission_type == "free_wash_every_n":
                every = int(snapshot.get("free_wash_every_n") or 0)
                completed = BookedAppointment.objects.filter(
                    venue=venue, valet_day__isnull=False, status="completed"
                ).count()
                if every > 0 and completed > 0 and completed % every == 0:
                    VenueEarning.objects.create(
                        venue=venue,
                        valet_day=day,
                        booking=booking,
                        booking_reference=booking.booking_reference,
                        service_name=getattr(booking.service_type, "name", "") or "",
                        kind=VenueEarning.KIND_FREE_WASH,
                        amount=paid,
                    )
        terms = venue.terms.filter(superseded_at__isnull=True).first()
        fee = day.concession_fee_override
        period_kind = "none"
        if fee is None and terms is not None:
            fee = terms.concession_fee_amount
            period_kind = terms.concession_fee_period
        elif terms is not None:
            period_kind = terms.concession_fee_period
        fee = money(fee or 0)
        if fee <= 0 or period_kind in (None, "", "none"):
            return
        if period_kind == "per_day":
            if not VenueEarning.objects.filter(valet_day=day, kind=VenueEarning.KIND_CONCESSION).exists():
                VenueEarning.objects.create(
                    venue=venue,
                    valet_day=day,
                    service_name="Concession",
                    kind=VenueEarning.KIND_CONCESSION,
                    amount=fee,
                )
        elif period_kind == "per_month":
            period = day.date.strftime("%Y-%m")
            if not VenueEarning.objects.filter(venue=venue, kind=VenueEarning.KIND_CONCESSION, period=period).exists():
                VenueEarning.objects.create(
                    venue=venue,
                    valet_day=day,
                    service_name="Concession",
                    kind=VenueEarning.KIND_CONCESSION,
                    amount=fee,
                    period=period,
                )


def redeem_free_wash(venue: Venue) -> VenueEarning:
    """Turn the oldest free-wash credit into a winner voucher for the venue contact."""
    if not venue.internal_contact_email:
        raise ValueError("Add a venue contact email before redeeming a free wash.")
    row = (
        VenueEarning.objects.select_for_update()
        .filter(venue=venue, kind=VenueEarning.KIND_FREE_WASH, redeemed_at__isnull=True)
        .order_by("created_at")
        .first()
    )
    if row is None:
        raise ValueError("This venue has no free-wash credit to redeem.")
    code = f"VW-{secrets.token_hex(4).upper()}"
    WinnerVoucher.objects.create(
        code=code,
        assigned_email=venue.internal_contact_email,
        credit_amount=row.amount or Decimal("0.00"),
    )
    row.redeemed_at = timezone.now()
    row.redeemed_code = code
    row.save(update_fields=["redeemed_at", "redeemed_code"])
    return row


def void_booking_earnings(booking: BookedAppointment) -> int:
    """A refund after completion drops the commission or free-wash row for that booking."""
    if not booking.valet_day_id:
        return 0
    return VenueEarning.objects.filter(booking=booking, voided_at__isnull=True).update(voided_at=timezone.now())


def mark_earning_paid(row: VenueEarning, actor: str) -> VenueEarning:
    """Support records that this venue amount was paid. Nothing is sent automatically."""
    if row.voided_at is not None:
        raise ValueError("This earning was voided by a refund.")
    if row.paid_at is None:
        row.paid_at = timezone.now()
        row.paid_by = actor
        row.save(update_fields=["paid_at", "paid_by"])
    return row


def _venue_discount(booking: BookedAppointment) -> Decimal:
    snapshot = booking.venue_terms_snapshot or {}
    percent = Decimal(str(snapshot.get("discount_percent") or "0"))
    total = money(booking.total_amount or 0)
    if percent <= 0 or percent >= 100:
        return Decimal("0.00")
    sticker = money(total / (Decimal("1") - percent / Decimal("100")))
    return money(sticker - total)


def day_report(day: ValetDay) -> dict:
    """Bookings, money, and ledger rows for one valet day. No customer contact details."""
    bookings = list(
        BookedAppointment.objects.filter(valet_day=day).select_related("service_type").order_by("start_time")
    )
    live = [booking for booking in bookings if booking.status != "cancelled"]
    revenue = money(sum(((booking.total_amount or Decimal("0")) for booking in live), Decimal("0")))
    discounts = money(sum((_venue_discount(booking) for booking in live), Decimal("0")))
    counts: dict[str, int] = {}
    for booking in bookings:
        counts[booking.status] = counts.get(booking.status, 0) + 1
    earnings = list(VenueEarning.objects.filter(valet_day=day).order_by("created_at"))
    commission = money(
        sum(
            (row.amount for row in earnings if row.kind == VenueEarning.KIND_COMMISSION and row.voided_at is None),
            Decimal("0"),
        )
    )
    concession = money(
        sum(
            (row.amount for row in earnings if row.kind == VenueEarning.KIND_CONCESSION and row.voided_at is None),
            Decimal("0"),
        )
    )
    free_wash = money(
        sum(
            (row.amount for row in earnings if row.kind == VenueEarning.KIND_FREE_WASH and row.voided_at is None),
            Decimal("0"),
        )
    )
    ex_vat = money(revenue / (Decimal("1") + VAT_RATE))
    return {
        "metrics": {
            "statusCounts": counts,
            "revenue": str(revenue),
            "revenueExVat": str(ex_vat),
            "discounts": str(discounts),
            "commission": str(commission),
            "concession": str(concession),
            "freeWash": str(free_wash),
            "contribution": str(money(ex_vat - commission - concession)),
        },
        "bookings": [
            {
                "reference": booking.booking_reference,
                "status": booking.status,
                "start": booking.start_time.strftime("%H:%M") if booking.start_time else "",
                "service": booking.service_type.name if booking.service_type_id else "",
                "total": str(money(booking.total_amount or 0)),
                "discount": str(_venue_discount(booking)),
            }
            for booking in bookings
        ],
        "earnings": [
            {
                "id": str(row.id),
                "kind": row.kind,
                "amount": str(row.amount),
                "bookingReference": row.booking_reference,
                "voidedAt": "" if row.voided_at is None else row.voided_at.isoformat(),
                "paidAt": "" if row.paid_at is None else row.paid_at.isoformat(),
                "paidBy": row.paid_by,
                "redeemedCode": row.redeemed_code,
            }
            for row in earnings
        ],
    }


def earnings_rows(year: int, month: int, venue_id: str = "") -> list[dict]:
    """One row per venue per date. No customer name, email, phone, or plate."""
    start = datetime(year, month, 1).date()
    end = datetime(year + 1, 1, 1).date() if month == 12 else datetime(year, month + 1, 1).date()
    days = ValetDay.objects.filter(date__gte=start, date__lt=end).select_related("venue")
    if venue_id:
        days = days.filter(venue_id=venue_id)
    grouped: dict[tuple, list] = {}
    for day in days:
        grouped.setdefault((day.venue_id, day.date), []).append(day)
    payload = []
    for (_venue_id, on_date), group in sorted(grouped.items(), key=lambda item: (item[0][1], item[1][0].venue.name)):
        booking_qs = BookedAppointment.objects.filter(valet_day__in=group).exclude(status="cancelled")
        revenue = money(sum(((booking.total_amount or Decimal("0")) for booking in booking_qs), Decimal("0")))
        commission = money(
            sum(
                VenueEarning.objects.filter(
                    valet_day__in=group,
                    kind=VenueEarning.KIND_COMMISSION,
                    voided_at__isnull=True,
                ).values_list("amount", flat=True),
                Decimal("0"),
            )
        )
        payload.append(
            {
                "date": on_date.isoformat(),
                "bookings": booking_qs.count(),
                "completed": booking_qs.filter(status="completed").count(),
                "revenue": str(revenue),
                "commission": str(commission),
            }
        )
    return payload


def valet_reschedule_error(booking: BookedAppointment, new_date, new_time) -> str | None:
    """A valet booking can only move to another open slot on the same valet day."""
    day = booking.valet_day
    if day is None or day.status not in (ValetDay.STATUS_OPEN, ValetDay.STATUS_CONFIRMED):
        return "This valet day is not open for rescheduling."
    if new_date != day.date:
        return "Choose another slot on the same valet day."
    try:
        starts = build_slot_starts(day.start_time, day.end_time, day.slot_minutes)
    except ValetScheduleError:
        return "That valet day has no slots."
    slot = new_time.replace(second=0, microsecond=0)
    if slot not in starts:
        return "That slot is not on this valet day."
    taken = BookedAppointment.objects.filter(valet_day=day, start_time=slot).exclude(status="cancelled").exclude(pk=booking.pk)
    if taken.exists():
        return "That slot is already booked."
    try:
        starts_at, _ends = aware_window(day.date, day.start_time, day.end_time)
    except ValetScheduleError:
        return "That valet day has no slots."
    if timezone.now() >= starts_at - timedelta(hours=day.booking_cutoff_hours):
        return "Booking for this valet day has closed."
    return None
