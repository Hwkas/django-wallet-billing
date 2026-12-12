# Design notes

This document has the state diagram, the ER diagram and the main implementation decisions. Diagrams are Mermaid, which GitHub renders inline.

## Session state diagram

```mermaid
stateDiagram-v2
    [*] --> unassigned: user creates session
    unassigned --> assigned: assign (user picks provider)
    assigned --> unassigned: reject (provider)
    assigned --> accepted_by_provider: accept (provider)
    accepted_by_provider --> in_progress: start (user)<br/>needs balance ≥ 5 × rate, locks rate
    in_progress --> completed: end (user or provider)
    in_progress --> completed: system: insufficient balance
    unassigned --> cancelled: cancel (user)
    assigned --> cancelled: cancel (user)
    accepted_by_provider --> cancelled: cancel (user)
    completed --> [*]
    cancelled --> [*]
```

Any action not shown here returns **400** `invalid_transition`. An action by someone who is not the session's user or provider, or by the wrong role, returns **403**.

The whole table lives in one dict, `TRANSITIONS` in [consultations/services.py](../consultations/services.py). The URL routes and the exhaustive test (`test_every_action_is_rejected_from_every_disallowed_state`) are both generated from that dict, so they cannot drift apart.

## ER diagram

```mermaid
erDiagram
    USER ||--o| WALLET : "has (USER role)"
    USER ||--o| PROVIDER_PROFILE : "has (PROVIDER role)"
    USER }o--o{ GROUP : "role = USER | PROVIDER"
    USER ||--o{ RECHARGE : initiates
    USER ||--o{ CONSULTATION_SESSION : "books (user)"
    USER |o--o{ CONSULTATION_SESSION : "serves (provider)"
    WALLET ||--o{ WALLET_TRANSACTION : ledger
    RECHARGE |o--o| WALLET_TRANSACTION : "credited by (max 1)"
    CONSULTATION_SESSION |o--o{ WALLET_TRANSACTION : "billed by (1 per minute)"

    WALLET {
        decimal balance "CHECK >= 0"
    }
    PROVIDER_PROFILE {
        decimal per_minute_rate "CHECK > 0"
    }
    RECHARGE {
        decimal amount
        uuid reference "unique"
        string status "pending | success | failed"
    }
    WALLET_TRANSACTION {
        string kind "credit | debit"
        decimal amount
        decimal balance_after
        int minute_number "UNIQUE (session, minute_number)"
    }
    CONSULTATION_SESSION {
        string status
        decimal rate_locked "copied at start"
        datetime started_at
        datetime ended_at
        int billed_minutes "high-water mark"
        decimal amount_billed
        int duration_seconds
        string ended_by "user | provider | system"
        string end_reason
    }
```

## Key implementation decisions

### Roles use Django Groups
There are two groups, `USER` and `PROVIDER`, created by a data migration ([accounts/migrations/0002_create_role_groups.py](../accounts/migrations/0002_create_role_groups.py)), so they exist in every environment and in the test database. Registration puts each account in exactly one group. A `USER` account also gets a `Wallet`, and a `PROVIDER` account gets a `ProviderProfile` that holds `per_minute_rate`. The DRF permissions `IsConsumer` and `IsProvider` check group membership.

### Thin views, rules live in the service layer
The views only parse input and serialize output. Every rule lives in `wallet/services.py` and `consultations/services.py`. Services raise domain errors (`InvalidTransition`, `InsufficientBalance`, `NotAllowed`, …), and one DRF exception handler ([config/exceptions.py](../config/exceptions.py)) maps them to HTTP responses with the body `{"error": {"code", "message"}}`. The services know nothing about HTTP, and every API error has the same shape.

### State machine: a hand-written transition table
`TRANSITIONS` maps each action to its allowed source states, target state and allowed role. `perform()` does the following in order:
1. Lock the session row.
2. Check that the actor is the session's user or provider in the right role (403 if not).
3. Check that the current state is a valid source (400 if not).
4. Run the action's handler.

A library such as django-fsm would also work, but the table is about 20 lines and easy to explain and audit. The system's own transition (in_progress → completed when the balance runs out) has no API action. Only the billing code can perform it.

### Money
Amounts use `DecimalField(12, 2)` in rupees, and there is no float maths anywhere. `Wallet.balance` holds the spendable amount. Every change to it also writes a row to `WalletTransaction` (an append-only ledger with `balance_after`), so the balance can be audited against the ledger.

