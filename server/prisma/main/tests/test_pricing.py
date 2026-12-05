"""
Pricing rules: VAT 13.5%, travel fee EUR 10, SUV surcharge, express fee, business hours.

These tests pin the owner-confirmed constants and the quote math customers see / pay.
"""
from decimal import Decimal

from django.test import SimpleTestCase, TestCase

from main.pricing import (
    BUSINESS_HOURS_END,
    BUSINESS_HOURS_LABEL,
    BUSINESS_HOURS_START,
    EXPRESS_FEE_EUR,
    FREE_ZONE_RADIUS_KM,
    MAX_SERVICE_RADIUS_KM,
    TRAVEL_SURCHARGE_EUR,
    VAT_RATE,
    VAT_RATE_PERCENT,
    public_pricing_constants,
)
from main.services.booking_quote import (
    compute_price_breakdown_parts,
    line_total_inc_vat_to_parts,
    quote_booking_for_user,
    validate_booking_financials,
)
from main.tests.helpers import (
    make_addon,
    make_service,
    make_user,
    set_suv_percent,
)
from main.utils.geo_utils import classify_service_area, travel_surcharge_for_location


class PricingConstantsTests(SimpleTestCase):
    def test_vat_is_thirteen_point_five_percent(self):
        self.assertEqual(VAT_RATE, Decimal("0.135"))
        self.assertEqual(VAT_RATE_PERCENT, Decimal("13.50"))

    def test_travel_fee_is_ten_euro(self):
        self.assertEqual(TRAVEL_SURCHARGE_EUR, Decimal("10.00"))

    def test_express_fee_is_thirty_euro(self):
        self.assertEqual(EXPRESS_FEE_EUR, Decimal("30.00"))

    def test_service_area_radii(self):
        self.assertEqual(FREE_ZONE_RADIUS_KM, 25.0)
        self.assertEqual(MAX_SERVICE_RADIUS_KM, 35.0)

    def test_business_hours_label(self):
        self.assertEqual(BUSINESS_HOURS_LABEL, "9am-9pm")
        self.assertEqual(BUSINESS_HOURS_START, "09:00")
        self.assertEqual(BUSINESS_HOURS_END, "21:00")

    def test_public_pricing_constants_payload(self):
        payload = public_pricing_constants(suv_surcharge_percent=15)
        self.assertEqual(payload["vat_rate_percent"], 13.5)
        self.assertEqual(payload["travel_surcharge_eur"], 10.0)
        self.assertEqual(payload["express_fee_eur"], 30.0)
        self.assertEqual(payload["business_hours_label"], "9am-9pm")
        self.assertEqual(payload["suv_surcharge_percent"], 15.0)


class VatSplitTests(SimpleTestCase):
    def test_line_total_splits_at_13_5(self):
        sub_ex, vat_amt, total = line_total_inc_vat_to_parts(Decimal("113.50"))
        self.assertEqual(total, Decimal("113.50"))
        self.assertEqual(sub_ex + vat_amt, total)
        # 113.50 / 1.135 ≈ 100.00 net, 13.50 VAT
        self.assertEqual(sub_ex, Decimal("100.00"))
        self.assertEqual(vat_amt, Decimal("13.50"))


class GeoTravelFeeTests(SimpleTestCase):
    def test_inside_free_zone(self):
        # Spire itself
        zone, distance, fee = classify_service_area(53.3498, -6.2603)
        self.assertEqual(zone, "in_zone")
        self.assertLessEqual(distance, FREE_ZONE_RADIUS_KM)
        self.assertEqual(fee, Decimal("0"))

    def test_surcharge_zone_uses_ten_euro(self):
        # ~30 km north of Spire (approx)
        zone, distance, fee = classify_service_area(53.62, -6.2603)
        self.assertEqual(zone, "surcharge")
        self.assertGreater(distance, FREE_ZONE_RADIUS_KM)
        self.assertLessEqual(distance, MAX_SERVICE_RADIUS_KM)
        self.assertEqual(fee, Decimal("10.00"))

    def test_out_of_area(self):
        zone, distance, fee = classify_service_area(54.5, -6.2603)
        self.assertEqual(zone, "out_of_area")
        self.assertGreater(distance, MAX_SERVICE_RADIUS_KM)
        self.assertIsNone(fee)


