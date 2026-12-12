"""Required scenario 1: a user with < 5 minutes of balance cannot start."""

from decimal import Decimal

from consultations.models import ConsultationSession, SessionStatus
from tests.conftest import balance_of


def test_cannot_start_with_less_than_five_minutes_of_balance(make_consumer, make_provider, client_for, accepted_session):
    consumer = make_consumer(balance="249.99")  # 5 x 50 = 250 needed
    provider = make_provider(rate="50.00")
    session_id = accepted_session(consumer, provider)

    response = client_for(consumer).post(f"/api/sessions/{session_id}/start/")

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "insufficient_balance"
    session = ConsultationSession.objects.get(pk=session_id)
    assert session.status == SessionStatus.ACCEPTED_BY_PROVIDER
    assert session.started_at is None
    assert session.rate_locked is None
    assert balance_of(consumer) == Decimal("249.99")


def test_exactly_five_minutes_of_balance_is_enough(make_consumer, make_provider, client_for, accepted_session):
    consumer = make_consumer(balance="250.00")
    provider = make_provider(rate="50.00")
    session_id = accepted_session(consumer, provider)

    response = client_for(consumer).post(f"/api/sessions/{session_id}/start/")

    assert response.status_code == 200
    assert response.json()["status"] == "in_progress"
    assert response.json()["rate_locked"] == "50.00"
