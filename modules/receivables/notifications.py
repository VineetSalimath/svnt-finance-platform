"""Internal notifications only. Customer addresses are never used as recipients."""
import os
import uuid
from collections import defaultdict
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


KINDS = ('summary', 'reminder', 'overdue')
LABELS = {'summary':'Friday summary', 'reminder':'Due-date reminder', 'overdue':'Overdue follow-up'}


def dates_snapshot(item):
    return {'due_date':str(item.due_date or ''), 'verified':item.due_date_verified,
            'next_follow_up':str(item.next_follow_up or ''), 'owner':item.owner_id, 'salesperson':item.salesperson_id}


def reason_for_kind(item, policy, today, kind):
    if item.status=='closed': return ''
    if kind=='summary': return 'Weekly receivables and retention summary' if today.weekday()==4 else ''
    dates=[]
    if item.next_follow_up: dates.append((item.next_follow_up,'Follow-up'))
    if item.due_date_verified and item.due_date: dates.append((item.due_date,'Payment / release'))
    if kind=='reminder': return '; '.join(label+' due today' for value,label in dates if value==today)
    if kind=='overdue':
        overdue=[(value,label) for value,label in dates if value<today]
        # Same cadence as Pending Billing: days 5, 10, 15 from the earliest overdue trigger.
        if overdue and (today-min(v for v,_ in overdue)).days % 5==0:
            return '; '.join(label+f' overdue by {(today-value).days} days' for value,label in overdue)
    return ''


def reason_due(item, policy, today):
    return '; '.join(filter(None,(reason_for_kind(item,policy,today,kind) for kind in KINDS)))


def recipients_for(item, policy, today):
    recipients={u.pk:u for u in policy.team.all()}
    for user in [item.owner,item.salesperson]:
        if user: recipients[user.pk]=user
    if policy.escalation_enabled and item.due_date_verified and item.due_date and (today-item.due_date).days>=policy.escalation_after_days:
        recipients.update({u.pk:u for u in policy.managers.all()})
    return {pk:user for pk,user in recipients.items() if visible_items(user).filter(pk=item.pk).exists()}


def enqueue(today=None):
    today=today or timezone.localdate()
    policy=ReminderPolicy.objects.filter(pk=1,enabled=True).first()
    if not policy: return 0
    count=0
    for item in WorkItem.objects.exclude(status='closed').select_related('owner','salesperson'):
        for kind in KINDS:
            reason=reason_for_kind(item,policy,today,kind)
            if not reason: continue
            for u in recipients_for(item,policy,today).values():
                for channel in ['in_app']+(['email'] if policy.email_enabled and not mail_paused() else []):
                    with transaction.atomic():
                        notice,created=Notification.objects.get_or_create(item=item,recipient=u,channel=channel,scheduled_date=today,kind=kind,
                            defaults={'reason':reason[:100],'trigger_dates':dates_snapshot(item),'status':'available' if channel=='in_app' else 'pending'})
                        if created:
                            count+=1
                            audit(item,None,'notification_queued',{'notification':str(notice.pk),'recipient_id':u.pk,'channel':channel,'reason':reason,'kind':kind})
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
    def send(self, recipient, subject, body, *, cc=None):
        if mail_paused(): return 'blocked', 'All Finance email sending is paused, including tests.'
        if outlook_selected():
            config = outlook.configuration()
            self.sender = config['sender']
            state, result, self.request_id = outlook.OutlookTransport().send(
                self.sender, recipient, subject, body, request_id=uuid.uuid4(),extra_cc=cc)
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
        from django.core.validators import validate_email
        from django.core.exceptions import ValidationError
        try:
            for address in [recipient,*(cc or [])]:
                validate_email(address)
                if address.rsplit('@',1)[-1].lower()!=sender.rsplit('@',1)[-1].lower():
                    return 'blocked','Internal email recipients must be in the sender company domain.'
        except ValidationError: return 'blocked','Invalid internal email recipient.'
        result=EmailMessage(subject,body,sender,[recipient],cc=cc or [],connection=connection).send(fail_silently=False)
        return ('sent','Accepted by SMTP server') if result==1 else ('failed','SMTP did not accept the message')


class WhatsAppTransport:
    def send(self, recipient, subject, body):
        return 'blocked','No authorized WhatsApp provider or approved template configured'


