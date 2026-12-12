"""Required scenario 3: the wallet cannot cover the next minute."""

from datetime import timedelta
from decimal import Decimal

from consultations.models import ConsultationSession
from tests.conftest import T0, balance_of


def test_session_auto_ends_when_next_minute_is_unaffordable(clock, make_consumer, make_provider, client_for, accepted_session):
    # 290 at 50/min: 5 minutes are paid, leaving 40 (the brief's example).
    consumer = make_consumer(balance="290.00")
    provider = make_provider(rate="50.00")
    session_id = accepted_session(consumer, provider)
    api = client_for(consumer)
    api.post(f"/api/sessions/{session_id}/start/")

    clock.move_to(T0 + timedelta(minutes=4, seconds=30))
    first = api.post(f"/api/sessions/{session_id}/bill/").json()
    assert first["minutes_charged"] == 4
    assert first["ended_by_system"] is False  # 90 left, still covers minute 5

    clock.move_to(T0 + timedelta(minutes=5, seconds=10))
    second = api.post(f"/api/sessions/{session_id}/bill/").json()
    assert second["minutes_charged"] == 1
    assert second["ended_by_system"] is True  # 40 left, cannot cover minute 6

    session = ConsultationSession.objects.get(pk=session_id)
    assert session.status == "completed"
    assert session.ended_by == "system"
    assert session.end_reason == "insufficient_balance"
    assert session.billed_minutes == 5
    assert session.amount_billed == Decimal("250.00")
    assert session.ended_at == T0 + timedelta(minutes=5)
    assert session.duration_seconds == 300
    assert balance_of(consumer) == Decimal("40.00")


def test_late_billing_never_overdraws_the_wallet(clock, make_consumer, make_provider, client_for, accepted_session):
    # 300 covers exactly 6 minutes, but billing only runs at minute 10.
    consumer = make_consumer(balance="300.00")
    provider = make_provider(rate="50.00")
    session_id = accepted_session(consumer, provider)
    api = client_for(consumer)
    api.post(f"/api/sessions/{session_id}/start/")

    clock.move_to(T0 + timedelta(minutes=10))
    result = api.post(f"/api/sessions/{session_id}/bill/").json()

    assert result["minutes_charged"] == 6
    assert result["ended_by_system"] is True
    session = ConsultationSession.objects.get(pk=session_id)
    # Talk time is what was paid for, not wall-clock time until billing ran.
    assert session.ended_at == T0 + timedelta(minutes=6)
    assert session.duration_seconds == 360
    assert balance_of(consumer) == Decimal("0.00")


def test_user_end_after_money_ran_out_records_system_end(clock, make_consumer, make_provider, client_for, accepted_session):
    consumer = make_consumer(balance="260.00")
    provider = make_provider(rate="50.00")
    session_id = accepted_session(consumer, provider)
    api = client_for(consumer)
    api.post(f"/api/sessions/{session_id}/start/")

    clock.move_to(T0 + timedelta(minutes=8))
    ended = api.post(f"/api/sessions/{session_id}/end/").json()

    assert ended["ended_by"] == "system"
    assert ended["end_reason"] == "insufficient_balance"
    assert ended["billed_minutes"] == 5
    assert balance_of(consumer) == Decimal("10.00")


def test_billing_a_completed_session_is_rejected(clock, make_consumer, make_provider, client_for, accepted_session):
    consumer = make_consumer(balance="290.00")
    session_id = accepted_session(consumer, make_provider())
    api = client_for(consumer)
    api.post(f"/api/sessions/{session_id}/start/")
    clock.move_to(T0 + timedelta(minutes=6))
    api.post(f"/api/sessions/{session_id}/bill/")

    response = api.post(f"/api/sessions/{session_id}/bill/")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_transition"
    assert balance_of(consumer) == Decimal("40.00")
