import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("main", "0112_booking_valet_day"),
    ]

    operations = [
        migrations.AddField(
            model_name="bookedappointment",
            name="valet_reminder_24h_sent_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="bookedappointment",
            name="valet_reminder_morning_sent_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="valetday",
            name="cutoff_processed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="valetday",
            name="eod_alert_sent_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="VenueEarning",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("booking_reference", models.CharField(blank=True, max_length=255)),
                ("service_name", models.CharField(blank=True, max_length=120)),
                ("kind", models.CharField(max_length=20)),
                ("amount", models.DecimalField(decimal_places=2, default=0, max_digits=10)),
                ("period", models.CharField(blank=True, help_text="YYYY-MM for a monthly concession.", max_length=7)),
                ("redeemed_at", models.DateTimeField(blank=True, null=True)),
                ("redeemed_code", models.CharField(blank=True, max_length=64)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("booking", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="venue_earnings", to="main.bookedappointment")),
                ("valet_day", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="earnings", to="main.valetday")),
                ("venue", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="earnings", to="main.venue")),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.AddIndex(
            model_name="venueearning",
            index=models.Index(fields=["venue", "kind", "created_at"], name="venue_earn_kind_idx"),
        ),
    ]
