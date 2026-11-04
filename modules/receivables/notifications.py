"""Internal notifications only. Customer addresses are never used as recipients."""
import os
import uuid
from django.conf import settings
from urllib.parse import urlparse
from django.core.mail import EmailMessage, get_connection
from django.db import transaction
from django.utils import timezone
from .access import allowed, visible_items
from .models import WorkItem, ReminderPolicy, Notification
from .services import audit
from . import outlook
from svnt.outlook_mail import mail_paused


def outlook_selected():
    return ((settings.DATA_DIR / 'receivables-mail.local.json').exists() or
            any(key.startswith('SVNT_RECEIVABLES_MAIL_') for key in os.environ))


def reason_due(item, policy, today):
    if item.status=='closed': return ''
    if item.next_follow_up and item.next_follow_up<=today and (today-item.next_follow_up).days % policy.followup_interval_days==0:
        return 'Scheduled customer follow-up needs an update'
    if not item.due_date or not item.due_date_verified: return ''
    days=(today-item.due_date).days
    if days==-policy.before_days: return 'Due date approaching'
    if days>=0 and days % policy.overdue_interval_days==0: return 'Due or overdue item needs follow-up'
    return ''


def enqueue(today=None):
    today=today or timezone.localdate()
    policy=ReminderPolicy.objects.filter(pk=1,enabled=True).first()
    if not policy: return 0
    count=0
    for item in WorkItem.objects.exclude(status='closed').select_related('owner','salesperson'):
        reason=reason_due(item,policy,today)
        if not reason: continue
        recipients={u.pk:u for u in policy.team.all()}
        for u in [item.owner,item.salesperson]:
            if u: recipients[u.pk]=u
        if policy.escalation_enabled and item.due_date_verified and item.due_date and (today-item.due_date).days>=policy.escalation_after_days:
            recipients.update({u.pk:u for u in policy.managers.all()})
        for u in recipients.values():
            if not visible_items(u).filter(pk=item.pk).exists(): continue
            for channel in ['in_app']+(['email'] if policy.email_enabled else []):
                with transaction.atomic():
                    notice,created=Notification.objects.get_or_create(item=item,recipient=u,channel=channel,scheduled_date=today,
                        defaults={'reason':reason,'status':'available' if channel=='in_app' else 'pending'})
                    if created:
                        count+=1
                        audit(item,None,'notification_queued',{'notification':str(notice.pk),'recipient_id':u.pk,'channel':channel,'reason':reason})
    return count


def internal_content(notice):
    item=notice.item
    body=f'This item needs follow-up. Contact the customer and update the tracker.\n\nRecord: {item.pk}\nType: {item.get_kind_display()}\nCustomer: {item.customer}\nReference: {item.reference}\nAction: {notice.reason}\n'
    base=os.environ.get('SVNT_TRACKER_BASE_URL','').rstrip('/')
    parsed=urlparse(base)
    if parsed.scheme=='https' and parsed.netloc and not parsed.username and not parsed.query and not parsed.fragment:
        body+=f'\nOpen tracker: {base}/receivables/items/{item.pk}/\n'
    return body


class EmailTransport:
    def send(self, recipient, subject, body):
        if mail_paused(): return 'blocked', 'All Finance email sending is paused, including tests.'
        if outlook_selected():
            config = outlook.configuration()
            self.sender = config['sender']
            state, result, self.request_id = outlook.OutlookTransport().send(
                self.sender, recipient, subject, body, request_id=uuid.uuid4())
            return state, result
        if os.environ.get('SVNT_TRACKER_EMAIL_ENABLED')!='1':
            return 'blocked','Email delivery is disabled in the server environment'
        host=os.environ.get('SVNT_TRACKER_SMTP_HOST','')
        sender=os.environ.get('SVNT_TRACKER_EMAIL_FROM','')
        self.sender = sender
        if not host or not sender: return 'blocked','SMTP host and sender are required'
        tls=os.environ.get('SVNT_TRACKER_SMTP_TLS','1')=='1'
        ssl=os.environ.get('SVNT_TRACKER_SMTP_SSL','0')=='1'
        if tls==ssl: return 'blocked','Choose exactly one encrypted SMTP mode: TLS or SSL'
        connection=get_connection('django.core.mail.backends.smtp.EmailBackend',host=host,
            port=int(os.environ.get('SVNT_TRACKER_SMTP_PORT','587')),username=os.environ.get('SVNT_TRACKER_SMTP_USER',''),
            password=os.environ.get('SVNT_TRACKER_SMTP_PASSWORD',''),use_tls=tls,use_ssl=ssl,timeout=20)
        result=EmailMessage(subject,body,sender,[recipient],connection=connection).send(fail_silently=False)
        return ('sent','Accepted by SMTP server') if result==1 else ('failed','SMTP did not accept the message')


class WhatsAppTransport:
    def send(self, recipient, subject, body):
        return 'blocked','No authorized WhatsApp provider or approved template configured'


def deliver_pending(transport=None):
    if mail_paused(): return 0
    policy=ReminderPolicy.objects.filter(pk=1,enabled=True,email_enabled=True).first()
    if not policy: return 0
    if transport is None and outlook_selected():
        config = outlook.configuration()
        # Leave notices pending while disconnected/test-only; never fall back to SMTP.
        if not config['ready'] or config['mode'] != 'live': return 0
    transport=transport or EmailTransport()
    count=0
    # A claimed delivery is never automatically retried: SMTP may accept a message before a process dies.
    for notice in Notification.objects.filter(channel='email',status='pending').select_related('item','recipient').order_by('created_at')[:200]:
        if not Notification.objects.filter(pk=notice.pk,status='pending').update(status='sending',attempted_at=timezone.now()): continue
        address=notice.recipient.email
        body=internal_content(notice)
        state,result='suppressed','Record closed, recipient access removed, or notice is stale'
        if reason_due(notice.item,policy,timezone.localdate()) and notice.scheduled_date==timezone.localdate() and visible_items(notice.recipient).filter(pk=notice.item_id).exists():
            if not address:
                state,result='blocked','Internal recipient has no email address'
            else:
                try: state,result=transport.send(address,'SVNT internal follow-up: '+str(notice.item_id),body)
                except Exception:
                    state,result='uncertain','Delivery failed or acceptance is uncertain. Check provider logs before any manual resend.'
        with transaction.atomic():
            Notification.objects.filter(pk=notice.pk).update(status=state,result=result,recipient_address=address,
                content=body,sent_at=timezone.now() if state in {'sent', 'accepted'} else None)
            audit(notice.item,None,'notification_result',{'notification':str(notice.pk),'status':state,'result':result,
                'sender':getattr(transport, 'sender', '') if state != 'suppressed' else '',
                'request_id':getattr(transport, 'request_id', '') if state != 'suppressed' else ''})
        count+=1
    return count
