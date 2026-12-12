from decimal import Decimal

from django.conf import settings
from django.db import models
from django.db.models import Q


class SessionStatus(models.TextChoices):
    UNASSIGNED = "unassigned"
    ASSIGNED = "assigned"
    ACCEPTED_BY_PROVIDER = "accepted_by_provider"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class EndedBy(models.TextChoices):
    USER = "user"
    PROVIDER = "provider"
    SYSTEM = "system"


class EndReason(models.TextChoices):
    USER_ENDED = "user_ended"
    PROVIDER_ENDED = "provider_ended"
    INSUFFICIENT_BALANCE = "insufficient_balance"


class ConsultationSession(models.Model):
    """A paid 1:1 consultation. ``status`` only changes via consultations.services."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sessions_as_user"
    )
    provider = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="sessions_as_provider",
    )
    status = models.CharField(
        max_length=32, choices=SessionStatus.choices, default=SessionStatus.UNASSIGNED
    )

    # Fixed when the session starts; never changes afterwards.
    rate_locked = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)

    started_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)

    # Billing progress. ``billed_minutes`` is the high-water mark: minute N is
    # charged only when N > billed_minutes, so a minute can never be billed twice.
    billed_minutes = models.PositiveIntegerField(default=0)
    amount_billed = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))

    # Actual talk time, persisted when the session ends.
    duration_seconds = models.PositiveIntegerField(null=True, blank=True)

    ended_by = models.CharField(max_length=16, choices=EndedBy.choices, null=True, blank=True)
    end_reason = models.CharField(max_length=32, choices=EndReason.choices, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            # A user can have at most one in-progress session.
            models.UniqueConstraint(
                fields=["user"],
                condition=Q(status="in_progress"),
                name="one_in_progress_session_per_user",
            ),
        ]

    def __str__(self) -> str:
        return f"Session {self.pk} ({self.status})"
