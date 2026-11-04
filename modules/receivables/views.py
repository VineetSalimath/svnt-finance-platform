import io
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import urlencode
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from svnt.modules import module_required
from .access import allowed, visible_items, tracker_users, ROLE_PERMISSIONS
from .models import Receivable, Retention, ImportBatch, ReminderPolicy, Notification, Activity
from .forms import ReceivableForm, RetentionForm, MovementForm, FollowUpForm, RescheduleForm, PolicyForm, suggested_due_date
from .services import save_item, add_movement, add_followup, reschedule_followup, audit
from .history import followup_summary
from .importing import preview_import, review_rows, commit_import, refresh_review


def context(request, **kwargs):
    return {'can_manage':allowed(request.user,'manage_tracker'),'can_followup':allowed(request.user,'followup_tracker'),
            'can_admin':allowed(request.user,'admin_tracker'),**kwargs}


def require(user, permission):
    if not allowed(user,permission): raise PermissionDenied


@never_cache
@module_required('receivables')
@require_http_methods(['GET'])
def dashboard(request):
    qs=visible_items(request.user)
    filters=request.GET
    for query,field in [('customer','customer__icontains'),('owner','owner_id'),('salesperson','salesperson_id'),('source_salesperson','source_salesperson__icontains'),('kind','kind'),('status','status')]:
        value=filters.get(query,'').strip()
        if value and (query not in ['owner','salesperson'] or value.isdigit()): qs=qs.filter(**{field:value})
    for query,field in [('due_from','due_date__gte'),('due_to','due_date__lte')]:
        try:
            if filters.get(query): qs=qs.filter(due_date_verified=True,**{field:date.fromisoformat(filters[query])})
        except ValueError: messages.error(request,'Invalid due-date filter.')
    today=timezone.localdate()
    rows=list(qs)
    age=filters.get('age','')
    bands={'1-30':(1,30),'31-60':(31,60),'61-90':(61,90),'90+':(91,999999)}
    if age in bands:
        low,high=bands[age]
        rows=[r for r in rows if r.status!='closed' and r.due_date_verified and r.due_date and low<=(today-r.due_date).days<=high]
    def balance(r): return r.balance if r.balance_confirmed and r.balance is not None else Decimal('0')
    categories={
        'outstanding':lambda r:r.kind=='receivable' and r.status!='closed' and (r.balance is None or r.balance>0),
        'overdue':lambda r:r.kind=='receivable' and r.status!='closed' and r.due_date_verified and r.due_date and r.due_date<today,
        'soon':lambda r:r.status!='closed' and r.due_date_verified and r.due_date and today<=r.due_date<=today+timedelta(days=7),
        'followup':lambda r:r.needs_follow_up,
        'update':lambda r:r.status!='closed' and r.next_follow_up and r.next_follow_up<=today,
        'no_owner':lambda r:r.status!='closed' and not r.owner_id,
        'no_due':lambda r:r.status!='closed' and (not r.due_date or not r.due_date_verified),
        'no_contact':lambda r:r.status!='closed' and not r.contact_email and not r.contact_phone,
        'unverified':lambda r:r.status!='closed' and (not r.balance_confirmed or r.balance is None),
        'retention':lambda r:r.kind=='retention' and r.status!='closed',
        'release':lambda r:r.kind=='retention' and r.status!='closed' and (r.next_follow_up and r.next_follow_up<=today or r.due_date_verified and r.due_date and r.due_date<=today),
    }
    labels={'outstanding':'Outstanding receivables','overdue':'Overdue receivables','soon':'Due in 7 days','followup':'Needs follow-up',
            'update':'Awaiting internal update','no_owner':'No internal owner','no_due':'Due date needs review',
            'no_contact':'Missing customer contact','unverified':'Balance needs review','retention':'Outstanding retentions','release':'Retention release follow-up'}
    cards=[]
    for key,predicate in categories.items():
        group=[r for r in rows if predicate(r)]
        params=filters.copy();params['queue']=key;params.pop('page',None)
        cards.append({'label':labels[key],'count':len(group),'total':sum((balance(r) for r in group),Decimal('0')),
                      'show_total':key in ['outstanding','overdue','retention'],'url':'?'+params.urlencode()})
    selected=filters.get('queue','')
    if selected in categories: rows=[r for r in rows if categories[selected](r)]
    page=Paginator(rows,50).get_page(filters.get('page'))
    params=filters.copy(); params.pop('page',None)
    return render(request,'receivables/dashboard.html',context(request,cards=cards,page=page,filters=filters,users=tracker_users(),
        selected_label=labels.get(selected,'All records'),last_updated=qs.order_by('-updated_at').values_list('updated_at',flat=True).first(),
        page_query=params.urlencode(),total=sum((balance(r) for r in rows),Decimal('0')),row_count=len(rows)))


