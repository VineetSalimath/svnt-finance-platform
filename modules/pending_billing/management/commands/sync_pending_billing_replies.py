from django.core.management.base import BaseCommand,CommandError
from django.core.exceptions import ValidationError
from modules.pending_billing.replies import sync


class Command(BaseCommand):
    help='Read billing mailbox replies only when reply sync is explicitly enabled and all-mail pause is absent.'
    def handle(self,*args,**kwargs):
        try:self.stdout.write(str(sync()))
        except ValidationError as exc:raise CommandError('; '.join(exc.messages))
