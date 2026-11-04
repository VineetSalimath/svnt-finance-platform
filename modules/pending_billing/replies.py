"""Idempotent reply capture; email text never changes financial values."""
import re
from datetime import timedelta
from urllib.parse import quote,urlsplit
from django.db import transaction
from django.db.models import Q,F
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.core.exceptions import ValidationError
from django.contrib.auth import get_user_model
from .models import EmailDelivery,MailReply,MailSyncCursor,Scope,FollowUp
from .assignments import recipient_preview
from .access import allowed,require
from .services import audit,claim
from .graph_mail import GraphMailbox,sync_enabled


def headers(message):
    return {h.get('name','').lower():h.get('value','') for h in message.get('internetMessageHeaders',[])}


def addresses(message,key):
    return sorted({r.get('emailAddress',{}).get('address','').strip().lower() for r in message.get(key,[])})


def classify(text):
    # Conservative positive report, never an accounting confirmation. Negated,
    # hypothetical, future or quoted statements must not stop manager reminders.
    text=text.lower().strip()
    text=re.split(r'(?m)^\s*(?:thanks|thank you|regards|best regards)\b',text)[0].strip()
    if re.search(r'\b(not|no|never|pending|will|shall|when|once|if|almost|partly|partially|yet|tomorrow)\b|n.t\b|\?',text): return 'update'
    if re.search(r'(^|[.!\n])\s*(?:done[ \t]*(?:[.!]|(?=\n|$))|billing (?:is |has been )?done\b|invoice (?:is |has been )?raised\b|invoicing completed\b|billing completed\b)',text):
        return 'billing_done'
    return 'update'


def reply_text(message):
    body=message.get('uniqueBody',{})
    if body.get('contentType','').lower()!='text': return ''
    text=body.get('content','')[:50000]
    return re.split(r'(?im)^\s*(?:From:|On .+wrote:|-----Original Message-----|_{5,}|>{1,})',text)[0].strip()


def register_sent(message,mailbox):
    h=headers(message); token=h.get('x-svnt-delivery-id','')
    if not token:
        match=re.search(r'\[PB:([0-9a-f-]{36})\]',message.get('subject',''))
        token=match.group(1) if match else ''
    if not re.fullmatch(r'[0-9a-f-]{36}',token): return
    email=EmailDelivery.objects.filter(pk=token,scope__isnull=False,sender=mailbox,status__in=['accepted','uncertain','sending']).first()
    if not email or message.get('isDraft'): return
    sender=message.get('from',{}).get('emailAddress',{}).get('address','').lower()
    sent=parse_datetime(message.get('sentDateTime',''))
    if (sender!=mailbox or addresses(message,'toRecipients')!=sorted(email.to_addresses)
            or addresses(message,'ccRecipients')!=sorted(email.cc_addresses) or message.get('subject')!=email.subject
            or not sent or not timezone.is_aware(sent) or sent<email.created_at-timedelta(minutes=5)):
        return
    mid=message.get('internetMessageId','');cid=message.get('conversationId','')
    if mid and cid and (not email.internet_message_id or email.internet_message_id==mid):
        EmailDelivery.objects.filter(pk=email.pk).update(internet_message_id=mid,conversation_id=cid)


def matching_deliveries(reply):
    if not reply.in_reply_to: return []
    # A reply must contain a reference to an actual sent message or previously
    # linked reply, and agree with the provider conversation. Subject alone fails.
    direct=list(EmailDelivery.objects.filter(sender=reply.mailbox,scope__isnull=False,
        internet_message_id__in=reply.in_reply_to,conversation_id=reply.conversation_id))
    parents=MailReply.objects.filter(mailbox=reply.mailbox,internet_message_id__in=reply.in_reply_to,
        status='applied',conversation_id=reply.conversation_id,delivery__isnull=False).select_related('delivery')
    return list({e.pk:e for e in direct+[p.delivery for p in parents]}.values())


