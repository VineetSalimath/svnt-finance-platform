from datetime import date
from django.core.management.base import BaseCommand, CommandError
from modules.pending_billing.notifications import KINDS, LABELS
from modules.pending_billing.notifications import enqueue
from modules.pending_billing.mail import queue_digests, deliver_pending, preview
from modules.pending_billing.models import ReminderPolicy


class Command(BaseCommand):
    help = 'Preview or queue internal billing reminders. Outlook sending additionally requires --deliver and live mail configuration.'

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group()
        group.add_argument('--deliver', action='store_true', help='Submit separate Outlook emails when policy, time and server settings allow.')
        group.add_argument('--preview', action='store_true', help='Show email counts only; do not queue or send anything.')
        parser.add_argument('--date', type=date.fromisoformat, help='Preview only: YYYY-MM-DD. Cannot be used to queue or send.')

    def handle(self, *args, **options):
        if options.get('date') and not options['preview']:
            raise CommandError('--date requires --preview; delivery always uses today.')
        if options['preview']:
            policy = ReminderPolicy.objects.filter(pk=1).first() or ReminderPolicy(pk=1)
            groups, missing = preview(policy, options.get('date'))
            for kind in KINDS:
                matching = [g for g in groups if g['kind'] == kind]
                self.stdout.write(f'{LABELS[kind]}: {len(matching)} emails; {sum(len(g["scopes"]) for g in matching)} records.')
            self.stdout.write(f'{missing} records without owners. Preview only; nothing queued or sent.')
            return
        count = enqueue()
        emails = queue_digests()
        attempted = deliver_pending() if options['deliver'] else 0
        self.stdout.write(f'{count} internal notices and {emails} separate emails queued. {attempted} email attempts processed.' +
                          ('' if options['deliver'] else ' No external delivery attempted.'))
