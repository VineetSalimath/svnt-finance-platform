"""Separate weekly summaries, due-date reminders and overdue follow-ups."""
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from .access import visible_scopes
from .models import Scope, ReminderPolicy, Notification
from .services import audit

KINDS = ('summary', 'reminder', 'overdue')
LABELS = {'summary': 'Weekly summary', 'reminder': 'Due-date reminder', 'overdue': 'Overdue follow-up'}
DATE_FIELDS = (('expected_billing_date', 'Expected billing'), ('next_follow_up', 'Follow-up'))


def dates_snapshot(scope):
    return {field: str(getattr(scope, field) or '') for field, _ in DATE_FIELDS}


def reason_for_kind(scope, policy, today, kind):
    if scope.status == 'closed' or scope.is_sample: return ''
    dates = [(getattr(scope, field), label) for field, label in DATE_FIELDS if getattr(scope, field)]
    if kind == 'summary':
        return 'Weekly billing summary' if today.weekday() == policy.summary_weekday else ''
    if scope.accounts_review_pending: return ''
    if kind == 'reminder':
        return '; '.join(label+' due today' for value, label in dates if value == today)
    if kind == 'overdue':
        overdue = [(value, label) for value, label in dates if value < today]
        if not overdue: return ''
        days = (today-min(value for value, _ in overdue)).days
        if days % policy.overdue_interval_days: return ''
        return '; '.join(f'{label} overdue by {(today-value).days} days (due {value})' for value, label in overdue)
    return ''


def reason_due(scope, policy, today):
    return '; '.join(reason_for_kind(scope, policy, today, kind) for kind in KINDS
                     if reason_for_kind(scope, policy, today, kind))


def eligible(scope, policy, today, kind=None):
    return bool(scope.owner and visible_scopes(scope.owner).filter(pk=scope.pk).exists() and
                (reason_for_kind(scope, policy, today, kind) if kind else reason_due(scope, policy, today)))


def enqueue(today=None):
    today = today or timezone.localdate()
    policy = ReminderPolicy.objects.filter(pk=1, enabled=True).first()
    if not policy: return 0
    count = 0
    for scope in Scope.objects.filter(is_sample=False).exclude(status='closed').select_related('owner'):
        if not eligible(scope, policy, today): continue
        with transaction.atomic():
            Scope.objects.filter(pk=scope.pk).update(version=F('version'))
            current = Scope.objects.select_related('owner').get(pk=scope.pk)
            if current.owner_id != scope.owner_id or not eligible(current, policy, today): continue
            for kind in KINDS:
                reason = reason_for_kind(current, policy, today, kind)
                if not reason: continue
                recipients = {current.owner_id: current.owner}
                if kind != 'summary' and hasattr(current,'followup_assignment'):
                    from .access import allowed
                    recipients = {}
                    for target in current.followup_assignment.recipients.select_related('person','team'):
                        people = [target.person] if target.person_id else list(target.team.members.all()) if target.team.active else []
                        for person in people:
                            if allowed(person): recipients[person.pk] = person
                for person in recipients.values():
                    notice, created = Notification.objects.get_or_create(scope=current, recipient=person,
                        scheduled_date=today, kind=kind, defaults={'reason': reason,
                            'trigger_dates': dates_snapshot(current) if kind != 'summary' else {},
                            'result': 'Available in My reminders.'})
                    if created:
                        count += 1
                        audit(current, None, 'internal_reminder_queued', {'notification': notice.pk,
                            'kind': kind, 'recipient': person.pk, 'result': notice.result})
    return count
