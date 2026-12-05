"""
Regression tests for sandbox/prod hardening: IDOR, amount binding, Decimal
detailer payload, health, Redis URL password, Celery failure helper.
"""
from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from main.models import BookedAppointment, PaymentTransaction, PendingBooking, RefundRecord
from main.tests.helpers import (
    make_address,
    make_service,
    make_user,
    make_valet,
    make_vehicle,
    set_suv_percent,
)
from main.utils.redis_url import build_redis_url
from main.views.payment import (
    build_detailer_payload_from_booking_data,
    expected_charge_cents,
    resolve_detailer_booking_payload,
)


def _booking_data(user, service, valet, address, vehicle, *, total=100.0, ref="APTSEC001"):
    return {
        "date": "2030-06-15",
        "vehicle": {"id": str(vehicle.id), "licence": vehicle.registration_number, "make": vehicle.make, "model": vehicle.model, "color": vehicle.color, "year": vehicle.year},
        "valet_type": {"id": str(valet.id), "name": valet.name},
        "service_type": {"id": str(service.id), "name": service.name},
        "address": {
            "id": str(address.id),
            "latitude": float(address.latitude),
            "longitude": float(address.longitude),
        },
        "addons": [],
        "booking_is_suv": False,
        "is_express_service": False,
        "total_amount": total,
        "subtotal_amount": round(total / 1.135, 2),
        "vat_amount": round(total - total / 1.135, 2),
        "vat_rate": 13.5,
        "start_time": "10:00:00.000",
        "duration": 60,
        "booking_reference": ref,
    }


