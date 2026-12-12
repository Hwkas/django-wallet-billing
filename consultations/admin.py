from django.contrib import admin

from config.admin_utils import ReadOnlyAdmin
from consultations.models import ConsultationSession


@admin.register(ConsultationSession)
class ConsultationSessionAdmin(ReadOnlyAdmin):
    list_display = [
        "id",
        "user",
        "provider",
        "status",
        "rate_locked",
        "billed_minutes",
        "amount_billed",
        "duration_seconds",
        "ended_by",
        "end_reason",
        "created_at",
    ]
    list_filter = ["status", "ended_by", "end_reason"]
    search_fields = ["user__username", "provider__username"]
