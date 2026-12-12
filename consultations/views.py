from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from consultations import services
from consultations.models import ConsultationSession
from consultations.serializers import AssignSerializer, ConsultationSessionSerializer


def _visible_sessions(user):
    return ConsultationSession.objects.filter(Q(user=user) | Q(provider=user)).select_related(
        "user", "provider"
    )


class SessionListCreateView(APIView):
    def get(self, request):
        sessions = _visible_sessions(request.user)[:200]
        return Response(ConsultationSessionSerializer(sessions, many=True).data)

    def post(self, request):
        session = services.create_session(request.user)
        return Response(ConsultationSessionSerializer(session).data, status=status.HTTP_201_CREATED)


class SessionDetailView(APIView):
    def get(self, request, pk):
        session = get_object_or_404(_visible_sessions(request.user), pk=pk)
        return Response(ConsultationSessionSerializer(session).data)


class SessionActionView(APIView):
    """POST /api/sessions/<id>/<action>/ for every state-machine action."""

    action = None  # set via as_view(action=...)

    def post(self, request, pk):
        provider_id = None
        if self.action == "assign":
            serializer = AssignSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            provider_id = serializer.validated_data["provider_id"]
        session = services.perform(pk, self.action, request.user, provider_id=provider_id)
        return Response(ConsultationSessionSerializer(session).data)


class SessionBillView(APIView):
    """Bill all fully elapsed minutes. Safe to call as often as you like."""

    def post(self, request, pk):
        session, result = services.bill_session(pk, request.user)
        return Response(
            {
                "minutes_charged": result.minutes_charged,
                "amount_charged": f"{result.amount_charged:.2f}",
                "ended_by_system": result.ended_by_system,
                "session": ConsultationSessionSerializer(session).data,
            }
        )
