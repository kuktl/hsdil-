# Haldi Matrimony backend (Python)

Backend API for the Haldi Matrimony coupon and scratch-card app. One server serves the
mobile app (Customer and Mediator logins) and the Admin web dashboard.

Built with **Python + FastAPI + PostgreSQL**, hosted on **Supabase**. Same API as the earlier Node.js version: the
same request and response shapes, extended since.

Status (all tested: 206 automated checks):
- Logins: OTP for Customers and Mediators, password for Admins; change password.
- Scratch cards: batches, card numbers + secret codes, print file, packs by card range,
  dispatch, delivered, customer claim (codes never shown to mediators).
- Wallets: mediator deposit, company wallet, claims, owing, deposits, withdrawals, reminders,
  online top-ups with Razorpay (fake mode until the keys arrive).
- Matrimony profiles: every field of the design, photos (max 5), Terms, submit, Admin review,
  Direct Upload, automatic linking when that person signs up.
- Landing website: OTP and lead forms connect here; Admin follows up the leads.
- Notifications: in-app list for everyone; push to phones once Firebase is set up.
- Admin reports (overview, monthly, per mediator) and CSV exports for Excel.
- Ready for hosting: Dockerfile; production refuses to start with pretend SMS or payments.
- Waiting on the team: MSG91 (real SMS), Razorpay keys, Firebase, Supabase Storage key for photos,
  a sample of the WhatsApp profiles to import, the hosting account.

## Run it on your computer

You need **Python 3.12+**. The database is either **Supabase** (online) or a local
PostgreSQL in **Docker Desktop** (works offline). Choose by setting `DATABASE_URL` in `.env`:

- **Supabase:** Supabase → your project → **Connect** → **Session pooler** → copy the URI, replace
  `[YOUR-PASSWORD]` with your database password, and paste it as `DATABASE_URL`. Docker isn't needed.
- **Local:** `DATABASE_URL=postgresql://haldi:haldi_pass@localhost:5432/haldi` and open Docker Desktop first.

Then, in a terminal in this folder:

```
python local.py
```

The first run takes a minute. It prints 7 steps:
1. installs the Python packages into `.venv`;
2. creates `.env`;
3. Supabase: nothing to start. Local: starts PostgreSQL in Docker;
4. checks the database answers;
5. creates the tables;
6. creates the Admin account;
7. starts the server.

Then open **http://localhost:4001/docs**.

- **Stop:** press **Ctrl+C**.
- **Change code:** just save the file. The server restarts by itself and prints
  `• RESTART Code changed (...)`. If you made a typo, it says so and waits until you fix it.
- **Already running?** Running `python local.py` again tells you so, with the link.

Admin login for testing: phone `9000000000`, password from `SEED_ADMIN_PASSWORD` in `.env`.

**Customers and Mediators log in with OTP** (no password):
1. `POST /api/v1/auth/otp/send` `{"phone": "9876543210"}`. In development the code is printed in the
   terminal and returned as `devCode` (never in production; real SMS/WhatsApp comes with MSG91).
2. `POST /api/v1/auth/otp/verify` `{"phone", "code"}`. An existing person is logged in. A new number gets
   `isNewUser: true` and a `signupToken` (valid 10 minutes).
3. New number only: `POST /api/v1/auth/otp/complete-signup` `{"signupToken", "role": "CUSTOMER" | "MEDIATOR", "name"}`.

Codes last 5 minutes, work once, allow 5 wrong tries; a new code after 30 seconds, max 5 per hour.

### Reading the terminal

```
17:42:25  ✔ AUTH      Login successful: Haldi Admin (ADMIN, user #1)        <- what happened, in words
17:42:25  → 200 POST /api/v1/auth/login  283 ms  [guest]                    <- one line per request
17:42:27  → 409 POST /api/v1/mediator/coupons/7/share  4 ms  [MEDIATOR #10]  This coupon was already shared ...
```

- **Icons:** `✔` success, `•` information, `!` warning (something was refused), `✖` error.
- **Request lines:** a green status means OK. Yellow means the caller sent something wrong,
  and the reason is at the end. Red means a bug in our code; the full error is printed above it.
- **Who:** `[who]` is `guest` (not logged in) or `ROLE #userId`.
- **Privacy:** passwords and tokens are never printed, and phone numbers show as `98******10`.

## Commands

Run these from this folder. On Windows the Python inside the project is `.venv\Scripts\python`.

| Command | What it does |
|---|---|
| `python local.py` | Set up everything and start the server (use this every day) |
| `.venv\Scripts\python run.py` | Start the server only (checks the database first) |
| `.venv\Scripts\python -m scripts.walkthrough` | **Guided tour**: the whole scratch-card story step by step, explained (press Enter per step) |
| `.venv\Scripts\python -m scripts.profile_test` | Test matrimony profiles: fields, photos, Terms, submit, Admin review, Direct Upload (34 checks) |
| `.venv\Scripts\python -m scripts.features_test` | Test the website connection, leads, top-ups, notifications, reports, exports (32 checks) |
| `.venv\Scripts\python -m scripts.cleanup_test_data` | Before going live: shows the test data that would be removed (`--yes` really removes it) |
| `.venv\Scripts\python -m scripts.smoke_test` | Test 96 things against the running server |
| `.venv\Scripts\python -m scripts.wallet_test` | Test wallets: deposits, claims, owing, withdrawals, safety rules (44 checks) |
| `.venv\Scripts\python -m alembic upgrade head` | Apply database table changes |
| `.venv\Scripts\python -m alembic revision --autogenerate -m "what changed"` | After editing `app/models.py`, create a table-change file |
| `.venv\Scripts\python -m scripts.seed_admin` | Create the first Admin from `.env` (safe to run twice) |

