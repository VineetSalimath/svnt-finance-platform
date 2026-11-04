import uuid
from datetime import time
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


class WorkItem(models.Model):
    KINDS = [('receivable', 'Receivable'), ('retention', 'Retention')]
    STATUSES = [('open', 'Open'), ('on_hold', 'On hold'), ('disputed', 'Disputed'), ('closed', 'Closed')]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=12, choices=KINDS)
    customer = models.CharField(max_length=240, blank=True)
    customer_code = models.CharField(max_length=100, blank=True)
    company = models.CharField(max_length=160, blank=True)
    project = models.CharField(max_length=200, blank=True)
    reference = models.CharField(max_length=180, blank=True)
    invoice_date = models.DateField(null=True, blank=True)
    po_number = models.CharField(max_length=240, blank=True)
    po_date = models.DateField(null=True, blank=True)
    currency = models.CharField(max_length=3, default='INR', editable=False)
    opening_balance = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True,
                                          validators=[MinValueValidator(0)])
    balance_confirmed = models.BooleanField(default=False)
    balance_as_of = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    due_date_verified = models.BooleanField(default=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                              related_name='owned_receivables')
    salesperson = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name='assigned_receivables')
    source_salesperson = models.CharField(max_length=200, blank=True)
    contact_name = models.CharField(max_length=200, blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=12, choices=STATUSES, default='open')
    next_follow_up = models.DateField(null=True, blank=True)
    remarks = models.TextField(blank=True)
    source_status = models.TextField(blank=True)
    historical_received_amount = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True,
                                                      validators=[MinValueValidator(0)])
    historical_received_date = models.DateField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now_add=True)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        ordering = ['-updated_at']
        permissions = [
            ('access_tracker', 'Access receivables tracker'),
            ('view_all_tracker', 'View all tracker records'),
            ('manage_tracker', 'Manage all tracker records and imports'),
            ('admin_tracker', 'Administer tracker roles and notifications'),
            ('followup_tracker', 'Log customer follow-ups'),
        ]
        indexes = [models.Index(fields=['status', 'due_date']), models.Index(fields=['next_follow_up'])]
        constraints = [models.CheckConstraint(condition=models.Q(opening_balance__gte=0) |
                                              models.Q(opening_balance__isnull=True), name='tracker_nonnegative_opening')]

    @property
    def source_row(self):
        return max(self.source_rows.all(), key=lambda row: (row.batch.committed_at or row.batch.created_at, row.pk), default=None)

    @property
    def balance(self):
        if self.opening_balance is None:
            return None
        events = list(self.movements.all())
        return self.opening_balance + sum((e.amount if e.kind == 'adjustment' else -e.amount for e in events), Decimal('0'))

    @property
    def invoice_age_days(self):
        return (timezone.localdate() - self.invoice_date).days if self.invoice_date else None

    @property
    def issues(self):
        issues = []
        if not self.customer: issues.append('Missing customer')
        if not self.reference: issues.append('Missing invoice/reference')
        if not self.owner_id: issues.append('No internal owner')
        if not self.due_date or not self.due_date_verified: issues.append('Missing or unverified due date')
        if not self.contact_email and not self.contact_phone: issues.append('Missing customer contact')
        if not self.balance_confirmed or self.opening_balance is None: issues.append('Balance needs review')
        if not self.next_follow_up: issues.append('No next follow-up date')
        return issues

    @property
    def needs_follow_up(self):
        today = timezone.localdate()
        return self.status != 'closed' and (bool(self.issues) or
            bool(self.next_follow_up and self.next_follow_up <= today) or
            bool(self.due_date_verified and self.due_date and self.due_date <= today))


class Receivable(WorkItem):
    original_invoice_amount = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True,
                                                  validators=[MinValueValidator(0)])
    basic_value = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True)
    gst = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True)
    payment_terms = models.TextField(blank=True)
    po_type = models.CharField(max_length=100, blank=True)
    wcc = models.TextField(blank=True)
    tds = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    retention_deduction = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    miscellaneous_charges = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True)
    miscellaneous_remarks = models.TextField(blank=True)
    ld = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])


class Retention(WorkItem):
    original_retention_amount = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True,
                                                    validators=[MinValueValidator(0)])
    voucher_number = models.CharField(max_length=180, blank=True)
    voucher_date = models.DateField(null=True, blank=True)
    account_name = models.CharField(max_length=160, blank=True)
    release_conditions = models.TextField(blank=True)
    release_evidence = models.TextField(blank=True)


class Movement(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    item = models.ForeignKey(WorkItem, on_delete=models.PROTECT, related_name='movements')
    kind = models.CharField(max_length=12, choices=[('payment', 'Payment'), ('adjustment', 'Adjustment')])
    amount = models.DecimalField(max_digits=19, decimal_places=2)
    effective_date = models.DateField()
    reference = models.CharField(max_length=200, blank=True)
    note = models.TextField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)


class FollowUp(models.Model):
    item = models.ForeignKey(WorkItem, on_delete=models.PROTECT, related_name='followups')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    contacted_at = models.DateTimeField()
    channel = models.CharField(max_length=20, choices=[('phone', 'Phone'), ('email', 'Email'),
                                                      ('whatsapp', 'WhatsApp'), ('meeting', 'Meeting'), ('other', 'Other')])
    outcome = models.TextField()
    next_action = models.TextField()
    next_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-contacted_at', '-pk']


