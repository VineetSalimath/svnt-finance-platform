import secrets
import uuid
from pathlib import Path
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from svnt.modules import can_access, get_module


class Command(BaseCommand):
    help = 'Run local files through the same audit/duplicate pipeline; no timed scheduler.'

    def add_arguments(self, parser):
        parser.add_argument('--bank', required=True)
        parser.add_argument('--receivables', required=True)
        parser.add_argument('--user', required=True)
        parser.add_argument('--rerun', action='store_true')
        parser.add_argument('--bank-account', default='', help='Configured account suffix; required when the file has no account header.')

    def handle(self, *args, **options):
        try:
            user = get_user_model().objects.get(username=options['user'], is_active=True)
        except get_user_model().DoesNotExist as exc:
            raise CommandError('Choose an existing active SVNT account.') from exc
        if not can_access(user, get_module('reconciliation')):
            raise CommandError('The selected user needs Bank reconciliation access.')
        paths = [Path(options['bank']), Path(options['receivables'])]
        if any(not p.is_file() or p.stat().st_size > 10485760 for p in paths):
            raise CommandError('Both input files must exist and be at most 10 MB.')
        # A local management command is administrator-authorized, like createsuperuser.
        client = Client(HTTP_HOST=settings.ALLOWED_HOSTS[0])
        client.force_login(user)
        files = [SimpleUploadedFile(p.name, p.read_bytes()) for p in paths]
        response = client.post(reverse('reconciliation:home'), {'bank_file': files[0], 'receivables_file': files[1], 'allow_rerun': options['rerun'],
                                    'bank_account': options['bank_account']}, secure=not settings.LOCAL)
        client.logout()
        if response.status_code != 302:
            raise CommandError('Run not started. Possible repeat files or invalid input; inspect the web upload screen.')
        self.stdout.write(f'Run review: {response.url}')
