from datetime import datetime, timezone as dt_timezone
from decimal import Decimal

import pytest
import time_machine
from django.conf import settings
from django.contrib.auth.models import Group
from rest_framework.test import APIClient

from accounts import roles
from accounts.models import ProviderProfile, User
from wallet.models import Wallet

T0 = datetime(2026, 1, 1, 10, 0, 0, tzinfo=dt_timezone.utc)


@pytest.fixture(autouse=True)
def _db(db):
    """Every test gets the database (the role groups come from a migration)."""


@pytest.fixture
def clock():
    """Frozen clock starting at T0. Move it with ``clock.move_to(...)``."""
    with time_machine.travel(T0, tick=False) as traveller:
        yield traveller


@pytest.fixture
def make_consumer():
    def _make(username="alice", balance="0.00"):
        user = User.objects.create_user(username=username, password="pass12345")
        user.groups.add(Group.objects.get_or_create(name=roles.CONSUMER)[0])
        Wallet.objects.create(user=user, balance=Decimal(balance))
        return user

    return _make


@pytest.fixture
def make_provider():
    def _make(username="dr_bob", rate="50.00"):
        user = User.objects.create_user(username=username, password="pass12345")
        user.groups.add(Group.objects.get_or_create(name=roles.PROVIDER)[0])
        ProviderProfile.objects.create(user=user, per_minute_rate=Decimal(rate))
        return user

    return _make


@pytest.fixture
def client_for():
    """Return an APIClient authenticated as the given user."""

    def _client(user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    return _client


@pytest.fixture
def webhook_client():
    client = APIClient()
    client.credentials(HTTP_X_WEBHOOK_SECRET=settings.RECHARGE_WEBHOOK_SECRET)
    return client


@pytest.fixture
def accepted_session(client_for):
    """Drive a session through create -> assign -> accept via the API."""

    def _make(consumer, provider):
        user_api = client_for(consumer)
        provider_api = client_for(provider)
        session_id = user_api.post("/api/sessions/").json()["id"]
        assert user_api.post(f"/api/sessions/{session_id}/assign/", {"provider_id": provider.id}).status_code == 200
        assert provider_api.post(f"/api/sessions/{session_id}/accept/").status_code == 200
        return session_id

    return _make


def balance_of(user) -> Decimal:
    return Wallet.objects.get(user=user).balance
