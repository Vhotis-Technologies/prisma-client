"""
Venue and terms admin for Support.

**Auth:** ``SupportPermissionAccess`` (internal key via the support server proxy).

**GET:** ``list_venues``, ``get_venue_detail``.

**POST:** ``create_venue`` (venue plus its first terms row).

**PATCH:** ``update_venue`` (profile only), ``replace_terms`` (new terms row; the previous row is kept).

**DELETE:** ``delete_venue``.

Concession fees, contacts, and notes are included because this API is Support-only.
Customer booking responses must not reuse this serializer.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from main.models import Venue, VenueTerms
from main.models.venue import VALET_V1_SERVICES
from main.services.venue_terms import (
    VenueTermsError,
    clean_code,
    clean_slug,
    clean_terms_payload,
    parse_coordinate,
)
from main.views.support.support_permission_access import SupportPermissionAccess

ACTOR_HEADER = "X-Support-Actor-Email"


def _actor_email(request) -> str:
    """Support user email forwarded by the BFF, used only for a cap override."""
    return (request.headers.get(ACTOR_HEADER) or "").strip()


def _money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.01")))


def _serialize_terms(terms: VenueTerms) -> dict[str, Any]:
    return {
        "id": str(terms.id),
        "effectiveFrom": terms.effective_from.isoformat() if terms.effective_from else None,
        "supersededAt": terms.superseded_at.isoformat() if terms.superseded_at else None,
        "isActive": terms.superseded_at is None,
        "discountPercent": _money(terms.discount_percent),
        "allowedServiceTypes": list(terms.allowed_service_types or []),
        "commissionType": terms.commission_type,
        "commissionPercent": _money(terms.commission_percent),
        "freeWashEveryN": terms.free_wash_every_n,
        "concessionFeeAmount": _money(terms.concession_fee_amount),
        "concessionFeePeriod": terms.concession_fee_period,
        "combinedCostCapPercent": _money(terms.combined_cost_cap_percent),
        "capOverrideBy": terms.cap_override_by or None,
        "capOverrideReason": terms.cap_override_reason or None,
        "createdAt": terms.created_at.isoformat() if terms.created_at else None,
    }


def _serialize_venue(venue: Venue, *, active_terms: VenueTerms | None = None) -> dict[str, Any]:
    return {
        "id": str(venue.id),
        "name": venue.name,
        "venueType": venue.venue_type,
        "address": venue.address,
        "latitude": str(venue.latitude),
        "longitude": str(venue.longitude),
        "bayInstructions": venue.bay_instructions,
        "code": venue.code,
        "slug": venue.slug,
        "status": venue.status,
        "internalContactName": venue.internal_contact_name,
        "internalContactPhone": venue.internal_contact_phone,
        "internalContactEmail": venue.internal_contact_email,
        "internalNotes": venue.internal_notes,
        "activeTerms": _serialize_terms(active_terms) if active_terms is not None else None,
        "createdAt": venue.created_at.isoformat(),
        "updatedAt": venue.updated_at.isoformat(),
    }


def _active_terms(venue: Venue) -> VenueTerms | None:
    return venue.terms.filter(superseded_at__isnull=True).first()


def _clean_profile(data: dict, *, exclude_venue_id=None) -> dict:
    name = str(data.get("name") or "").strip()
    if not name or len(name) > 200:
        raise VenueTermsError("Name is required (200 characters or fewer).")
    venue_type = str(data.get("venue_type") or "").strip()
    if venue_type not in Venue.TYPE_CHOICES:
        raise VenueTermsError("Choose a venue type.")
    address = str(data.get("address") or "").strip()
    if not address or len(address) > 255:
        raise VenueTermsError("Address is required.")
    status_value = str(data.get("status") or "active").strip()
    if status_value not in Venue.STATUS_CHOICES:
        raise VenueTermsError("Status must be active or paused.")
    email = str(data.get("internal_contact_email") or "").strip()
    if email and "@" not in email:
        raise VenueTermsError("Contact email is not valid.")
    return {
        "name": name,
        "venue_type": venue_type,
        "address": address,
        "latitude": parse_coordinate(
            data.get("latitude"), "Latitude", minimum=Decimal("-90"), maximum=Decimal("90")
        ),
        "longitude": parse_coordinate(
            data.get("longitude"), "Longitude", minimum=Decimal("-180"), maximum=Decimal("180")
        ),
        "bay_instructions": str(data.get("bay_instructions") or "").strip(),
        "code": clean_code(data.get("code"), exclude_venue_id=exclude_venue_id),
        "slug": clean_slug(
            data.get("slug"),
            fallback_name=name,
            exclude_venue_id=exclude_venue_id,
        ),
        "status": status_value,
        "internal_contact_name": str(data.get("internal_contact_name") or "").strip()[:200],
        "internal_contact_phone": str(data.get("internal_contact_phone") or "").strip()[:32],
        "internal_contact_email": email,
        "internal_notes": str(data.get("internal_notes") or "").strip(),
    }


class SupportVenuesView(APIView):
    """Internal CRUD for venues and their terms history."""

    permission_classes = [SupportPermissionAccess]

    get_action_handler = {
        "list_venues": "_list_venues",
        "get_venue_detail": "_get_venue_detail",
    }
    post_action_handler = {
        "create_venue": "_post_create_venue",
    }
    patch_action_handler = {
        "update_venue": "_patch_update_venue",
        "replace_terms": "_patch_replace_terms",
    }
    delete_action_handler = {
        "delete_venue": "_delete_venue",
    }

    def get(self, request, *args, **kwargs):
        action = kwargs.get("action")
        if action not in self.get_action_handler:
            return Response({"error": "Invalid action"}, status=status.HTTP_400_BAD_REQUEST)
        return getattr(self, self.get_action_handler[action])(request)

    def post(self, request, *args, **kwargs):
        action = kwargs.get("action")
        if action not in self.post_action_handler:
            return Response({"error": "Invalid action"}, status=status.HTTP_400_BAD_REQUEST)
        return getattr(self, self.post_action_handler[action])(request)

    def patch(self, request, *args, **kwargs):
        action = kwargs.get("action")
        if action not in self.patch_action_handler:
            return Response({"error": "Invalid action"}, status=status.HTTP_400_BAD_REQUEST)
        return getattr(self, self.patch_action_handler[action])(request)

    def delete(self, request, *args, **kwargs):
        action = kwargs.get("action")
        if action not in self.delete_action_handler:
            return Response({"error": "Invalid action"}, status=status.HTTP_400_BAD_REQUEST)
        return getattr(self, self.delete_action_handler[action])(request)

    def _list_venues(self, request):
        venues = Venue.objects.prefetch_related("terms").order_by("name")
        rows = []
        for venue in venues:
            active = next((row for row in venue.terms.all() if row.superseded_at is None), None)
            rows.append(_serialize_venue(venue, active_terms=active))
        return Response(
            {
                "data": {
                    "venues": rows,
                    "serviceChoices": list(VALET_V1_SERVICES),
                    "venueTypes": [
                        {"value": value, "label": label} for value, label in Venue.TYPE_CHOICES.items()
                    ],
                }
            }
        )

    def _venue_or_404(self, venue_id: str) -> Venue | Response:
        if not venue_id:
            return Response({"error": "venue_id required"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            return Venue.objects.get(pk=venue_id)
        except (Venue.DoesNotExist, ValueError, TypeError):
            return Response({"error": "Venue not found"}, status=status.HTTP_404_NOT_FOUND)

    def _get_venue_detail(self, request):
        found = self._venue_or_404(request.query_params.get("venue_id"))
        if isinstance(found, Response):
            return found
        history = [_serialize_terms(row) for row in found.terms.all()]
        active = next((row for row in history if row["isActive"]), None)
        payload = _serialize_venue(found)
        payload["activeTerms"] = active
        payload["termsHistory"] = history
        payload["serviceChoices"] = list(VALET_V1_SERVICES)
        return Response({"data": {"venue": payload}})

    def _post_create_venue(self, request):
        try:
            profile = _clean_profile(request.data)
            terms_fields = clean_terms_payload(request.data, override_by=_actor_email(request))
        except VenueTermsError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            venue = Venue.objects.create(**profile)
            terms = VenueTerms.objects.create(venue=venue, **terms_fields)
        return Response(
            {"data": {"venue": _serialize_venue(venue, active_terms=terms)}},
            status=status.HTTP_201_CREATED,
        )

    def _patch_update_venue(self, request):
        found = self._venue_or_404(str(request.data.get("venue_id") or ""))
        if isinstance(found, Response):
            return found
        try:
            profile = _clean_profile(request.data, exclude_venue_id=found.id)
        except VenueTermsError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        for key, value in profile.items():
            setattr(found, key, value)
        found.save()
        return Response({"data": {"venue": _serialize_venue(found, active_terms=_active_terms(found))}})

    def _patch_replace_terms(self, request):
        found = self._venue_or_404(str(request.data.get("venue_id") or ""))
        if isinstance(found, Response):
            return found
        try:
            terms_fields = clean_terms_payload(request.data, override_by=_actor_email(request))
        except VenueTermsError as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        try:
            with transaction.atomic():
                now = timezone.now()
                found.terms.filter(superseded_at__isnull=True).update(superseded_at=now)
                terms = VenueTerms.objects.create(venue=found, **terms_fields)
        except IntegrityError:
            return Response(
                {"error": "Terms were just updated. Reload and try again."},
                status=status.HTTP_409_CONFLICT,
            )
        history = [_serialize_terms(row) for row in found.terms.all()]
        payload = _serialize_venue(found, active_terms=terms)
        payload["termsHistory"] = history
        return Response({"data": {"venue": payload}})

    def _delete_venue(self, request):
        found = self._venue_or_404(request.query_params.get("venue_id"))
        if isinstance(found, Response):
            return found
        found.delete()
        return Response({"data": {"deleted": True}})