@transaction.atomic
def apply_reply(reply, actor=None, selected_scope=None):
    reply=MailReply.objects.select_for_update().get(pk=reply.pk)
    if reply.status!='review': return False
    matches=matching_deliveries(reply)
    if selected_scope is None:
        if len({m.scope_id for m in matches})!=1:
            reply.reason='Reply is not yet matched to one project thread; review required.';reply.save(update_fields=['reason']);return False
        delivery=matches[0];scope=Scope.objects.get(pk=delivery.scope_id)
        if reply.received_at < delivery.created_at-timedelta(minutes=5):
            reply.reason='Reply predates its project reminder; review required.';reply.save(update_fields=['reason']);return False
    else:
        require(actor,'admin');scope=selected_scope
        delivery=next((m for m in matches if m.scope_id==scope.pk),None)
    route=recipient_preview(scope)
    accepted=set(route['to']+route['cc'])
    sender=get_user_model().objects.filter(email__iexact=reply.sender,is_active=True).first()
    if selected_scope is None and (route['issues'] or reply.sender not in accepted):
        reply.reason='Sender is not a current project recipient; review required.';reply.save(update_fields=['reason']);return False
    if scope.status=='closed' or scope.is_sample:
        reply.reason='Closed or sample project; review required.';reply.save(update_fields=['reason']);return False
    if not reply.body:
        reply.reason='No unquoted plain-text reply was available; review required.';reply.save(update_fields=['reason']);return False
    # Claim without impersonating the mailbox or requiring a team mailbox login.
    if not Scope.objects.filter(pk=scope.pk,version=scope.version).update(version=F('version')+1,updated_at=timezone.now()):
        raise ValidationError('Project changed while applying reply; retry synchronization.')
    scope=Scope.objects.select_for_update().get(pk=scope.pk)
    event_date=timezone.localtime(reply.received_at).date()
    latest=scope.mail_replies.filter(status='applied').order_by('-received_at').first()
    is_latest=(not scope.last_follow_up or event_date>=scope.last_follow_up) and (not latest or reply.received_at>=latest.received_at)
    if scope.followups.filter(followed_up_on__gte=event_date,created_at__gt=reply.received_at).exists():is_latest=False
    reply.scope=scope;reply.delivery=delivery;reply.classification=classify(reply.body)
    if is_latest:
        scope.last_follow_up=event_date
        scope.last_outcome=f'Email reply from {reply.sender}:\n{reply.body}'
        if reply.classification=='billing_done':
            scope.accounts_review_pending=True;scope.accounts_review_since=reply.received_at
        scope.save(update_fields=['last_follow_up','last_outcome','accounts_review_pending','accounts_review_since'])
    # MailReply itself is the dated history event, preserving exact sender and
    # receipt time even when no platform user represents a shared mailbox.
    reply.status='applied';reply.reason='Email reply logged; financial values unchanged.'
    reply.reviewed_by=actor;reply.reviewed_at=timezone.now() if actor else None
    reply.save()
    audit(scope,actor,'email_reply_logged',{'reply':reply.pk,'sender':reply.sender,'received_at':str(reply.received_at),
        'classification':reply.classification,'current_fields_updated':is_latest,'financial_values_changed':False})
    return True


