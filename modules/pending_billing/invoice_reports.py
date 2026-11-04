from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from .models import InvoiceReport
from .services import claim,audit
from .access import require


class InvoiceRaisedForm(forms.ModelForm):
    version=forms.IntegerField(widget=forms.HiddenInput)
    class Meta:
        model=InvoiceReport
        fields=['invoice_number','invoice_date','amount']
        labels={'invoice_number':'ERP invoice number','invoice_date':'Invoice date','amount':'Supply basic amount (INR, excluding GST)'}
        widgets={'invoice_date':forms.DateInput(attrs={'type':'date'},format='%Y-%m-%d')}
        help_texts={'amount':'Enter the supply amount billed for this project. Accounts will reconcile it before the pending balance changes.'}

    def clean_invoice_date(self):
        value=self.cleaned_data['invoice_date']
        if value>timezone.localdate():raise forms.ValidationError('Invoice date cannot be in the future.')
        return value


@transaction.atomic
def report_invoice(scope,form,actor):
    require(actor,'followup')
    current=claim(scope,form.cleaned_data['version'],actor,'followup')
    if current.status=='closed' or current.is_sample:
        raise ValidationError('Report invoices only on an open, real project.')
    number=form.cleaned_data['invoice_number'].strip()
    normalized=' '.join(number.split()).upper()
    if InvoiceReport.objects.filter(scope=current,normalized_number=normalized).exists():
        raise ValidationError('This invoice was already reported for this project. Review the existing report; it was not added again.')
    report=InvoiceReport(scope=current,invoice_number=number,normalized_number=normalized,
        invoice_date=form.cleaned_data['invoice_date'],amount=form.cleaned_data['amount'],reported_by=actor)
    report.full_clean();report.save()
    current.accounts_review_pending=True
    current.accounts_review_since=timezone.now()
    current.save(update_fields=['accounts_review_pending','accounts_review_since'])
    audit(current,actor,'invoice_raised_reported',{'report':report.pk,'invoice_number':number,
        'invoice_date':str(report.invoice_date),'supply_basic_amount':str(report.amount),
        'financial_values_changed':False,'status':current.status})
    return report
