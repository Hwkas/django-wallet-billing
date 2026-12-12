# Wallet-based per-minute session billing

A Django + Django REST Framework backend for paid 1:1 consultation sessions. It provides:

- a prepaid wallet with a mock recharge flow whose gateway callback is idempotent;
- a session state machine;
- per-minute billing with no double charges;
- an automatic system end when the wallet can't pay for the next minute.

The state diagram, ER diagram and key implementation decisions are in **[docs/DESIGN.md](docs/DESIGN.md)**.

## Stack

- Python 3.13, Django 6.1, Django REST Framework, SimpleJWT
- PostgreSQL 19, gunicorn and WhiteNoise, all run with Docker Compose (SQLite works for quick local runs)
- pytest, pytest-django and time-machine for tests

## Quick start (Docker, one command)

You need Docker with Compose v2 and `make`.

```bash
make up
```

This builds the image and starts three containers. It waits until they are healthy.

| Service | What it does |
|---|---|
| `db` | PostgreSQL 19 on `localhost:5432` |
| `app` | The API on **http://localhost:8000/api/**. It runs migrations on startup, then gunicorn. |
| `billing` | Runs `bill_active_sessions` every 60s (set by `BILLING_INTERVAL_SECONDS`), so running sessions are billed with no manual calls |

Other targets (run `make` to list them all):

```bash
make test      # run the test suite inside the container against PostgreSQL
make logs      # follow logs from all services
make bill      # run one billing pass now
make superuser  # create an admin login for http://localhost:8000/admin/
make shell     # Django shell in the app container
make down      # stop (keeps data);  make clean  # stop and delete the DB volume
```

Configuration is read from the environment, or from a `.env` file next to `compose.yml`. See [.env.example](.env.example).

## Local setup without Docker

