"""Required scenario 2: recharge -> create -> accept -> start -> bill 2 min -> end.

Runs entirely through the HTTP API, including real JWT login.
"""

from datetime import timedelta
from decimal import Decimal

from rest_framework.test import APIClient

from tests.conftest import T0
from wallet.models import WalletTransaction


def _register_and_login(username, role, **extra):
    client = APIClient()
    resp = client.post(
        "/api/auth/register/",
        {"username": username, "password": "pass12345", "role": role, **extra},
        format="json",
    )
    assert resp.status_code == 201, resp.content
    tokens = client.post("/api/auth/token/", {"username": username, "password": "pass12345"}).json()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")
    return client, resp.json()


def test_happy_path(clock, webhook_client):
    user_api, _ = _register_and_login("alice", "USER")
    provider_api, provider = _register_and_login("dr_bob", "PROVIDER", per_minute_rate="50.00")

    # Recharge 500 via the mock gateway.
    recharge = user_api.post("/api/wallet/recharges/", {"amount": "500.00"}).json()
    assert recharge["status"] == "pending"
    callback = webhook_client.post(
        "/api/wallet/recharges/callback/",
        {"reference": recharge["reference"], "status": "success"},
    )
    assert callback.status_code == 200 and callback.json()["applied"] is True
    assert user_api.get("/api/wallet/").json()["balance"] == "500.00"

    # Create -> assign -> provider accepts -> user starts.
    session_id = user_api.post("/api/sessions/").json()["id"]
    assert user_api.post(f"/api/sessions/{session_id}/assign/", {"provider_id": provider["id"]}).json()["status"] == "assigned"
    assert provider_api.post(f"/api/sessions/{session_id}/accept/").json()["status"] == "accepted_by_provider"
    assert user_api.post(f"/api/sessions/{session_id}/start/").json()["status"] == "in_progress"

    # Two minutes pass; periodic billing charges both.
    clock.move_to(T0 + timedelta(minutes=2, seconds=5))
    bill = user_api.post(f"/api/sessions/{session_id}/bill/").json()
    assert bill["minutes_charged"] == 2
    assert bill["amount_charged"] == "100.00"

    # User ends 20 seconds later: the partial third minute is not charged.
    clock.move_to(T0 + timedelta(minutes=2, seconds=25))
    ended = user_api.post(f"/api/sessions/{session_id}/end/").json()

    assert ended["status"] == "completed"
    assert ended["ended_by"] == "user"
    assert ended["end_reason"] == "user_ended"
    assert ended["billed_minutes"] == 2
    assert ended["amount_billed"] == "100.00"
    assert ended["duration_seconds"] == 145
    assert user_api.get("/api/wallet/").json()["balance"] == "400.00"

    # Ledger: one credit, then one debit per minute.
    txs = user_api.get("/api/wallet/transactions/").json()
    kinds = sorted((t["kind"], t["minute_number"]) for t in txs)
    assert kinds == [("credit", None), ("debit", 1), ("debit", 2)]
    assert WalletTransaction.objects.filter(kind="debit").count() == 2
    assert sum(Decimal(t["amount"]) for t in txs if t["kind"] == "debit") == Decimal("100.00")


def test_provider_can_end_and_unbilled_minutes_are_settled_on_end(clock, make_consumer, make_provider, client_for, accepted_session):
    consumer = make_consumer(balance="500.00")
    provider = make_provider(rate="50.00")
    session_id = accepted_session(consumer, provider)
    client_for(consumer).post(f"/api/sessions/{session_id}/start/")

    # No periodic billing ran; ending must still charge the 3 full minutes.
    clock.move_to(T0 + timedelta(minutes=3, seconds=59))
    ended = client_for(provider).post(f"/api/sessions/{session_id}/end/").json()

    assert ended["ended_by"] == "provider"
    assert ended["end_reason"] == "provider_ended"
    assert ended["billed_minutes"] == 3
    assert client_for(consumer).get("/api/wallet/").json()["balance"] == "350.00"
