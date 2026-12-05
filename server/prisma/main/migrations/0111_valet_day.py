# Valet day container. The detailer block lives on the detailer service.

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("main", "0110_venue_and_terms"),
    ]

    operations = [
        migrations.CreateModel(
            name="ValetDay",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("date", models.DateField()),
                ("start_time", models.TimeField()),
                ("end_time", models.TimeField()),
                ("service_types", models.JSONField(default=list)),
                (
                    "slot_minutes",
                    models.PositiveIntegerField(
                        help_text="Minutes each customer slot occupies. Copied from the longest selected service.",
                    ),
                ),
                ("detailer_id", models.UUIDField()),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("draft", "Draft"),
                            ("open", "Open"),
                            ("confirmed", "Confirmed"),
                            ("cancelled", "Cancelled"),
                            ("completed", "Completed"),
                        ],
                        default="draft",
                        max_length=20,
                    ),
                ),
                ("booking_cutoff_hours", models.PositiveSmallIntegerField(default=48)),
                ("min_bookings", models.PositiveSmallIntegerField(default=4)),
                ("force_run", models.BooleanField(default=False)),
                ("concession_fee_override", models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True)),
                ("cancel_reason", models.TextField(blank=True)),
                ("internal_notes", models.TextField(blank=True)),
                ("created_by", models.CharField(blank=True, max_length=255)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "venue",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="valet_days",
                        to="main.venue",
                    ),
                ),
            ],
            options={"ordering": ["date", "start_time"]},
        ),
        migrations.AddIndex(
            model_name="valetday",
            index=models.Index(fields=["status", "date"], name="valetday_status_date_idx"),
        ),
        migrations.AddIndex(
            model_name="valetday",
            index=models.Index(fields=["detailer_id", "date"], name="valetday_detailer_date_idx"),
        ),
        migrations.AddConstraint(
            model_name="valetday",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status__in", ("draft", "open", "confirmed", "completed"))),
                fields=("venue", "date"),
                name="one_live_valet_day_per_venue_date",
            ),
        ),
    ]
