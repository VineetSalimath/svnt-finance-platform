from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from modules.pending_billing.access import ROLE_PERMISSIONS
from modules.pending_billing.services import audit


class Command(BaseCommand):
    help = 'Assign only a Pending Billing role to an existing platform user.'

    def add_arguments(self, parser):
        parser.add_argument('--user', required=True)
        parser.add_argument('--role', required=True, choices=[*ROLE_PERMISSIONS, 'none'])

    @transaction.atomic
    def handle(self, *args, **options):
        try: user = get_user_model().objects.get(username=options['user'])
        except get_user_model().DoesNotExist: raise CommandError('Create/link the company user through the existing platform workflow first.')
        groups = {}
        for role, names in ROLE_PERMISSIONS.items():
            group, _ = Group.objects.get_or_create(name='Pending Billing: '+role)
            group.permissions.set(Permission.objects.filter(content_type__app_label='pending_billing', codename__in=[n+'_pending' for n in names]))
            groups[role] = group
        user.groups.remove(*groups.values())
        if options['role'] != 'none': user.groups.add(groups[options['role']])
        audit(None, None, 'role_changed', {'user': user.pk, 'role': options['role'], 'via': 'server command'})
        self.stdout.write('Pending Billing role updated. Other modules and direct permissions are unchanged.')