@never_cache
@module_required('receivables')
@require_http_methods(['GET'])
def detail(request, pk):
    item=get_object_or_404(visible_items(request.user),pk=pk)
    specific=item.receivable if item.kind=='receivable' else item.retention
    suggestion=suggested_due_date(item.invoice_date,specific.payment_terms) if item.kind=='receivable' else None
    history=followup_summary(item)
    form_cls=ReceivableForm if item.kind=='receivable' else RetentionForm
    field_labels={name:field.label for name,field in form_cls(instance=specific).fields.items()}
    editable_details=[{'name':name,'label':field_labels[name],'value':getattr(specific,name)} for name in field_labels
                      if name not in ['version','date_change_reason']]
    for field in editable_details:
        value=field['value']
        field['missing']=value is None or value==''
        if isinstance(value,bool): field['value']='Yes' if value else 'No'
    return render(request,'receivables/detail.html',context(request,item=item,specific=specific,suggestion=suggestion,
        followup_form=FollowUpForm(initial={'version':item.version,'contacted_at':timezone.localtime().strftime('%Y-%m-%dT%H:%M')}),
        movement_form=MovementForm(initial={'version':item.version,'effective_date':timezone.localdate()}),
        reschedule_form=RescheduleForm(initial={'version':item.version,'next_follow_up':item.next_follow_up}),
        followup_stats=history,followup_page=Paginator(history['entries'],20).get_page(request.GET.get('followup_page')),
        date_history=Paginator(item.date_changes.select_related('actor'),30).get_page(request.GET.get('date_page')),
        editable_details=editable_details,
        activities=Paginator(item.activities.select_related('actor'),50).get_page(request.GET.get('history_page')),source=getattr(item,'source_row',None),
        import_sources=item.source_rows.select_related('batch').order_by('-batch__committed_at','-pk')))


@never_cache
@module_required('receivables')
@require_http_methods(['GET','POST'])
def edit(request, kind=None, pk=None):
    require(request.user,'manage_tracker')
    item=get_object_or_404(visible_items(request.user),pk=pk) if pk else None
    kind=item.kind if item else kind
    if kind not in ['receivable','retention']: raise PermissionDenied
    cls=ReceivableForm if kind=='receivable' else RetentionForm
    instance=(item.receivable if kind=='receivable' else item.retention) if item else None
    form=cls(request.POST if request.method=='POST' else None,instance=instance)
    if request.method=='POST' and form.is_valid():
        try:
            obj=save_item(form,request.user,kind,item)
            return redirect('receivables:detail',pk=obj.pk)
        except ValidationError as exc: form.add_error(None,exc)
    return render(request,'receivables/form.html',context(request,form=form,title=('Edit ' if item else 'Add ')+kind,item=item))


@module_required('receivables')
@require_POST
def movement(request, pk):
    require(request.user,'manage_tracker')
    item=get_object_or_404(visible_items(request.user),pk=pk)
    form=MovementForm(request.POST)
    if form.is_valid():
        try: add_movement(item,form,request.user); return redirect('receivables:detail',pk=pk)
        except ValidationError as exc: form.add_error(None,exc)
    return render(request,'receivables/form.html',context(request,form=form,title='Record payment or adjustment',item=item),status=400)


