# Link a normal booking to a valet day. Empty for home bookings.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("main", "0111_valet_day"),
    ]

    operations = [
        migrations.AddField(
            model_name="bookedappointment",
            name="valet_day",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="bookings",
                to="main.valetday",
            ),
        ),
        migrations.AddField(
            model_name="bookedappointment",
            name="venue",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="bookings",
                to="main.venue",
            ),
        ),
        migrations.AddField(
            model_name="bookedappointment",
            name="venue_code_used",
            field=models.CharField(blank=True, max_length=16),
        ),
        migrations.AddField(
            model_name="bookedappointment",
            name="venue_terms_snapshot",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="bookedappointment",
            name="vehicle_location_note",
            field=models.TextField(blank=True),
        ),
        migrations.AddIndex(
            model_name="bookedappointment",
            index=models.Index(fields=["valet_day", "start_time"], name="booked_valet_slot_idx"),
        ),
    ]