@transaction.atomic
def ingest(message,mailbox):
    if message.get('isDraft') or not message.get('id'): return None
    h=headers(message);subject=message.get('subject','')
    refs=re.findall(r'<[^<>\s]+>',h.get('in-reply-to','')+' '+h.get('references',''))
    cid=message.get('conversationId','')
    if not refs and '[PB:' not in subject and 'SVNT Finance' not in subject: return None
    if not EmailDelivery.objects.filter(sender=mailbox,conversation_id=cid).exclude(conversation_id='').exists() and '[PB:' not in subject and 'SVNT Finance' not in subject:return None
    received=parse_datetime(message.get('receivedDateTime',''))
    if not received or not timezone.is_aware(received) or received>timezone.now()+timedelta(minutes=5):return None
    if message.get('internetMessageId'):
        existing=MailReply.objects.filter(mailbox=mailbox,internet_message_id=message['internetMessageId']).first()
        if existing:return existing
    sender=message.get('from',{}).get('emailAddress',{}).get('address','').strip().lower()
    ignored=(h.get('auto-submitted','no').lower()!='no' or h.get('x-autoreply') or h.get('x-autorespond')
        or h.get('content-type','').lower().startswith('multipart/report')
        or re.match(r'(?i)^(automatic reply|out of office|undeliverable|delivery status)',subject) or sender==mailbox)
    link=message.get('webLink','');parts=urlsplit(link)
    if parts.scheme!='https' or parts.netloc not in ('outlook.office.com','outlook.office365.com','outlook.live.com'):link=''
    reply,created=MailReply.objects.get_or_create(mailbox=mailbox,message_id=message['id'],defaults={
        'internet_message_id':message.get('internetMessageId',''),'conversation_id':cid,'in_reply_to':list(dict.fromkeys(refs)),
        'sender':sender,'received_at':received,'subject':subject[:998],'body':reply_text(message),'web_link':link,
        'status':'ignored' if ignored else 'review','reason':'Automatic or delivery-status message.' if ignored else ''})
    if reply.status=='review':apply_reply(reply)
    return reply


def sync(client=None,max_pages=20):
    if not sync_enabled():raise ValidationError('Reply sync is paused or disabled. No mailbox was read.')
    client=client or GraphMailbox(reading=True)
    earliest=EmailDelivery.objects.filter(scope__isnull=False,status__in=['accepted','uncertain','sending']).order_by('created_at').first()
    if not earliest:return {'messages':0,'logged':0}
    messages=0
    for folder in ('sentitems','inbox'):
        cursor,_=MailSyncCursor.objects.get_or_create(mailbox=client.mailbox,folder=folder)
        # An unfiltered delta avoids Graph's 5,000-item cap on date-filtered
        # delta. Pages are bounded and persisted; unrelated mail is not stored.
        url=cursor.delta_url or client.root+'/mailFolders/'+folder+'/messages/delta?$select=id'
        for _ in range(max_pages):
            if not sync_enabled():raise ValidationError('Reply sync was paused; stopped before reading further.')
            page=client.get(url)
            for item in page.get('value',[]):
                if '@removed' in item:continue
                message=client.message(item['id'])
                if folder=='sentitems':register_sent(message,client.mailbox)
                else:ingest(message,client.mailbox)
                messages+=1
            continuation=page.get('@odata.nextLink') or page.get('@odata.deltaLink')
            if not continuation:raise ValidationError('Graph did not return a continuation cursor.')
            cursor.delta_url=continuation;cursor.save(update_fields=['delta_url','updated_at'])
            if not page.get('@odata.nextLink'):break
            url=continuation
        else:return {'messages':messages,'limited':True}
    for reply in MailReply.objects.filter(status='review',mailbox=client.mailbox).order_by('received_at')[:500]:apply_reply(reply)
    return {'messages':messages,'logged':MailReply.objects.filter(status='applied',mailbox=client.mailbox).count()}


@transaction.atomic
def review_accounts(scope,version,note,actor):
    require(actor,'admin')
    if not note.strip():raise ValidationError('Record the Accounts review outcome.')
    current=claim(scope,version,actor)
    if not current.accounts_review_pending:raise ValidationError('This record is no longer awaiting Accounts review.')
    current.accounts_review_pending=False;current.accounts_review_since=None
    current.save(update_fields=['accounts_review_pending','accounts_review_since'])
    reports=current.invoice_reports.filter(reviewed_at__isnull=True)
    report_ids=list(reports.values_list('pk',flat=True))
    reports.update(reviewed_at=timezone.now(),reviewed_by=actor,review_note=note.strip())
    audit(current,actor,'accounts_review_completed',{'note':note,'invoice_reports':report_ids,'financial_values_changed':False,'status':current.status})