### Billing model: wall-clock minutes, charged after they finish
- `billable_minutes = floor((now − started_at) / 60s)`. A partial minute is never charged, so ending at 2m40s bills 2 minutes.
- Minute *N* is charged only after it has fully elapsed.
- `session.billed_minutes` is a high-water mark. A billing run charges only minutes `billed_minutes+1 … billable_minutes`. Calling it again in the same minute finds nothing to charge, and that is how "never charge the same minute twice" works.
- `rate_locked` is copied from the provider's profile at `start`. If the provider changes their rate later, a running session is not affected.
- There are three triggers, and all of them call the same `_bill_locked()` function:
  - `POST /api/sessions/{id}/bill/`, for the session's user or provider.
  - `manage.py bill_active_sessions`, meant to run from cron as the "periodic" trigger.
  - Every manual `end`, which settles any minutes not yet billed before closing the session.

### Insufficient balance
- **Before starting:** `start` requires `balance >= 5 × rate`. The wallet row is locked while this is checked.
- **During a session:**
  - After each billing run, if `balance < rate`, the wallet cannot pay for the next minute. The system ends the session with `ended_by=system` and `end_reason=insufficient_balance`.
  - If billing runs late, the loop stops at the last minute the wallet can pay for.
  - `ended_at` is set to `started_at + billed_minutes`, the moment the paid time ran out, not the moment billing happened to run. So `duration_seconds` is the talk time actually paid for.
- **No negative balance:** `debit()` refuses an overdraft, and a database `CHECK (balance >= 0)` backs that up.

### Idempotency and concurrency
Every operation runs in a single database transaction. It locks the session row first and then the wallet row (`SELECT … FOR UPDATE`), always in that order, so two operations cannot deadlock waiting on each other. On PostgreSQL, two concurrent `bill` or `end` calls on the same session therefore run one after the other, and the second one finds the high-water mark already advanced.

Each idempotency rule is enforced by the service logic and backed by a database constraint:

| Rule | Service logic | Database backstop |
|---|---|---|
| Recharge credited once | Recharge row is locked; only `pending` can change, and a repeat callback returns `applied: false` | `UNIQUE (recharge)` on ledger credits |
| Minute charged once | `billed_minutes` high-water mark | `UNIQUE (session, minute_number)` on ledger debits |
| One in-progress session per user | Checked at `start` | Partial `UNIQUE (user) WHERE status='in_progress'` |
| Balance never negative | `debit()` refuses | `CHECK (balance >= 0)` |

A `failed` recharge is final. A later `success` callback for the same reference does nothing, because only a `pending` recharge can change.

### Mock recharge webhook
`POST /api/wallet/recharges/callback/` uses no JWT, because the caller is the payment gateway, not a user. Instead it must send a shared secret in the `X-Webhook-Secret` header, which is compared in constant time. The recharge `reference` is a UUID generated by the server when the recharge is created.

### Admin is read-only for money and state
The brief puts an admin panel out of scope. One is included for inspection, but wallets, ledger entries, recharges and sessions are view-only there. Editing them in the admin would skip the ledger, the row locks and the transition table.

### Testing
The tests use pytest, pytest-django and `time-machine`. The clock is frozen and moved forward explicitly, so the billing tests are deterministic and need no `sleep`. Each required scenario has its own file (`tests/test_01_…` to `tests/test_06_…`). The happy-path test goes through the real HTTP API, including registration and JWT login.

### Concurrency is tested, not just designed
[tests/test_07_concurrency.py](../tests/test_07_concurrency.py) runs real races on PostgreSQL. Each test uses a barrier to release 8 threads at once, each thread has its own connection, and the tests use real transactions. The races are:
- simultaneous `bill` calls on one session (each minute is charged once);
- duplicate recharge callbacks (the wallet is credited once);
- two sessions started at once for the same user (exactly one starts);
- billing races when the money runs out mid-race (no overdraft, and the system ends the session once).

These tests were run with every `select_for_update` removed. Three of the four then fail: racing threads collide on the unique constraints and get `IntegrityError` (HTTP 500). The constraints still stop any double charge, but the API breaks under contention. With the locks in place, the late threads simply wait and then see nothing left to do. The tests skip on SQLite.

### Known limitations and possible next steps
- PostgreSQL is the supported database. SQLite is kept only for quick local runs. It ignores `SELECT … FOR UPDATE`, so it can't give real concurrency guarantees, although the database constraints still apply.
- Periodic billing is a small `billing` container that runs the management command in a loop (every 60s by default). It is simple, and safe to run more than once, because billing is idempotent. In production, a Celery beat task (or similar) would call the same `bill_session()`.
- Wallets have a single currency (INR), as the brief allows.
