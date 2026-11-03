"""Internal queue only. No email/WhatsApp transport is invoked by this module."""
from datetime import timedelta
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from .access import visible_scopes
from .models import Scope, ReminderPolicy, Notification
from .services import audit


def enqueue(today=None):
    today = today or timezone.localdate()
    policy = ReminderPolicy.objects.filter(pk=1, enabled=True).first()
    if not policy: return 0
    count = 0
    for scope in Scope.objects.exclude(status='closed').select_related('owner'):
        if not scope.owner or not visible_scopes(scope.owner).filter(pk=scope.pk).exists(): continue
        reasons = []
        for label, value in [('Expected billing', scope.expected_billing_date), ('Follow-up', scope.next_follow_up)]:
            if value and value <= today+timedelta(days=policy.before_days):
                reasons.append(label + (' overdue' if value < today else ' approaching / due'))
        if not reasons: continue
        with transaction.atomic():
            # Claim scope first: serializes scheduled runs on SQLite and PostgreSQL.
            Scope.objects.filter(pk=scope.pk).update(version=F('version'))
            current = Scope.objects.select_related('owner').get(pk=scope.pk)
            if current.status == 'closed' or current.owner_id != scope.owner_id or not visible_scopes(current.owner).filter(pk=current.pk).exists(): continue
            if Notification.objects.filter(scope=scope, recipient=scope.owner,
                    scheduled_date__gt=today-timedelta(days=policy.repeat_days)).exists(): continue
            notice, created = Notification.objects.get_or_create(scope=scope, recipient=scope.owner, scheduled_date=today,
                defaults={'reason': '; '.join(reasons)})
            if created:
                count += 1
                audit(scope, None, 'internal_reminder_queued', {'notification': notice.pk, 'recipient': scope.owner_id, 'result': notice.result})
    return count
