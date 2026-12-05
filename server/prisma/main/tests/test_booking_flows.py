"""
Core booking flows: authenticated quote/catalog, guest catalog/quote, tickets,
and payment intent creation with Stripe mocked.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.test import TestCase
from rest_framework.test import APIClient

from main.models import PendingBooking, Ticket
from main.pricing import BUSINESS_HOURS_LABEL, TRAVEL_SURCHARGE_EUR, VAT_RATE_PERCENT
from main.tests.helpers import (
    make_address,
    make_service,
    make_user,
    make_valet,
    make_vehicle,
    set_suv_percent,
)


class CatalogApiTests(TestCase):
    def setUp(self):
        set_suv_percent("15.00")
        self.service = make_service()
        self.valet = make_valet()
        self.client = APIClient()
        self.user = make_user(email="catalog@example.com")
        self.client.force_authenticate(user=self.user)

    def test_service_catalog_exposes_pricing_constants(self):
        response = self.client.get("/api/v1/events/get_service_type/")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["vat_rate_percent"], float(VAT_RATE_PERCENT))
        self.assertEqual(body["travel_surcharge_eur"], float(TRAVEL_SURCHARGE_EUR))
        self.assertEqual(body["business_hours_label"], BUSINESS_HOURS_LABEL)
        self.assertEqual(body["suv_surcharge_percent"], 15.0)
        self.assertTrue(any(s["id"] == str(self.service.id) for s in body["services"]))

    def test_guest_catalog_exposes_pricing_constants(self):
        guest = APIClient()
        response = guest.get("/api/v1/guest/catalog/")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["vat_rate_percent"], float(VAT_RATE_PERCENT))
        self.assertEqual(body["travel_surcharge_eur"], float(TRAVEL_SURCHARGE_EUR))
        self.assertEqual(body["business_hours_label"], BUSINESS_HOURS_LABEL)
        self.assertIn("services", body)
        self.assertIn("valets", body)


class QuoteApiTests(TestCase):
    def setUp(self):
        set_suv_percent("15.00")
        self.service = make_service(price="100.00")
        self.user = make_user(email="quote@example.com")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_authenticated_quote_includes_travel_and_vat(self):
        response = self.client.post(
            "/api/v1/events/quote_booking/",
            {
                "service_type_id": str(self.service.id),
                "addon_ids": [],
                "is_suv": False,
                "is_express": False,
                "apply_partner_booking_discount": False,
                "latitude": 53.62,
                "longitude": -6.2603,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["vat_rate_percent"], 13.5)
        self.assertEqual(body["travel_surcharge"], 10.0)
        self.assertEqual(body["payable_full"]["total"], 110.0)

    def test_guest_quote_works_without_auth(self):
        guest = APIClient()
        response = guest.post(
            "/api/v1/guest/quote_booking/",
            {
                "service_type_id": str(self.service.id),
                "addon_ids": [],
                "is_suv": False,
                "is_express": False,
                "latitude": 53.3498,
                "longitude": -6.2603,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["vat_rate_percent"], 13.5)
        self.assertEqual(body["payable_full"]["total"], 100.0)


class TicketApiTests(TestCase):
    def setUp(self):
        self.user = make_user(email="tickets@example.com")
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    @patch("main.views.tickets.send_ticket_created_email.delay")
    def test_create_list_and_detail_ticket(self, mock_email):
        create = self.client.post(
            "/api/v1/tickets/create/",
            {
                "issue_type": "booking",
                "description": "My booking was not assigned a detailer.",
                "booking_reference": "APTTEST123",
            },
            format="json",
        )
        self.assertEqual(create.status_code, 201)
        payload = create.json()
        self.assertTrue(payload["ticket_code"])
        self.assertEqual(Ticket.objects.filter(user=self.user).count(), 1)
        mock_email.assert_called_once()

        listed = self.client.get("/api/v1/tickets/list/")
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(len(listed.json()["tickets"]), 1)

        detail = self.client.get(f"/api/v1/tickets/detail/{payload['id']}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["description"], "My booking was not assigned a detailer.")


class PaymentIntentTests(TestCase):
    def setUp(self):
        set_suv_percent("15.00")
        self.user = make_user(email="pay@example.com")
        self.service = make_service(price="100.00")
        self.valet = make_valet()
        self.address = make_address(self.user)
        self.vehicle = make_vehicle(self.user)
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    @patch("main.views.payment.stripe.EphemeralKey.create")
    @patch("main.views.payment.stripe.PaymentIntent.create")
    @patch("main.views.payment.stripe.Customer.create")
    def test_create_payment_sheet_charges_quoted_total(
        self,
        mock_customer,
        mock_pi,
        mock_ek,
    ):
        mock_customer.return_value = MagicMock(id="cus_test_123")
        mock_pi.return_value = MagicMock(
            id="pi_test_123",
            client_secret="pi_test_123_secret",
        )
        mock_ek.return_value = MagicMock(secret="ek_test_secret")

        booking_data = {
            "date": "2030-06-15",
            "vehicle": {"id": str(self.vehicle.id)},
            "valet_type": {"id": str(self.valet.id)},
            "service_type": {
                "id": str(self.service.id),
                "name": self.service.name,
            },
            "address": {
                "id": str(self.address.id),
                "latitude": float(self.address.latitude),
                "longitude": float(self.address.longitude),
            },
            "addons": [],
            "booking_is_suv": False,
            "is_express_service": False,
            "total_amount": 100.0,
            "subtotal_amount": 88.11,
            "vat_amount": 11.89,
            "vat_rate": 13.5,
            "start_time": "10:00:00.000",
            "duration": 60,
            "booking_reference": "APTTESTPAY001",
        }

        response = self.client.post(
            "/api/v1/payment/create_payment_sheet/",
            {
                "booking_data": booking_data,
                "booking_reference": "APTTESTPAY001",
                "detailer_booking_data": {"booking_reference": "APTTESTPAY001"},
                "amount": 10000,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body["booking_reference"], "APTTESTPAY001")
        self.assertEqual(body["paymentIntent"], "pi_test_123_secret")
        mock_pi.assert_called_once()
        pi_kwargs = mock_pi.call_args.kwargs
        self.assertEqual(pi_kwargs["amount"], 10000)
        self.assertEqual(pi_kwargs["currency"], "eur")
        self.assertTrue(
            PendingBooking.objects.filter(booking_reference="APTTESTPAY001").exists()
        )

    @patch("main.views.payment.stripe.EphemeralKey.create")
    @patch("main.views.payment.stripe.PaymentIntent.create")
    @patch("main.views.payment.stripe.Customer.create")
    def test_payment_sheet_rejects_mismatched_total(
        self,
        mock_customer,
        mock_pi,
        mock_ek,
    ):
        booking_data = {
            "date": "2030-06-15",
            "vehicle": {"id": str(self.vehicle.id)},
            "valet_type": {"id": str(self.valet.id)},
            "service_type": {
                "id": str(self.service.id),
                "name": self.service.name,
            },
            "address": {
                "id": str(self.address.id),
                "latitude": float(self.address.latitude),
                "longitude": float(self.address.longitude),
            },
            "addons": [],
            "booking_is_suv": False,
            "is_express_service": False,
            "total_amount": 50.0,
            "vat_rate": 13.5,
            "start_time": "10:00:00.000",
            "duration": 60,
            "booking_reference": "APTTESTPAYBAD",
        }
        response = self.client.post(
            "/api/v1/payment/create_payment_sheet/",
            {
                "booking_data": booking_data,
                "booking_reference": "APTTESTPAYBAD",
                "detailer_booking_data": {"booking_reference": "APTTESTPAYBAD"},
                "amount": 5000,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("does not match", response.json().get("error", ""))
        mock_pi.assert_not_called()
