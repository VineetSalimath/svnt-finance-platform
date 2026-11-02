from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from .models import WorkItem, Activity, DateChange
from .access import allowed, visible_items


def audit(item, actor, action, details):
    return Activity.objects.create(item=item, actor=actor, action=action, details=details)


def claim(item, version):
    if not WorkItem.objects.filter(pk=item.pk, version=version).update(version=F('version')+1, updated_at=timezone.now()):
        raise ValidationError('This record changed while you were editing. Reload it and review the latest information.')


def track_date_changes(item, actor, previous, reason, source, activity):
    for field in ['due_date','next_follow_up']:
        old = previous.get(field)
        new = getattr(item,field)
        if old != new:
            DateChange.objects.create(item=item,actor=actor,field=field,previous_date=old,new_date=new,
                                      reason=reason,source=source,activity=activity)


@transaction.atomic
def save_item(form, actor, kind, existing=None):
    if not allowed(actor, 'manage_tracker'): raise PermissionDenied
    obj = form.save(commit=False)
    changed_fields = [name for name in form.changed_data if name not in ['version','date_change_reason']]
    previous_dates = {}
    if existing:
        previous = WorkItem.objects.get(pk=existing.pk)
        claim(previous, form.cleaned_data['version'])
        previous_dates = {field:getattr(previous,field) for field in ['due_date','next_follow_up']}
        if any(getattr(obj,field)!=value for field,value in previous_dates.items()) and not form.cleaned_data.get('date_change_reason','').strip():
            raise ValidationError('A reason is required when changing due or follow-up dates.')
        if previous.movements.exists() and (obj.opening_balance != previous.opening_balance or obj.balance_as_of != previous.balance_as_of):
            raise ValidationError('The opening balance is locked after the first payment or adjustment.')
        prior = type(obj).objects.get(pk=obj.pk)
        before = {name: str(getattr(prior, name)) for name in changed_fields}
        obj.version = previous.version + 1
        obj.updated_at = timezone.now()
    else:
        before = {}
        obj.kind = kind
        obj.created_by = actor
    obj.save()
    after = {name: str(getattr(obj, name)) for name in changed_fields}
    reason = form.cleaned_data.get('date_change_reason','').strip() or 'Initial schedule on record creation'
    activity = audit(obj, actor, 'edited' if existing else 'created', {'before': before, 'after': after, 'date_change_reason':reason})
    track_date_changes(obj,actor,previous_dates,reason,'edit' if existing else 'creation',activity)
    return obj


@transaction.atomic
def add_movement(item, form, actor):
    if not allowed(actor, 'manage_tracker'): raise PermissionDenied
    claim(item, form.cleaned_data['version'])
    item = WorkItem.objects.prefetch_related('movements').get(pk=item.pk)
    if item.status == 'closed': raise ValidationError('Reopen the record before adding a payment or adjustment.')
    if not item.balance_confirmed or item.balance is None: raise ValidationError('Verify the opening balance before recording payments or adjustments.')
    obj = form.save(commit=False)
    if item.balance_as_of and obj.effective_date < item.balance_as_of:
        raise ValidationError('This predates the opening snapshot and may already be included. Review it instead of deducting it again.')
    delta = -obj.amount if obj.kind == 'payment' else obj.amount
    if item.balance + delta < 0: raise ValidationError('This would create a negative balance. Review the allocation first.')
    obj.item, obj.actor = item, actor
    obj.save()
    audit(item, actor, obj.kind, {'amount':str(obj.amount),'date':str(obj.effective_date),'reference':obj.reference,'note':obj.note})
    return obj


@transaction.atomic
def add_followup(item, form, actor):
    if not allowed(actor, 'followup_tracker') or not visible_items(actor).filter(pk=item.pk).exists(): raise PermissionDenied
    claim(item, form.cleaned_data['version'])
    item = WorkItem.objects.get(pk=item.pk)
    if item.status == 'closed': raise ValidationError('Reopen the record before logging a follow-up.')
    obj = form.save(commit=False)
    obj.item, obj.actor = item, actor
    obj.save()
    WorkItem.objects.filter(pk=item.pk).update(next_follow_up=obj.next_date)
    previous_dates = {'due_date':item.due_date,'next_follow_up':item.next_follow_up}
    item.next_follow_up = obj.next_date
    activity = audit(item, actor, 'follow_up', {'when':obj.contacted_at.isoformat(),'channel':obj.channel,'outcome':obj.outcome,
                                   'next_action':obj.next_action,'next_date':str(obj.next_date or ''),
                                   'previous_next_date':str(previous_dates['next_follow_up'] or '')})
    track_date_changes(item,actor,previous_dates,obj.next_action,'follow_up',activity)
    return obj


@transaction.atomic
def reschedule_followup(item, form, actor):
    if not allowed(actor,'followup_tracker') or not visible_items(actor).filter(pk=item.pk).exists(): raise PermissionDenied
    claim(item,form.cleaned_data['version'])
    item = WorkItem.objects.get(pk=item.pk)
    if item.status=='closed': raise ValidationError('Reopen the record before changing its follow-up date.')
    previous = {'due_date':item.due_date,'next_follow_up':item.next_follow_up}
    if item.next_follow_up==form.cleaned_data['next_follow_up']:
        raise ValidationError('Choose a different follow-up date. No change has been saved.')
    reason = form.cleaned_data['reason'].strip()
    if not reason: raise ValidationError('A reason is required.')
    item.next_follow_up = form.cleaned_data['next_follow_up']
    WorkItem.objects.filter(pk=item.pk).update(next_follow_up=item.next_follow_up)
    activity = audit(item,actor,'follow_up_rescheduled',{'before':{'next_follow_up':str(previous['next_follow_up'] or '')},
        'after':{'next_follow_up':str(item.next_follow_up or '')},'date_change_reason':reason})
    track_date_changes(item,actor,previous,reason,'reschedule',activity)
    return item
