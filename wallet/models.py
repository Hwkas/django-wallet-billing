import uuid
from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q


class Wallet(models.Model):
    """One prepaid wallet per USER account.

    ``balance`` is the source of truth for spendable money and is only ever
    changed by ``wallet.services`` while the row is locked. The CHECK
    constraint makes a negative balance impossible even if a bug slipped past
    the service-layer checks.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="wallet"
    )
    balance = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(balance__gte=0), name="wallet_balance_non_negative"
            ),
        ]

    def __str__(self) -> str:
        return f"Wallet({self.user_id}) = {self.balance}"


class Recharge(models.Model):
    """A mock top-up: created pending, settled once by the gateway callback."""

    class Status(models.TextChoices):
        PENDING = "pending"
        SUCCESS = "success"
        FAILED = "failed"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="recharges"
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    reference = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="recharge_amount_positive"),
        ]

    def __str__(self) -> str:
        return f"Recharge({self.reference}, {self.amount}, {self.status})"


class WalletTransaction(models.Model):
    """Append-only ledger. Every balance change writes exactly one row.

    Two unique constraints back up the idempotency rules at the database
    level:

    * a recharge can produce at most one credit;
    * a (session, minute) pair can produce at most one debit.
    """

    class Kind(models.TextChoices):
        CREDIT = "credit"
        DEBIT = "debit"

    wallet = models.ForeignKey(Wallet, on_delete=models.CASCADE, related_name="transactions")
    kind = models.CharField(max_length=8, choices=Kind.choices)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    balance_after = models.DecimalField(max_digits=12, decimal_places=2)
    recharge = models.ForeignKey(
        Recharge, null=True, blank=True, on_delete=models.PROTECT, related_name="transactions"
    )
    session = models.ForeignKey(
        "consultations.ConsultationSession",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="charges",
    )
    minute_number = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="wallet_tx_amount_positive"),
            models.UniqueConstraint(
                fields=["recharge"],
                condition=Q(recharge__isnull=False),
                name="one_credit_per_recharge",
            ),
            models.UniqueConstraint(
                fields=["session", "minute_number"],
                condition=Q(session__isnull=False),
                name="one_debit_per_session_minute",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} {self.amount} -> {self.balance_after}"
