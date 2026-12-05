"""
A scheduled on-site valet day at one venue.

One detailer, one day. The window starts with a 30-minute drive, then slots are
packed on the service duration with no gap between cars. ``slot_minutes`` is
stored so a later catalog change does not move an existing day.
"""
import uuid

from django.db import models
from django.db.models import Q

from .venue import Venue


class ValetDay(models.Model):
    """Support-scheduled container. Each customer booking is still its own job."""

    STATUS_DRAFT = "draft"
    STATUS_OPEN = "open"
    STATUS_CONFIRMED = "confirmed"
    STATUS_CANCELLED = "cancelled"
    STATUS_COMPLETED = "completed"
    STATUS_CHOICES = {
        STATUS_DRAFT: "Draft",
        STATUS_OPEN: "Open",
        STATUS_CONFIRMED: "Confirmed",
        STATUS_CANCELLED: "Cancelled",
        STATUS_COMPLETED: "Completed",
    }
    LIVE_STATUSES = (STATUS_DRAFT, STATUS_OPEN, STATUS_CONFIRMED, STATUS_COMPLETED)

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    venue = models.ForeignKey(Venue, on_delete=models.PROTECT, related_name="valet_days")
    date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField()
    service_types = models.JSONField(default=list)
    slot_minutes = models.PositiveIntegerField(
        help_text="Minutes each customer slot occupies. Copied from the longest selected service.",
    )
    detailer_id = models.UUIDField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    booking_cutoff_hours = models.PositiveSmallIntegerField(default=48)
    min_bookings = models.PositiveSmallIntegerField(default=4)
    force_run = models.BooleanField(default=False)
    concession_fee_override = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    cancel_reason = models.TextField(blank=True)
    internal_notes = models.TextField(blank=True)
    created_by = models.CharField(max_length=255, blank=True)
    cutoff_processed_at = models.DateTimeField(null=True, blank=True)
    eod_alert_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["date", "start_time"]
        constraints = [
            models.UniqueConstraint(
                fields=["venue", "date"],
                condition=Q(status__in=("draft", "open", "confirmed", "completed")),
                name="one_live_valet_day_per_venue_date",
            ),
        ]
        indexes = [
            models.Index(fields=["status", "date"]),
            models.Index(fields=["detailer_id", "date"]),
        ]

    def __str__(self) -> str:
        return f"{self.venue.name} {self.date} ({self.status})"
