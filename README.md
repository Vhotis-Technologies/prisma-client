# Prisma Car Care — client booking platform

Expo mobile app (`prisma_client/`), Vite web app (`prisma_web/`), and Django/Daphne API (`server/`).

## Running tests

Backend tests need **no Redis, Postgres, GCS, or Stripe**. They use SQLite, in-memory cache/channels, and mocked Stripe.

From the repo root:

```bash
make test
```

Or equivalently:

```bash
python server/scripts/run_tests.py
```

On Windows:

```bat
server\scripts\run_tests.bat
```

Optional: run a single module or raise verbosity:

```bash
python server/scripts/run_tests.py main.tests.test_pricing
python server/scripts/run_tests.py -v 2
```

GitHub Actions runs the same suite on every push and pull request (see `.github/workflows/backend-tests.yml`). The existing deploy workflow is unchanged.

## Pricing source of truth

Canonical booking constants live in `server/prisma/main/pricing.py`:

- VAT **13.5%**
- Travel surcharge **EUR 10** (B2C/guest, 25–35 km from Spire)
- Express fee **EUR 30**
- Business hours label **9am–9pm**

Catalog and quote APIs expose these fields so the apps prefer server values over local fallbacks.
