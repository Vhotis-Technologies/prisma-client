#!/usr/bin/env python3
"""
Cross-platform test runner for the Prisma Django backend.

Works on macOS, Linux, and Windows. No Redis, Postgres, GCS, or Stripe needed.

Examples:
    python scripts/run_tests.py
    python scripts/run_tests.py main.tests.test_pricing
    python scripts/run_tests.py -v 2
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root = Path(__file__).resolve().parents[1]
    prisma_dir = root / "prisma"
    os.chdir(prisma_dir)
    sys.path.insert(0, str(prisma_dir))

    os.environ["PRISMA_TESTING"] = "1"
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "prisma.test_settings")
    os.environ.setdefault("DJANGO_SECRET_KEY", "test-insecure-secret-key")

    logs_dir = prisma_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    import django
    from django.core.management import execute_from_command_line

    django.setup()
    cmd = ["manage.py", "test", *args]
    if not any(a.startswith("-v") for a in args) and "-v" not in args:
        # Insert verbosity after 'test' for readable failures by default.
        cmd = ["manage.py", "test", "-v", "2", *args]
    execute_from_command_line(cmd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
