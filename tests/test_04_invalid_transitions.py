"""Required scenario 4: invalid transitions return 400; plus role/ownership rules."""

import pytest

from consultations.models import ConsultationSession, SessionStatus
from consultations.services import TRANSITIONS


def test_ending_a_session_before_it_started_returns_400(make_consumer, make_provider, client_for, accepted_session):
    consumer = make_consumer(balance="1000.00")
    session_id = accepted_session(consumer, make_provider())

    response = client_for(consumer).post(f"/api/sessions/{session_id}/end/")

    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_transition"
    assert "accepted_by_provider" in error["message"]
    assert ConsultationSession.objects.get(pk=session_id).status == SessionStatus.ACCEPTED_BY_PROVIDER


@pytest.mark.parametrize(
    "action, from_status",
    [
        (action, status)
        for action, t in TRANSITIONS.items()
        for status in SessionStatus.values
        if status not in t.sources
    ],
)
def test_every_action_is_rejected_from_every_disallowed_state(action, from_status, make_consumer, make_provider, client_for):
    """Exhaustive check of the transition table: every (action, state) pair
    not listed in TRANSITIONS must be a 400 and leave the session unchanged."""
    consumer = make_consumer(balance="1000.00")
    provider = make_provider()
    session = ConsultationSession.objects.create(
        user=consumer,
        provider=provider,
        status=from_status,
        rate_locked="50.00",
    )
    actor = consumer if "USER" in TRANSITIONS[action].actors else provider

    response = client_for(actor).post(
        f"/api/sessions/{session.id}/{action}/", {"provider_id": provider.id}
    )

    assert response.status_code == 400, response.content
    assert response.json()["error"]["code"] == "invalid_transition"
    session.refresh_from_db()
    assert session.status == from_status


def test_provider_cannot_start_and_user_cannot_accept(make_consumer, make_provider, client_for):
    consumer = make_consumer(balance="1000.00")
    provider = make_provider()
    session_id = client_for(consumer).post("/api/sessions/").json()["id"]
    client_for(consumer).post(f"/api/sessions/{session_id}/assign/", {"provider_id": provider.id})

    assert client_for(consumer).post(f"/api/sessions/{session_id}/accept/").status_code == 403
    client_for(provider).post(f"/api/sessions/{session_id}/accept/")
    assert client_for(provider).post(f"/api/sessions/{session_id}/start/").status_code == 403


def test_other_users_cannot_touch_a_session(make_consumer, make_provider, client_for, accepted_session):
    owner = make_consumer("alice", balance="1000.00")
    stranger = make_consumer("mallory", balance="1000.00")
    other_provider = make_provider("dr_eve")
    session_id = accepted_session(owner, make_provider())

    assert client_for(stranger).post(f"/api/sessions/{session_id}/start/").status_code == 403
    assert client_for(other_provider).post(f"/api/sessions/{session_id}/end/").status_code == 403
    assert client_for(stranger).get(f"/api/sessions/{session_id}/").status_code == 404


def test_user_cannot_have_two_sessions_in_progress(make_consumer, make_provider, client_for, accepted_session):
    consumer = make_consumer(balance="1000.00")
    provider = make_provider()
    first = accepted_session(consumer, provider)
    second = accepted_session(consumer, provider)
    api = client_for(consumer)

    assert api.post(f"/api/sessions/{first}/start/").status_code == 200
    response = api.post(f"/api/sessions/{second}/start/")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "active_session_exists"


def test_provider_reject_returns_session_to_unassigned(make_consumer, make_provider, client_for):
    consumer = make_consumer()
    provider = make_provider()
    session_id = client_for(consumer).post("/api/sessions/").json()["id"]
    client_for(consumer).post(f"/api/sessions/{session_id}/assign/", {"provider_id": provider.id})

    rejected = client_for(provider).post(f"/api/sessions/{session_id}/reject/").json()

    assert rejected["status"] == "unassigned"
    assert rejected["provider"] is None


def test_assigning_a_non_provider_is_rejected(make_consumer, client_for):
    consumer = make_consumer("alice")
    not_a_provider = make_consumer("carol")
    session_id = client_for(consumer).post("/api/sessions/").json()["id"]

    response = client_for(consumer).post(f"/api/sessions/{session_id}/assign/", {"provider_id": not_a_provider.id})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "validation_failed"


def test_rate_is_locked_at_start(clock, make_consumer, make_provider, client_for, accepted_session):
    from datetime import timedelta
    from decimal import Decimal

    from tests.conftest import T0, balance_of

    consumer = make_consumer(balance="1000.00")
    provider = make_provider(rate="50.00")
    session_id = accepted_session(consumer, provider)
    client_for(consumer).post(f"/api/sessions/{session_id}/start/")

    provider.provider_profile.per_minute_rate = Decimal("80.00")
    provider.provider_profile.save()
    clock.move_to(T0 + timedelta(minutes=2))
    client_for(consumer).post(f"/api/sessions/{session_id}/bill/")

    assert balance_of(consumer) == Decimal("900.00")
