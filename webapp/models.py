import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q


class Run(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    started = models.DateTimeField(auto_now_add=True)
    completed = models.DateTimeField(null=True)
    status = models.CharField(max_length=20, default='running')
    bank_name = models.CharField(max_length=180)
    ar_name = models.CharField(max_length=180)
    bank_hash = models.CharField(max_length=64)
    ar_hash = models.CharField(max_length=64)
    config_hash = models.CharField(max_length=64)
    failure_code = models.CharField(max_length=40, blank=True)
    explicit_rerun = models.BooleanField(default=False)

    class Meta:
        ordering = ['-started']
        permissions = [('access_reconciliation', 'Can access Bank reconciliation')]
        constraints = [models.UniqueConstraint(fields=['user'], condition=Q(status='running'), name='one_active_run_per_user'),
                       models.UniqueConstraint(fields=['bank_hash', 'ar_hash'], condition=Q(status='running'), name='one_active_run_per_input_pair')]


class TransactionSeen(models.Model):
    run = models.ForeignKey(Run, on_delete=models.CASCADE)
    digest = models.CharField(max_length=64, db_index=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['run', 'digest'], name='unique_fingerprint_per_run')]


class LoginThrottle(models.Model):
    key = models.CharField(primary_key=True, max_length=64)
    failures = models.PositiveIntegerField(default=0)
    window_start = models.DateTimeField()


class EntraIdentity(models.Model):
    """Explicit administrator link; email/name claims never establish ownership."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    tenant_id = models.UUIDField()
    object_id = models.UUIDField()
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['tenant_id', 'object_id'], name='unique_entra_identity')]


class InternalTeam(models.Model):
    """An assignment destination, not a shared login account."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=160, unique=True)
    email = models.EmailField(blank=True)
    email_verified = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    members = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='finance_teams')
    evidence = models.JSONField(default=dict)

    def __str__(self):
        return self.name


class StaffContact(models.Model):
    """Directory evidence does not authorize Microsoft sign-in; EntraIdentity does."""
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='finance_contact')
    directory_object_id = models.UUIDField(null=True, blank=True, unique=True)
    verified_email = models.EmailField()
    verified_at = models.DateTimeField()
    evidence = models.JSONField(default=dict)


class StaffAlias(models.Model):
    normalized_name = models.CharField(max_length=240, unique=True)
    source_name = models.CharField(max_length=240)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT)
    team = models.ForeignKey(InternalTeam, null=True, blank=True, on_delete=models.PROTECT)
    evidence = models.JSONField(default=dict)

    class Meta:
        constraints = [models.CheckConstraint(condition=(Q(user__isnull=False, team__isnull=True) |
            Q(user__isnull=True, team__isnull=False)), name='staff_alias_one_target')]
