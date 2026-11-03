from django.core.management.base import BaseCommand
from modules.pending_billing.notifications import enqueue


class Command(BaseCommand):
    help = 'Queue internal Pending Billing reminders only. Never sends email or WhatsApp.'

    def handle(self, *args, **options):
        self.stdout.write(f'{enqueue()} internal reminders queued. No external delivery attempted.')