class PaymentIdorTests(TestCase):
    def setUp(self):
        self.owner = make_user(email="owner@example.com")
        self.other = make_user(email="other@example.com")
        self.service = make_service(price="100.00")
        self.valet = make_valet()
        self.vehicle = make_vehicle(self.owner)
        self.address = make_address(self.owner)
        self.booking = BookedAppointment.objects.create(
            user=self.owner,
            vehicle=self.vehicle,
            service_type=self.service,
            valet_type=self.valet,
            address=self.address,
            booking_reference="APTIDOROWNER1",
            appointment_date="2030-06-15",
            start_time="10:00:00",
            duration=60,
            total_amount=Decimal("100.00"),
            status="confirmed",
        )
        self.txn = PaymentTransaction.objects.create(
            booking=self.booking,
            user=self.owner,
            booking_reference=self.booking.booking_reference,
            stripe_payment_intent_id="pi_idor_owner_1",
            transaction_type="payment",
            amount=Decimal("100.00"),
            currency="eur",
            status="succeeded",
        )
        self.client = APIClient()

    def test_check_payment_status_hides_other_customer_booking(self):
        self.client.force_authenticate(user=self.other)
        response = self.client.post(
            "/api/v1/payment/check_payment_status/",
            {"booking_reference": self.booking.booking_reference},
            format="json",
        )
        self.assertEqual(response.status_code, 404)

    def test_check_payment_status_hides_other_payment_intent(self):
        self.client.force_authenticate(user=self.other)
        response = self.client.post(
            "/api/v1/payment/check_payment_status/",
            {"payment_intent_id": "pi_idor_owner_1"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertFalse(body.get("has_payment"))
        self.assertEqual(body.get("payment_status"), "not_found")

    def test_confirm_payment_intent_hides_other_customer(self):
        self.client.force_authenticate(user=self.other)
        response = self.client.post(
            "/api/v1/payment/confirm_payment_intent/",
            {"payment_intent_id": "pi_idor_owner_1"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json().get("confirmed"))

    def test_owner_can_confirm_own_payment_intent(self):
        self.client.force_authenticate(user=self.owner)
        response = self.client.post(
            "/api/v1/payment/confirm_payment_intent/",
            {"payment_intent_id": "pi_idor_owner_1"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json().get("confirmed"))

    def test_get_refund_status_hides_other_customer(self):
        RefundRecord.objects.create(
            booking=self.booking,
            user=self.owner,
            original_transaction=self.txn,
            requested_amount=Decimal("10.00"),
            status="succeeded",
            admin_notes="internal only",
        )
        self.client.force_authenticate(user=self.other)
        response = self.client.post(
            "/api/v1/payment/get_refund_status/",
            {"booking_reference": self.booking.booking_reference},
            format="json",
        )
        self.assertEqual(response.status_code, 404)

    def test_owner_refund_status_omits_admin_notes(self):
        RefundRecord.objects.create(
            booking=self.booking,
            user=self.owner,
            original_transaction=self.txn,
            requested_amount=Decimal("10.00"),
            status="succeeded",
            admin_notes="secret note",
        )
        self.client.force_authenticate(user=self.owner)
        response = self.client.post(
            "/api/v1/payment/get_refund_status/",
            {"booking_reference": self.booking.booking_reference},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        refunds = response.json()["refunds"]
        self.assertEqual(len(refunds), 1)
        self.assertNotIn("admin_notes", refunds[0])


class AmountBindingTests(TestCase):
    def setUp(self):
        set_suv_percent("15.00")
        self.user = make_user(email="amt@example.com")
        self.service = make_service(price="100.00")
        self.valet = make_valet()
        self.address = make_address(self.user, lat=53.3498, lng=-6.2603)
        self.vehicle = make_vehicle(self.user)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _post(self, amount, total=100.0, ref="APTAMT001", detailer=True, **extra_booking):
        booking_data = _booking_data(
            self.user, self.service, self.valet, self.address, self.vehicle, total=total, ref=ref
        )
        booking_data.update(extra_booking)
        body = {
            "booking_data": booking_data,
            "booking_reference": ref,
            "amount": amount,
        }
        if detailer:
            body["detailer_booking_data"] = {
                "booking_reference": ref,
                "booking_date": "2030-06-15",
                "valet_type": self.valet.name,
                "service_type": self.service.name,
                "start_time": "10:00:00.000",
            }
        return self.client.post("/api/v1/payment/create_payment_sheet/", body, format="json")

    @patch("main.views.payment.stripe.EphemeralKey.create")
    @patch("main.views.payment.stripe.PaymentIntent.create")
    @patch("main.views.payment.stripe.Customer.create")
    def test_rejects_negative_amount(self, mock_customer, mock_pi, mock_ek):
        response = self._post(amount=-100, ref="APTAMTNEG")
        self.assertEqual(response.status_code, 400)
        self.assertIn("negative", response.json().get("error", "").lower())
        mock_pi.assert_not_called()

    @patch("main.views.payment.stripe.EphemeralKey.create")
    @patch("main.views.payment.stripe.PaymentIntent.create")
    @patch("main.views.payment.stripe.Customer.create")
    def test_rejects_undercharge_amount(self, mock_customer, mock_pi, mock_ek):
        response = self._post(amount=1, total=100.0, ref="APTAMTUNDER")
        self.assertEqual(response.status_code, 400)
        self.assertIn("does not match", response.json().get("error", ""))
        mock_pi.assert_not_called()

    @patch("main.views.payment.stripe.EphemeralKey.create")
    @patch("main.views.payment.stripe.PaymentIntent.create")
    @patch("main.views.payment.stripe.Customer.create")
    def test_charges_server_expected_cents(self, mock_customer, mock_pi, mock_ek):
        mock_customer.return_value = MagicMock(id="cus_amt")
        mock_pi.return_value = MagicMock(id="pi_amt", client_secret="sec")
        mock_ek.return_value = MagicMock(secret="ek")
        response = self._post(amount=10000, total=100.0, ref="APTAMTOK")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(mock_pi.call_args.kwargs["amount"], 10000)

    def test_zero_without_free_entitlement_rejected(self):
        response = self._post(amount=0, total=0, ref="APTAMTZERO")
        self.assertEqual(response.status_code, 400)
        self.assertIn("required", response.json().get("error", "").lower())


class DetailerPayloadTests(TestCase):
    def setUp(self):
        set_suv_percent("15.00")
        self.user = make_user(email="dec@example.com")
        self.service = make_service(price="100.00")
        self.valet = make_valet()
        self.address = make_address(self.user, lat=53.3498, lng=-6.2603)
        self.vehicle = make_vehicle(self.user)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_build_detailer_payload_casts_decimal_coords(self):
        booking_data = _booking_data(
            self.user, self.service, self.valet, self.address, self.vehicle, ref="APTDEC001"
        )
        # Force Decimal coords like ORM Address fields
        booking_data["address"] = {"id": str(self.address.id)}
        payload = build_detailer_payload_from_booking_data(booking_data, self.user, "APTDEC001")
        self.assertIsInstance(payload["latitude"], float)
        self.assertIsInstance(payload["longitude"], float)
        # Must be JSON-serializable without DjangoJSONEncoder
        json.dumps(payload)

    def test_resolve_rejects_incomplete_client_payload(self):
        booking_data = _booking_data(
            self.user, self.service, self.valet, self.address, self.vehicle, ref="APTINCOMP"
        )
        # Empty valet name from missing valet_type name would fail — wipe date
        booking_data["date"] = ""
        booking_data["appointment_date"] = ""
        with self.assertRaises(ValueError) as ctx:
            resolve_detailer_booking_payload(
                booking_data,
                self.user,
                "APTINCOMP",
                client_payload={"booking_reference": "APTINCOMP"},
            )
        self.assertIn("booking_date", str(ctx.exception))

    @patch("main.views.payment.stripe.EphemeralKey.create")
    @patch("main.views.payment.stripe.PaymentIntent.create")
    @patch("main.views.payment.stripe.Customer.create")
    def test_create_payment_sheet_without_client_detailer_payload(self, mock_customer, mock_pi, mock_ek):
        mock_customer.return_value = MagicMock(id="cus_dec")
        mock_pi.return_value = MagicMock(id="pi_dec", client_secret="sec")
        mock_ek.return_value = MagicMock(secret="ek")
        booking_data = _booking_data(
            self.user, self.service, self.valet, self.address, self.vehicle, ref="APTDEC002"
        )
        # Omit detailer_booking_data so server builds it (Decimal lat/lng path)
        booking_data["address"] = {"id": str(self.address.id)}
        response = self.client.post(
            "/api/v1/payment/create_payment_sheet/",
            {
                "booking_data": booking_data,
                "booking_reference": "APTDEC002",
                "amount": 10000,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        pending = PendingBooking.objects.get(booking_reference="APTDEC002")
        self.assertIsInstance(pending.detailer_booking_data.get("latitude"), float)
        json.dumps(pending.detailer_booking_data)


class HealthAndRedisTests(SimpleTestCase):
    def test_health_endpoint(self):
        client = APIClient()
        response = client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.decode(), "ok")

    def test_health_endpoint_accepts_loopback_host(self):
        """Docker healthchecks send Host: 127.0.0.1 — must not 400 DisallowedHost."""
        from django.conf import settings

        client = APIClient()
        # Even with a tight public hostname list, loopback stays allowed for probes.
        with self.settings(ALLOWED_HOSTS=["client.prismavalet.com", "127.0.0.1", "localhost"]):
            response = client.get("/health", HTTP_HOST="127.0.0.1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.decode(), "ok")
        self.assertIn("127.0.0.1", settings.ALLOWED_HOSTS)

    def test_build_redis_url_with_password(self):
        url = build_redis_url("prisma_redis", 6379, 0, password="s3cret")
        self.assertEqual(url, "redis://:s3cret@prisma_redis:6379/0")

    def test_build_redis_url_without_password(self):
        url = build_redis_url("prisma_redis", 6379, 1, password="")
        self.assertEqual(url, "redis://prisma_redis:6379/1")


class CeleryHelperTests(SimpleTestCase):
    def test_fail_and_retry_raises_retry(self):
        from celery.exceptions import Retry
        from main.tasks.celery_helpers import fail_and_retry

        class FakeTask:
            def retry(self, exc=None, countdown=None, max_retries=None):
                raise Retry(exc=exc)

        with self.assertRaises(Retry):
            fail_and_retry(FakeTask(), RuntimeError("boom"), task_name="unit_test_task")