def deliver_pending(transport=None):
    if mail_paused(): return 0
    policy=ReminderPolicy.objects.filter(pk=1,enabled=True,email_enabled=True).first()
    if not policy or timezone.localtime().time()<policy.send_after: return 0
    if transport is None and outlook_selected():
        config = outlook.configuration()
        # Leave notices pending while disconnected/test-only; never fall back to SMTP.
        if not config['ready'] or config['mode'] != 'live': return 0
    transport=transport or EmailTransport()
    count,groups=0,defaultdict(list)
    today=timezone.localdate()
    for notice in Notification.objects.filter(channel='email',status='pending').select_related('item__owner','item__salesperson','recipient').prefetch_related('item__movements').order_by('created_at'):
        valid=(notice.kind in KINDS and notice.scheduled_date==today and reason_for_kind(notice.item,policy,today,notice.kind)
            and notice.recipient_id in recipients_for(notice.item,policy,today)
            and (notice.kind=='summary' or notice.trigger_dates==dates_snapshot(notice.item)))
        if not valid:
            Notification.objects.filter(pk=notice.pk,status='pending').update(status='suppressed',result='Stale date, recipient, ownership or policy.');continue
        groups[(notice.recipient_id,notice.kind,notice.item.owner_id if notice.kind!='summary' else None)].append(notice)
    for (recipient_id,kind,owner_id),notices in groups.items():
        if mail_paused(): break
        delivery_key=uuid.uuid4()
        with transaction.atomic():
            from .models import ImportLock
            ImportLock.objects.filter(pk=1).update(id=1)
            ImportLock.objects.select_for_update().get(pk=1)
            previous=Notification.objects.filter(recipient_id=recipient_id,kind=kind,scheduled_date=today,channel='email',delivery_key__isnull=False)
            if kind!='summary':previous=previous.filter(trigger_dates__owner=owner_id)
            if previous.exists():
                Notification.objects.filter(pk__in=[n.pk for n in notices],status='pending').update(status='suppressed',result='This digest was already processed today; no automatic repeat.')
                continue
            # Claim the whole digest atomically; interrupted/uncertain attempts are never retried.
            ids=[n.pk for n in notices]
            claimed=Notification.objects.filter(pk__in=ids,status='pending').update(status='sending',attempted_at=timezone.now(),delivery_key=delivery_key)
            if claimed!=len(ids):
                transaction.set_rollback(True);continue
        address=notices[0].recipient.email.strip().lower()
        cc=[a.strip().lower() for a in policy.required_cc.split(',') if a.strip()]
        missing_owner=False
        if kind!='summary':
            owner=notices[0].item.owner
            missing_owner=not owner or not owner.is_active or not owner.email
            if not missing_owner: cc.append(owner.email.strip().lower())
        cc=sorted(set(cc)-{address})
        lines=[f'{LABELS[kind]} — {today}', 'Internal staff only. Contact the customer and update the tracker.','']
        for notice in notices:
            item=notice.item
            balance=f'INR {item.balance:,.2f}' if item.balance is not None and item.balance_confirmed else 'Unverified — review in tracker'
            lines.append(f'{item.get_kind_display()} | {item.company} | {item.customer} | {item.reference} | PO {item.po_number} | Outstanding: {balance} | Due: {item.due_date or "Not verified"} | {reason_for_kind(item,policy,today,kind)}')
        body='\n'.join(lines)
        if not address or missing_owner: state,result='blocked','Verified internal owner and recipient email addresses are required.'
        else:
            try: state,result=transport.send(address,f'SVNT Finance — {LABELS[kind]} — {today}',body,cc=cc)
            except Exception: state,result='uncertain','Outcome uncertain. Check provider logs before any manual resend.'
        with transaction.atomic():
            Notification.objects.filter(pk__in=ids,delivery_key=delivery_key).update(status=state,result=result,recipient_address=address,
                content=body,cc_addresses=cc,sent_at=timezone.now() if state in {'sent','accepted'} else None)
            for notice in notices:
                audit(notice.item,None,'notification_result',{'notification':str(notice.pk),'delivery_key':str(delivery_key),'kind':kind,
                    'status':state,'result':result,'cc':cc,'sender':getattr(transport,'sender',''),'request_id':getattr(transport,'request_id','')})
        count+=len(notices)
    return count
