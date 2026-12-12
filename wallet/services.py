"""Wallet operations. The only code allowed to change ``Wallet.balance``.

Rules:
* ``credit`` / ``debit`` expect the caller to hold a row lock on the wallet
  (``lock_wallet``) inside ``transaction.atomic``.
* The balance never goes negative: ``debit`` refuses, and the DB CHECK
  constraint is the backstop.
"""

import hmac
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from config.exceptions import (
    InsufficientBalance,
    NotAllowed,
    NotFound,
    ValidationFailed,
)
from wallet.models import Recharge, Wallet, WalletTransaction


def lock_wallet(user_id: int) -> Wallet:
    """Return the user's wallet with a row lock. Call inside an atomic block."""
    try:
        return Wallet.objects.select_for_update().get(user_id=user_id)
    except Wallet.DoesNotExist:
        raise NotFound("This account has no wallet.")


def credit(wallet: Wallet, amount: Decimal, *, recharge: Recharge | None = None) -> WalletTransaction:
    if amount <= 0:
        raise ValidationFailed("Credit amount must be positive.")
    wallet.balance += amount
    wallet.save(update_fields=["balance", "updated_at"])
    return WalletTransaction.objects.create(
        wallet=wallet,
        kind=WalletTransaction.Kind.CREDIT,
        amount=amount,
        balance_after=wallet.balance,
        recharge=recharge,
    )


def debit(wallet: Wallet, amount: Decimal, *, session=None, minute_number: int | None = None) -> WalletTransaction:
    if amount <= 0:
        raise ValidationFailed("Debit amount must be positive.")
    if wallet.balance < amount:
        raise InsufficientBalance(
            f"Wallet balance {wallet.balance} cannot cover a charge of {amount}."
        )
    wallet.balance -= amount
    wallet.save(update_fields=["balance", "updated_at"])
    return WalletTransaction.objects.create(
        wallet=wallet,
        kind=WalletTransaction.Kind.DEBIT,
        amount=amount,
        balance_after=wallet.balance,
        session=session,
        minute_number=minute_number,
    )


# --- Mock recharge ---------------------------------------------------------


def create_recharge(user, amount: Decimal) -> Recharge:
    if not hasattr(user, "wallet"):
        raise NotAllowed("Only accounts with a wallet can recharge.")
    if amount <= 0:
        raise ValidationFailed("Recharge amount must be positive.")
    if amount > settings.MAX_RECHARGE_AMOUNT:
        raise ValidationFailed(f"Recharge amount cannot exceed {settings.MAX_RECHARGE_AMOUNT}.")
    return Recharge.objects.create(user=user, amount=amount)


def verify_webhook_secret(provided: str | None) -> None:
    expected = settings.RECHARGE_WEBHOOK_SECRET
    if not provided or not hmac.compare_digest(provided, expected):
        raise NotAllowed("Invalid webhook secret.")


@transaction.atomic
def process_recharge_callback(reference, new_status: str) -> tuple[Recharge, bool]:
    """Settle a recharge from the (mock) gateway callback.

    Idempotent: the recharge row is locked, and only a ``pending`` recharge
    can change. Any repeat delivery finds it already settled and is a no-op.

    Returns ``(recharge, applied)`` where ``applied`` is False for a repeat.
    """
    if new_status not in (Recharge.Status.SUCCESS, Recharge.Status.FAILED):
        raise ValidationFailed("Callback status must be 'success' or 'failed'.")

    try:
        recharge = Recharge.objects.select_for_update().get(reference=reference)
    except (Recharge.DoesNotExist, ValueError):
        raise NotFound("Unknown recharge reference.")

    if recharge.status != Recharge.Status.PENDING:
        return recharge, False

    recharge.status = new_status
    recharge.completed_at = timezone.now()
    recharge.save(update_fields=["status", "completed_at"])

    if new_status == Recharge.Status.SUCCESS:
        credit(lock_wallet(recharge.user_id), recharge.amount, recharge=recharge)

    return recharge, True
