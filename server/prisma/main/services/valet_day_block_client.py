"""Calls the detailer service to open, release, or move a valet-day block."""
from __future__ import annotations

import requests
from django.conf import settings

from main.utils.detailer_client import detailer_request_headers


def _post(action: str, payload: dict) -> tuple[bool, str]:
    base = (getattr(settings, "DETAILER_APP_URL", None) or "").rstrip("/")
    if not base:
        base = (getattr(settings, "API_CONFIG", {}) or {}).get("detailerAppUrl") or ""
        base = str(base).rstrip("/")
    if not base:
        return False, "Detailer app is not configured."
    try:
        response = requests.post(
            f"{base}/api/v1/valet-blocks/{action}/",
            json=payload,
            headers=detailer_request_headers(),
            timeout=30,
        )
    except requests.RequestException as exc:
        return False, f"Detailer service unavailable: {exc}"
    try:
        body = response.json() if response.content else {}
    except ValueError:
        body = {}
    if response.status_code >= 400:
        return False, str(body.get("error") or "Detailer service rejected the block.")
    return True, ""


def open_valet_block(valet_day_id, detailer_id, starts_at, ends_at) -> tuple[bool, str]:
    return _post(
        "open_block",
        {
            "valet_day_id": str(valet_day_id),
            "detailer_id": str(detailer_id),
            "starts_at": starts_at.isoformat(),
            "ends_at": ends_at.isoformat(),
        },
    )


def release_valet_block(valet_day_id) -> tuple[bool, str]:
    return _post("release_block", {"valet_day_id": str(valet_day_id)})


def reassign_valet_block(valet_day_id, detailer_id) -> tuple[bool, str]:
    return _post(
        "reassign_block",
        {"valet_day_id": str(valet_day_id), "detailer_id": str(detailer_id)},
    )
