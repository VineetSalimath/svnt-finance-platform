from uuid import UUID
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction
from webapp.models import EntraIdentity


class Command(BaseCommand):
    help = 'Link an existing SVNT user to a tenant/user Object ID. Grants no permissions.'

    def add_arguments(self, parser):
        parser.add_argument('--user', required=True)
        parser.add_argument('--tenant-id', required=True)
        parser.add_argument('--object-id', required=True)

    def handle(self, *args, **options):
        try:
            tenant, oid = UUID(options['tenant_id']), UUID(options['object_id'])
        except ValueError:
            raise CommandError('Tenant ID and user Object ID must be GUIDs.') from None
        if settings.ENTRA_ENABLED and str(tenant) != settings.ENTRA_TENANT_ID:
            raise CommandError('Tenant ID must match the configured Microsoft tenant.')
        try:
            user = get_user_model().objects.get(username=options['user'], is_active=True)
        except get_user_model().DoesNotExist:
            raise CommandError('An active existing SVNT user is required.') from None
        try:
            with transaction.atomic():
                existing = EntraIdentity.objects.filter(user=user).first()
                if existing and (existing.tenant_id != tenant or existing.object_id != oid):
                    raise CommandError('This user is already linked to a different identity. No changes made.')
                EntraIdentity.objects.get_or_create(user=user, tenant_id=tenant, object_id=oid)
        except IntegrityError:
            raise CommandError('That Microsoft identity is already linked to another SVNT user. No changes made.') from None
        self.stdout.write(self.style.SUCCESS('Microsoft identity linked. Existing permissions and report ownership are unchanged.'))
