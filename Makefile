# Prisma Car Care — common developer commands
#
# Run backend tests (no Redis / Postgres / Stripe required):
#   make test

.PHONY: test test-verbose

PYTHON ?= python3

test:
	$(PYTHON) server/scripts/run_tests.py

test-verbose:
	$(PYTHON) server/scripts/run_tests.py -v 2
