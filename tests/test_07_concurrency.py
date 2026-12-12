"""Concurrency: real races against PostgreSQL row locks.

Each test releases several threads at the same instant (a barrier). Every
thread has its own DB connection, and the tests use real transactions, so the
``SELECT ... FOR UPDATE`` locks are genuinely contested. Skipped on SQLite,
which has no row-level locking.

Without the locks, these races double-charge, double-credit, or crash on the
database's unique constraints.
"""

import threading
from datetime import timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.utils import timezone

from config.exceptions import ActiveSessionExists
from consultations import services as session_services
from consultations.models import ConsultationSession, SessionStatus
from tests.conftest import balance_of
from wallet.models import Recharge, WalletTransaction
from wallet.services import process_recharge_callback

pytestmark = [
    pytest.mark.skipif(
        connection.vendor != "postgresql",
        reason="Row-level locking needs PostgreSQL (run `make test`).",
    ),
    pytest.mark.django_db(transaction=True),
]

THREADS = 8


def run_concurrently(fn, n=THREADS):
    """Run ``fn`` in ``n`` threads released together. Returns (results, errors)."""
    barrier = threading.Barrier(n)
    results, errors = [], []
    lock = threading.Lock()

    def worker():
        try:
            barrier.wait()
            outcome = fn()
            with lock:
                results.append(outcome)
        except Exception as exc:  # collected and asserted on by the test
            with lock:
                errors.append(exc)
        finally:
            connection.close()  # each thread opened its own connection

    threads = [threading.Thread(target=worker) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "a thread hung (deadlock?)"
    return results, errors


def _in_progress_session(consumer, provider, *, minutes_ago, seconds=10):
    """A session that started ``minutes_ago`` minutes (plus a few seconds) ago."""
    return ConsultationSession.objects.create(
        user=consumer,
        provider=provider,
        status=SessionStatus.IN_PROGRESS,
        rate_locked=Decimal("50.00"),
        started_at=timezone.now() - timedelta(minutes=minutes_ago, seconds=seconds),
    )


def test_concurrent_billing_charges_each_minute_once(make_consumer, make_provider):
    consumer = make_consumer(balance="500.00")
    session = _in_progress_session(consumer, make_provider(), minutes_ago=3)

    results, errors = run_concurrently(lambda: session_services.bill_session(session.id)[1])

    assert errors == []
    assert sum(r.minutes_charged for r in results) == 3
    assert balance_of(consumer) == Decimal("350.00")
    assert WalletTransaction.objects.filter(session=session).count() == 3
    session.refresh_from_db()
    assert session.billed_minutes == 3
    assert session.amount_billed == Decimal("150.00")


def test_concurrent_duplicate_callbacks_credit_once(make_consumer):
    consumer = make_consumer(balance="0.00")
    recharge = Recharge.objects.create(user=consumer, amount=Decimal("500.00"))

    results, errors = run_concurrently(
        lambda: process_recharge_callback(recharge.reference, Recharge.Status.SUCCESS)[1]
    )

    assert errors == []
    assert results.count(True) == 1
    assert results.count(False) == THREADS - 1
    assert balance_of(consumer) == Decimal("500.00")
    assert WalletTransaction.objects.filter(recharge=recharge).count() == 1


def test_concurrent_starts_allow_only_one_in_progress_session(make_consumer, make_provider):
    consumer = make_consumer(balance="1000.00")
    provider = make_provider()
    sessions = [
        ConsultationSession.objects.create(
            user=consumer, provider=provider, status=SessionStatus.ACCEPTED_BY_PROVIDER
        )
        for _ in range(2)
    ]
    ids = iter(s.id for s in sessions)
    id_lock = threading.Lock()

    def start_one():
        with id_lock:
            session_id = next(ids)
        return session_services.perform(session_id, "start", consumer).id

    results, errors = run_concurrently(start_one, n=2)

    assert len(results) == 1
    assert len(errors) == 1 and isinstance(errors[0], ActiveSessionExists)
    assert ConsultationSession.objects.filter(user=consumer, status=SessionStatus.IN_PROGRESS).count() == 1


def test_concurrent_billing_when_money_runs_out_never_overdraws(make_consumer, make_provider):
    # 300 pays for 6 minutes; 10 have elapsed. Every thread races to bill.
    consumer = make_consumer(balance="300.00")
    session = _in_progress_session(consumer, make_provider(), minutes_ago=10)

    def bill():
        try:
            return session_services.bill_session(session.id)[1]
        except Exception as exc:
            # Threads that lock the row after the system ended the session
            # are refused with InvalidTransition (400): expected, not an error.
            if getattr(exc, "code", None) == "invalid_transition":
                return None
            raise

    results, errors = run_concurrently(bill)

    assert errors == []
    billed = [r for r in results if r is not None]
    assert sum(r.minutes_charged for r in billed) == 6
    assert sum(r.ended_by_system for r in billed) == 1
    assert balance_of(consumer) == Decimal("0.00")
    session.refresh_from_db()
    assert session.status == SessionStatus.COMPLETED
    assert session.ended_by == "system"
    assert session.end_reason == "insufficient_balance"
    assert session.billed_minutes == 6
