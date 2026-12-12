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

[tests/test_accounts.py](tests/test_accounts.py) covers registration, JWT and roles.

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

### Walkthrough with curl

```bash
API=http://127.0.0.1:8000/api
json='Content-Type: application/json'

curl -s -X POST $API/auth/register/ -H "$json" -d '{"username":"alice","password":"pass12345","role":"USER"}'
curl -s -X POST $API/auth/register/ -H "$json" -d '{"username":"drbob","password":"pass12345","role":"PROVIDER","per_minute_rate":"50.00"}'

USER=$(curl -s -X POST $API/auth/token/ -H "$json" -d '{"username":"alice","password":"pass12345"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["access"])')
PROV=$(curl -s -X POST $API/auth/token/ -H "$json" -d '{"username":"drbob","password":"pass12345"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["access"])')
PROVIDER_ID=$(curl -s $API/auth/me/ -H "Authorization: Bearer $PROV" | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')

# Recharge 500, then have the mock gateway confirm it (sending it twice credits once)
REF=$(curl -s -X POST $API/wallet/recharges/ -H "Authorization: Bearer $USER" -H "$json" -d '{"amount":"500.00"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["reference"])')
curl -s -X POST $API/wallet/recharges/callback/ -H "X-Webhook-Secret: dev-webhook-secret" -H "$json" -d "{\"reference\":\"$REF\",\"status\":\"success\"}"
curl -s -X POST $API/wallet/recharges/callback/ -H "X-Webhook-Secret: dev-webhook-secret" -H "$json" -d "{\"reference\":\"$REF\",\"status\":\"success\"}"
curl -s $API/wallet/ -H "Authorization: Bearer $USER"

# Session lifecycle
SID=$(curl -s -X POST $API/sessions/ -H "Authorization: Bearer $USER" | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')
curl -s -X POST $API/sessions/$SID/assign/ -H "Authorization: Bearer $USER" -H "$json" -d "{\"provider_id\":$PROVIDER_ID}"
curl -s -X POST $API/sessions/$SID/accept/ -H "Authorization: Bearer $PROV"
curl -s -X POST $API/sessions/$SID/start/  -H "Authorization: Bearer $USER"
# ...wait a minute or two...
curl -s -X POST $API/sessions/$SID/bill/   -H "Authorization: Bearer $USER"
curl -s -X POST $API/sessions/$SID/end/    -H "Authorization: Bearer $USER"
```

## Project layout

```
config/          settings, URLs, domain errors and the DRF exception handler
accounts/        custom User, group-based roles, ProviderProfile, register/JWT
wallet/          Wallet, WalletTransaction ledger, Recharge, wallet services, webhook
consultations/   ConsultationSession, state machine and billing services, bill command
tests/           pytest suite (required scenarios 01–06, plus accounts)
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
