from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management.base import BaseCommand, CommandError
from svnt.modules import MODULES, get_module


class Command(BaseCommand):
    help = 'Grant or revoke direct module access for an existing user. Run on the trusted server.'

    def add_arguments(self, parser):
        parser.add_argument('--user', required=True)
        parser.add_argument('--module', required=True, choices=[module.slug for module in MODULES])
        action = parser.add_mutually_exclusive_group(required=True)
        action.add_argument('--grant', action='store_true')
        action.add_argument('--revoke', action='store_true')

    def handle(self, *args, **options):
        try:
            user = get_user_model().objects.get(username=options['user'])
        except get_user_model().DoesNotExist as exc:
            raise CommandError('User not found.') from exc
        module = get_module(options['module'])
        app_label, codename = module.permission.split('.')
        try:
            permission = Permission.objects.get(content_type__app_label=app_label, codename=codename)
        except Permission.DoesNotExist as exc:
            raise CommandError('Module permission is missing. Run migrate first.') from exc
        if options['grant']:
            user.user_permissions.add(permission)
        else:
            if user.is_superuser or user.groups.filter(permissions=permission).exists():
                raise CommandError('Access is also granted by superuser status or a group. Remove that grant before revoking direct access.')
            user.user_permissions.remove(permission)
        self.stdout.write(f'{module.title}: access {"granted" if options["grant"] else "revoked"} for {user.username}.')
