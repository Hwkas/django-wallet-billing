from rest_framework import serializers

from consultations.models import ConsultationSession


class ConsultationSessionSerializer(serializers.ModelSerializer):
    user = serializers.CharField(source="user.username", read_only=True)
    provider = serializers.CharField(source="provider.username", read_only=True, default=None)
    provider_id = serializers.IntegerField(read_only=True)

    class Meta:
        model = ConsultationSession
        fields = [
            "id",
            "user",
            "provider",
            "provider_id",
            "status",
            "rate_locked",
            "started_at",
            "ended_at",
            "billed_minutes",
            "amount_billed",
            "duration_seconds",
            "ended_by",
            "end_reason",
            "created_at",
        ]
        read_only_fields = fields


class AssignSerializer(serializers.Serializer):
    provider_id = serializers.IntegerField()