class DateChange(models.Model):
    item = models.ForeignKey(WorkItem, on_delete=models.PROTECT, related_name='date_changes')
    field = models.CharField(max_length=30, choices=[('due_date', 'Due / release date'),
                                                   ('next_follow_up', 'Next follow-up date')])
    previous_date = models.DateField(null=True)
    previous_date_known = models.BooleanField(default=True)
    new_date = models.DateField(null=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    changed_at = models.DateTimeField(default=timezone.now)
    change_time_known = models.BooleanField(default=True)
    reason = models.TextField()
    source = models.CharField(max_length=30)
    activity = models.ForeignKey('Activity', null=True, on_delete=models.PROTECT, related_name='date_changes')

    class Meta:
        ordering = ['-changed_at', '-pk']
        constraints = [models.UniqueConstraint(fields=['activity','field'], name='one_date_change_per_activity_field')]


class Activity(models.Model):
    item = models.ForeignKey(WorkItem, null=True, on_delete=models.PROTECT, related_name='activities')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT)
    action = models.CharField(max_length=60)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-pk']


class ImportBatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    filename = models.CharField(max_length=240)
    sha256 = models.CharField(max_length=64, db_index=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    committed_at = models.DateTimeField(null=True)
    mappings = models.JSONField(default=dict)
    warnings = models.JSONField(default=list)
    input_kind = models.CharField(max_length=12, default='workbook')
    snapshot_date = models.DateField(null=True, blank=True)


class ImportRow(models.Model):
    batch = models.ForeignKey(ImportBatch, on_delete=models.PROTECT, related_name='rows')
    sheet = models.CharField(max_length=100)
    row_number = models.PositiveIntegerField()
    kind = models.CharField(max_length=12, blank=True)
    raw = models.JSONField(default=dict)
    proposed = models.JSONField(default=dict)
    issues = models.JSONField(default=list)
    disposition = models.CharField(max_length=12, default='pending', choices=[('pending', 'Pending'),
                                    ('include', 'Include'), ('exclude', 'Exclude'), ('reference', 'Reference only')])
    review_note = models.TextField(blank=True)
    item = models.ForeignKey(WorkItem, null=True, on_delete=models.PROTECT, related_name='source_rows')
    plan = models.JSONField(default=dict)

    @property
    def review_issues(self):
        optional = {'Missing due date', 'Missing customer contact', 'Internal owner needs assignment',
                    'Balance needs review; historical receipts are not deducted again', 'Due date needs verification'}
        return [issue for issue in self.issues if issue not in optional]

    @property
    def bulk_eligible(self):
        return bool(self.kind and self.plan) and not self.review_issues and not self.plan.get('blocked')

    class Meta:
        ordering = ['sheet', 'row_number']
        constraints = [models.UniqueConstraint(fields=['batch','sheet','row_number'], name='unique_import_source_row')]


class ImportLock(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)


class ReminderPolicy(models.Model):
    name = models.CharField(max_length=100, default='Internal follow-up')
    enabled = models.BooleanField(default=False)
    before_days = models.PositiveIntegerField(default=0)
    overdue_interval_days = models.PositiveIntegerField(default=5, validators=[MinValueValidator(1)])
    followup_interval_days = models.PositiveIntegerField(default=5, validators=[MinValueValidator(1)])
    summary_weekday = models.PositiveSmallIntegerField(default=4)
    send_after = models.TimeField(default=time(9,30))
    required_cc = models.TextField(default='vineet@svntech.com,amcsupport@svntech.com')
    email_enabled = models.BooleanField(default=False)
    team = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name='tracker_notification_policies', blank=True)
    escalation_enabled = models.BooleanField(default=False)
    escalation_after_days = models.PositiveIntegerField(default=30)
    managers = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name='tracker_escalation_policies', blank=True)
    updated_at = models.DateTimeField(auto_now=True)


class Notification(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    item = models.ForeignKey(WorkItem, on_delete=models.PROTECT, related_name='notifications')
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    channel = models.CharField(max_length=12, default='in_app')
    scheduled_date = models.DateField()
    reason = models.CharField(max_length=100)
    kind = models.CharField(max_length=12, default='legacy')
    trigger_dates = models.JSONField(default=dict)
    cc_addresses = models.JSONField(default=list)
    delivery_key = models.UUIDField(null=True)
    status = models.CharField(max_length=20, default='pending')
    attempted_at = models.DateTimeField(null=True)
    sent_at = models.DateTimeField(null=True)
    result = models.CharField(max_length=200, blank=True)
    recipient_address = models.EmailField(blank=True)
    content = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['item','recipient','channel','scheduled_date','kind'], name='one_tracker_notice_per_kind_day')]


class CustomerMailProfile(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.CharField(max_length=160)
    customer = models.CharField(max_length=240)
    customer_code = models.CharField(max_length=100, blank=True)
    to_addresses = models.JSONField(default=list)
    enabled = models.BooleanField(default=False)
    verification_note = models.TextField()
    verified_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    verified_at = models.DateTimeField(default=timezone.now)
    version = models.PositiveIntegerField(default=1)


class CustomerDraft(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    profile = models.ForeignKey(CustomerMailProfile, on_delete=models.PROTECT, related_name='drafts')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    kind = models.CharField(max_length=12)
    reason = models.CharField(max_length=12)
    scheduled_date = models.DateField()
    active_key = models.CharField(max_length=64, unique=True, null=True)
    cycle_key = models.CharField(max_length=64, unique=True)
    sender = models.EmailField(default='rehman@svntech.com')
    to_addresses = models.JSONField(default=list)
    cc_addresses = models.JSONField(default=list)
    subject = models.CharField(max_length=255)
    body_html = models.TextField()
    snapshot = models.JSONField(default=dict)
    status = models.CharField(max_length=20, default='local')
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name='+')
    reviewed_at = models.DateTimeField(null=True)
    review_note = models.TextField(blank=True)
    attempted_at = models.DateTimeField(null=True)
    outlook_id = models.TextField(blank=True)
    outlook_url = models.TextField(blank=True)
    result = models.TextField(blank=True)
