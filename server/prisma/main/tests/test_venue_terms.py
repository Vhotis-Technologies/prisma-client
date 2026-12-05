"""Cap and payload checks for venue terms. Database uniqueness is covered by the API."""
from decimal import Decimal

from django.test import SimpleTestCase

from main.services.venue_terms import (
    COMMISSION_FREE_WASH,
    COMMISSION_NONE,
    COMMISSION_PERCENT,
    VenueTermsError,
    cap_is_exceeded,
    clean_terms_payload,
)


class VenueTermsCapTests(SimpleTestCase):
    def test_percent_commission_counts_toward_the_cap(self):
        self.assertTrue(
            cap_is_exceeded(Decimal("15.00"), COMMISSION_PERCENT, Decimal("10.00"), Decimal("20.00"))
        )
        self.assertFalse(
            cap_is_exceeded(Decimal("15.00"), COMMISSION_NONE, None, Decimal("20.00"))
        )

    def test_free_wash_commission_does_not_count_as_percent(self):
        self.assertFalse(
            cap_is_exceeded(
                Decimal("15.00"),
                COMMISSION_FREE_WASH,
                Decimal("50.00"),
                Decimal("20.00"),
            )
        )

    def test_over_cap_requires_actor_and_reason(self):
        payload = {
            "discount_percent": "15",
            "commission_type": "percent",
            "commission_percent": "10",
            "combined_cost_cap_percent": "20",
            "allowed_service_types": ["Prisma Exterior Shine"],
        }
        with self.assertRaises(VenueTermsError):
            clean_terms_payload(payload, override_by="")
        with self.assertRaises(VenueTermsError):
            clean_terms_payload(payload, override_by="ops@prisma.test")

        saved = clean_terms_payload(
            {**payload, "cap_override_reason": "Concession site, approved by finance."},
            override_by="ops@prisma.test",
        )
        self.assertEqual(saved["cap_override_by"], "ops@prisma.test")
        self.assertEqual(saved["discount_percent"], Decimal("15.00"))

    def test_within_cap_drops_a_stale_override(self):
        saved = clean_terms_payload(
            {
                "discount_percent": "15",
                "commission_type": "none",
                "combined_cost_cap_percent": "20",
                "allowed_service_types": ["Prisma Exterior Shine", "Prisma Quick Sparkle"],
                "cap_override_reason": "no longer needed",
            },
            override_by="ops@prisma.test",
        )
        self.assertEqual(saved["cap_override_by"], "")
        self.assertEqual(saved["cap_override_reason"], "")
        self.assertEqual(
            saved["allowed_service_types"],
            ["Prisma Exterior Shine", "Prisma Quick Sparkle"],
        )
