from django import forms
from django.core.exceptions import ValidationError
from webapp.models import InternalTeam
from .access import users
from .assignments import staff_label


class AssignmentForm(forms.Form):
    version = forms.IntegerField(widget=forms.HiddenInput)
    person = forms.ModelChoiceField(queryset=None, required=False, label='Follow-up assigned to (person)')
    team = forms.ModelChoiceField(queryset=None, required=False, label='Or assign to a team')
    reason = forms.CharField(label='Assignment reason / next action', widget=forms.Textarea(attrs={'rows': 3}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['person'].queryset = users()
        self.fields['person'].label_from_instance = staff_label
        self.fields['team'].queryset = InternalTeam.objects.filter(active=True).order_by('name')

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('person') and cleaned.get('team'):
            raise ValidationError('Choose either a person or a team, not both.')
        return cleaned
