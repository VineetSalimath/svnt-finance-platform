import json
from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction,IntegrityError
from django.shortcuts import render,redirect,get_object_or_404
from django.views.decorators.http import require_http_methods
from django.views.decorators.cache import never_cache
from svnt.modules import module_required
from .access import require,visible_scopes
from .models import MailReply,Scope
from .views import context,error_message
from .forms import ReasonForm
from .replies import apply_reply,review_accounts
from .verification import confirm_snapshot,verification_issues
from .services import audit
from .graph_mail import sync_enabled


class SnapshotForm(forms.Form):
    scopes=forms.ModelMultipleChoiceField(queryset=Scope.objects.none(),widget=forms.CheckboxSelectMultiple,label='Records covered by this verified workbook snapshot')
    snapshot_date=forms.DateField(widget=forms.DateInput(attrs={'type':'date'}),label='Invoice totals are complete through')
    evidence=forms.CharField(widget=forms.Textarea(attrs={'rows':2}),label='Source / verification confirmation')
    confirmed=forms.BooleanField(label='These opening invoice totals and the snapshot date have already been verified')
    versions=forms.CharField(widget=forms.HiddenInput)
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        eligible=[s for s in Scope.objects.filter(supply_verified=False,is_sample=False).select_related('owner') if not verification_issues(s)]
        self.fields['scopes'].queryset=Scope.objects.filter(pk__in=[s.pk for s in eligible]).select_related('owner')
        self.fields['scopes'].label_from_instance=lambda s:f'{s.project_no} · {s.owner.get_full_name() if s.owner else "Unassigned"}'
        self.fields['versions'].initial=json.dumps({str(s.pk):s.version for s in eligible})
    def clean_versions(self):
        try:
            value=json.loads(self.cleaned_data['versions'])
            if not isinstance(value,dict):raise ValueError()
            return value
        except (ValueError,TypeError):raise forms.ValidationError('Reload this review page.')


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET','POST'])
def snapshots(request):
    require(request.user,'admin')
    form=SnapshotForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        try:
            versions={str(s.pk):form.cleaned_data['versions'].get(str(s.pk),-1) for s in form.cleaned_data['scopes']}
            count=confirm_snapshot(versions,form.cleaned_data['snapshot_date'],form.cleaned_data['evidence'],request.user)
            messages.success(request,f'{count} opening snapshots confirmed. Unchanged imports retain this verification. No email sent.')
            return redirect('pending_billing:dashboard')
        except (ValidationError,ValueError,TypeError) as exc:form.add_error(None,error_message(exc))
    return render(request,'pending_billing/form.html',context(request,form=form,title='Confirm verified workbook balances once'))


class ReplyReviewForm(forms.Form):
    action=forms.ChoiceField(choices=[('match','Log against selected project'),('ignore','Ignore this reply')])
    scope=forms.ModelChoiceField(queryset=Scope.objects.none(),required=False)
    reason=forms.CharField(widget=forms.Textarea(attrs={'rows':2}))
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields['scope'].queryset=Scope.objects.filter(is_sample=False).exclude(status='closed')
        self.fields['scope'].label_from_instance=lambda s:f'{s.project_no} · {s.customer_po_number}'
    def clean(self):
        data=super().clean()
        if data.get('action')=='match' and not data.get('scope'):raise forms.ValidationError('Choose the project this reply concerns.')
        return data


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET'])
def inbox(request):
    require(request.user,'admin')
    from django.core.paginator import Paginator
    return render(request,'pending_billing/reply_inbox.html',context(request,
        page=Paginator(MailReply.objects.filter(status='review'),30).get_page(request.GET.get('page')),
        sync_enabled=sync_enabled()))


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET','POST'])
def reply_review(request,pk):
    require(request.user,'admin')
    reply=get_object_or_404(MailReply,pk=pk)
    form=ReplyReviewForm(request.POST or None)
    if request.method=='POST' and form.is_valid():
        try:
            with transaction.atomic():
                reply=MailReply.objects.select_for_update().get(pk=pk)
                if reply.status!='review':raise ValidationError('Reply already reviewed.')
                if form.cleaned_data['action']=='ignore':
                    from django.utils import timezone
                    reply.status='ignored';reply.reason=form.cleaned_data['reason'];reply.reviewed_by=request.user;reply.reviewed_at=timezone.now();reply.save()
                elif not apply_reply(reply,request.user,form.cleaned_data['scope']):
                    raise ValidationError('Reply could not be applied. Check its text and selected project.')
                audit(form.cleaned_data.get('scope'),request.user,'reply_reviewed',{'reply':reply.pk,'action':form.cleaned_data['action'],'reason':form.cleaned_data['reason']})
            messages.success(request,'Reply review saved. No email sent.')
            return redirect('pending_billing:reply_inbox')
        except ValidationError as exc:form.add_error(None,error_message(exc))
    return render(request,'pending_billing/reply_review.html',context(request,form=form,reply=reply))


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET','POST'])
def accounts_review(request,pk):
    require(request.user,'admin')
    scope=get_object_or_404(visible_scopes(request.user),pk=pk)
    form=ReasonForm(request.POST or None,initial={'version':scope.version})
    if request.method=='POST' and form.is_valid():
        try:
            review_accounts(scope,form.cleaned_data['version'],form.cleaned_data['reason'],request.user)
            messages.success(request,'Accounts review recorded. Open records resume normal reminders when mail is enabled; balances and closure are unchanged.')
            return redirect('pending_billing:detail',pk=scope.pk)
        except ValidationError as exc:form.add_error(None,error_message(exc))
    return render(request,'pending_billing/accounts_review.html',context(request,form=form,scope=scope,
        reports=scope.invoice_reports.filter(reviewed_at__isnull=True).select_related('reported_by')))


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET','POST'])
def invoice_raised(request,pk):
    require(request.user,'followup')
    from .invoice_reports import InvoiceRaisedForm,report_invoice
    scope=get_object_or_404(visible_scopes(request.user),pk=pk)
    form=InvoiceRaisedForm(request.POST or None,initial={'version':scope.version})
    if request.method=='POST' and form.is_valid():
        try:
            report_invoice(scope,form,request.user)
            messages.success(request,'Invoice reported. Manager reminders are on hold until Accounts reviews it. The project remains open and its balance is unchanged. No email sent.')
            return redirect('pending_billing:detail',pk=scope.pk)
        except (ValidationError,IntegrityError) as exc:form.add_error(None,error_message(exc))
    return render(request,'pending_billing/invoice_raised.html',context(request,scope=scope,form=form))
