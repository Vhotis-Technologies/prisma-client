from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("main", "0113_valet_lifecycle_ledger"),
    ]

    operations = [
        migrations.AddField(
            model_name="venueearning",
            name="voided_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="venueearning",
            name="paid_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="venueearning",
            name="paid_by",
            field=models.CharField(blank=True, max_length=255),
        ),
    ]
