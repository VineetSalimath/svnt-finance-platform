"""Internal reminder eligibility; queueing never invokes external delivery."""
from datetime import timedelta
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from .access import visible_scopes
from .models import Scope, ReminderPolicy, Notification
from .services import audit


def reason_due(scope, policy, today):
    if scope.status == 'closed' or scope.is_sample: return ''
    reasons = []
    for label, value in [('Expected billing', scope.expected_billing_date), ('Follow-up', scope.next_follow_up)]:
        if value and value <= today+timedelta(days=policy.before_days):
            reasons.append(label + (' overdue' if value < today else ' approaching / due'))
    last = scope.last_follow_up or timezone.localtime(scope.created_at).date()
    if (today-last).days >= policy.stale_days:
        reasons.append('No recent follow-up recorded')
    return '; '.join(reasons)


def eligible(scope, policy, today):
    return bool(scope.owner and visible_scopes(scope.owner).filter(pk=scope.pk).exists() and reason_due(scope, policy, today))


def enqueue(today=None):
    today = today or timezone.localdate()
    policy = ReminderPolicy.objects.filter(pk=1, enabled=True).first()
    if not policy or (policy.weekdays_only and today.weekday() >= 5): return 0
    count = 0
    for scope in Scope.objects.filter(is_sample=False).exclude(status='closed').select_related('owner'):
        if not eligible(scope, policy, today): continue
        with transaction.atomic():
            # Claim scope first: serializes scheduled runs on SQLite and PostgreSQL.
            Scope.objects.filter(pk=scope.pk).update(version=F('version'))
            current = Scope.objects.select_related('owner').get(pk=scope.pk)
            if current.owner_id != scope.owner_id or not eligible(current, policy, today): continue
            if Notification.objects.filter(scope=scope, recipient=scope.owner,
                    scheduled_date__gt=today-timedelta(days=policy.repeat_days)).exists(): continue
            notice, created = Notification.objects.get_or_create(scope=scope, recipient=scope.owner, scheduled_date=today,
                defaults={'reason': reason_due(current, policy, today), 'result': 'Available in My reminders.'})
            if created:
                count += 1
                audit(scope, None, 'internal_reminder_queued', {'notification': notice.pk, 'recipient': scope.owner_id, 'result': notice.result})
    return count
