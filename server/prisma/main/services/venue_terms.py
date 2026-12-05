"""
Validation for venue codes and commercial terms.

Discount percent plus a percent commission must stay within the venue cap unless
Support records who overrode the cap and why. Concession fees are internal and
are not part of the customer-facing cap.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from django.utils.text import slugify

from main.models.venue import VALET_V1_SERVICES, Venue, VenueTerms

COMMISSION_NONE = "none"
COMMISSION_PERCENT = "percent"
COMMISSION_FREE_WASH = "free_wash_every_n"
CONCESSION_NONE = "none"

CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{2,15}$")
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class VenueTermsError(ValueError):
    """A venue or terms payload failed validation."""


def normalize_code(raw: Any) -> str:
    """Uppercase a venue code and strip surrounding space."""
    return str(raw or "").strip().upper()


def parse_percent(raw: Any, field: str) -> Decimal:
    """Parse a 0–100 percent with up to two decimal places."""
    try:
        value = Decimal(str(raw if raw is not None else "0").strip())
    except (InvalidOperation, AttributeError) as exc:
        raise VenueTermsError(f"{field} must be a number.") from exc
    if value < 0 or value > 100:
        raise VenueTermsError(f"{field} must be between 0 and 100.")
    return value.quantize(Decimal("0.01"))


def parse_money(raw: Any, field: str) -> Decimal:
    """Parse a non-negative money amount."""
    try:
        value = Decimal(str(raw if raw is not None else "0").strip())
    except (InvalidOperation, AttributeError) as exc:
        raise VenueTermsError(f"{field} must be a number.") from exc
    if value < 0:
        raise VenueTermsError(f"{field} cannot be negative.")
    return value.quantize(Decimal("0.01"))


def normalize_services(raw: Any) -> list[str]:
    """Keep only v1 service names, in catalog order, with at least one selected."""
    if not isinstance(raw, list) or not raw:
        raise VenueTermsError("Choose at least one allowed service.")
    chosen = []
    for name in raw:
        label = str(name or "").strip()
        if label not in VALET_V1_SERVICES:
            raise VenueTermsError(f"Unknown service '{label}'.")
        if label not in chosen:
            chosen.append(label)
    ordered = [name for name in VALET_V1_SERVICES if name in chosen]
    if not ordered:
        raise VenueTermsError("Choose at least one allowed service.")
    return ordered


def cap_is_exceeded(
    discount_percent: Decimal,
    commission_type: str,
    commission_percent: Decimal | None,
    cap_percent: Decimal,
) -> bool:
    """True when discount plus percent-commission is above the cap."""
    commission = commission_percent if commission_type == COMMISSION_PERCENT else Decimal("0")
    if commission is None:
        commission = Decimal("0")
    return (discount_percent + commission) > cap_percent


def clean_terms_payload(data: dict, *, override_by: str) -> dict:
    """
    Validate a terms write.

    ``override_by`` is the Support actor email. It is stored only when the
    combined discount and percent commission exceed the cap and a reason is present.
    """
    discount = parse_percent(data.get("discount_percent", 0), "Discount percent")
    cap = parse_percent(data.get("combined_cost_cap_percent", 20), "Combined cost cap")
    services = normalize_services(data.get("allowed_service_types"))

    commission_type = str(data.get("commission_type") or COMMISSION_NONE).strip()
    if commission_type not in VenueTerms.COMMISSION_CHOICES:
        raise VenueTermsError("Unknown commission type.")

    commission_percent = None
    free_wash_every_n = None
    if commission_type == COMMISSION_PERCENT:
        if data.get("commission_percent") in (None, ""):
            raise VenueTermsError("Commission percent is required for a percent commission.")
        commission_percent = parse_percent(data.get("commission_percent"), "Commission percent")
    elif commission_type == COMMISSION_FREE_WASH:
        try:
            free_wash_every_n = int(data.get("free_wash_every_n"))
        except (TypeError, ValueError) as exc:
            raise VenueTermsError("Free wash every N must be a whole number.") from exc
        if free_wash_every_n < 1:
            raise VenueTermsError("Free wash every N must be at least 1.")

    period = str(data.get("concession_fee_period") or CONCESSION_NONE).strip()
    if period not in VenueTerms.CONCESSION_CHOICES:
        raise VenueTermsError("Unknown concession fee period.")
    amount = Decimal("0.00")
    if period != CONCESSION_NONE:
        if data.get("concession_fee_amount") in (None, ""):
            raise VenueTermsError("Concession fee amount is required for this period.")
        amount = parse_money(data.get("concession_fee_amount"), "Concession fee")

    reason = str(data.get("cap_override_reason") or "").strip()
    actor = (override_by or "").strip()
    if cap_is_exceeded(discount, commission_type, commission_percent, cap):
        if not reason or not actor:
            raise VenueTermsError(
                "Discount plus commission percent exceeds the cap. "
                "Save an override reason to continue."
            )
        stored_by = actor
        stored_reason = reason
    else:
        stored_by = ""
        stored_reason = ""

    return {
        "discount_percent": discount,
        "allowed_service_types": services,
        "commission_type": commission_type,
        "commission_percent": commission_percent,
        "free_wash_every_n": free_wash_every_n,
        "concession_fee_amount": amount,
        "concession_fee_period": period,
        "combined_cost_cap_percent": cap,
        "cap_override_by": stored_by,
        "cap_override_reason": stored_reason,
    }


def clean_code(raw: Any, *, exclude_venue_id=None) -> str:
    """Validate a unique uppercase venue code."""
    code = normalize_code(raw)
    if not CODE_RE.match(code):
        raise VenueTermsError(
            "Code must be 3–16 characters: letters, numbers, and hyphens, starting with a letter or number."
        )
    qs = Venue.objects.filter(code=code)
    if exclude_venue_id is not None:
        qs = qs.exclude(pk=exclude_venue_id)
    if qs.exists():
        raise VenueTermsError("That code is already in use.")
    return code


def clean_slug(raw: Any, *, fallback_name: str, exclude_venue_id=None) -> str:
    """Validate a unique slug, generating one from the venue name when blank."""
    source = str(raw or "").strip() or fallback_name
    slug = slugify(source)[:80].strip("-")
    if not slug or not SLUG_RE.match(slug):
        raise VenueTermsError("Slug must be lowercase letters, numbers, and hyphens.")
    qs = Venue.objects.filter(slug=slug)
    if exclude_venue_id is not None:
        qs = qs.exclude(pk=exclude_venue_id)
    if qs.exists():
        raise VenueTermsError("That link slug is already in use.")
    return slug


def parse_coordinate(raw: Any, field: str, *, minimum: Decimal, maximum: Decimal) -> Decimal:
    """Parse a required latitude or longitude inside its geographic range."""
    if raw in (None, ""):
        raise VenueTermsError(f"{field} is required.")
    try:
        value = Decimal(str(raw).strip())
    except (InvalidOperation, AttributeError) as exc:
        raise VenueTermsError(f"{field} must be a number.") from exc
    if value < minimum or value > maximum:
        raise VenueTermsError(f"{field} is out of range.")
    return value.quantize(Decimal("0.00000001"))
