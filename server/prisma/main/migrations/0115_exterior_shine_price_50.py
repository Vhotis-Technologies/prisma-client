# Align Prisma Exterior Shine list (and stale fleet) price with marketing site (€50).

from decimal import Decimal

from django.db import migrations

SERVICE_NAME = "Prisma Exterior Shine"
CORRECT_PRICE = Decimal("50.00")
STALE_PRICE = Decimal("55.00")


def set_exterior_shine_price(apps, schema_editor):
    ServiceType = apps.get_model("main", "ServiceType")
    for row in ServiceType.objects.filter(name__iexact=SERVICE_NAME):
        update_fields = []
        if row.price != CORRECT_PRICE:
            row.price = CORRECT_PRICE
            update_fields.append("price")
        if row.fleet_price == STALE_PRICE:
            row.fleet_price = CORRECT_PRICE
            update_fields.append("fleet_price")
        if update_fields:
            update_fields.append("updated_at")
            row.save(update_fields=update_fields)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ("main", "0114_venue_earning_paid_void"),
    ]

    operations = [
        migrations.RunPython(set_exterior_shine_price, noop_reverse),
    ]