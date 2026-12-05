"""
Django settings for the local / CI test suite.

Usage (preferred):
    make test
    python scripts/run_tests.py

This module sets ``PRISMA_TESTING`` before importing production settings so
Postgres, GCS, Redis, and Stripe are not required. Overrides keep the runner
deterministic and offline.
"""
import os

os.environ["PRISMA_TESTING"] = "1"
os.environ.setdefault("DJANGO_SECRET_KEY", "test-insecure-secret-key")
os.environ.setdefault("PRISMA_ENV", "staging")
os.environ.setdefault("DEBUG", "False")
# File-backed SQLite is more reliable than :memory: across Django test connections.
_test_db = os.environ.get("PRISMA_TEST_DB") or os.path.join(
    os.path.dirname(os.path.dirname(__file__)),
    "test_db.sqlite3",
)
os.environ.setdefault("DATABASE_URL", f"sqlite:///{_test_db}")

from prisma.settings import *  # noqa: E402,F401,F403

# Quiet console during tests; keep handlers that do not need Redis/files beyond BASE_DIR/logs.
LOGGING["handlers"] = {
    "console": {
        "level": "WARNING",
        "class": "logging.StreamHandler",
        "formatter": "simple",
    },
}
LOGGING["root"] = {"handlers": ["console"], "level": "WARNING"}
for _logger in LOGGING.get("loggers", {}).values():
    _logger["handlers"] = ["console"]
    _logger["level"] = "WARNING"

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]

STRIPE_SECRET_KEY = "sk_test_dummy"
STRIPE_PUBLISHABLE_KEY = "pk_test_dummy"
STRIPE_WEBHOOK_SECRET = "whsec_test_dummy"
DETAILER_APP_URL = "http://detailer.test"
DETAILER_API_SECRET = "test-detailer-secret"
