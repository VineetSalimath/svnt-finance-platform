from django.core.management.base import BaseCommand
from modules.receivables.notifications import enqueue, deliver_pending


class Command(BaseCommand):
    help = 'Run server-side internal reminder checks. Delivery additionally requires --deliver and enabled configuration.'

    def add_arguments(self, parser):
        parser.add_argument('--deliver',action='store_true')

    def handle(self,*args,**options):
        count=enqueue()
        sent=deliver_pending() if options['deliver'] else 0
        self.stdout.write(f'Queued {count} notifications; processed {sent} email attempts. See tracker delivery history for results.')