@module_required('receivables')
@require_POST
def followup(request, pk):
    require(request.user,'followup_tracker')
    item=get_object_or_404(visible_items(request.user),pk=pk)
    form=FollowUpForm(request.POST)
    if form.is_valid():
        try: add_followup(item,form,request.user); return redirect('receivables:detail',pk=pk)
        except ValidationError as exc: form.add_error(None,exc)
    return render(request,'receivables/form.html',context(request,form=form,title='Record customer follow-up',item=item),status=400)


@module_required('receivables')
@require_POST
def reschedule(request, pk):
    require(request.user,'followup_tracker')
    item=get_object_or_404(visible_items(request.user),pk=pk)
    form=RescheduleForm(request.POST)
    if form.is_valid():
        try:
            reschedule_followup(item,form,request.user)
            return redirect('receivables:detail',pk=pk)
        except ValidationError as exc: form.add_error(None,exc)
    return render(request,'receivables/form.html',context(request,form=form,title='Change follow-up date',item=item),status=400)


@never_cache
@module_required('receivables')
@require_http_methods(['GET','POST'])
def imports(request):
    require(request.user,'manage_tracker')
    if request.method=='POST':
        upload=request.FILES.get('workbook')
        try:
            mode=request.POST.get('input_kind','workbook')
            options={'snapshot_date':request.POST.get('snapshot_date') or None}
            if mode=='paste':
                batch=preview_import(request.POST.get('pasted_data',''),'Pasted Excel cells.tsv',request.user,
                    input_kind='paste',kind=request.POST.get('kind'),**options)
            elif mode=='workbook':
                if not upload or not upload.name.lower().endswith('.xlsx'): raise ValidationError('Choose an XLSX workbook.')
                if upload.size>10*1024*1024: raise ValidationError('Workbook exceeds 10 MB.')
                batch=preview_import(upload.read(),upload.name,request.user,**options)
            else: raise ValidationError('Choose upload or paste.')
            return redirect('receivables:import_review',pk=batch.pk)
        except ValidationError as exc: messages.error(request,' '.join(exc.messages))
    return render(request,'receivables/imports.html',context(request,batches=ImportBatch.objects.order_by('-created_at')[:30],
        pasted_data=request.POST.get('pasted_data',''),paste_kind=request.POST.get('kind','receivable')))


@never_cache
@module_required('receivables')
@require_http_methods(['GET','POST'])
def import_review(request, pk):
    require(request.user,'manage_tracker')
    batch=get_object_or_404(ImportBatch,pk=pk)
    if request.method=='POST':
        try:
            if request.POST.get('action')=='commit':
                if request.POST.get('acknowledge')!='yes': raise ValidationError('Confirm that you reviewed the decisions and remaining issues.')
                count=commit_import(batch,request.user); messages.success(request,f'Applied {count} reviewed rows. Matched records were updated in place. Verify balances, dates and assignments before use.')
            elif request.POST.get('action')=='refresh':
                refresh_review(batch,request.user);messages.success(request,'Validation refreshed. Review decisions have been reset against the current records.')
            elif request.POST.get('action')=='approve_valid':
                count=review_rows(batch,request.user,disposition='include',note='Approved valid rows after reviewing the import preview.')
                messages.success(request,f'Approved {count} valid rows. Rows with issues remain for review.')
            else:
                row_id=request.POST.get('row_id')
                if row_id and not row_id.isdigit(): raise ValidationError('Invalid source row.')
                count=review_rows(batch,request.user,int(row_id) if row_id else None,request.POST.get('disposition',''),request.POST.get('note',''))
                messages.success(request,f'Reviewed {count} rows.')
            return redirect('receivables:import_review',pk=pk)
        except ValidationError as exc: messages.error(request,' '.join(exc.messages))
    rows=list(batch.rows.all())
    counts={action:sum(row.plan.get('action')==action for row in rows) for action in ['create','update','unchanged']}
    eligible=sum(row.bulk_eligible and row.disposition=='pending' for row in rows)
    needs_refresh=any(row.kind and not row.plan for row in rows)
    selected=request.GET.get('show','transactions')
    if selected=='pending': rows=[row for row in rows if row.disposition=='pending']
    elif selected=='issues': rows=[row for row in rows if row.kind and not row.bulk_eligible]
    elif selected!='all': rows=[row for row in rows if row.kind];selected='transactions'
    page=Paginator(rows,40).get_page(request.GET.get('page'))
    return render(request,'receivables/import_review.html',context(request,batch=batch,page=page,selected=selected,counts=counts,eligible=eligible,needs_refresh=needs_refresh,
        pending=batch.rows.filter(disposition='pending').count(),included=batch.rows.filter(disposition='include').count(),
        excluded=batch.rows.filter(disposition='exclude').count(),reference_count=batch.rows.filter(disposition='reference').count()))


