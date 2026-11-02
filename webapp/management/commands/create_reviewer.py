from getpass import getpass
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import transaction
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Interactively create an ordinary reviewer; no password arguments or defaults.'

    def handle(self, *args, **options):
        try:
            permission = Permission.objects.get(content_type__app_label='webapp', codename='access_reconciliation')
        except Permission.DoesNotExist as exc:
            raise CommandError('Run migrate before creating a reconciliation reviewer.') from exc
        username = input('Reviewer username: ').strip()
        if not username:
            raise CommandError('Username is required.')
        user = get_user_model()(username=username)
        try:
            user.full_clean(exclude=['password'])
        except ValidationError as exc:
            raise CommandError('Username is invalid or already exists.') from exc
        password = getpass('Password (at least 12 characters): ')
        if password != getpass('Confirm password: '):
            raise CommandError('Passwords do not match.')
        try:
            validate_password(password, user)
        except ValidationError as exc:
            raise CommandError('; '.join(exc.messages)) from exc
        user.set_password(password)
        with transaction.atomic():
            user.save()
            user.user_permissions.add(permission)
        self.stdout.write('Reviewer created with Bank reconciliation access. Sign in through Finance home.')