## How the code is organised

```
local.py                 One command: set up everything and start
run.py                   Checks settings, database, tables and port; starts the server
                         and restarts it when you save a file
requirements.txt         The Python packages used, with exact versions
.env                     Your private settings (never shared)
alembic/                 Database table history ("migrations")
scripts/
  seed_admin.py          Creates the first Admin
  smoke_test.py          End-to-end test of every endpoint
app/
  main.py                Builds the app: request logging, security headers, routes, /docs
  config.py              Reads and checks .env
  database.py            Database connection
  models.py              Every database table, as a Python class
  security.py            Password hashing and login tokens
  deps.py                Guards: require_auth (checks the token), require_role("ADMIN")
  errors.py              Every error becomes the same JSON shape
  logger.py              The coloured terminal lines
  utils.py               Coupon codes, pagination, small helpers
  modules/
    common.py            Shared field rules (phone, password, name, email)
    auth/                OTP login + sign-up (otp.py), Admin password login, refresh, logout
    users/               "Who am I" and Admin mediator management
    coupons/             Batches, codes, assigning, sharing
```

Each feature folder has the same three files:

| File | Role |
|---|---|
| `schemas.py` | The form rules: what the app may send, and the shape of the answer |
| `routes.py` | The counter: which URL runs which function, and who may call it |
| `service.py` | The officer in the back who does the real work with the database |

### How one request flows

```
POST /api/v1/auth/login  {phone, password}
  → main.py              logs the request, adds security headers
  → auth/routes.py       "/auth/login" → login()
  → auth/schemas.py      LoginIn checks phone is 10 digits (else 400)
  → auth/service.py      finds the user, checks the password, creates tokens
  → response             {user, accessToken, refreshToken}
  → terminal             ✔ AUTH Login successful ... / → 200 POST /api/v1/auth/login
```

## Security built in

- **Supabase Data API locked:** Supabase publishes tables through its own web API. Migration 0002
  turns on Row Level Security with no rules, so nobody can read our tables that way; only this
  backend (the database owner) can.
- **Encrypted database connection:** SSL is switched on automatically for Supabase.
- **Passwords:** stored only as bcrypt hashes. A wrong phone takes as long to answer as a
  wrong password, so attackers can't find out which numbers are registered.
- **Tokens:** access tokens last 15 minutes, and refresh tokens last 30 days and work once.
  Reusing an old refresh token logs the user out on every phone.
- **Roles:** every route checks your role, so a customer calling `/admin/...` gets `403`.
- **Blocking:** a blocked user is logged out everywhere.
- **Rate limit:** login and sign-up are limited to 20 attempts per 15 minutes per IP in
  production.
- **Coupon codes:** made with Python's `secrets` module, about 850 billion possibilities.
- **No double handling:** assigning and sharing lock the database rows (`SELECT ... FOR
  UPDATE`), so one coupon can never go to two people.
- **Retries:** sharing is safe to repeat when the phone's network drops.

## API reference for the mobile and dashboard developers

The full, always-up-to-date reference is at **`/docs`** on the running server. You can
try every endpoint there. Base URL: `https://<your-server>/api/v1`. Logged-in requests send
`Authorization: Bearer <accessToken>`.

Errors always look like:

```json
{ "error": { "code": "BAD_REQUEST", "message": "Some fields are invalid",
  "details": [{ "field": "phone", "message": "Enter a valid 10-digit mobile number" }] } }
```

## Deploying to Railway

1. Push this folder to GitHub (`.env` and `.venv` are ignored, which is correct).
2. In Railway, create a project and add a service from the repo (the database stays on Supabase).
3. Set the variables from `.env.example`:
   - `DATABASE_URL`: the Supabase Session pooler URI (`postgresql://...`).
   - `ENVIRONMENT=production`.
   - `PORT`: the value Railway gives.
4. Start command: `python -m alembic upgrade head && python run.py`
5. Run `python -m scripts.seed_admin` once from Railway's shell, then change the password.
6. Health check path: `/health`. Railway provides HTTPS, which Android and iOS require.

## Decisions to confirm with Haldi Matrimony

- **Wallet money flow:** does the mediator pay upfront, with each customer claim
  deducting the coupon's value? This is needed before the wallet step.
- **Who can claim:** only the customer whose phone the coupon was shared with, or anyone
  who has the code?
- **Manual assignment:** should the Admin assign coupons by hand (cash deals), or only
  through Razorpay?
