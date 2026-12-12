from decimal import Decimal

from django.contrib.auth.models import AbstractUser
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from accounts import roles


class User(AbstractUser):
    """Custom user. Roles are expressed via the USER / PROVIDER Groups.

    Each account belongs to exactly one of the two groups; registration
    enforces this.
    """

    def has_role(self, role: str) -> bool:
        # Cache per instance: one query per request instead of one per check.
        cache = self.__dict__.setdefault("_role_cache", {})
        if role not in cache:
            cache[role] = self.groups.filter(name=role).exists()
        return cache[role]

    @property
    def is_consumer(self) -> bool:
        return self.has_role(roles.CONSUMER)

    @property
    def is_provider(self) -> bool:
        return self.has_role(roles.PROVIDER)

    @property
    def role(self) -> str | None:
        if self.is_consumer:
            return roles.CONSUMER
        if self.is_provider:
            return roles.PROVIDER
        return None


class ProviderProfile(models.Model):
    """Provider-only data. The rate is copied onto a session when it starts."""

    user = models.OneToOneField(
        User, on_delete=models.CASCADE, related_name="provider_profile"
    )
    per_minute_rate = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(per_minute_rate__gt=0),
                name="provider_rate_positive",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user.username} @ {self.per_minute_rate}/min"