You need [uv](https://docs.astral.sh/uv/).

```bash
uv sync                                   # create .venv and install dependencies
uv run python manage.py migrate           # SQLite (db.sqlite3) by default
uv run python manage.py runserver
```

To use the Postgres container from a local run:

```bash
docker compose up -d db
export DATABASE_URL=postgres://wallet:wallet@localhost:5432/wallet_billing
uv run python manage.py migrate && uv run python manage.py runserver
```

## Running the tests

```bash
make test                     # in Docker, against PostgreSQL
make test-local               # locally with uv, against SQLite (same as: uv run pytest)
```

Required scenarios and where they're tested:

| # | Scenario | Test file |
|---|---|---|
| 1 | Insufficient balance: less than 5 minutes of balance can't start | [tests/test_01_insufficient_balance.py](tests/test_01_insufficient_balance.py) |
| 2 | Happy path: recharge → create → accept → start → bill 2 min → end | [tests/test_02_happy_path.py](tests/test_02_happy_path.py) |
| 3 | Balance runs out: auto end, never negative, reason recorded | [tests/test_03_balance_runs_out.py](tests/test_03_balance_runs_out.py) |
| 4 | Invalid transition returns 400 (every invalid action/state pair is tested) | [tests/test_04_invalid_transitions.py](tests/test_04_invalid_transitions.py) |
| 5 | Duplicate recharge callback credits once | [tests/test_05_duplicate_recharge_callback.py](tests/test_05_duplicate_recharge_callback.py) |
| 6 | Duplicate billing charges once | [tests/test_06_duplicate_billing.py](tests/test_06_duplicate_billing.py) |

Additional tests:
- [tests/test_07_concurrency.py](tests/test_07_concurrency.py) races 8 threads against the row locks. It covers simultaneous billing, duplicate callbacks, double start, and money running out mid-race. These tests only run on PostgreSQL (`make test`) and are skipped on SQLite.
- [tests/test_accounts.py](tests/test_accounts.py) covers registration, JWT and roles.

## Django admin

The admin is at **http://localhost:8000/admin/**. Create a login with `make superuser` (or `uv run python manage.py createsuperuser` locally).

- Users and provider rates can be edited.
- Wallets, the ledger, recharges and sessions are **read-only**. Balances and session states must change only through the services, so every change is written to the ledger and checked by the state machine.

## API

All endpoints are under `/api/`. Every endpoint except register, token and the recharge callback needs `Authorization: Bearer <access token>`.

| Method | Path | Who | Purpose |
|---|---|---|---|
| POST | `/auth/register/` | anyone | `{username, password, role: USER\|PROVIDER, per_minute_rate?}` |
| POST | `/auth/token/` | anyone | JWT login, returns `{access, refresh}` |
| POST | `/auth/token/refresh/` | anyone | `{refresh}` → new access token |
| GET | `/auth/me/` | any | current account and role |
| GET | `/wallet/` | USER | balance |
| GET | `/wallet/transactions/` | USER | ledger (credits and per-minute debits) |
| GET/POST | `/wallet/recharges/` | USER | list recharges / start a mock recharge `{amount}` (status `pending`) |
| POST | `/wallet/recharges/callback/` | gateway | `{reference, status: success\|failed}` plus header `X-Webhook-Secret` |
| GET/POST | `/sessions/` | USER / both | create a session (USER) / list your sessions |
| GET | `/sessions/{id}/` | participants | session details |
| POST | `/sessions/{id}/assign/` | USER | `{provider_id}`: unassigned → assigned |
| POST | `/sessions/{id}/reject/` | PROVIDER | assigned → unassigned |
| POST | `/sessions/{id}/accept/` | PROVIDER | assigned → accepted_by_provider |
| POST | `/sessions/{id}/start/` | USER | accepted_by_provider → in_progress (needs balance ≥ 5 × rate) |
| POST | `/sessions/{id}/bill/` | participants | charge any minutes that have fully elapsed (safe to repeat) |
| POST | `/sessions/{id}/end/` | participants | in_progress → completed (settles unbilled minutes first) |
| POST | `/sessions/{id}/cancel/` | USER | any state before in_progress → cancelled |

Periodic billing for every running session. Under Docker the `billing` container does this automatically. To run it by hand:

```bash
make bill                                        # in Docker
uv run python manage.py bill_active_sessions     # locally, e.g. from cron every minute
```

Errors look like `{"error": {"code": "invalid_transition", "message": "..."}}`:

- 400 means a business-rule or state error.
- 403 means the wrong role, or not your session.
- 404 means not found.

### Walkthrough with curl or Postman

Each step is one curl command. You can paste it into a terminal, or import it into Postman with **Import → Raw text**.

Values in `{{double braces}}` come from earlier responses:

- **In Postman:** set each one as a variable in your environment.
- **In a terminal:** replace each one with the actual value.

| Variable | Where it comes from |
|---|---|
| `{{provider_id}}` | `id` in the step 2 response |
| `{{user_token}}` | `access` in the step 3 response |
| `{{provider_token}}` | `access` in the step 4 response |
| `{{reference}}` | `reference` in the step 5 response |
| `{{session_id}}` | `id` in the step 8 response |

If `alice` or `drbob` already exists, use other usernames.

**1. Register a user**

```bash
curl --location 'http://localhost:8000/api/auth/register/' \
--header 'Content-Type: application/json' \
--data-raw '{"username": "alice", "password": "pass12345", "role": "USER"}'
```

**2. Register a provider.** Save `id` as `provider_id`.

```bash
curl --location 'http://localhost:8000/api/auth/register/' \
--header 'Content-Type: application/json' \
--data-raw '{"username": "drbob", "password": "pass12345", "role": "PROVIDER", "per_minute_rate": "50.00"}'
```

**3. Log in as the user.** Save `access` as `user_token`.

```bash
curl --location 'http://localhost:8000/api/auth/token/' \
--header 'Content-Type: application/json' \
--data-raw '{"username": "alice", "password": "pass12345"}'
```

**4. Log in as the provider.** Save `access` as `provider_token`.

```bash
curl --location 'http://localhost:8000/api/auth/token/' \
--header 'Content-Type: application/json' \
--data-raw '{"username": "drbob", "password": "pass12345"}'
```

**5. Start a mock recharge of ₹500.** It is created as `pending`. Save `reference` as `reference`.

```bash
curl --location 'http://localhost:8000/api/wallet/recharges/' \
--header 'Content-Type: application/json' \
--header 'Authorization: Bearer {{user_token}}' \
--data-raw '{"amount": "500.00"}'
```

**6. Gateway callback marks the recharge successful.** Send it twice. The first response has `"applied": true`, and the second has `"applied": false`: the wallet is credited only once.

```bash
curl --location 'http://localhost:8000/api/wallet/recharges/callback/' \
--header 'Content-Type: application/json' \
--header 'X-Webhook-Secret: dev-webhook-secret' \
--data-raw '{"reference": "{{reference}}", "status": "success"}'
```

**7. Check the wallet balance.** It should be `500.00`.

```bash
curl --location 'http://localhost:8000/api/wallet/' \
--header 'Authorization: Bearer {{user_token}}'
```

**8. Create a session.** Save `id` as `session_id`.

```bash
curl --location --request POST 'http://localhost:8000/api/sessions/' \
--header 'Authorization: Bearer {{user_token}}'
```

**9. Try to end the session before it starts.** This returns `400 invalid_transition`.

```bash
curl --location --request POST 'http://localhost:8000/api/sessions/{{session_id}}/end/' \
--header 'Authorization: Bearer {{user_token}}'
```

**10. Assign the provider**

```bash
curl --location 'http://localhost:8000/api/sessions/{{session_id}}/assign/' \
--header 'Content-Type: application/json' \
--header 'Authorization: Bearer {{user_token}}' \
--data-raw '{"provider_id": {{provider_id}}}'
```

**11. Provider accepts**

```bash
curl --location --request POST 'http://localhost:8000/api/sessions/{{session_id}}/accept/' \
--header 'Authorization: Bearer {{provider_token}}'
```

**12. User starts the session.** This needs a balance of at least 5 × rate, which is ₹250 here.

```bash
curl --location --request POST 'http://localhost:8000/api/sessions/{{session_id}}/start/' \
--header 'Authorization: Bearer {{user_token}}'
```

**13. Bill elapsed minutes.** Wait a minute or two first. It's safe to repeat: a minute is never charged twice. Under Docker, the `billing` container also does this every 60s.

```bash
curl --location --request POST 'http://localhost:8000/api/sessions/{{session_id}}/bill/' \
--header 'Authorization: Bearer {{user_token}}'
```

**14. End the session.** Any whole minutes not yet billed are charged first. To end it as the provider, use `provider_token` instead.

```bash
curl --location --request POST 'http://localhost:8000/api/sessions/{{session_id}}/end/' \
--header 'Authorization: Bearer {{user_token}}'
```

**15. Check the ledger.** It shows one credit and one debit per billed minute.

```bash
curl --location 'http://localhost:8000/api/wallet/transactions/' \
--header 'Authorization: Bearer {{user_token}}'
```

## Project layout

```
config/          settings, URLs, domain errors and the DRF exception handler
accounts/        custom User, group-based roles, ProviderProfile, register/JWT
wallet/          Wallet, WalletTransaction ledger, Recharge, wallet services, webhook
consultations/   ConsultationSession, state machine and billing services, bill command
tests/           pytest suite (required scenarios 01–06, concurrency 07, accounts)
docs/DESIGN.md   state diagram, ER diagram, implementation decisions
docker/          container entrypoint (runs migrations, then the command)
Dockerfile       uv-based image; gunicorn serves the API
compose.yml      db + app + billing services
Makefile         one-command workflows (make up / make test / ...)
```

## AI usage disclosure

AI tools were used to build this project, as the assignment allows. The design decisions were settled in an interview-style planning session with Claude Code (Anthropic), including:

- the billing model;
- the idempotency strategy;
- the use of Django Groups for roles;
- JWT authentication;
- the state machine's extra paths.

Claude Code then drafted the implementation, tests and documentation, working from those decisions.
