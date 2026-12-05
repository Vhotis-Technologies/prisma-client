"""
Canonical booking pricing constants for Prisma Car Care.

Owner-confirmed business rules:
- Irish reduced VAT on valet bookings: 13.5%
- Travel surcharge for B2C/guest bookings 25–35 km from the Spire: EUR 10
- Express fee: EUR 30
- Public support / booking hours label: 9am–9pm

Import these values anywhere VAT, travel fee, express fee, or business hours are
defined, defaulted, computed, or returned to clients. Do not hard-code duplicates.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, Optional

# VAT on valet / booking line items (fraction and percent forms).
VAT_RATE = Decimal("0.135")
VAT_RATE_PERCENT = Decimal("13.50")

# Travel surcharge (B2C / guest only) when 25–35 km from Spire of Dublin.
TRAVEL_SURCHARGE_EUR = Decimal("10.00")
FREE_ZONE_RADIUS_KM = 25.0
MAX_SERVICE_RADIUS_KM = 35.0

# Flat express booking fee (VAT-inclusive sticker stack).
EXPRESS_FEE_EUR = Decimal("30.00")

# Public support / booking hours shown in apps (Europe/Dublin local time).
BUSINESS_HOURS_START = "09:00"
BUSINESS_HOURS_END = "21:00"
BUSINESS_HOURS_LABEL = "9am-9pm"


def public_pricing_constants(
    *,
    suv_surcharge_percent: Optional[float] = None,
) -> Dict[str, Any]:
    """
    JSON-serialisable pricing constants for catalog / quote responses.

    Args:
        suv_surcharge_percent: Optional admin SUV / MPV percent to include.

    Returns:
        Dict of pricing fields clients should prefer over local hard-codes.
    """
    payload: Dict[str, Any] = {
        "vat_rate_percent": float(VAT_RATE_PERCENT),
        "travel_surcharge_eur": float(TRAVEL_SURCHARGE_EUR),
        "express_fee_eur": float(EXPRESS_FEE_EUR),
        "travel_free_radius_km": FREE_ZONE_RADIUS_KM,
        "travel_max_radius_km": MAX_SERVICE_RADIUS_KM,
        "business_hours_label": BUSINESS_HOURS_LABEL,
        "business_hours_start": BUSINESS_HOURS_START,
        "business_hours_end": BUSINESS_HOURS_END,
    }
    if suv_surcharge_percent is not None:
        payload["suv_surcharge_percent"] = float(suv_surcharge_percent)
    return payload
