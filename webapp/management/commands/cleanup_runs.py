from django.core.management.base import BaseCommand
from webapp.storage import cleanup

class Command(BaseCommand):
    help = 'Remove expired report/source files and old audit entries; no reconciliation is started.'

    def handle(self, *args, **options):
        cleanup()
        self.stdout.write('Expired storage cleaned.')
