# Haldi Matrimony API

Backend for the Haldi Matrimony mobile app (customers and mediators) and the admin web dashboard.

**Stack:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL (Supabase).

## Features

- **Auth:** OTP login and sign-up for customers and mediators, password login for admins, rotating refresh tokens with reuse detection.
- **Scratch cards:** batches, card generation, printer export, assignment by card range, dispatch, delivery confirmation and customer claims. Codes are never exposed to mediators.
- **Wallets:** mediator deposits, company wallet, claim transfers (mediators may go negative), withdrawals, Razorpay top-ups and low-deposit reminders. Every movement is ledgered and idempotent.
- **Profiles:** matrimony profile drafting, photos, terms acceptance, admin review, direct upload, and automatic linking on sign-up.
- **Admin:** mediator management, website leads, dashboard reports and CSV exports.
- **Notifications:** in-app notifications with push delivery.

## Getting started

Requirements: Python 3.12+, and either a Supabase database or Docker Desktop for a local PostgreSQL.

```bash
python local.py
```

`local.py` creates `.venv` and `.env` if needed, starts a local PostgreSQL container when `DATABASE_URL` points at localhost, applies migrations, creates the admin account from `SEED_ADMIN_*` and starts the server with auto-restart.

API docs: http://localhost:4001/docs

### Manual setup

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt   # bin/python on macOS/Linux
cp .env.example .env                                         # then edit DATABASE_URL and secrets
.venv/Scripts/python -m alembic upgrade head
.venv/Scripts/python -m scripts.seed_admin
.venv/Scripts/python run.py
```

## Configuration

All settings are environment variables; see [.env.example](.env.example). With `ENVIRONMENT=production` the server refuses to start while a development provider (`OTP_PROVIDER=console`, `PUSH_PROVIDER=console`, `PAYMENT_PROVIDER=fake`) is configured.

## Project layout

```
app/
  main.py            application, middleware, router registration
  config.py          settings
  database.py        engine and sessions
  models.py          SQLAlchemy models
  security.py        password hashing, JWT, OTP hashing
  deps.py            auth dependencies
  errors.py          error types and handlers
  integrations/      SMS, push, storage, Razorpay
  modules/           one package per feature (routes, schemas, service)
alembic/             migrations
scripts/             seed_admin, cleanup_test_data, walkthrough
tests/               end-to-end suites (run against a live server)
```

## Development

```bash
python -m ruff check .            # lint
python -m ruff format .           # format
python -m alembic revision --autogenerate -m "describe change"
```

### Tests

The suites call a running server (and, for `wallet`, the database directly). Start the server, then:

```bash
python -m tests.smoke
python -m tests.wallet
python -m tests.profiles
python -m tests.features
```

`python -m scripts.walkthrough` runs an interactive demo of the full scratch-card flow.

## API conventions

- Base path `/api/v1`; authenticate with `Authorization: Bearer <accessToken>`.
- JSON uses camelCase. Money is a two-decimal string (`"500.00"`); timestamps are UTC ISO 8601.
- Errors: `{"error": {"code": "...", "message": "...", "details": [...]}}`. `message` is safe to show to users.

## Deployment

```bash
docker build -t haldi-api .
docker run -p 8080:8080 --env-file .env.production haldi-api
```

The container applies migrations on start. Health check: `GET /health`. After the first deploy, run `python -m scripts.seed_admin` once and change the admin password.

## Security notes

- Row Level Security is enabled on all tables, so the Supabase Data API cannot read them.
- Passwords are bcrypt-hashed; OTP codes are stored as keyed hashes.
- Login, OTP and claim endpoints are rate limited.
- Card assignment, dispatch, claims and wallet movements use row locks and unique references, so concurrent or retried requests cannot double-apply.
