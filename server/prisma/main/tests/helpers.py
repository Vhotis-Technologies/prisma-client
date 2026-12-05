"""Shared factories for backend tests."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from main.models import (
    AddOns,
    Address,
    ServiceType,
    SuvSurcharge,
    User,
    ValetType,
    Vehicle,
    VehicleOwnership,
)


def make_user(**kwargs) -> User:
    defaults = {
        "email": kwargs.pop("email", f"user-{timezone.now().timestamp()}@example.com"),
        "name": "Test User",
        "password": "test-pass-123",
        "has_signup_promotions": False,
    }
    defaults.update(kwargs)
    password = defaults.pop("password")
    user = User.objects.create_user(password=password, **defaults)
    return user


def make_service(*, name="Prisma Quick Sparkle", price="80.00", duration=60, **kwargs) -> ServiceType:
    return ServiceType.objects.create(
        name=name,
        description=["Interior", "Exterior"],
        price=Decimal(price),
        duration=duration,
        **kwargs,
    )


def make_valet(*, name="Mobile Valet") -> ValetType:
    return ValetType.objects.create(name=name, description="On-site wash")


def make_addon(*, name="Pet Hair", price="15.00", extra_duration=15) -> AddOns:
    return AddOns.objects.create(
        name=name,
        description=name,
        price=Decimal(price),
        extra_duration=extra_duration,
    )


def make_address(user, *, lat=53.3498, lng=-6.2603, **kwargs) -> Address:
    defaults = {
        "address": "1 O'Connell Street",
        "post_code": "D01",
        "city": "Dublin",
        "country": "Ireland",
        "latitude": Decimal(str(lat)),
        "longitude": Decimal(str(lng)),
    }
    defaults.update(kwargs)
    return Address.objects.create(user=user, **defaults)


def make_vehicle(user, *, body_style="Saloon", **kwargs) -> Vehicle:
    defaults = {
        "registration_number": kwargs.pop("registration_number", "TEST123"),
        "country": "Ireland",
        "make": "Toyota",
        "model": "Corolla",
        "year": 2020,
        "color": "Blue",
        "body_style": body_style,
    }
    defaults.update(kwargs)
    vehicle = Vehicle.objects.create(**defaults)
    VehicleOwnership.objects.create(
        vehicle=vehicle,
        owner=user,
        ownership_type="private",
        start_date=date.today() - timedelta(days=30),
    )
    return vehicle


def set_suv_percent(percent="15.00") -> SuvSurcharge:
    row = SuvSurcharge.current()
    row.suv_surcharge_percent = Decimal(percent)
    row.save()
    return row
