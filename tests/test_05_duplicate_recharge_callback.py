"""Required scenario 5: the same success callback twice credits once."""

from decimal import Decimal

import pytest
from django.db import IntegrityError, transaction

from tests.conftest import balance_of
from wallet.models import Recharge, WalletTransaction
from wallet.services import credit, lock_wallet

CALLBACK = "/api/wallet/recharges/callback/"


def _start_recharge(client, amount="500.00"):
    response = client.post("/api/wallet/recharges/", {"amount": amount})
    assert response.status_code == 201
    return response.json()["reference"]


def test_duplicate_success_callback_credits_only_once(make_consumer, client_for, webhook_client):
    consumer = make_consumer()
    reference = _start_recharge(client_for(consumer))

    first = webhook_client.post(CALLBACK, {"reference": reference, "status": "success"})
    second = webhook_client.post(CALLBACK, {"reference": reference, "status": "success"})

    assert first.status_code == 200 and first.json()["applied"] is True
    assert second.status_code == 200 and second.json()["applied"] is False
    assert balance_of(consumer) == Decimal("500.00")
    assert WalletTransaction.objects.filter(recharge__reference=reference).count() == 1


def test_failed_recharge_never_credits_even_if_success_arrives_later(make_consumer, client_for, webhook_client):
    consumer = make_consumer()
    reference = _start_recharge(client_for(consumer))

    webhook_client.post(CALLBACK, {"reference": reference, "status": "failed"})
    late = webhook_client.post(CALLBACK, {"reference": reference, "status": "success"})

    assert late.json()["applied"] is False
    assert late.json()["recharge"]["status"] == "failed"
    assert balance_of(consumer) == Decimal("0.00")


def test_callback_requires_the_webhook_secret(make_consumer, client_for):
    from rest_framework.test import APIClient

    consumer = make_consumer()
    reference = _start_recharge(client_for(consumer))
    forged = APIClient()
    forged.credentials(HTTP_X_WEBHOOK_SECRET="wrong")

    response = forged.post(CALLBACK, {"reference": reference, "status": "success"})

    assert response.status_code == 403
    assert Recharge.objects.get(reference=reference).status == "pending"
    assert balance_of(consumer) == Decimal("0.00")


def test_unknown_reference_returns_404(webhook_client):
    response = webhook_client.post(
        CALLBACK, {"reference": "00000000-0000-0000-0000-000000000000", "status": "success"}
    )
    assert response.status_code == 404


def test_database_refuses_a_second_credit_for_the_same_recharge(make_consumer):
    """Backstop: even bypassing the service's status check, the unique
    constraint stops a recharge from being credited twice."""
    consumer = make_consumer()
    recharge = Recharge.objects.create(user=consumer, amount=Decimal("100.00"))
    credit(lock_wallet(consumer.id), recharge.amount, recharge=recharge)

    with pytest.raises(IntegrityError), transaction.atomic():
        credit(lock_wallet(consumer.id), recharge.amount, recharge=recharge)


def test_providers_cannot_recharge(make_provider, client_for):
    response = client_for(make_provider()).post("/api/wallet/recharges/", {"amount": "10.00"})
    assert response.status_code == 403
