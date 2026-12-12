from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from accounts.models import ProviderProfile, User


class ProviderProfileInline(admin.StackedInline):
    model = ProviderProfile
    can_delete = False
    extra = 0


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ["username", "role_display", "is_staff", "date_joined"]
    list_filter = ["groups", "is_staff", "is_superuser"]
    inlines = [ProviderProfileInline]

    @admin.display(description="Role")
    def role_display(self, obj):
        return obj.role or "-"


@admin.register(ProviderProfile)
class ProviderProfileAdmin(admin.ModelAdmin):
    list_display = ["user", "per_minute_rate"]
    search_fields = ["user__username"]