class QuotePricingTests(TestCase):
    def setUp(self):
        set_suv_percent("15.00")
        self.user = make_user(email="pricing@example.com")
        self.service = make_service(price="100.00")
        self.addon = make_addon(price="20.00")

    def test_base_quote_vat_rate_and_no_travel_near_spire(self):
        quote = quote_booking_for_user(
            self.user,
            service=self.service,
            addons=[],
            is_suv=False,
            is_express=False,
            apply_partner_booking_discount=False,
            latitude=53.3498,
            longitude=-6.2603,
        )
        self.assertEqual(quote["vat_rate_percent"], 13.5)
        self.assertEqual(quote["travel_surcharge_eur"], 10.0)
        self.assertEqual(quote["express_fee_eur"], 30.0)
        self.assertEqual(quote["travel_surcharge"], 0.0)
        self.assertEqual(quote["payable_full"]["total"], 100.0)
        # VAT-inclusive 100 → net ≈ 88.11, VAT ≈ 11.89
        self.assertAlmostEqual(
            quote["payable_full"]["subtotal"] + quote["payable_full"]["vat"],
            quote["payable_full"]["total"],
            places=2,
        )

    def test_travel_surcharge_added_in_25_35km_zone(self):
        quote = quote_booking_for_user(
            self.user,
            service=self.service,
            addons=[],
            is_suv=False,
            is_express=False,
            apply_partner_booking_discount=False,
            latitude=53.62,
            longitude=-6.2603,
        )
        self.assertEqual(quote["travel_surcharge"], 10.0)
        self.assertEqual(quote["payable_full"]["total"], 110.0)
        self.assertEqual(quote["payable_full"].get("travel_surcharge"), 10.0)

    def test_fleet_user_skips_travel_surcharge(self):
        fleet_user = make_user(email="fleet@example.com", is_fleet_owner=True)
        fee = travel_surcharge_for_location(fleet_user, 53.62, -6.2603)
        self.assertEqual(fee, Decimal("0"))

    def test_suv_surcharge_percent_applied(self):
        parts = compute_price_breakdown_parts(
            self.user,
            self.service,
            [],
            is_suv=True,
            is_express=False,
            exclude_service_price=False,
            latitude=53.3498,
            longitude=-6.2603,
        )
        # 100 service + 15% SUV = 115 sticker
        self.assertEqual(parts["suv_surcharge_inc_vat"], Decimal("15.00"))
        self.assertEqual(parts["sticker_inc_vat"], Decimal("115.00"))
        self.assertEqual(parts["total_inc_vat"], Decimal("115.00"))

    def test_express_fee_from_pricing_constant(self):
        parts = compute_price_breakdown_parts(
            self.user,
            self.service,
            [],
            is_suv=False,
            is_express=True,
            exclude_service_price=False,
            latitude=53.3498,
            longitude=-6.2603,
        )
        self.assertEqual(parts["express_fee_inc_vat"], EXPRESS_FEE_EUR)
        self.assertEqual(parts["sticker_inc_vat"], Decimal("130.00"))

    def test_validate_booking_financials_matches_server_total(self):
        quote = quote_booking_for_user(
            self.user,
            service=self.service,
            addons=[self.addon],
            is_suv=True,
            is_express=True,
            apply_partner_booking_discount=False,
            latitude=53.62,
            longitude=-6.2603,
        )
        booking_data = {
            "service_type": {"id": str(self.service.id), "name": self.service.name},
            "addons": [{"id": str(self.addon.id)}],
            "booking_is_suv": True,
            "is_express_service": True,
            "total_amount": quote["payable_full"]["total"],
            "latitude": 53.62,
            "longitude": -6.2603,
        }
        self.assertIsNone(validate_booking_financials(self.user, booking_data))

    def test_validate_booking_financials_rejects_wrong_total(self):
        booking_data = {
            "service_type": {"id": str(self.service.id), "name": self.service.name},
            "addons": [],
            "booking_is_suv": False,
            "is_express_service": False,
            "total_amount": 999.0,
            "latitude": 53.3498,
            "longitude": -6.2603,
        }
        err = validate_booking_financials(self.user, booking_data)
        self.assertIsNotNone(err)
        self.assertIn("does not match", err)
