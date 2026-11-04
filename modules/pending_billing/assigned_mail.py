"""One project per reminder thread, with frozen recipients and send-time checks."""
from django.db import transaction
from django.utils import timezone
from .models import Scope, EmailDelivery, ReminderPolicy
from .assignments import recipient_preview
from .notifications import dates_snapshot, reason_for_kind
from .outlook import configuration, OutlookTransport
from .services import audit
from svnt.outlook_mail import mail_paused


def routing(scope):
    result = recipient_preview(scope)
    assignment = getattr(scope, 'followup_assignment', None)
    result['snapshot'] = {'owner': scope.owner_id, 'assignment': str(assignment.pk) if assignment else '',
        'people': sorted(assignment.recipients.exclude(person=None).values_list('person_id', flat=True)) if assignment else [],
        'teams': sorted(str(v) for v in assignment.recipients.exclude(team=None).values_list('team_id', flat=True)) if assignment else [],
        'to': sorted(result['to']), 'cc': sorted(result['cc']), 'sender': result['sender']}
    return result


def project_content(scope, policy, today, config, kind, token=None):
    from .mail import content
    subject, body = content(scope.owner, [scope], policy, today, config, kind)
    subject = f'SVNT Finance — {kind.title()} — {scope.project_no or scope.pk}'
    if token: subject += f' [PB:{token}]'
    body = 'Hello team,\n' + body.split('\n', 1)[1]
    body += ('\nReply to this email with your update. Your reply and its date will be recorded against this project. '
             'If billing is done, reply "invoice raised" or "billing done"; Accounts will review before closure.\n')
    return subject[:240], body


def previews(policy, today):
    result = []
    for scope in Scope.objects.filter(is_sample=False, followup_assignment__isnull=False).exclude(status='closed').select_related('owner'):
        if not scope.owner_id: continue
        route = routing(scope)
        for kind in ('reminder', 'overdue'):
            if not reason_for_kind(scope, policy, today, kind): continue
            subject, body = project_content(scope, policy, today, configuration(), kind)
            result.append(dict(recipient=route['name'], address=', '.join(route['to']), cc=route['cc'],
                kind=kind, kind_label=kind.title(), scopes=[scope], subject=subject, body=body,
                blocked=bool(route['issues']), issues=route['issues']))
    return result


def queue(policy, today):
    if mail_paused(): return 0
    count = 0
    for scope in Scope.objects.filter(is_sample=False, followup_assignment__isnull=False).exclude(status='closed').select_related('owner'):
        route = routing(scope)
        if route['issues']: continue
        for kind in ('reminder','overdue'):
            if not reason_for_kind(scope, policy, today, kind): continue
            with transaction.atomic():
                email, created = EmailDelivery.objects.get_or_create(dedupe_key=f'project:{scope.pk}:{kind}:{today}', defaults={
                    'scope': scope, 'kind': kind, 'recipient': scope.owner, 'recipient_address': route['to'][0],
                    'to_addresses': route['to'], 'cc_addresses': route['cc'], 'sender': route['sender'],
                    'routing_snapshot': route['snapshot'], 'trigger_dates': dates_snapshot(scope), 'scheduled_date': today})
                if created:
                    email.subject, email.body = project_content(scope, policy, today, configuration(), kind, email.pk)
                    email.save(update_fields=['subject','body'])
                    audit(scope, None, 'assigned_email_queued', {'email':str(email.pk),'kind':kind,'to':route['to'],'cc':route['cc']})
                    count += 1
    return count


def deliver(email_id, transport=None):
    config = configuration()
    if mail_paused() or not config['ready'] or config['mode'] != 'live': return False
    if not EmailDelivery.objects.filter(pk=email_id,status='pending').update(status='sending',attempted_at=timezone.now()): return False
    email = EmailDelivery.objects.select_related('scope__owner').get(pk=email_id)
    scope, today = email.scope, timezone.localdate()
    policy = ReminderPolicy.objects.filter(pk=1,enabled=True,email_enabled=True).first()
    route = routing(scope)
    permitted = (policy and email.scheduled_date == today and timezone.localtime().time() >= policy.send_after
        and email.kind in ('reminder','overdue') and reason_for_kind(scope,policy,today,email.kind)
        and not route['issues'] and route['snapshot'] == email.routing_snapshot
        and dates_snapshot(scope) == email.trigger_dates and config['sender'] == email.sender
        and route['to'] == email.to_addresses and route['cc'] == email.cc_addresses)
    state, result, provider = 'suppressed', 'Project dates, assignment, access or review status changed.', ''
    if permitted:
        email.subject, email.body = project_content(scope,policy,today,config,email.kind,email.pk)
        EmailDelivery.objects.filter(pk=email.pk).update(subject=email.subject,body=email.body)
        try:
            state,result,provider = (transport or OutlookTransport()).send_project(email)
        except Exception:
            state,result = 'uncertain','Submission outcome uncertain. Check Sent Items before any resend.'
    with transaction.atomic():
        EmailDelivery.objects.filter(pk=email.pk).update(status=state,result=result,request_id=provider,
            accepted_at=timezone.now() if state=='accepted' else None)
        audit(scope,None,'assigned_email_result',{'email':str(email.pk),'status':state,'to':email.to_addresses,'cc':email.cc_addresses,'result':result})
    return True
