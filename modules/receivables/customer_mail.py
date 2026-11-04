"""Reviewed customer statements. Only draft creation is supported; never sending."""
import hashlib
import json
from collections import defaultdict
from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone
from .access import allowed
from .models import CustomerMailProfile, CustomerDraft, Receivable, Retention, ImportLock
from .services import audit

FIXED_CC = ('vineet@svntech.com', 'amcsupport@svntech.com')
SENDER = 'rehman@svntech.com'


def normalize(value): return ' '.join(str(value or '').split()).casefold()


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def require_manage(actor):
    if not allowed(actor,'manage_tracker'): raise PermissionDenied


def addresses(value, *, external=False):
    values=value if isinstance(value,list) else str(value).replace(';',',').replace('\n',',').split(',')
    result=[]
    for value in values:
        address=value.strip().lower()
        if not address: continue
        validate_email(address)
        if external and address.rsplit('@',1)[-1]=='svntech.com':
            raise ValidationError('Customer To addresses must be external customer contacts. Internal colleagues belong in CC.')
        if address not in result: result.append(address)
    if not result or len(result)>20: raise ValidationError('Provide between 1 and 20 verified customer addresses.')
    return sorted(result)


def customer_reason(item,today):
    # Customer due dates are accounting dates, never the internal next-follow-up field.
    if not item.due_date or not item.due_date_verified: return ''
    days=(today-item.due_date).days
    if days==0: return 'reminder'
    if days>0 and days%5==0: return 'overdue'
    return ''


def item_issues(item,profile,today):
    issues=[]
    if item.status!='open': issues.append('Record is on hold, disputed or closed.')
    if not item.balance_confirmed or item.balance is None or item.balance<=0 or not item.balance_as_of or item.balance_as_of>today:
        issues.append('Verify a positive outstanding balance and its snapshot date.')
    if not item.customer or not item.company or not item.reference or not item.po_number:
        issues.append('Company, customer, invoice and PO references are required.')
    if not item.invoice_date or item.invoice_date>today: issues.append('A valid invoice date is required.')
    if not item.due_date or not item.due_date_verified: issues.append('Verify the payment / retention release due date.')
    if not item.owner or not item.owner.is_active or not item.owner.email:
        issues.append('Assign an active project owner with an internal email for CC.')
    elif item.owner.email.rsplit('@',1)[-1].lower()!='svntech.com': issues.append('Owner email must be an SVNTech address.')
    else:
        try:validate_email(item.owner.email)
        except ValidationError:issues.append('Invalid owner email.')
    if item.kind=='retention' and (not item.release_conditions or not item.release_evidence or not item.voucher_number):
        issues.append('Retention requires its voucher, release conditions and release evidence.')
    if not profile: issues.append('No unique enabled, verified customer recipient profile matches this record.')
    else:
        try:
            verified=addresses(profile.to_addresses,external=True)
            if item.contact_email and item.contact_email.strip().lower() not in verified:
                issues.append('Invoice contact differs from the verified customer To list. Review the contact or profile.')
        except ValidationError:issues.append('Customer recipient profile contains invalid addresses.')
    return issues


def candidates(today=None):
    today=today or timezone.localdate()
    profiles=list(CustomerMailProfile.objects.filter(enabled=True))
    groups,blocked=defaultdict(list),[]
    for cls in (Receivable,Retention):
        for item in cls.objects.exclude(status='closed').select_related('owner').prefetch_related('movements'):
            matches=[p for p in profiles if normalize(p.company)==normalize(item.company) and normalize(p.customer)==normalize(item.customer)
                and normalize(p.customer_code)==normalize(item.customer_code)]
            profile=matches[0] if len(matches)==1 else None
            issues=item_issues(item,profile,today)
            reason=customer_reason(item,today)
            if issues:blocked.append({'item':item,'issues':issues});continue
            if reason:groups[(profile.pk,item.owner_id,item.kind)].append((item,reason,profile))
    plans=[]
    for (profile_id,owner_id,kind),entries in groups.items():
        profile=entries[0][2]
        # A single customer statement may list both today's due invoices and invoices on their 5-day follow-up.
        reason='overdue' if any(r=='overdue' for _,r,_ in entries) else 'reminder'
        plans.append(build_plan(profile,[item for item,_,_ in entries],today,reason))
    return plans,blocked


def build_plan(profile,items,today,reason):
    items=sorted(items,key=lambda i:(i.reference,str(i.pk)))
    owner=items[0].owner
    rows=[]
    for item in items:
        rows.append({'id':str(item.pk),'version':item.version,'company':item.company,'customer':item.customer,'customer_code':item.customer_code,
            'kind':item.kind,'invoice':item.reference,'invoice_date':str(item.invoice_date),'po':item.po_number,'po_date':str(item.po_date or ''),
            'outstanding':str(item.balance),'balance_as_of':str(item.balance_as_of),'due_date':str(item.due_date),
            'days_outstanding':(today-item.invoice_date).days,'days_overdue':max(0,(today-item.due_date).days),
            'voucher':getattr(item,'voucher_number',''),'owner':item.owner_id,'owner_email':item.owner.email.strip().lower(),
            'contact_email':item.contact_email,'movement_ids':sorted(str(m.pk) for m in item.movements.all()),
            'release_conditions':getattr(item,'release_conditions',''),'release_evidence':getattr(item,'release_evidence','')})
    to=addresses(profile.to_addresses,external=True)
    cc=sorted(set([*FIXED_CC,owner.email.strip().lower()])-set(to))
    snapshot={'template_version':1,'profile_id':str(profile.pk),'profile_version':profile.version,'to':to,'cc':cc,'rows':rows,'as_of':str(today)}
    key=digest([str(profile.pk),owner.pk,items[0].kind])
    subject=('Request for release of retention amount' if items[0].kind=='retention' else 'Request for release of payments')+' - '+profile.customer
    body=render_to_string('receivables/customer_statement.html',{'rows':rows,'customer':profile.customer,'kind':items[0].kind,
        'as_of':today,'total':sum((i.balance for i in items),Decimal(0))})
    return dict(profile=profile,owner=owner,kind=items[0].kind,reason=reason,scheduled_date=today,active_key=key,cycle_key=digest([key,str(today)]),
        sender=SENDER,to_addresses=to,cc_addresses=cc,subject=subject[:255],body_html=body,snapshot=snapshot)


