"""
Public valet entry. No login.

**GET** ``lookup`` with ``code`` or ``slug``. Unknown and paused codes share one error.
**GET** ``timeslots`` with ``valet_day_id``. Same slot shape as the home booking times.

**POST** ``quote`` with ``valet_day_id``, ``slot``, ``service_name``, ``is_suv``, optional ``registration``.
"""
from __future__ import annotations

import hashlib
import logging

from django.utils.decorators import method_decorator
from django_ratelimit.decorators import ratelimit
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from main.services.valet_public import (
    GENERIC_CODE_ERROR,
    ValetBookingError,
    lookup_venue,
    quote_for_day,
    timeslots_for_day,
)
from main.services.guest import GuestEmailInUse, GuestPlateBlocked
from main.services.valet_checkout import (
    assign_valet_job_now,
    drop_checkout,
    load_checkout,
    open_confirmed_checkout,
    prepare_checkout,
    refund_cache_key,
)
from main.utils.ratelimit_helpers import rate_limit_json_response

logger = logging.getLogger(__name__)


def _plate_hash(plate: str) -> str:
    normalized = "".join(ch for ch in str(plate or "").upper() if ch.isalnum())
    if not normalized:
        return ""
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]


def _client_ip(request) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return str(forwarded).split(",", 1)[0].strip()
    return str(request.META.get("REMOTE_ADDR") or "")


