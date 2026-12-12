from django.contrib import admin


class ReadOnlyAdmin(admin.ModelAdmin):
    """View-only admin.

    Money and session state must change only through the service layer
    (ledger, locks, state machine), so the admin can inspect but not edit.
    """

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
