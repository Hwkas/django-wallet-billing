"""Session state machine and per-minute billing.

Every state change goes through ``perform`` and the transition table below.
Billing goes through ``_bill_locked``, which manual ending, the bill endpoint
and the ``bill_active_sessions`` command all share.

Concurrency: each operation runs in one DB transaction and locks the session
row first, then the wallet row (always in that order, so no deadlocks).
Concurrent calls on the same session queue up behind each other.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts import roles
from config.exceptions import (
    ActiveSessionExists,
    InsufficientBalance,
    InvalidTransition,
    NotAllowed,
    NotFound,
    ValidationFailed,
)
from consultations.models import ConsultationSession, EndedBy, EndReason, SessionStatus
from wallet import services as wallet_services

S = SessionStatus


@dataclass(frozen=True)
class Transition:
    sources: frozenset[str]
    target: str
    # Which role may trigger it. Ownership is checked too: a consumer must be
    # the session's user, a provider must be the session's provider.
    actors: frozenset[str]


TRANSITIONS: dict[str, Transition] = {
    "assign": Transition(frozenset({S.UNASSIGNED}), S.ASSIGNED, frozenset({roles.CONSUMER})),
    "reject": Transition(frozenset({S.ASSIGNED}), S.UNASSIGNED, frozenset({roles.PROVIDER})),
    "accept": Transition(frozenset({S.ASSIGNED}), S.ACCEPTED_BY_PROVIDER, frozenset({roles.PROVIDER})),
    "start": Transition(frozenset({S.ACCEPTED_BY_PROVIDER}), S.IN_PROGRESS, frozenset({roles.CONSUMER})),
    "end": Transition(frozenset({S.IN_PROGRESS}), S.COMPLETED, frozenset({roles.CONSUMER, roles.PROVIDER})),
    "cancel": Transition(
        frozenset({S.UNASSIGNED, S.ASSIGNED, S.ACCEPTED_BY_PROVIDER}),
        S.CANCELLED,
        frozenset({roles.CONSUMER}),
    ),
}
# The system's own transition (in_progress -> completed on insufficient
# balance) has no API action; only ``_bill_locked`` performs it.


@dataclass
class BillingResult:
    minutes_charged: int
    amount_charged: object  # Decimal
    ended_by_system: bool


# --- Public API ------------------------------------------------------------


def create_session(user) -> ConsultationSession:
    if not user.is_consumer:
        raise NotAllowed("Only USER accounts can create sessions.")
    return ConsultationSession.objects.create(user=user)


@transaction.atomic
def perform(session_id: int, action: str, actor, *, provider_id: int | None = None) -> ConsultationSession:
    """Apply ``action`` to the session on behalf of ``actor``.

    Raises NotAllowed (403) if the actor may not act on this session, and
    InvalidTransition (400) if the action is not valid from the current state.
    """
    if action not in TRANSITIONS:
        raise InvalidTransition(f"Unknown action '{action}'.")
    transition = TRANSITIONS[action]

    session = _lock_session(session_id)
    actor_role = _authorize(session, actor, transition)

    if session.status not in transition.sources:
        allowed = ", ".join(sorted(transition.sources))
        raise InvalidTransition(
            f"Cannot '{action}' a session that is '{session.status}'. "
            f"Allowed from: {allowed}."
        )

    handler = _HANDLERS[action]
    handler(session, actor=actor, actor_role=actor_role, provider_id=provider_id)
    return session


@transaction.atomic
def bill_session(session_id: int, actor=None, *, now: datetime | None = None) -> tuple[ConsultationSession, BillingResult]:
    """Charge every fully elapsed, not-yet-billed minute of a session.

    ``actor`` is None for system callers (the management command). Calling
    this repeatedly within the same minute charges nothing extra.
    """
    session = _lock_session(session_id)
    if actor is not None:
        _authorize(session, actor, TRANSITIONS["end"])  # same people who can end it
    if session.status != S.IN_PROGRESS:
        raise InvalidTransition(
            f"Only in-progress sessions can be billed; this one is '{session.status}'."
        )
    wallet = wallet_services.lock_wallet(session.user_id)
    result = _bill_locked(session, wallet, now or timezone.now())
    return session, result


def billable_minutes(session: ConsultationSession, now: datetime) -> int:
    """Whole minutes elapsed since the session started (partial minutes are free)."""
    elapsed = (now - session.started_at).total_seconds()
    return max(0, int(elapsed // 60))


# --- Transition handlers -------------------------------------------------------


def _assign(session, *, provider_id, **_):
    if provider_id is None:
        raise ValidationFailed("provider_id is required.")
    from accounts.models import User

    try:
        provider = User.objects.select_related("provider_profile").get(pk=provider_id)
    except User.DoesNotExist:
        raise NotFound("Provider not found.")
    if not provider.is_provider or not hasattr(provider, "provider_profile"):
        raise ValidationFailed("That account is not a provider.")
    session.provider = provider
    session.status = S.ASSIGNED
    session.save(update_fields=["provider", "status", "updated_at"])


def _reject(session, **_):
    session.provider = None
    session.status = S.UNASSIGNED
    session.save(update_fields=["provider", "status", "updated_at"])


def _accept(session, **_):
    session.status = S.ACCEPTED_BY_PROVIDER
    session.save(update_fields=["status", "updated_at"])


def _start(session, **_):
    if ConsultationSession.objects.filter(user_id=session.user_id, status=S.IN_PROGRESS).exists():
        raise ActiveSessionExists("You already have a session in progress.")

    rate = session.provider.provider_profile.per_minute_rate
    required = rate * settings.MIN_START_MINUTES
    wallet = wallet_services.lock_wallet(session.user_id)
    if wallet.balance < required:
        raise InsufficientBalance(
            f"Starting needs at least {required} ({settings.MIN_START_MINUTES} minutes "
            f"at {rate}/min); wallet balance is {wallet.balance}."
        )

    session.rate_locked = rate
    session.started_at = timezone.now()
    session.status = S.IN_PROGRESS
    try:
        # Savepoint so a lost race on the unique constraint becomes a clean 400.
        with transaction.atomic():
            session.save(update_fields=["rate_locked", "started_at", "status", "updated_at"])
    except IntegrityError:
        raise ActiveSessionExists("You already have a session in progress.")


def _end(session, *, actor_role, **_):
    now = timezone.now()
    wallet = wallet_services.lock_wallet(session.user_id)
    # Settle every finished minute first. If the money ran out, billing has
    # already ended the session as the system, and that outcome stands.
    result = _bill_locked(session, wallet, now)
    if result.ended_by_system:
        return

    if actor_role == roles.PROVIDER:
        ended_by, reason = EndedBy.PROVIDER, EndReason.PROVIDER_ENDED
    else:
        ended_by, reason = EndedBy.USER, EndReason.USER_ENDED
    _complete(session, ended_at=now, ended_by=ended_by, reason=reason)


def _cancel(session, **_):
    session.status = S.CANCELLED
    session.save(update_fields=["status", "updated_at"])


_HANDLERS = {
    "assign": _assign,
    "reject": _reject,
    "accept": _accept,
    "start": _start,
    "end": _end,
    "cancel": _cancel,
}


# --- Billing core ----------------------------------------------------------------


def _bill_locked(session: ConsultationSession, wallet, now: datetime) -> BillingResult:
    """Bill minutes up to ``now``. Caller holds locks on session and wallet.

    Minutes are postpaid: minute N is charged once it has fully elapsed. After
    charging, if the wallet cannot cover the next minute, the system ends the
    session. ``ended_at`` is then the end of the last paid minute, so the
    stored talk time equals the time actually paid for.
    """
    rate = session.rate_locked
    due_through = billable_minutes(session, now)
    charged = 0

    for minute in range(session.billed_minutes + 1, due_through + 1):
        if wallet.balance < rate:
            break
        wallet_services.debit(wallet, rate, session=session, minute_number=minute)
        session.billed_minutes = minute
        session.amount_billed += rate
        charged += 1

    if charged:
        session.save(update_fields=["billed_minutes", "amount_billed", "updated_at"])

    ended = False
    if wallet.balance < rate:
        paid_until = session.started_at + timedelta(minutes=session.billed_minutes)
        _complete(
            session,
            ended_at=min(paid_until, now),
            ended_by=EndedBy.SYSTEM,
            reason=EndReason.INSUFFICIENT_BALANCE,
        )
        ended = True

    return BillingResult(minutes_charged=charged, amount_charged=rate * charged, ended_by_system=ended)


def _complete(session, *, ended_at, ended_by, reason) -> None:
    session.status = S.COMPLETED
    session.ended_at = ended_at
    session.duration_seconds = int((ended_at - session.started_at).total_seconds())
    session.ended_by = ended_by
    session.end_reason = reason
    session.save(
        update_fields=[
            "status",
            "ended_at",
            "duration_seconds",
            "ended_by",
            "end_reason",
            "updated_at",
        ]
    )


# --- Helpers ---------------------------------------------------------------------


def _lock_session(session_id: int) -> ConsultationSession:
    try:
        return (
            # of=("self",): lock only the session row. Postgres refuses FOR UPDATE
            # on the nullable side of the outer join to the provider.
            ConsultationSession.objects.select_for_update(of=("self",))
            .select_related("provider__provider_profile")
            .get(pk=session_id)
        )
    except ConsultationSession.DoesNotExist:
        raise NotFound("Session not found.")


def _authorize(session: ConsultationSession, actor, transition: Transition) -> str:
    """Return the role the actor is acting in, or raise NotAllowed."""
    if roles.CONSUMER in transition.actors and actor.is_consumer and session.user_id == actor.pk:
        return roles.CONSUMER
    if roles.PROVIDER in transition.actors and actor.is_provider and session.provider_id == actor.pk:
        return roles.PROVIDER
    raise NotAllowed("You are not allowed to perform this action on this session.")
