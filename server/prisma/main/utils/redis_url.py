"""
Build Redis URLs with optional password from ``REDIS_PASSWORD``.

Backwards compatible: when the env var is empty, URLs have no auth segment
(local/dev without requirepass). Production must set ``REDIS_PASSWORD`` and
configure Redis ``requirepass`` to match.
"""
from __future__ import annotations

import os
from urllib.parse import quote


def redis_password() -> str:
    """Return ``REDIS_PASSWORD`` stripped, or empty when unset."""
    return (os.getenv("REDIS_PASSWORD") or "").strip()


def build_redis_url(
    host: str,
    port: int | str,
    db: int | str = 0,
    *,
    password: str | None = None,
) -> str:
    """
    Build a redis:// URL, inserting a password when configured.

    Args:
        host: Redis hostname.
        port: Redis port.
        db: Database index.
        password: Override; ``None`` reads ``REDIS_PASSWORD``.

    Returns:
        str: ``redis://[:password@]host:port/db``.
    """
    pw = redis_password() if password is None else (password or "").strip()
    if pw:
        return f"redis://:{quote(pw, safe='')}@{host}:{port}/{db}"
    return f"redis://{host}:{port}/{db}"
