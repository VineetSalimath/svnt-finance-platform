from datetime import time
from django.core.management.base import BaseCommand
from django.db import transaction
from modules.pending_billing.models import ReminderPolicy
from modules.pending_billing.services import audit


class Command(BaseCommand):
    help = 'Enable the approved Friday / due-date / five-day local email schedule. Does not queue or send email.'

    def handle(self, *args, **options):
        with transaction.atomic():
            ReminderPolicy.objects.update_or_create(pk=1, defaults={
                'enabled': True, 'email_enabled': True, 'send_after': time(9, 30),
                'summary_weekday': 4, 'overdue_interval_days': 5})
            audit(None, None, 'reminder_schedule_configured', {
                'source': 'local_setup', 'summary_weekday': 4, 'overdue_interval_days': 5,
                'send_after': '09:30', 'timezone': 'Asia/Kolkata'})
        self.stdout.write('Rules enabled: Friday summary, due-date reminders, overdue every 5 calendar days. No email queued or sent.')
