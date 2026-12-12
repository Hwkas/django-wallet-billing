"""Domain errors and the DRF exception handler that turns them into responses.

Services raise these errors without knowing about HTTP; the handler below maps
each one to a status code and a consistent JSON body:

    {"error": {"code": "invalid_transition", "message": "..."}}
"""

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler


class DomainError(Exception):
    """A business rule was violated. Maps to HTTP 400 unless overridden."""

    status_code = status.HTTP_400_BAD_REQUEST
    code = "domain_error"

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code


class InvalidTransition(DomainError):
    code = "invalid_transition"


class InsufficientBalance(DomainError):
    code = "insufficient_balance"


class ActiveSessionExists(DomainError):
    code = "active_session_exists"


class ValidationFailed(DomainError):
    code = "validation_failed"


class NotAllowed(DomainError):
    """The caller is authenticated but may not act on this object."""

    status_code = status.HTTP_403_FORBIDDEN
    code = "not_allowed"


class NotFound(DomainError):
    status_code = status.HTTP_404_NOT_FOUND
    code = "not_found"


def exception_handler(exc, context):
    if isinstance(exc, DomainError):
        return Response(
            {"error": {"code": exc.code, "message": exc.message}},
            status=exc.status_code,
        )
    return drf_exception_handler(exc, context)
