"""Registration, JWT login, and group-based roles."""

from rest_framework.test import APIClient

from accounts.models import User


def test_register_user_gets_wallet_and_user_group():
    client = APIClient()
    resp = client.post("/api/auth/register/", {"username": "alice", "password": "pass12345", "role": "USER"})

    assert resp.status_code == 201
    assert resp.json()["role"] == "USER"
    user = User.objects.get(username="alice")
    assert list(user.groups.values_list("name", flat=True)) == ["USER"]
    assert user.wallet.balance == 0
    assert not hasattr(user, "provider_profile")


def test_register_provider_requires_rate():
    client = APIClient()
    missing = client.post("/api/auth/register/", {"username": "bob", "password": "pass12345", "role": "PROVIDER"})
    ok = client.post(
        "/api/auth/register/",
        {"username": "bob", "password": "pass12345", "role": "PROVIDER", "per_minute_rate": "75.00"},
    )

    assert missing.status_code == 400
    assert ok.status_code == 201
    user = User.objects.get(username="bob")
    assert user.is_provider and not user.is_consumer
    assert not hasattr(user, "wallet")


def test_jwt_is_required():
    client = APIClient()
    assert client.get("/api/wallet/").status_code == 401

    client.post("/api/auth/register/", {"username": "alice", "password": "pass12345", "role": "USER"})
    tokens = client.post("/api/auth/token/", {"username": "alice", "password": "pass12345"}).json()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {tokens['access']}")

    assert client.get("/api/auth/me/").json()["role"] == "USER"
    assert client.get("/api/wallet/").json()["balance"] == "0.00"


def test_providers_have_no_wallet_endpoint(make_provider, client_for):
    assert client_for(make_provider()).get("/api/wallet/").status_code == 403


def test_only_users_create_sessions(make_provider, client_for):
    assert client_for(make_provider()).post("/api/sessions/").status_code == 403