@never_cache
@module_required('receivables')
@require_http_methods(['GET','POST'])
def settings_view(request):
    require(request.user,'admin_tracker')
    policy=ReminderPolicy.objects.filter(pk=1).first() or ReminderPolicy(pk=1)
    form=PolicyForm(request.POST if request.method=='POST' and request.POST.get('action')=='policy' else None,instance=policy)
    if request.method=='POST':
        if request.POST.get('action')=='role':
            user=get_object_or_404(get_user_model(),pk=request.POST.get('user'))
            role=request.POST.get('role')
            if role not in [*ROLE_PERMISSIONS,'none']: raise PermissionDenied
            with transaction.atomic():
                call_command('set_tracker_role',user=user.username,role=role,stdout=io.StringIO())
                audit(None,request.user,'role_changed_by_admin',{'user_id':user.pk,'role':role})
            messages.success(request,'Tracker role updated. Other grants and superuser privileges still apply.')
            return redirect('receivables:settings')
        if form.is_valid():
            with transaction.atomic():
                form.save()
                audit(None,request.user,'reminder_policy_changed',{k:str(v) for k,v in form.cleaned_data.items()})
            messages.success(request,'Internal reminder settings saved. Server scheduling and email credentials are configured separately.')
            return redirect('receivables:settings')
    from . import outlook
    from .notifications import outlook_selected
    return render(request,'receivables/settings.html',context(request,form=form,roles=ROLE_PERMISSIONS,
        mail_connection=outlook.configuration() if outlook_selected() else None,
        company_users=get_user_model().objects.filter(is_active=True),audit=Activity.objects.filter(item__isnull=True)[:30]))


@never_cache
@module_required('receivables')
@require_http_methods(['GET'])
def notifications(request):
    qs=Notification.objects.filter(item__in=visible_items(request.user)).select_related('item','recipient').order_by('-created_at')
    if not allowed(request.user,'view_all_tracker'): qs=qs.filter(recipient=request.user)
    return render(request,'receivables/notifications.html',context(request,page=Paginator(qs,50).get_page(request.GET.get('page'))))


@never_cache
@module_required('receivables')
@require_POST
def customer_draft(request, pk):
    require(request.user,'followup_tracker')
    item=get_object_or_404(visible_items(request.user),pk=pk)
    if request.POST.get('verified')!='yes' or not item.customer or not item.reference or not item.contact_email or not item.balance_confirmed or item.balance is None:
        messages.error(request,'Verify the customer, reference, email and remaining balance before creating a draft.')
        return redirect('receivables:detail',pk=pk)
    body=f'To: {item.contact_email}\nSubject: Follow-up on {item.reference}\n\nDear {item.contact_name or item.customer},\n\nCould you please share an update on reference {item.reference}? Our verified remaining balance is INR {item.balance:,.2f}. Please let us know the expected next step and timing.\n\nThank you,\nSVNT Infotech'
    audit(item,request.user,'customer_draft_created',{'recipient':item.contact_email,'content':body,'verified_by_user':True})
    return render(request,'receivables/draft.html',context(request,item=item,draft=body))
