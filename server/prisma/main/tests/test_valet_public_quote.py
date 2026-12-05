"""Venue discount on the sticker price. No database, so the SUV path is not covered here."""
from decimal import Decimal

from django.test import SimpleTestCase

from main.services.valet_public import quote_valet_booking


class _Service:
    name = "Prisma Exterior Shine"
    price = Decimal("40.00")


class ValetQuoteTests(SimpleTestCase):
    def test_discount_comes_off_the_vat_inclusive_price_with_no_travel(self):
        quote = quote_valet_booking(service=_Service(), is_suv=False, discount_percent=Decimal("15"))
        self.assertEqual(quote["sticker_inc_vat"], 40.0)
        self.assertEqual(quote["venue_discount_inc_vat"], 6.0)
        self.assertEqual(quote["total_inc_vat"], 34.0)
        self.assertEqual(quote["travel_surcharge_inc_vat"], 0.0)
        self.assertEqual(quote["suv_surcharge_inc_vat"], 0.0)
