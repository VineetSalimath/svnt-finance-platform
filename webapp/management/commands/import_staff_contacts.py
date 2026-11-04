"""Apply reviewed Outlook identities; never sends mail or provisions sign-in."""
import json
from pathlib import Path
from uuid import UUID
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from webapp.models import StaffAlias, StaffContact, InternalTeam
from modules.pending_billing.assignments import normalize_name, initialize_assignment
from modules.pending_billing.models import Scope
from modules.pending_billing.services import audit
from svnt.outlook_mail import mail_paused


class Command(BaseCommand):
    help = 'Import a reviewed staff identity manifest and map unassigned billing records. Requires paused mail.'

    def add_arguments(self, parser):
        parser.add_argument('--manifest', required=True)
        parser.add_argument('--actor', required=True)

    @transaction.atomic
    def handle(self, *args, **options):
        if not mail_paused(): raise CommandError('Pause all mail before applying staff mappings.')
        actor = get_user_model().objects.get(username=options['actor'], is_active=True, is_superuser=True)
        data = json.loads(Path(options['manifest']).read_text(encoding='utf-8'))
        if not isinstance(data, dict) or set(data) != {'staff', 'teams'}: raise CommandError('Invalid manifest.')
        created_count = 0
        for record in data['staff']:
            email = record['email'].strip().lower()
            validate_email(email)
            if email.rsplit('@', 1)[1] != 'svntech.com': raise CommandError('Use confirmed SVNTech work addresses.')
            directory_id = UUID(record['directory_object_id'])
            matches = list(get_user_model().objects.filter(email__iexact=email))
            if len(matches) > 1: raise CommandError('Ambiguous existing email: '+email)
            if matches:
                user = matches[0]
                if not user.is_active: raise CommandError('Existing staff member is inactive: '+email)
            else:
                username = email.split('@', 1)[0]
                if get_user_model().objects.filter(username=username).exists(): raise CommandError('Username conflict: '+username)
                first, _, last = record['name'].partition(' ')
                user = get_user_model().objects.create_user(username=username, email=email, first_name=first, last_name=last)
                created_count += 1
            if user.is_superuser or user.is_staff:
                raise CommandError('Do not overwrite privileged accounts through staff import.')
            perms = Permission.objects.filter(content_type__app_label='pending_billing', codename__in=['access_pending', 'followup_pending'])
            if perms.count() != 2: raise CommandError('Run migrations before staff import.')
            user.user_permissions.add(*perms)
            contact, created = StaffContact.objects.get_or_create(user=user, defaults={
                'directory_object_id': directory_id, 'verified_email': email, 'verified_at': timezone.now(), 'evidence': record['evidence']})
            if not created and (contact.directory_object_id != directory_id or contact.verified_email.lower() != email):
                raise CommandError('Existing directory identity conflicts: '+email)
            for name in [record['name'], *record.get('aliases', [])]:
                self.alias(name, user, None, record['evidence'])
        for record in data['teams']:
            email = record['email'].strip().lower(); validate_email(email)
            if email.rsplit('@',1)[1] != 'svntech.com': raise CommandError('Invalid team domain.')
            team, created = InternalTeam.objects.get_or_create(name=record['name'], defaults={
                'email': email, 'email_verified': True, 'evidence': record['evidence']})
            if team.email.lower() != email or not team.active or not team.email_verified:
                raise CommandError('Existing team needs individual review: '+record['name'])
            for name in [record['name'], *record.get('aliases', [])]: self.alias(name, None, team, record['evidence'])
        mapped = 0
        for scope in Scope.objects.select_for_update().filter(is_sample=False):
            mapped += bool(initialize_assignment(scope, actor))
        audit(None, actor, 'staff_directory_imported', {'created_staff': created_count, 'mapped_scopes': mapped,
            'sign_in_provisioned': False, 'emails_sent': 0})
        self.stdout.write(json.dumps({'created_staff': created_count, 'mapped_scopes': mapped, 'mail_paused': True}))

    def alias(self, name, user, team, evidence):
        normalized = normalize_name(name)
        if not normalized: raise CommandError('Empty alias.')
        alias, created = StaffAlias.objects.get_or_create(normalized_name=normalized, defaults={
            'source_name': name, 'user': user, 'team': team, 'evidence': evidence})
        if (alias.user_id, alias.team_id) != (user.pk if user else None, team.pk if team else None):
            raise CommandError('Conflicting alias: '+name)
