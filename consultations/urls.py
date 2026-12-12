from django.urls import path

from consultations.services import TRANSITIONS
from consultations.views import SessionActionView, SessionBillView, SessionDetailView, SessionListCreateView

urlpatterns = [
    path("", SessionListCreateView.as_view(), name="sessions"),
    path("<int:pk>/", SessionDetailView.as_view(), name="session-detail"),
    path("<int:pk>/bill/", SessionBillView.as_view(), name="session-bill"),
] + [
    path(f"<int:pk>/{action}/", SessionActionView.as_view(action=action), name=f"session-{action}")
    for action in TRANSITIONS
]
