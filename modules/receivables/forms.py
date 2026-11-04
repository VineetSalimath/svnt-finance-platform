import re
from datetime import timedelta
from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from .models import Receivable, Retention, Movement, FollowUp, ReminderPolicy
from .access import tracker_users


COMMON_FIELDS = ['customer','customer_code','company','project','reference','invoice_date','po_number','po_date',
    'opening_balance','balance_confirmed','balance_as_of','due_date','due_date_verified','owner','salesperson',
    'source_salesperson','contact_name','contact_email','contact_phone','status','next_follow_up','remarks','source_status',
    'historical_received_amount','historical_received_date']


def suggested_due_date(invoice_date, terms):
    match = re.fullmatch(r'(\d{1,3})\s+days?\s+from\s+(?:the\s+)?(?:date\s+of\s+invoice|invoice\s+date)', terms.strip(), re.I)
    return invoice_date + timedelta(days=int(match.group(1))) if invoice_date and match else None


class ItemForm(forms.ModelForm):
    version = forms.IntegerField(widget=forms.HiddenInput, initial=0)
    date_change_reason = forms.CharField(required=False, label='Reason for changing due / follow-up dates',
                                        widget=forms.Textarea(attrs={'rows':2}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.original_dates = {name:getattr(self.instance,name) for name in ['due_date','next_follow_up']}
        self.fields['owner'].queryset = tracker_users()
        self.fields['salesperson'].queryset = tracker_users()
        self.fields['opening_balance'].label = 'Opening remaining balance (INR)'
        self.fields['balance_confirmed'].label = 'I have verified the remaining balance and its as-of date'
        self.fields['opening_balance'].help_text = 'Import: verify the snapshot balance. Manual entry: enter the remaining balance before payments recorded here.'
        self.fields['historical_received_amount'].label = 'Amount received before opening snapshot (INR)'
        self.fields['historical_received_date'].label = 'Historical amount received date'
        self.fields['source_status'].label = 'Workbook status / additional status notes'
        for name in ['historical_received_amount','historical_received_date','tds','retention_deduction','miscellaneous_charges','miscellaneous_remarks','ld']:
            if name in self.fields:
                self.fields[name].help_text = 'Historical accounting information only. It does not change the remaining balance. Record new payments or balance corrections separately below the record.'
        for field in self.fields.values():
            if isinstance(field, forms.DateField): field.widget = forms.DateInput(attrs={'type':'date'})
            if isinstance(field.widget, forms.Textarea): field.widget.attrs['rows'] = 3
        if self.instance.pk and self.instance.created_at:
            self.fields['version'].initial = self.instance.version
            if self.instance.movements.exists():
                for name in ['opening_balance', 'balance_as_of']:
                    self.fields[name].disabled = True
                    self.fields[name].help_text = 'Payment history exists. Use an audited adjustment to correct the balance.'

    def clean(self):
        d = super().clean()
        changed_dates = any(d.get(name)!=old for name,old in self.original_dates.items() if name in d)
        if self.instance.created_at and changed_dates and not d.get('date_change_reason','').strip():
            self.add_error('date_change_reason','Explain why the due or follow-up date changed. The previous date will be kept in history.')
        if d.get('balance_confirmed') and (d.get('opening_balance') is None or not d.get('balance_as_of')):
            raise ValidationError('A confirmed balance requires an amount and an as-of date.')
        if d.get('due_date_verified') and not d.get('due_date'):
            raise ValidationError('Enter a due date before verifying it.')
        if d.get('balance_as_of') and d['balance_as_of'] > timezone.localdate():
            raise ValidationError('The balance as-of date cannot be in the future.')
        if d.get('status') == 'closed':
            balance = self.instance.balance if self.instance.created_at and self.instance.movements.exists() else d.get('opening_balance')
            if balance != 0 or not d.get('balance_confirmed'):
                raise ValidationError('Confirm a zero remaining balance before closing. Record payments or explained adjustments first.')
        return d


class ReceivableForm(ItemForm):
    class Meta:
        model = Receivable
        fields = COMMON_FIELDS + ['original_invoice_amount','basic_value','gst','payment_terms','po_type','wcc',
                                  'tds','retention_deduction','miscellaneous_charges','miscellaneous_remarks','ld']


class RetentionForm(ItemForm):
    class Meta:
        model = Retention
        fields = COMMON_FIELDS + ['original_retention_amount','voucher_number','voucher_date','account_name',
                                   'release_conditions','release_evidence']


class MovementForm(forms.ModelForm):
    version = forms.IntegerField(widget=forms.HiddenInput)
    class Meta:
        model = Movement
        fields = ['kind','amount','effective_date','reference','note']
        widgets = {'effective_date': forms.DateInput(attrs={'type':'date'}), 'note': forms.Textarea(attrs={'rows':3})}

    def clean(self):
        d = super().clean()
        if d.get('amount') == 0: raise ValidationError('Enter a nonzero amount.')
        if d.get('kind') == 'payment' and d.get('amount') is not None and d['amount'] <= 0:
            raise ValidationError('A payment must be positive.')
        if d.get('effective_date') and d['effective_date'] > timezone.localdate():
            raise ValidationError('Payments and adjustments cannot have future effective dates.')
        return d


class FollowUpForm(forms.ModelForm):
    version = forms.IntegerField(widget=forms.HiddenInput)
    class Meta:
        model = FollowUp
        fields = ['contacted_at','channel','outcome','next_action','next_date']
        widgets = {'contacted_at': forms.DateTimeInput(attrs={'type':'datetime-local'}),
                   'next_date': forms.DateInput(attrs={'type':'date'}),
                   'outcome': forms.Textarea(attrs={'rows':3}), 'next_action': forms.Textarea(attrs={'rows':2})}

    def clean_contacted_at(self):
        value = self.cleaned_data['contacted_at']
        if value > timezone.now(): raise ValidationError('Contact time cannot be in the future.')
        return value


class RescheduleForm(forms.Form):
    version = forms.IntegerField(widget=forms.HiddenInput)
    next_follow_up = forms.DateField(required=False, widget=forms.DateInput(attrs={'type':'date'}))
    reason = forms.CharField(widget=forms.Textarea(attrs={'rows':2}), label='Reason for changing the follow-up date')


class PolicyForm(forms.ModelForm):
    class Meta:
        model = ReminderPolicy
        fields = ['enabled','email_enabled',
                  'team','escalation_enabled','escalation_after_days','managers']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Team and escalation recipients must have access to every record they receive.
        users = [u.pk for u in tracker_users() if u.has_perm('receivables.view_all_tracker')]
        self.fields['team'].queryset = tracker_users().filter(pk__in=users)
        self.fields['managers'].queryset = tracker_users().filter(pk__in=users)

    def clean(self):
        d = super().clean()
        from svnt.outlook_mail import mail_paused
        if mail_paused() and d.get('email_enabled'):
            raise ValidationError('All Finance emails are paused. Keep email delivery disabled until explicitly resumed.')
        if d.get('escalation_enabled') and not d.get('managers'):
            raise ValidationError('Choose management recipients before enabling escalation.')
        return d