@method_decorator(
    ratelimit(key="ip", rate="30/m", method="GET", block=rate_limit_json_response),
    name="get",
)
@method_decorator(
    ratelimit(key="ip", rate="30/m", method="POST", block=rate_limit_json_response),
    name="post",
)
class ValetPublicView(APIView):
    """Code and link lookup, then a venue-discount quote."""

    permission_classes = [AllowAny]
    get_actions = {"lookup": "_lookup", "timeslots": "_timeslots"}
    post_actions = {"quote": "_quote", "checkout": "_checkout", "confirm": "_confirm"}

    def get(self, request, *args, **kwargs):
        action = kwargs.get("action")
        if action not in self.get_actions:
            return Response({"error": "Invalid action"}, status=status.HTTP_400_BAD_REQUEST)
        return getattr(self, self.get_actions[action])(request)

    def post(self, request, *args, **kwargs):
        action = kwargs.get("action")
        if action not in self.post_actions:
            return Response({"error": "Invalid action"}, status=status.HTTP_400_BAD_REQUEST)
        return getattr(self, self.post_actions[action])(request)

    def _lookup(self, request):
        code = (request.query_params.get("code") or "").strip()
        slug = (request.query_params.get("slug") or "").strip()
        if not code and not slug:
            return Response({"error": GENERIC_CODE_ERROR}, status=status.HTTP_404_NOT_FOUND)
        try:
            payload = lookup_venue(code=code, slug=slug)
        except ValetBookingError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_404_NOT_FOUND)
        return Response({"data": payload})

    def _timeslots(self, request):
        try:
            payload = timeslots_for_day(str(request.query_params.get("valet_day_id") or ""))
        except ValetBookingError as exc:
            code = status.HTTP_404_NOT_FOUND if str(exc) == GENERIC_CODE_ERROR else status.HTTP_400_BAD_REQUEST
            return Response({"error": str(exc), "slots": []}, status=code)
        return Response(payload)

    def _quote(self, request):
        is_suv = request.data.get("is_suv")
        if isinstance(is_suv, str):
            is_suv = is_suv.lower() in ("1", "true", "yes")
        try:
            payload = quote_for_day(
                valet_day_id=str(request.data.get("valet_day_id") or ""),
                service_name=str(request.data.get("service_name") or ""),
                is_suv=bool(is_suv),
                registration=str(request.data.get("registration") or ""),
                slot=str(request.data.get("slot") or request.data.get("start_time") or ""),
            )
        except ValetBookingError as exc:
            code = status.HTTP_404_NOT_FOUND if str(exc) == GENERIC_CODE_ERROR else status.HTTP_400_BAD_REQUEST
            return Response({"error": str(exc)}, status=code)
        return Response({"data": payload})

    def _checkout(self, request):
        from django.db import IntegrityError
        from django_ratelimit.core import is_ratelimited

        if is_ratelimited(
            request,
            group="valet_checkout",
            key="ip",
            rate="8/h",
            method="POST",
            increment=True,
        ):
            logger.warning("valet_checkout_rate_limited ip=%s", _client_ip(request))
            return Response({"error": "Too many checkout attempts. Please try again later."}, status=429)
        body = request.data or {}
        is_suv = body.get("is_suv")
        if isinstance(is_suv, str):
            is_suv = is_suv.lower() in ("1", "true", "yes")
        payload = dict(body)
        payload["is_suv"] = bool(is_suv)
        plate_hash = _plate_hash(
            (body.get("vehicle") or {}).get("registration_number")
            or body.get("registration")
            or ""
        )
        try:
            prepared = prepare_checkout(payload)
        except (ValetBookingError, GuestEmailInUse, GuestPlateBlocked, ValueError) as exc:
            logger.warning(
                "valet_checkout_prepare_failed reason=%s checkout_id=%s amount_cents=%s booking_ref=%s plate_hash=%s",
                type(exc).__name__,
                "",
                "",
                "",
                plate_hash or "-",
            )
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        checkout_id = prepared["checkout_id"]
        booking_ref = prepared["booking_reference"]
        amount_cents = prepared["amount_cents"]
        if prepared["amount_cents"] == 0:
            snapshot = load_checkout(prepared["checkout_id"])
            try:
                pending, booking = open_confirmed_checkout(snapshot, "", None)
                assign_valet_job_now(pending, booking)
            except (ValetBookingError, GuestEmailInUse, GuestPlateBlocked, ValueError) as exc:
                drop_checkout(prepared["checkout_id"])
                logger.warning(
                    "valet_checkout_free_failed reason=%s checkout_id=%s amount_cents=%s booking_ref=%s",
                    type(exc).__name__,
                    checkout_id,
                    amount_cents,
                    booking_ref,
                )
                return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            except IntegrityError:
                drop_checkout(prepared["checkout_id"])
                logger.warning(
                    "valet_checkout_free_failed reason=IntegrityError checkout_id=%s amount_cents=%s booking_ref=%s",
                    checkout_id,
                    amount_cents,
                    booking_ref,
                )
                return Response({"error": "This booking is already being processed."}, status=status.HTTP_409_CONFLICT)
            logger.info(
                "valet_checkout_free checkout_id=%s amount_cents=%s booking_ref=%s",
                checkout_id,
                amount_cents,
                booking_ref,
            )
            logger.info("valet_booking_created booking_ref=%s amount_cents=%s free=1", booking_ref, amount_cents)
            drop_checkout(prepared["checkout_id"])
            return Response(
                {
                    "data": {
                        "free_booking": True,
                        "booking_reference": booking.booking_reference,
                        "amount_cents": 0,
                    }
                }
            )
        import stripe
        from django.conf import settings as dj_settings

        if not getattr(dj_settings, "STRIPE_SECRET_KEY", None):
            drop_checkout(prepared["checkout_id"])
            logger.error(
                "valet_checkout_stripe_failed reason=StripeNotConfigured checkout_id=%s amount_cents=%s booking_ref=%s",
                checkout_id,
                amount_cents,
                booking_ref,
            )
            return Response({"error": "Stripe is not configured."}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        stripe.api_key = dj_settings.STRIPE_SECRET_KEY
        try:
            payment_intent = stripe.PaymentIntent.create(
                amount=prepared["amount_cents"],
                currency="eur",
                receipt_email=str(payload.get("email") or "").strip().lower(),
                automatic_payment_methods={"enabled": True},
                metadata={
                    "type": "valet_booking",
                    "valet_checkout_id": prepared["checkout_id"],
                    "booking_reference": prepared["booking_reference"],
                },
            )
        except stripe.error.StripeError as exc:
            drop_checkout(prepared["checkout_id"])
            logger.warning(
                "valet_checkout_stripe_failed reason=%s checkout_id=%s amount_cents=%s booking_ref=%s",
                type(exc).__name__,
                checkout_id,
                amount_cents,
                booking_ref,
            )
            return Response({"error": str(exc)}, status=status.HTTP_502_BAD_GATEWAY)
        logger.info(
            "valet_payment_intent_created checkout_id=%s amount_cents=%s booking_ref=%s payment_intent_id=%s",
            checkout_id,
            amount_cents,
            booking_ref,
            payment_intent.id,
        )
        return Response(
            {
                "data": {
                    "paymentIntent": payment_intent.client_secret,
                    "paymentIntentId": payment_intent.id,
                    "booking_reference": prepared["booking_reference"],
                    "amount_cents": prepared["amount_cents"],
                    "currency": "eur",
                }
            }
        )

    def _confirm(self, request):
        from django.core.cache import cache

        from main.models import PaymentTransaction, PendingBooking
        from main.views.payment import PaymentView

        payment_intent_id = str((request.data or {}).get("payment_intent_id") or "").strip()
        if not payment_intent_id:
            return Response({"error": "payment_intent_id is required"}, status=status.HTTP_400_BAD_REQUEST)
        message = cache.get(refund_cache_key(payment_intent_id))
        if message:
            return Response(
                {
                    "confirmed": False,
                    "payment_intent_id": payment_intent_id,
                    "status": "refunded_slot_unavailable",
                    "message": message,
                }
            )
        pending = PendingBooking.objects.filter(stripe_payment_intent_id=payment_intent_id).select_related("user").first()
        txn = PaymentTransaction.objects.filter(stripe_payment_intent_id=payment_intent_id).select_related("user").first()
        owner = pending.user if pending is not None else (txn.user if txn is not None else None)
        if owner is not None and not getattr(owner, "is_guest", False):
            return Response({"confirmed": False, "payment_intent_id": payment_intent_id})
        return PaymentView().confirm_payment_intent(request)
