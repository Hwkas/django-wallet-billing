from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsConsumer
from wallet import services
from wallet.models import Recharge, Wallet, WalletTransaction
from wallet.serializers import (
    RechargeCallbackSerializer,
    RechargeCreateSerializer,
    RechargeSerializer,
    WalletSerializer,
    WalletTransactionSerializer,
)


class WalletView(APIView):
    """GET the caller's balance."""

    permission_classes = [IsConsumer]

    def get(self, request):
        # Query fresh rather than trusting a cached ``user.wallet``.
        return Response(WalletSerializer(Wallet.objects.get(user=request.user)).data)


class WalletTransactionListView(APIView):
    permission_classes = [IsConsumer]

    def get(self, request):
        txs = WalletTransaction.objects.filter(wallet__user=request.user).select_related("recharge")[:200]
        return Response(WalletTransactionSerializer(txs, many=True).data)


class RechargeListCreateView(APIView):
    """POST starts a pending mock recharge; GET lists the caller's recharges."""

    permission_classes = [IsConsumer]

    def get(self, request):
        recharges = Recharge.objects.filter(user=request.user)[:200]
        return Response(RechargeSerializer(recharges, many=True).data)

    def post(self, request):
        serializer = RechargeCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        recharge = services.create_recharge(request.user, serializer.validated_data["amount"])
        return Response(RechargeSerializer(recharge).data, status=status.HTTP_201_CREATED)


class RechargeCallbackView(APIView):
    """Mock payment-gateway webhook.

    Not JWT-authenticated (the gateway is not a user); instead it must send
    the shared secret in ``X-Webhook-Secret``. Safe to call repeatedly.
    """

    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        services.verify_webhook_secret(request.headers.get("X-Webhook-Secret"))
        serializer = RechargeCallbackSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        recharge, applied = services.process_recharge_callback(
            serializer.validated_data["reference"],
            serializer.validated_data["status"],
        )
        return Response({"recharge": RechargeSerializer(recharge).data, "applied": applied})
