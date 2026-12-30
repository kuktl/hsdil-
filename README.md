# Haldi Matrimony API

Backend for the Haldi Matrimony mobile app (families and mediators) and the admin dashboard.

**Stack:** Python 3.12+, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL (Supabase).

Related repos: mobile app [kuktl/haldi-mobile](https://github.com/kuktl/haldi-mobile), admin dashboard [kuktl/haldi-admin](https://github.com/kuktl/haldi-admin).

## Who logs in where

| Who | App | Login |
|---|---|---|
| Family (customer) | Mobile app | Phone + OTP |
| Mediator | Same mobile app | Phone + OTP (added by an admin, or signs up and passes the ID check) |
| Admin | Admin dashboard | Phone + password |

## Features

- **Auth:** OTP sign-up and login, password login for admins, rotating refresh tokens with reuse detection, rate limits.
- **Profiles:** six-step matrimony profile, photos, horoscope. A submitted profile goes live at once; admin can ask for changes (with a note), hide or restore it.
- **Browsing (members only):** home categories, matches, search with filters, horoscope matching, interests, shortlist, block and report, who viewed me. Customers only see the other side: grooms see brides, brides see grooms.
- **Memberships:** plans, checkout (Razorpay or a test provider), printed coupon codes, invoices.
- **Mediators:** ID check, coupon cards, sales, earnings and payouts.
- **Admin:** profiles, mediators, memberships, coupons, plans and prices, website leads, reports and CSV exports, account deletion, adding and removing admins.
- **Notifications:** in-app notifications, per-type settings, category alerts. Push is a console stand-in until Firebase is set up.
- **Accounts:** users can delete their own account; payments stay, anonymised, for tax records.

## Getting started

Requirements: Python 3.12+, and a Supabase database (or Docker Desktop for a local PostgreSQL).

```bash
python local.py
```

`local.py` creates `.venv` and `.env` if needed, starts a local PostgreSQL container when `DATABASE_URL` points at localhost, applies migrations, creates the first admin from `SEED_ADMIN_*` and starts the server with auto-restart.

API docs (Swagger): http://localhost:4001/docs

### Running it again later

The packages are installed in `.venv`, so use its Python. Plain `python run.py` fails with `No module named 'sqlalchemy'`.

```powershell
.\.venv\Scripts\Activate.ps1     # once per terminal; macOS/Linux: source .venv/bin/activate
python run.py
```

If PowerShell says running scripts is disabled, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

### Manual setup

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt   # bin/python on macOS/Linux
cp .env.example .env                                         # then set DATABASE_URL and the secrets
.venv/Scripts/python -m alembic upgrade head
.venv/Scripts/python -m scripts.seed_admin
.venv/Scripts/python run.py
```

## Configuration

All settings are environment variables; see [.env.example](.env.example) for every one with a description. `.env` holds secrets and is never committed.

`ENVIRONMENT` is one of:

| Value | Where | What it allows |
|---|---|---|
| `development` | a laptop | everything: test OTP codes, test payments, files on disk, any `localhost` port |
| `staging` | the online test server | test OTP codes and test payments (until the real keys arrive); files must be in the bucket; error details hidden |
| `production` | real users | refuses to start with a stand-in (`OTP_PROVIDER=console`, `PAYMENT_PROVIDER=fake`, `STORAGE_PROVIDER=local`) or without the Razorpay keys |

Staging shows the login code in the app, so anyone could log in as any phone number: use it only before launch, with test accounts.

## File storage (photos, horoscopes, ID proofs)

Files are never public; the API serves each one only to people allowed to see it.

- `STORAGE_PROVIDER=local` (default) keeps them in `uploads/`. Fine on a laptop.
- `STORAGE_PROVIDER=supabase` keeps them in a **private** Supabase Storage bucket. **Required on a server**, because a server's own disk is wiped on every deploy (production refuses to start with `local`).

To switch to Supabase:

1. In Supabase, open Project Settings → API. Copy the Project URL into `SUPABASE_URL` and the `service_role` key into `SUPABASE_SERVICE_KEY` in `.env` (secret: it can read every file).
2. `python -m scripts.setup_storage --copy` creates the private bucket (`SUPABASE_BUCKET`, default `haldi-private`) and copies the existing files into it.
3. Set `STORAGE_PROVIDER=supabase` and restart the server.

Recently viewed files are kept in the server's memory (`STORAGE_CACHE_MB`, default 64), so popular photos don't go back to storage each time. This is safe because every upload gets a new random file name.

## Admin accounts

Admin logins live in the database (passwords bcrypt-hashed), not in `.env`.

1. **First admin, once:** `python -m scripts.seed_admin` creates it from `SEED_ADMIN_NAME`, `SEED_ADMIN_PHONE` and `SEED_ADMIN_PASSWORD`. It does nothing if that phone already has an account. Remove `SEED_ADMIN_PASSWORD` from `.env` afterwards.
2. **Everyone else:** an admin adds them on the dashboard under **Admins & password → Add admin**, with a first password told privately.
3. **First login:** anyone whose password was set by someone else (seeded, added or reset) sees only **Choose your own password** until they pick one; the API answers `403 PASSWORD_CHANGE_REQUIRED` to every admin request until then.
4. **Forgotten password:** another admin uses **Reset password** on that admin's row. Their old password stops working, their sessions are ended, and they choose a new one at the next login.
5. **Nobody can log in** (the only admin forgot): on a machine with the server's database settings, `python -m scripts.reset_admin_password <phone>` prints a temporary password and gives access back.
6. **Removing someone:** **Remove access** logs them out within `ADMIN_RECHECK_SECONDS` (30 by default).

**Handing over to the client:** add the client as an admin with their own mobile number, tell them the first password on a call, and let them choose their own at login. They then remove the developers' access (or keep one for support).

## Test data

- `python -m scripts.sample_profiles` adds 10 sample brides and 10 grooms; `--clear` removes them. **Remove them before launch.**
- `python -m scripts.cleanup_test_data` shows what would be deleted; with `--yes` it deletes **all** app data except admin accounts (for a clean start before go-live). It can't be undone, so take a database backup first.
- The test suites clean up after themselves, so you don't need it after running tests.

## Project layout

```
app/
  main.py            application, middleware, router registration
  config.py          settings
  database.py        engine and sessions (pipelined pg8000 connections)
  models.py          SQLAlchemy models
  security.py        password hashing, JWT, OTP hashing
  deps.py            auth dependencies
  errors.py          error types and handlers
  integrations/      SMS, push, storage, Razorpay
  modules/           one package per feature (routes, schemas, service)
alembic/             migrations
scripts/             seed_admin, reset_admin_password, setup_storage, sample_profiles, cleanup_test_data, walkthrough
tests/               end-to-end suites (run against a live server)
```

## Development

```bash
python -m ruff check .            # lint
python -m ruff format .           # format
python -m alembic revision --autogenerate -m "describe change"
```

### Tests

The suites call a running server (start it first) and remove everything they create.

```bash
python -m tests.smoke
python -m tests.wallet
python -m tests.profiles
python -m tests.features
python -m tests.marketplace
python -m tests.account
python -m tests.browse
python -m tests.admins
```

## Performance

The database is in Mumbai, so every round trip costs about 40 ms. The code keeps them low:

- Connections are pipelined (`app/pg_pipeline.py`) and pinged only after 10 s idle, because the pooler drops idle connections.
- List endpoints get their total with `count() OVER ()` and category counts with `count() FILTER`, in one query each.
- Admin access re-checks are cached for `ADMIN_RECHECK_SECONDS`.

Typical times from India: home, matches and search about 0.2 s; admin pages up to about 0.3 s.

## API conventions

- Base path `/api/v1`; authenticate with `Authorization: Bearer <accessToken>`.
- JSON uses camelCase. Money is a two-decimal string (`"500.00"`); timestamps are UTC ISO 8601.
- Errors: `{"error": {"code": "...", "message": "...", "details": [...]}}`. `message` is safe to show to users. Invalid input returns 400.

## Deployment (Render, Singapore)

The server runs on [Render](https://render.com) from the `Dockerfile`, set up by [render.yaml](render.yaml) (a Render Blueprint). The database and files stay on Supabase.

**First time:**

1. Render → **New → Blueprint** → connect GitHub and pick this repo. Render reads `render.yaml`.
2. It asks for the keys marked `sync: false` (`DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_SERVICE_KEY`, `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`). Copy them from your local `.env.cloud`. `JWT_ACCESS_SECRET` is generated by Render.
3. **Apply**. The first build takes about 5 minutes. The address is shown at the top, e.g. `https://haldi-api.onrender.com`.

**Every release:** push to `main`. Render builds the image, runs `alembic upgrade head` once (the pre-deploy command), then switches traffic to the new server only after `/health` answers. If the migration or the health check fails, the old server keeps running.

**Settings:** Render → haldi-api → **Environment**. Changing a value restarts the server. `.env.cloud` is your local copy of the keys and is git-ignored: never commit or share it. To go live, set `ENVIRONMENT=production`, `OTP_PROVIDER=otpdev` with `OTPDEV_API_KEY` and `OTPDEV_TEMPLATE_ID`, the Razorpay live keys, and `BUSINESS_NAME`, `BUSINESS_ADDRESS`, `SUPPORT_PHONE`, `GRIEVANCE_OFFICER` (production refuses to start without them).

Server size: Starter (always on), 1 server. Each server keeps 5 database connections and the Supabase free pooler allows about 15.

Logs: Render → haldi-api → **Logs**. Health check: `GET /health` (shows the environment). Razorpay webhook URL: `https://<render address>/api/v1/payments/razorpay/webhook`. The first admin: `python -m scripts.seed_admin` (see [Admin accounts](#admin-accounts)); the database is shared, so existing admins already work.

## Security notes

- Row Level Security is enabled on all tables, so the Supabase Data API can't read them.
- Passwords are bcrypt-hashed; OTP codes are stored as keyed hashes.
- Login, OTP and coupon endpoints are rate limited.
- Payments, coupon redemption and wallet movements use row locks and unique references, so retried requests can't apply twice.
