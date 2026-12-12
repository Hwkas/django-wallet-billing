"""Bill every in-progress session. Run it from cron (e.g. every minute).

Each session is billed in its own transaction, so one failure does not
block the rest, and running the command twice in a minute charges nothing extra.
"""

from django.core.management.base import BaseCommand

from config.exceptions import DomainError
from consultations import services
from consultations.models import ConsultationSession, SessionStatus


class Command(BaseCommand):
    help = "Charge all fully elapsed minutes for every in-progress session."

    def handle(self, *args, **options):
        ids = list(
            ConsultationSession.objects.filter(status=SessionStatus.IN_PROGRESS).values_list("id", flat=True)
        )
        charged = ended = 0
        for session_id in ids:
            try:
                _, result = services.bill_session(session_id)
            except DomainError:
                # Ended between listing and locking; nothing to bill.
                continue
            charged += result.minutes_charged
            ended += int(result.ended_by_system)
        self.stdout.write(
            f"Billed {len(ids)} session(s): {charged} minute(s) charged, {ended} ended for insufficient balance."
        )
