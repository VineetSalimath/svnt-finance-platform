from decimal import Decimal
import uuid
from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from .models import Scope, FollowUp, Adjustment, ReminderPolicy, COMPONENTS
from .access import users
from .receivables_gateway import invoices

SCOPE_FIELDS = ['project_no', 'financial_year', 'company', 'customer', 'customer_po_number', 'po_date', 'project_name',
    'project_type', 'supply_po', 'service_po', 'opening_supply_billed', 'opening_as_of',
    'supply_verified', 'salesperson', 'source_salesperson', 'owner', 'source_followup_person',
    'status', 'source_status', 'blocker', 'last_follow_up', 'last_outcome', 'next_follow_up', 'expected_billing_date', 'remarks', 'pm_remarks']
FINANCIAL_FIELDS = ['project_type', 'supply_po', 'service_po', 'opening_supply_billed', 'opening_service_billed', 'opening_as_of']


def style(form):
    for field in form.fields.values():
        if isinstance(field, forms.DateField): field.widget = forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'})
        if isinstance(field.widget, forms.Textarea): field.widget.attrs['rows'] = 3


class ScopeForm(forms.ModelForm):
    version = forms.IntegerField(initial=0, widget=forms.HiddenInput)
    reason = forms.CharField(label='Reason / verification evidence', widget=forms.Textarea(attrs={'rows': 2}))
    class Meta:
        model = Scope
        fields = SCOPE_FIELDS

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['owner'].queryset = users()
        self.fields['salesperson'].queryset = users()
        from .assignments import staff_label
        for field in ['owner', 'salesperson']:
            self.fields[field].label_from_instance = staff_label
        self.fields['owner'].label = 'Project owner (accountable salesperson)'
        self.fields['owner'].help_text = 'Follow-up assignment is separate and can be changed on the record page.'
        self.fields['salesperson'].label = 'Salesperson attribution (if different)'
        for field in ['source_salesperson', 'source_followup_person']:
            self.fields[field].disabled = True
            self.fields[field].help_text = 'Original workbook value, retained for source history. Use the owner and follow-up assignment controls.'
        self.fields['customer_po_number'].label = 'Customer PO Number'
        self.fields['service_po'].label = 'SITC service PO basic (reference only)'
        self.fields['service_po'].help_text = 'Retained for context. This tracker calculates pending supply billing only.'
        for key in ['supply']:
            self.fields[f'opening_{key}_billed'].help_text = 'Basic value already invoiced at the opening date. Enter 0 only if verified as no prior billing.'
            self.fields[key+'_verified'].label = f'I verified {key} PO, opening invoices and snapshot date'
        self.fields['opening_as_of'].help_text = 'Historical invoice links dated on/before this date must replace opening billed value.'
        self.fields['next_follow_up'].help_text = 'Optional when an expected billing date is set. Use this for a separate follow-up reminder.'
        self.fields['last_outcome'].help_text = 'Existing workbook remarks are used when this is blank; no need to enter the same note again.'
        if self.instance.created_at:
            self.fields['version'].initial = self.instance.version
        style(self)

    def clean(self):
        d = super().clean()
        for key in ['supply']:
            if d.get(key+'_verified'):
                if d.get(key+'_po') is None or d.get('opening_'+key+'_billed') is None or not d.get('opening_as_of'):
                    raise ValidationError('Verified components require PO basic, opening billed basic and opening as-of date.')
                if d['opening_'+key+'_billed'] > d[key+'_po']:
                    raise ValidationError('Opening billed value exceeds the PO. Resolve the source discrepancy first.')
        if d.get('project_type') == 'supply' and d.get('service_po') not in (None, 0):
            raise ValidationError('Choose SITC to record service values.')
        if any(d.get(f) and d[f] > timezone.localdate() for f in ['opening_as_of', 'last_follow_up']):
            raise ValidationError('Opening and last follow-up dates cannot be in the future.')
        return d


class FollowUpForm(forms.ModelForm):
    version = forms.IntegerField(widget=forms.HiddenInput)
    class Meta:
        model = FollowUp
        fields = ['followed_up_on', 'outcome', 'blocker', 'next_action', 'next_date']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs); style(self)

    def clean_followed_up_on(self):
        value = self.cleaned_data['followed_up_on']
        if value > timezone.localdate(): raise ValidationError('Follow-up cannot be in the future.')
        return value


class AdjustmentForm(forms.ModelForm):
    version = forms.IntegerField(widget=forms.HiddenInput)
    class Meta:
        model = Adjustment
        fields = ['component', 'amount', 'effective_date', 'reason']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs); style(self)
        self.fields['component'].choices = COMPONENTS[:1]
        self.fields['component'].initial = 'supply'
        self.fields['amount'].help_text = 'Signed change to billing-scope value. Negative for approved short closure. No deletion of history.'

    def clean(self):
        d = super().clean()
        if d.get('amount') == 0: raise ValidationError('Enter a nonzero adjustment.')
        if d.get('effective_date') and d['effective_date'] > timezone.localdate(): raise ValidationError('Future adjustments are not supported.')
        return d


class InvoiceChoice(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return f'{obj.reference} | {obj.customer} | PO {obj.po_number} | Basic {obj.basic_value} | {obj.pk}'


class LinkForm(forms.Form):
    version = forms.IntegerField(widget=forms.HiddenInput)
    invoice = InvoiceChoice(queryset=None)
    component = forms.ChoiceField(choices=COMPONENTS[:1], initial='supply')
    amount = forms.DecimalField(max_digits=19, decimal_places=2, min_value=Decimal('0.01'), label='Supply basic value allocated to this scope')
    replaces_opening = forms.BooleanField(required=False, label='This invoice is already included in the verified opening billed value')
    confirmed = forms.BooleanField(label='I confirm this invoice, customer PO and supply-only allocation, excluding service value and GST')
    reason = forms.CharField(widget=forms.Textarea(attrs={'rows': 2}), label='Allocation evidence / reason')

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['invoice'].queryset = invoices(user).order_by('reference')


class ReasonForm(forms.Form):
    version = forms.IntegerField(widget=forms.HiddenInput)
    reason = forms.CharField(widget=forms.Textarea(attrs={'rows': 2}))


class PolicyForm(forms.ModelForm):
    class Meta:
        model = ReminderPolicy
        fields = ['enabled', 'email_enabled', 'send_after', 'summary_weekday', 'overdue_interval_days']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['enabled'].label = 'Enable internal reminders'
        self.fields['email_enabled'].label = 'Enable Outlook emails'
        self.fields['send_after'].label = 'Send emails after (Asia/Kolkata)'
        self.fields['send_after'].widget = forms.TimeInput(format='%H:%M', attrs={'type': 'time'})
        self.fields['summary_weekday'].label = 'Weekly summary day'
        self.fields['overdue_interval_days'].label = 'Overdue follow-up interval (calendar days)'
        self.fields['overdue_interval_days'].help_text = 'First follow-up this many days after the earliest overdue date; repeats at the same interval until dates are updated or the record is closed.'


class TestEmailForm(forms.Form):
    recipient = forms.ModelChoiceField(queryset=None, label='Internal test recipient')
    confirmed = forms.BooleanField(label='Send one test email to this staff member (no project data)')
    request_key = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['recipient'].queryset = users().exclude(email='')
        self.fields['recipient'].label_from_instance = lambda user: f'{user.get_username()} — {user.email}'
