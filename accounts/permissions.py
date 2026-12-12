from rest_framework.permissions import BasePermission


class IsConsumer(BasePermission):
    """Caller belongs to the USER group."""

    message = "Only accounts with the USER role can do this."

    def has_permission(self, request, view) -> bool:
        return bool(request.user and request.user.is_authenticated and request.user.is_consumer)


class IsProvider(BasePermission):
    """Caller belongs to the PROVIDER group."""

    message = "Only accounts with the PROVIDER role can do this."

    def has_permission(self, request, view) -> bool:
        return bool(request.user and request.user.is_authenticated and request.user.is_provider)
