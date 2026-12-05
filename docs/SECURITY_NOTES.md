# Security notes (client API)

Operational constraints and accepted risks from the security hardening review.

## WebSocket JWT (`?token=` query string)

Mobile apps and the Prisma Web SPA still authenticate WebSocket connections with the JWT in the
query string (`wss://…/ws/…?token=<access>`). Browsers do not send `Authorization` on the
WebSocket handshake the same way as REST, and changing this would break shipped clients.

**Mitigation today:** configure the reverse proxy (e.g. Nginx Proxy Manager) to log `$uri` without
the query string, or strip `token` from access logs.

**Future:** migrate to a subprotocol or a short-lived post-connect auth message once all clients
support it.

## Guest and email link tokens

Guest booking results, job photo links, and password-reset flows use opaque tokens in URLs
(often GET). These exist so users can open links from email on mobile without an app session.

Treat logs, referrers, and shared screenshots as sensitive. Do not log full tokens or reset URLs.

## Redis password and deploy order

Shared Redis (`prisma_redis`) is defined outside this repo’s compose. Before deploy:

1. Stop publishing Redis (and Postgres) on `0.0.0.0` — bind to `127.0.0.1` or drop `ports:` so
   only Docker networks can reach them. This client staging compose already binds Postgres to
   `127.0.0.1:5433`.
2. Set `REDIS_PASSWORD` in the environment used by Django, Celery, Channels, and
   `subscribe_redis`.
3. Configure Redis `requirepass` (or managed Redis ACL) to the same value.
4. Delete any attacker keys (e.g. `crack`), then restart Redis, then application workers, beat,
   and the API so connections reconnect with auth.

`settings.py` builds broker, cache, and channel URLs from `REDIS_HOST` + `REDIS_PASSWORD` when
`CELERY_BROKER_URL` / `REDIS_URL` are not overridden. Empty `REDIS_PASSWORD` stays valid for local
dev without `requirepass`.

## Celery beat (single scheduler)

Only one `client_celery_beat` container should run. The schedule lives in
`settings.CELERY_BEAT_SCHEDULE` with `django_celery_beat`’s `DatabaseScheduler`. Do not also pass
`-B` on the worker.

## `data/keys.json`

This file is intentionally tracked for now (owner deferred). **Do not delete or rewrite it** as
part of security cleanups; rotate keys through the proper operational process instead.

## Production DEBUG and hosts

- `PRISMA_ENV=production` forces `DEBUG=False` regardless of the `DEBUG` env var.
- Do not set `ALLOWED_HOSTS=*` or `DJANGO_ALLOWED_HOSTS=*` in production compose; use explicit
  hostnames in `.env`.

## Stripe publishable key

Docker builds for `prisma_web` default `VITE_STRIPE_PUBLISHABLE_KEY` to empty. Provide
`STRIPE_PUBLISHABLE_KEY` at build time from CI or `.env`; never bake a live key into the Dockerfile.