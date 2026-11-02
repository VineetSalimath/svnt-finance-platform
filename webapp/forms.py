from django import forms


class UploadForm(forms.Form):
    bank_account = forms.ChoiceField(required=False, label='Bank account', choices=[('', 'Detect from statement header')])
    bank_file = forms.FileField(label='Bank statement', widget=forms.ClearableFileInput(attrs={'accept': '.xlsx,.xls,.csv'}))
    receivables_file = forms.FileField(label='Grow Smart receivables', widget=forms.ClearableFileInput(attrs={'accept': '.xlsx,.xls,.csv'}))
    allow_rerun = forms.BooleanField(required=False, label='Explicitly rerun previously uploaded files (previously seen receipts will be flagged)')

    def __init__(self, *args, max_file_bytes=10485760, **kwargs):
        super().__init__(*args, **kwargs)
        self.max_file_bytes = min(max_file_bytes, 10485760)

    def clean(self):
        data = super().clean()
        for name in ('bank_file', 'receivables_file'):
            file = data.get(name)
            if file and (file.size == 0 or file.size > self.max_file_bytes):
                self.add_error(name, f'Choose a nonempty file up to {self.max_file_bytes / 1048576:g} MB.')
            if file and file.name.lower().rsplit('.', 1)[-1] not in ('xlsx', 'xls', 'csv'):
                self.add_error(name, 'Use XLSX, XLS or CSV.')
        return data
