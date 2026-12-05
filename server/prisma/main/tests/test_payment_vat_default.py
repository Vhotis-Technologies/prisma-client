"""Ensure booking persistence defaults VAT to 13.5%, not the legacy 23% fallback."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from main.models import PendingBooking
from main.pricing import VAT_RATE_PERCENT
from main.tests.helpers import (
    make_address,
    make_service,
    make_user,
    make_valet,
    make_vehicle,
)
from main.views.payment import create_booking_from_pending


class CreateBookingVatDefaultTests(TestCase):
    def setUp(self):
        self.user = make_user(email="vat-default@example.com")
        self.service = make_service(price="113.50")
        self.valet = make_valet()
        self.address = make_address(self.user)
        self.vehicle = make_vehicle(self.user)

    @patch("main.views.payment.send_push_notification.delay")
    def test_missing_vat_rate_defaults_to_13_5(self, _mock_push):
        pending = PendingBooking.objects.create(
            booking_reference="APTVATDEFAULT1",
            user=self.user,
            booking_data={
                "date": "2030-07-01",
                "vehicle": {"id": str(self.vehicle.id)},
                "valet_type": {"id": str(self.valet.id)},
                "service_type": {
                    "id": str(self.service.id),
                    "name": self.service.name,
                },
                "address": {"id": str(self.address.id)},
                "addons": [],
                "total_amount": 113.50,
                # Intentionally omit vat_rate / subtotal / vat_amount
                "start_time": "11:00:00.000",
                "duration": 60,
            },
            detailer_booking_data={},
            payment_status="succeeded",
            expires_at=timezone.now() + timedelta(hours=1),
        )
        appointment = create_booking_from_pending(pending)
        self.assertEqual(Decimal(appointment.vat_rate), VAT_RATE_PERCENT)
        self.assertEqual(Decimal(appointment.total_amount), Decimal("113.50"))
        self.assertEqual(Decimal(appointment.subtotal_amount), Decimal("100.00"))
        self.assertEqual(Decimal(appointment.vat_amount), Decimal("13.50"))
