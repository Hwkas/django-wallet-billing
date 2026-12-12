"""Required scenario 6: billing the same minute more than once charges once."""

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.management import call_command
from django.db import IntegrityError, transaction

from consultations.models import ConsultationSession
from tests.conftest import T0, balance_of
from wallet.models import WalletTransaction
from wallet.services import debit, lock_wallet


def _started(consumer, provider, client_for, accepted_session):
    session_id = accepted_session(consumer, provider)
    client_for(consumer).post(f"/api/sessions/{session_id}/start/")
    return session_id


def test_billing_twice_in_the_same_minute_charges_once(clock, make_consumer, make_provider, client_for, accepted_session):
    consumer = make_consumer(balance="500.00")
    session_id = _started(consumer, make_provider(rate="50.00"), client_for, accepted_session)
    api = client_for(consumer)

    clock.move_to(T0 + timedelta(minutes=1, seconds=10))
    first = api.post(f"/api/sessions/{session_id}/bill/").json()
    clock.move_to(T0 + timedelta(minutes=1, seconds=50))
    second = api.post(f"/api/sessions/{session_id}/bill/").json()
    third = api.post(f"/api/sessions/{session_id}/bill/").json()

    assert first["minutes_charged"] == 1
    assert second["minutes_charged"] == 0
    assert third["minutes_charged"] == 0
    assert balance_of(consumer) == Decimal("450.00")
    assert WalletTransaction.objects.filter(session_id=session_id).count() == 1

    # The next minute is still billed once it elapses.
    clock.move_to(T0 + timedelta(minutes=2, seconds=1))
    assert api.post(f"/api/sessions/{session_id}/bill/").json()["minutes_charged"] == 1
    assert balance_of(consumer) == Decimal("400.00")


def test_billing_before_the_first_minute_charges_nothing(clock, make_consumer, make_provider, client_for, accepted_session):
    consumer = make_consumer(balance="500.00")
    session_id = _started(consumer, make_provider(), client_for, accepted_session)

    clock.move_to(T0 + timedelta(seconds=59))
    result = client_for(consumer).post(f"/api/sessions/{session_id}/bill/").json()

    assert result["minutes_charged"] == 0
    assert balance_of(consumer) == Decimal("500.00")


def test_management_command_and_api_do_not_double_charge(clock, make_consumer, make_provider, client_for, accepted_session):
    consumer = make_consumer(balance="500.00")
    session_id = _started(consumer, make_provider(rate="50.00"), client_for, accepted_session)

    clock.move_to(T0 + timedelta(minutes=3, seconds=30))
    call_command("bill_active_sessions")
    call_command("bill_active_sessions")
    client_for(consumer).post(f"/api/sessions/{session_id}/bill/")

    session = ConsultationSession.objects.get(pk=session_id)
    assert session.billed_minutes == 3
    assert balance_of(consumer) == Decimal("350.00")


def test_database_refuses_a_second_debit_for_the_same_minute(clock, make_consumer, make_provider, client_for, accepted_session):
    """Backstop: the (session, minute) unique constraint blocks a double charge
    even if the billed_minutes high-water mark were bypassed."""
    consumer = make_consumer(balance="500.00")
    session_id = _started(consumer, make_provider(), client_for, accepted_session)
    session = ConsultationSession.objects.get(pk=session_id)
    debit(lock_wallet(consumer.id), Decimal("50.00"), session=session, minute_number=1)

    with pytest.raises(IntegrityError), transaction.atomic():
        debit(lock_wallet(consumer.id), Decimal("50.00"), session=session, minute_number=1)
