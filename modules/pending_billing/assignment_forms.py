from django import forms
from webapp.models import InternalTeam
from .access import users
from .assignments import staff_label


class AssignmentForm(forms.Form):
    version = forms.IntegerField(widget=forms.HiddenInput)
    people = forms.ModelMultipleChoiceField(queryset=None, required=False, label='Follow-up assigned to (people)', widget=forms.CheckboxSelectMultiple)
    teams = forms.ModelMultipleChoiceField(queryset=None, required=False, label='Follow-up teams', widget=forms.CheckboxSelectMultiple)
    reason = forms.CharField(label='Assignment reason / next action', widget=forms.Textarea(attrs={'rows': 3}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['people'].queryset = users()
        self.fields['people'].label_from_instance = staff_label
        self.fields['people'].help_text = 'Select everyone responsible for this follow-up. All selected recipients appear in To.'
        self.fields['teams'].queryset = InternalTeam.objects.filter(active=True).order_by('name')
