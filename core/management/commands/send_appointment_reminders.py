from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core.services import send_upcoming_appointment_reminders


class Command(BaseCommand):
    help = "Create reminder notifications for appointments in the upcoming time window."

    def add_arguments(self, parser):
        parser.add_argument("--hours", type=int, default=24)

    def handle(self, *args, **options):
        hours = options["hours"]
        if hours < 1:
            raise CommandError("--hours must be at least one.")
        start = timezone.now()
        notified = send_upcoming_appointment_reminders(
            start,
            start + timedelta(hours=hours),
        )
        self.stdout.write(self.style.SUCCESS(f"Created {notified} reminder notifications."))
