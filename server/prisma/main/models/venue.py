"""
Partner venues for scheduled on-site valet days.

Support creates venues and their commercial terms. Venues have no login.
Terms are append-only: editing inserts a new row and supersedes the previous one
so existing bookings can keep the snapshot they were priced with.
"""
import uuid

from django.db import models
from django.db.models import Q


# v1 bookable washes. Exterior Shine is the default allowance; Quick Sparkle is optional per venue.
VALET_SERVICE_EXTERIOR_SHINE = "Prisma Exterior Shine"
VALET_SERVICE_QUICK_SPARKLE = "Prisma Quick Sparkle"
VALET_V1_SERVICES = (VALET_SERVICE_EXTERIOR_SHINE, VALET_SERVICE_QUICK_SPARKLE)


class Venue(models.Model):
    """A gym, office, hotel, or other site where Prisma runs a valet day."""

    TYPE_CHOICES = {
        "gym": "Gym",
        "office": "Office",
        "hotel": "Hotel",
        "mall": "Mall",
        "park": "Park",
        "residential": "Residential",
        "other": "Other",
    }

    STATUS_CHOICES = {
        "active": "Active",
        "paused": "Paused",
    }

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    venue_type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    address = models.CharField(max_length=255)
    latitude = models.DecimalField(max_digits=10, decimal_places=8)
    longitude = models.DecimalField(max_digits=11, decimal_places=8)
    bay_instructions = models.TextField(
        blank=True,
        help_text="Shown to customers: where to leave the car.",
    )
    code = models.CharField(
        max_length=16,
        unique=True,
        help_text="Customer entry code. Stored uppercase and matched case-insensitively.",
    )
    slug = models.SlugField(max_length=80, unique=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="active")
    internal_contact_name = models.CharField(max_length=200, blank=True)
    internal_contact_phone = models.CharField(max_length=32, blank=True)
    internal_contact_email = models.EmailField(blank=True)
    internal_notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["status", "name"]),
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.code})"


class VenueTerms(models.Model):
    """One commercial terms version for a venue. The active row has no superseded_at."""

    COMMISSION_CHOICES = {
        "none": "None",
        "percent": "Percent",
        "free_wash_every_n": "Free wash every N",
    }

    CONCESSION_CHOICES = {  
        "none": "None",
        "per_day": "Per day",
        "per_month": "Per month",
    }

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    venue = models.ForeignKey(Venue, on_delete=models.CASCADE, related_name="terms")
    effective_from = models.DateTimeField(auto_now_add=True)
    superseded_at = models.DateTimeField(null=True, blank=True)
    discount_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    allowed_service_types = models.JSONField(default=list)
    commission_type = models.CharField(
        max_length=32,  
        choices=COMMISSION_CHOICES,
        default="none",
    )
    commission_percent = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    free_wash_every_n = models.PositiveIntegerField(null=True, blank=True)
    concession_fee_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    concession_fee_period = models.CharField(
        max_length=20,
        choices=CONCESSION_CHOICES,
        default="none",
    )
    combined_cost_cap_percent = models.DecimalField(max_digits=5, decimal_places=2, default=20)
    cap_override_by = models.CharField(max_length=255, blank=True)
    cap_override_reason = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-effective_from"]
        constraints = [
            models.UniqueConstraint(
                fields=["venue"],
                condition=Q(superseded_at__isnull=True),
                name="venue_terms_one_active",
            ),
        ]
        indexes = [
            models.Index(fields=["venue", "-effective_from"]),
        ]

    def __str__(self) -> str:
        state = "active" if self.superseded_at is None else "superseded"
        return f"{self.venue.name} terms ({state})"


class VenueEarning(models.Model):
    """What a venue is owed for a completed valet day. No customer contact details."""

    KIND_COMMISSION = "commission"
    KIND_CONCESSION = "concession"
    KIND_FREE_WASH = "free_wash"
    KIND_CHOICES = {
        KIND_COMMISSION: "Commission",
        KIND_CONCESSION: "Concession",
        KIND_FREE_WASH: "Free wash credit",
    }

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    venue = models.ForeignKey(Venue, on_delete=models.PROTECT, related_name="earnings")
    valet_day = models.ForeignKey(
        "ValetDay",
        on_delete=models.PROTECT,
        related_name="earnings",
        null=True,
        blank=True,
    )
    booking = models.ForeignKey(
        "BookedAppointment",
        on_delete=models.PROTECT,
        related_name="venue_earnings",
        null=True,
        blank=True,
    )
    booking_reference = models.CharField(max_length=255, blank=True)
    service_name = models.CharField(max_length=120, blank=True)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    period = models.CharField(max_length=7, blank=True, help_text="YYYY-MM for a monthly concession.")
    redeemed_at = models.DateTimeField(null=True, blank=True)
    redeemed_code = models.CharField(max_length=64, blank=True)
    voided_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    paid_by = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["venue", "kind", "created_at"], name="venue_earn_kind_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.venue.name} {self.kind} {self.amount}"
