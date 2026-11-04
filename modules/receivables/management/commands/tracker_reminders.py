from django.core.management.base import BaseCommand
from modules.receivables.notifications import enqueue, deliver_pending


class Command(BaseCommand):
    help = 'Run server-side internal reminder checks. Delivery additionally requires --deliver and enabled configuration.'

    def add_arguments(self, parser):
        parser.add_argument('--deliver',action='store_true')
        parser.add_argument('--prepare-drafts',action='store_true',help='Prepare local customer draft previews only; never save to Outlook or send.')

    def handle(self,*args,**options):
        count=enqueue()
        sent=deliver_pending() if options['deliver'] else 0
        if options['prepare_drafts']:
            from modules.receivables.customer_mail import prepare_drafts
            drafts,blocked=prepare_drafts()
            self.stdout.write(f'Prepared {drafts} local customer drafts; {blocked} records need review. No Outlook write or customer sending.')
        self.stdout.write(f'Queued {count} notifications; processed {sent} email attempts. See tracker delivery history for results.')
