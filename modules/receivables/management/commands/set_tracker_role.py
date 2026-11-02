from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from modules.receivables.access import ROLE_PERMISSIONS
from modules.receivables.models import Activity


class Command(BaseCommand):
    help = 'Assign an existing company user a tracker role. Does not grant reconciliation or platform administrator access.'

    def add_arguments(self, parser):
        parser.add_argument('--user', required=True)
        parser.add_argument('--role', choices=[*ROLE_PERMISSIONS, 'none'], required=True)

    @transaction.atomic
    def handle(self, *args, **options):
        try: user = get_user_model().objects.get(username=options['user'])
        except get_user_model().DoesNotExist: raise CommandError('Create/link the company account through the existing platform process first.')
        groups = []
        for role, names in ROLE_PERMISSIONS.items():
            group, _ = Group.objects.get_or_create(name='Receivables: ' + role)
            group.permissions.set(Permission.objects.filter(content_type__app_label='receivables', codename__in=names))
            groups.append(group)
        user.groups.remove(*groups)
        if options['role'] != 'none': user.groups.add(groups[list(ROLE_PERMISSIONS).index(options['role'])])
        Activity.objects.create(action='role_changed', details={'user_id':user.pk,'role':options['role'],'via':'server command'})
        self.stdout.write('Tracker role updated. Other groups, direct permissions and superuser privileges remain effective.')
