from django.core.management.base import BaseCommand
from modules.pending_billing.notifications import enqueue
from modules.pending_billing.mail import queue_digests, deliver_pending, preview
from modules.pending_billing.models import ReminderPolicy


class Command(BaseCommand):
    help = 'Preview or queue internal billing reminders. Outlook sending additionally requires --deliver and live mail configuration.'

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group()
        group.add_argument('--deliver', action='store_true', help='Submit pending Outlook summaries when policy, time and server settings allow.')
        group.add_argument('--preview', action='store_true', help='Show summary counts only; do not queue or send anything.')

    def handle(self, *args, **options):
        if options['preview']:
            policy = ReminderPolicy.objects.filter(pk=1).first() or ReminderPolicy(pk=1)
            groups, missing = preview(policy)
            self.stdout.write(f'{len(groups)} owner summaries; {sum(len(g["scopes"]) for g in groups)} records; {missing} records without owners. Preview only; nothing queued or sent.')
            return
        count = enqueue()
        emails = queue_digests()
        attempted = deliver_pending() if options['deliver'] else 0
        self.stdout.write(f'{count} internal reminders and {emails} email summaries queued. {attempted} email attempts processed.' +
                          ('' if options['deliver'] else ' No external delivery attempted.'))
