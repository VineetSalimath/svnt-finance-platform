from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import render,redirect,get_object_or_404
from django.utils import timezone
from django.template.loader import render_to_string
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods
from svnt.modules import module_required
from .models import CustomerMailProfile,CustomerDraft,ImportLock
from . import customer_mail as service
from .draft_transport import draft_connection
from .views import context
from .services import audit


class ProfileForm(forms.ModelForm):
    recipients=forms.CharField(widget=forms.Textarea(attrs={'rows':2}),label='Verified customer To addresses (comma separated)')
    confirm=forms.BooleanField(label='I verified these recipients are authorized to receive this customer’s invoice details.')
    version=forms.IntegerField(widget=forms.HiddenInput,initial=0)

    class Meta:
        model=CustomerMailProfile
        fields=['company','customer','customer_code','enabled','verification_note']
        widgets={'verification_note':forms.Textarea(attrs={'rows':3})}

    def clean_recipients(self):return service.addresses(self.cleaned_data['recipients'],external=True)

    def clean(self):
        values=super().clean()
        if not values.get('verification_note','').strip():self.add_error('verification_note','Explain how the customer recipients were verified.')
        return values


@never_cache
@module_required('receivables')
@require_http_methods(['GET'])
def sample(request):
    service.require_manage(request.user)
    from datetime import timedelta
    today=timezone.localdate()
    rows=[{'invoice':'SAMPLE/26-27/001','po':'SAMPLE-PO-001','invoice_date':str(today-timedelta(days=40)),
        'outstanding':'75000.00','days_outstanding':40,'due_date':str(today-timedelta(days=5)),'days_overdue':5}]
    body=render_to_string('receivables/customer_statement.html',{'rows':rows,'customer':'Synthetic Example Customer','kind':'receivable','as_of':today,'total':'75000.00'})
    return render(request,'receivables/customer_draft_sample.html',context(request,body=body))


@never_cache
@module_required('receivables')
@require_http_methods(['GET','POST'])
def drafts(request):
    service.require_manage(request.user)
    if request.method=='POST':
        try:
            if request.POST.get('action')!='prepare':raise ValidationError('Unknown draft action.')
            created,blocked=service.prepare_drafts(request.user)
            messages.success(request,f'Prepared {created} local drafts; {blocked} records need data or recipient review. No email sent or saved to Outlook.')
            return redirect('receivables:customer_drafts')
        except ValidationError as exc:messages.error(request,' '.join(exc.messages))
    plans,blocked=service.candidates()
    return render(request,'receivables/customer_drafts.html',context(request,plans=plans,blocked=blocked[:100],blocked_count=len(blocked),
        drafts=CustomerDraft.objects.select_related('profile','owner').order_by('-created_at')[:100],
        profiles=CustomerMailProfile.objects.order_by('company','customer'),connection=draft_connection()))


@never_cache
@module_required('receivables')
@require_http_methods(['GET','POST'])
def profile(request,pk=None):
    service.require_manage(request.user)
    obj=get_object_or_404(CustomerMailProfile,pk=pk) if pk else CustomerMailProfile()
    initial={'recipients':', '.join(obj.to_addresses),'version':obj.version if pk else 0}
    form=ProfileForm(request.POST or None,instance=obj,initial=initial)
    if request.method=='POST' and form.is_valid():
        try:
            with transaction.atomic():
                ImportLock.objects.filter(pk=1).update(id=1)
                ImportLock.objects.select_for_update().get(pk=1)
                if pk and not CustomerMailProfile.objects.filter(pk=pk,version=form.cleaned_data['version']).exists():
                    raise ValidationError('This recipient profile changed. Reload and review again.')
                obj=form.save(commit=False)
                for other in CustomerMailProfile.objects.exclude(pk=obj.pk):
                    if all(service.normalize(getattr(other,f))==service.normalize(getattr(obj,f)) for f in ['company','customer','customer_code']):
                        raise ValidationError('A recipient profile already exists for this exact customer identity. Edit that profile instead.')
                obj.to_addresses=form.cleaned_data['recipients'];obj.verified_by=request.user;obj.verified_at=timezone.now()
                obj.version=form.cleaned_data['version']+1;obj.save()
                audit(None,request.user,'customer_recipients_verified',{'profile':str(obj.pk),'version':obj.version,'to':obj.to_addresses,'note':obj.verification_note})
            return redirect('receivables:customer_drafts')
        except ValidationError as exc:form.add_error(None,exc)
    return render(request,'receivables/form.html',context(request,form=form,title='Verify customer draft recipients'))


@never_cache
@module_required('receivables')
@require_http_methods(['GET','POST'])
def draft_detail(request,pk):
    service.require_manage(request.user)
    draft=get_object_or_404(CustomerDraft.objects.select_related('profile','owner'),pk=pk)
    if request.method=='POST':
        try:
            action=request.POST.get('action');note=request.POST.get('note','')
            if action in {'review','refresh'}:
                if action=='review' and request.POST.get('verified')!='yes':raise ValidationError('Confirm recipients, balances and invoice details before review.')
                service.review_draft(pk,request.user,note,refresh=action=='refresh')
            elif action=='export':service.export_draft(pk,request.user)
            elif action=='resolve':service.resolve_draft(pk,request.user,note)
            else:raise ValidationError('Unknown draft action.')
            return redirect('receivables:customer_draft_detail',pk=pk)
        except ValidationError as exc:messages.error(request,' '.join(exc.messages))
    stale=''
    if draft.active_key:
        try:service.check_current(draft)
        except ValidationError as exc:stale=' '.join(exc.messages)
    return render(request,'receivables/customer_draft_detail.html',context(request,draft=draft,stale=stale,connection=draft_connection()))