@transaction.atomic
def prepare_drafts(actor=None,today=None):
    if actor: require_manage(actor)
    # Shared lock prevents concurrent preparations/import commits on PostgreSQL and SQLite.
    ImportLock.objects.filter(pk=1).update(id=1)
    ImportLock.objects.select_for_update().get(pk=1)
    plans,blocked=candidates(today)
    created=0
    for plan in plans:
        if CustomerDraft.objects.filter(cycle_key=plan['cycle_key']).exists():continue
        draft,new=CustomerDraft.objects.get_or_create(active_key=plan['active_key'],defaults=plan)
        if new:
            created+=1;audit(None,actor,'customer_draft_prepared',{'draft':str(draft.pk),'records':len(plan['snapshot']['rows'])})
    return created,len(blocked)


def current_plan(draft,today=None):
    plans,_=candidates(today)
    plan=next((p for p in plans if p['active_key']==draft.active_key),None)
    if not plan:raise ValidationError('This group is no longer eligible. Check balances, due dates, contacts and ownership.')
    return plan


def check_current(draft):
    plan=current_plan(draft)
    if plan['snapshot']!=draft.snapshot or plan['body_html']!=draft.body_html or plan['subject']!=draft.subject:
        raise ValidationError('This draft is stale. Refresh a local draft and review the current balances and recipients again. An Outlook copy must be reviewed in Outlook.')
    return plan


@transaction.atomic
def review_draft(draft_id,actor,note,refresh=False):
    require_manage(actor)
    draft=CustomerDraft.objects.select_for_update().get(pk=draft_id)
    if draft.status!='local' and not (refresh and draft.status in {'failed','blocked'}):
        raise ValidationError('Only local or definitively rejected drafts can be refreshed. Saved or uncertain Outlook copies are never overwritten or automatically retried.')
    if not note.strip():raise ValidationError('Record your recipient and balance verification before approving.')
    plan=current_plan(draft)
    if refresh:
        for name,value in plan.items():setattr(draft,name,value)
        draft.reviewed_by=None;draft.reviewed_at=None;draft.review_note='';draft.status='local';draft.result=''
    else:
        check_current(draft);draft.reviewed_by=actor;draft.reviewed_at=timezone.now();draft.review_note=note.strip()
    draft.save()
    audit(None,actor,'customer_draft_refreshed' if refresh else 'customer_draft_reviewed',{'draft':str(draft.pk),'note':note})
    return draft


def export_draft(draft_id,actor,transport=None):
    require_manage(actor)
    from .draft_transport import DraftTransport, draft_connection
    if not draft_connection()['ready']:raise ValidationError('Outlook draft saving is paused or not configured. Local previews are available.')
    with transaction.atomic():
        draft=CustomerDraft.objects.select_for_update().select_related('profile','owner').get(pk=draft_id)
        if draft.status!='local' or not draft.reviewed_at:raise ValidationError('Review this local draft first. A previous export attempt cannot be repeated.')
        check_current(draft)
        if not CustomerDraft.objects.filter(pk=draft.pk,status='local').update(status='saving',attempted_at=timezone.now()):
            raise ValidationError('Another user already claimed this draft.')
    try:state,result,provider_id,url=(transport or DraftTransport()).create(draft)
    except Exception:state,result,provider_id,url='uncertain','Draft creation outcome uncertain. Check Outlook before resolving this attempt.','',''
    CustomerDraft.objects.filter(pk=draft.pk,status='saving').update(status=state,result=result,outlook_id=provider_id,outlook_url=url)
    audit(None,actor,'customer_draft_export_result',{'draft':str(draft.pk),'state':state,'result':result,'outlook_id':provider_id})
    return state


@transaction.atomic
def resolve_draft(draft_id,actor,note):
    require_manage(actor)
    draft=CustomerDraft.objects.select_for_update().get(pk=draft_id)
    if draft.status=='saving':raise ValidationError('An export is in progress. Verify its outcome before resolving it.')
    if not note.strip():raise ValidationError('Record whether it was sent, discarded or otherwise checked in Outlook.')
    draft.status='resolved';draft.active_key=None;draft.result=note.strip();draft.save(update_fields=['status','active_key','result'])
    audit(None,actor,'customer_draft_resolved',{'draft':str(draft.pk),'note':note,'sent_status':'Not independently verified'})
