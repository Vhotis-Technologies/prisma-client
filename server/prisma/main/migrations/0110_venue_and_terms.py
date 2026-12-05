# Venue and append-only terms for on-site valet days.

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("main", "0109_suv_surcharge"),
    ]

    operations = [
        migrations.CreateModel(
            name="Venue",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("name", models.CharField(max_length=200)),
                (
                    "venue_type",
                    models.CharField(
                        choices=[
                            ("gym", "Gym"),
                            ("office", "Office"),
                            ("hotel", "Hotel"),
                            ("mall", "Mall"),
                            ("park", "Park"),
                            ("residential", "Residential"),
                            ("other", "Other"),
                        ],
                        max_length=20,
                    ),
                ),
                ("address", models.CharField(max_length=255)),
                ("latitude", models.DecimalField(decimal_places=8, max_digits=10)),
                ("longitude", models.DecimalField(decimal_places=8, max_digits=11)),
                (
                    "bay_instructions",
                    models.TextField(blank=True, help_text="Shown to customers: where to leave the car."),
                ),
                (
                    "code",
                    models.CharField(
                        help_text="Customer entry code. Stored uppercase and matched case-insensitively.",
                        max_length=16,
                        unique=True,
                    ),
                ),
                ("slug", models.SlugField(max_length=80, unique=True)),
                (
                    "status",
                    models.CharField(
                        choices=[("active", "Active"), ("paused", "Paused")],
                        default="active",
                        max_length=20,
                    ),
                ),
                ("internal_contact_name", models.CharField(blank=True, max_length=200)),
                ("internal_contact_phone", models.CharField(blank=True, max_length=32)),
                ("internal_contact_email", models.EmailField(blank=True, max_length=254)),
                ("internal_notes", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "ordering": ["name"],
            },
        ),
        migrations.AddIndex(
            model_name="venue",
            index=models.Index(fields=["status", "name"], name="main_venue_status_name_idx"),
        ),
        migrations.CreateModel(
            name="VenueTerms",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("effective_from", models.DateTimeField(auto_now_add=True)),
                ("superseded_at", models.DateTimeField(blank=True, null=True)),
                ("discount_percent", models.DecimalField(decimal_places=2, default=0, max_digits=5)),
                ("allowed_service_types", models.JSONField(default=list)),
                (
                    "commission_type",
                    models.CharField(
                        choices=[
                            ("none", "None"),
                            ("percent", "Percent"),
                            ("free_wash_every_n", "Free wash every N"),
                        ],
                        default="none",
                        max_length=32,
                    ),
                ),
                ("commission_percent", models.DecimalField(blank=True, decimal_places=2, max_digits=5, null=True)),
                ("free_wash_every_n", models.PositiveIntegerField(blank=True, null=True)),
                ("concession_fee_amount", models.DecimalField(decimal_places=2, default=0, max_digits=10)),
                (
                    "concession_fee_period",
                    models.CharField(
                        choices=[("none", "None"), ("per_day", "Per day"), ("per_month", "Per month")],
                        default="none",
                        max_length=20,
                    ),
                ),
                ("combined_cost_cap_percent", models.DecimalField(decimal_places=2, default=20, max_digits=5)),
                ("cap_override_by", models.CharField(blank=True, max_length=255)),
                ("cap_override_reason", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "venue",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="terms",
                        to="main.venue",
                    ),
                ),
            ],
            options={
                "ordering": ["-effective_from"],
            },
        ),
        migrations.AddIndex(
            model_name="venueterms",
            index=models.Index(fields=["venue", "-effective_from"], name="main_vterms_venue_from_idx"),
        ),
        migrations.AddConstraint(
            model_name="venueterms",
            constraint=models.UniqueConstraint(
                condition=models.Q(("superseded_at__isnull", True)),
                fields=("venue",),
                name="venue_terms_one_active",
            ),
        ),
    ]
