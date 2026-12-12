from decimal import Decimal

from rest_framework import serializers

from wallet.models import Recharge, Wallet, WalletTransaction


class WalletSerializer(serializers.ModelSerializer):
    class Meta:
        model = Wallet
        fields = ["balance", "updated_at"]


class WalletTransactionSerializer(serializers.ModelSerializer):
    recharge_reference = serializers.UUIDField(source="recharge.reference", read_only=True, default=None)

    class Meta:
        model = WalletTransaction
        fields = [
            "id",
            "kind",
            "amount",
            "balance_after",
            "recharge_reference",
            "session",
            "minute_number",
            "created_at",
        ]


class RechargeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Recharge
        fields = ["id", "reference", "amount", "status", "created_at", "completed_at"]
        read_only_fields = fields


class RechargeCreateSerializer(serializers.Serializer):
    amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))


class RechargeCallbackSerializer(serializers.Serializer):
    reference = serializers.UUIDField()
    status = serializers.ChoiceField(choices=[Recharge.Status.SUCCESS, Recharge.Status.FAILED])
