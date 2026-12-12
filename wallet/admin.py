from django.contrib import admin

from config.admin_utils import ReadOnlyAdmin
from wallet.models import Recharge, Wallet, WalletTransaction


@admin.register(Wallet)
class WalletAdmin(ReadOnlyAdmin):
    list_display = ["user", "balance", "updated_at"]
    search_fields = ["user__username"]


@admin.register(WalletTransaction)
class WalletTransactionAdmin(ReadOnlyAdmin):
    list_display = ["id", "wallet", "kind", "amount", "balance_after", "recharge", "session", "minute_number", "created_at"]
    list_filter = ["kind"]
    search_fields = ["wallet__user__username"]


@admin.register(Recharge)
class RechargeAdmin(ReadOnlyAdmin):
    list_display = ["reference", "user", "amount", "status", "created_at", "completed_at"]
    list_filter = ["status"]
    search_fields = ["reference", "user__username"]
