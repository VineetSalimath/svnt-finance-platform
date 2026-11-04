import uuid
from datetime import time, timedelta
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models
from django.utils import timezone

ZERO = Decimal('0')
COMPONENTS = [('supply', 'Supply'), ('service', 'Service')]


class Scope(models.Model):
    """One billing scope for one customer PO; project references may repeat."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    is_sample = models.BooleanField(default=False, editable=False)
    project_no = models.CharField(max_length=180, blank=True, db_index=True)
    financial_year = models.CharField(max_length=30, blank=True)
    company = models.CharField(max_length=160, blank=True)
    customer = models.CharField(max_length=240, blank=True)
    customer_po_number = models.CharField(max_length=240, blank=True, db_index=True)
    po_date = models.DateField(null=True, blank=True)
    project_name = models.CharField(max_length=500, blank=True)
    project_type = models.CharField(max_length=10, choices=[('supply', 'Supply'), ('sitc', 'SITC')], default='supply')
    supply_po = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    service_po = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    opening_supply_billed = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    opening_service_billed = models.DecimalField(max_digits=19, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    supply_verified = models.BooleanField(default=False)
    service_verified = models.BooleanField(default=False)
    opening_as_of = models.DateField(null=True, blank=True)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='pending_owned')
    salesperson = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='pending_sales')
    source_salesperson = models.CharField(max_length=200, blank=True)
    source_followup_person = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=20, blank=True, choices=[('open', 'Open'), ('on_hold', 'On hold'), ('blocked', 'Blocked'), ('closed', 'Closed')])
    source_status = models.CharField(max_length=200, blank=True)
    blocker = models.CharField(max_length=240, blank=True)
    last_follow_up = models.DateField(null=True, blank=True)
    last_outcome = models.TextField(blank=True)
    next_follow_up = models.DateField(null=True, blank=True)
    expected_billing_date = models.DateField(null=True, blank=True)
    remarks = models.TextField(blank=True)
    pm_remarks = models.TextField(blank=True)
    accounts_review_pending = models.BooleanField(default=False)
    accounts_review_since = models.DateTimeField(null=True, blank=True)
    version = models.PositiveIntegerField(default=1)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-updated_at', 'id']
        permissions = [(f'{p}_pending', label) for p, label in [
            ('access', 'Access pending billing'), ('view_all', 'View all pending billing'),
            ('manage', 'Manage pending billing and imports'), ('followup', 'Log pending billing follow-ups'),
            ('admin', 'Manage pending billing reminder settings')]]
        indexes = [models.Index(fields=['status', 'next_follow_up']), models.Index(fields=['expected_billing_date'])]
        constraints = [models.CheckConstraint(condition=models.Q(**{f'{f}__gte': 0}) | models.Q(**{f'{f}__isnull': True}),
                       name=f'pending_{f}_nonnegative') for f in ['supply_po', 'service_po', 'opening_supply_billed', 'opening_service_billed']]

    @property
    def components(self):
        result = []
        allocations = [a for a in self.allocations.all() if a.active]
        adjustments = list(self.adjustments.all())
        # This tracker covers supply billing for both Supply and SITC projects.
        # Service fields/history are retained as reference, never included here.
        for key, label in COMPONENTS[:1]:
            po = getattr(self, key + '_po')
            opening = getattr(self, 'opening_' + key + '_billed')
            linked = sum((a.amount for a in allocations if a.component == key), ZERO)
            replaced = sum((a.amount for a in allocations if a.component == key and a.replaces_opening), ZERO)
            delta = sum((a.amount for a in adjustments if a.component == key), ZERO)
            billed = None if opening is None else opening + linked - replaced
            balance = None if po is None or billed is None else po + delta - billed
            result.append(dict(key=key, label=label, po=po, opening=opening, linked=linked, replaced=replaced,
                               unlinked_opening=None if opening is None else opening-replaced, adjustments=delta,
                               billed=billed, balance=balance, verified=getattr(self, key + '_verified')))
        return result

    @property
    def effective_salesperson(self):
        return self.salesperson.get_username() if self.salesperson_id else self.source_salesperson

    @property
    def source_row(self):
        """Latest applied workbook snapshot, retaining every earlier import row."""
        return max(self.source_rows.all(), key=lambda row: (row.batch.committed_at or row.batch.created_at, row.pk), default=None)

    @property
    def closure_needs_review(self):
        return self.status != 'closed' and self.source_status.strip().casefold() in ['completed', 'short closed']

    @property
    def display_status(self):
        if self.status:
            return self.get_status_display()
        return self.source_status or 'Status missing'

    @property
    def total_po(self):
        values = [self.supply_po, self.service_po] if self.project_type == 'sitc' else [self.supply_po]
        return None if any(v is None for v in values) else sum(values, ZERO)

    @property
    def known_pending(self):
        return sum((c['balance'] for c in self.components if c['verified'] and c['balance'] is not None), ZERO)

    @property
    def followup_note(self):
        """Imported remarks are usable follow-up context, not a second required entry."""
        for value in (self.last_outcome, self.remarks):
            if value.strip().casefold() not in {'', '-', 'not updated', 'n/a', 'na'}:
                return value.strip()
        return ''

    @property
    def issues(self):
        issues = []
        for field, label in [('customer', 'customer'), ('customer_po_number', 'Customer PO Number'), ('owner_id', 'internal owner')]:
            if not getattr(self, field): issues.append('Missing ' + label)
        if self.status != 'closed' and not (self.next_follow_up or self.expected_billing_date):
            issues.append('No reminder date: set expected billing or next follow-up')
        if not self.status and not self.source_status: issues.append('Missing status')
        if self.closure_needs_review: issues.append('Closure needs review')
        if not self.last_follow_up: issues.append('Last follow-up date not recorded')
        if not self.followup_note: issues.append('Follow-up note not recorded')
        for c in self.components:
            if not c['verified'] or c['balance'] is None: issues.append(c['label'] + ' balance needs verification')
            if c['balance'] is not None and c['balance'] < 0: issues.append(c['label'] + ' is overbilled')
        return issues

    def needs_update(self, stale_days=14):
        return self.status != 'closed' and (bool(self.issues) or bool(self.last_follow_up and self.last_follow_up < timezone.localdate()-timedelta(days=stale_days))
                or bool(self.next_follow_up and self.next_follow_up <= timezone.localdate()))


class FollowUpAssignment(models.Model):
    """Current action owner, independent of the accountable project owner."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scope = models.OneToOneField(Scope, on_delete=models.PROTECT, related_name='followup_assignment')
    review_note = models.TextField(blank=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return ', '.join(str(recipient) for recipient in self.recipients.all()) or 'Needs assignment'


class FollowUpRecipient(models.Model):
    assignment = models.ForeignKey(FollowUpAssignment, on_delete=models.CASCADE, related_name='recipients')
    person = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='billing_followup_recipients')
    team = models.ForeignKey('webapp.InternalTeam', null=True, blank=True, on_delete=models.PROTECT, related_name='billing_followup_recipients')

    class Meta:
        ordering = ['pk']
        constraints = [
            models.CheckConstraint(condition=(models.Q(person__isnull=False, team__isnull=True) |
                models.Q(person__isnull=True, team__isnull=False)), name='billing_recipient_one_target'),
            models.UniqueConstraint(fields=['assignment', 'person'], condition=models.Q(person__isnull=False), name='billing_recipient_person_unique'),
            models.UniqueConstraint(fields=['assignment', 'team'], condition=models.Q(team__isnull=False), name='billing_recipient_team_unique'),
        ]

    def __str__(self):
        return (self.person.get_full_name() or self.person.username) if self.person_id else self.team.name


class InvoiceLink(models.Model):
    """Read-only snapshot of an existing Receivables invoice, never a collection ledger."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    receivable = models.OneToOneField('receivables.Receivable', on_delete=models.PROTECT, related_name='pending_billing_link')
    identity_key = models.CharField(max_length=64, unique=True)
    invoice_number = models.CharField(max_length=180)
    invoice_date = models.DateField()
    basic_value = models.DecimalField(max_digits=19, decimal_places=2)
    company = models.CharField(max_length=160)
    customer = models.CharField(max_length=240)
    po_number = models.CharField(max_length=240)
    version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)


class Allocation(models.Model):
    invoice = models.ForeignKey(InvoiceLink, on_delete=models.PROTECT, related_name='allocations')
    scope = models.ForeignKey(Scope, on_delete=models.PROTECT, related_name='allocations')
    component = models.CharField(max_length=10, choices=COMPONENTS)
    amount = models.DecimalField(max_digits=19, decimal_places=2)
    replaces_opening = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    reason = models.TextField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    voided_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name='pending_allocation_positive'),
            models.UniqueConstraint(fields=['invoice', 'scope', 'component'], condition=models.Q(active=True), name='pending_active_allocation_unique')]


class Adjustment(models.Model):
    scope = models.ForeignKey(Scope, on_delete=models.PROTECT, related_name='adjustments')
    component = models.CharField(max_length=10, choices=COMPONENTS)
    amount = models.DecimalField(max_digits=19, decimal_places=2)
    effective_date = models.DateField()
    reason = models.TextField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class FollowUp(models.Model):
    scope = models.ForeignKey(Scope, on_delete=models.PROTECT, related_name='followups')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    followed_up_on = models.DateField()
    outcome = models.TextField()
    blocker = models.CharField(max_length=240, blank=True)
    next_action = models.TextField()
    next_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-followed_up_on', '-pk']


class Audit(models.Model):
    scope = models.ForeignKey(Scope, null=True, on_delete=models.PROTECT, related_name='audit')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=60)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-pk']


class ImportBatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    filename = models.CharField(max_length=240)
    sha256 = models.CharField(max_length=64, db_index=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    mappings = models.JSONField(default=dict)
    warnings = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
    committed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['sha256'], condition=models.Q(committed_at__isnull=False), name='pending_committed_workbook_unique')]


class ImportRow(models.Model):
    batch = models.ForeignKey(ImportBatch, on_delete=models.PROTECT, related_name='rows')
    sheet = models.CharField(max_length=100)
    row_number = models.PositiveIntegerField()
    raw = models.JSONField(default=dict)
    proposed = models.JSONField(default=dict)
    issues = models.JSONField(default=list)
    decision = models.CharField(max_length=12, default='pending', choices=[('pending', 'Pending'), ('include', 'Include'), ('exclude', 'Exclude')])
    review_note = models.TextField(blank=True)
    scope = models.ForeignKey(Scope, null=True, on_delete=models.PROTECT, related_name='source_rows')
    plan = models.JSONField(default=dict)

    @property
    def review_issues(self):
        return [issue for issue in self.current_issues if issue not in [
            'Assign internal owner and next follow-up', 'Verify opening basic values and as-of date']]

    @property
    def bulk_eligible(self):
        return bool(self.plan) and not self.review_issues and not self.plan.get('blocked')

    @property
    def change_preview(self):
        return [{'label': Scope._meta.get_field(field).verbose_name.title(), **change}
                for field, change in self.plan.get('changes', {}).items()]

    @property
    def current_issues(self):
        # Keep original audit/provenance intact while retiring the earlier scope assumption.
        return [issue for issue in self.issues if issue != 'Service invoice history absent; service pending remains unknown']

    class Meta:
        ordering = ['sheet', 'row_number']
        constraints = [models.UniqueConstraint(fields=['batch', 'sheet', 'row_number'], name='pending_source_row_unique')]


class ImportLock(models.Model):
    """Singleton used to serialize matching and writes across workbook commits."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)


class ReminderPolicy(models.Model):
    enabled = models.BooleanField(default=False)
    email_enabled = models.BooleanField(default=False)
    weekdays_only = models.BooleanField(default=True)
    send_after = models.TimeField(default=time(9, 30))
    summary_weekday = models.PositiveSmallIntegerField(default=4, choices=list(enumerate([
        'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'])))
    overdue_interval_days = models.PositiveIntegerField(default=5, validators=[MinValueValidator(1), MaxValueValidator(90)])
    before_days = models.PositiveIntegerField(default=7)
    repeat_days = models.PositiveIntegerField(default=7, validators=[MinValueValidator(1)])
    stale_days = models.PositiveIntegerField(default=14, validators=[MinValueValidator(1)])


class Notification(models.Model):
    scope = models.ForeignKey(Scope, on_delete=models.PROTECT, related_name='notifications')
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    scheduled_date = models.DateField()
    kind = models.CharField(max_length=16, default='legacy', choices=[('legacy', 'Earlier reminder'),
        ('summary', 'Weekly summary'), ('reminder', 'Due-date reminder'), ('overdue', 'Overdue follow-up')])
    trigger_dates = models.JSONField(default=dict)
    reason = models.TextField()
    status = models.CharField(max_length=20, default='available')
    attempted_at = models.DateTimeField(default=timezone.now)
    result = models.CharField(max_length=240, default='Available internally. External delivery is not configured.')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['scope', 'recipient', 'scheduled_date', 'kind'], name='pending_notice_kind_daily_unique')]


class EmailDelivery(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dedupe_key = models.CharField(max_length=180, unique=True)
    kind = models.CharField(max_length=16, choices=[('digest', 'Earlier summary'), ('summary', 'Weekly summary'),
        ('reminder', 'Due-date reminder'), ('overdue', 'Overdue follow-up'), ('test', 'Test email')])
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name='+')
    sender = models.EmailField()
    recipient_address = models.EmailField()
    scope = models.ForeignKey(Scope, null=True, blank=True, on_delete=models.PROTECT, related_name='project_emails')
    to_addresses = models.JSONField(default=list)
    routing_snapshot = models.JSONField(default=dict)
    trigger_dates = models.JSONField(default=dict)
    internet_message_id = models.CharField(max_length=998, blank=True, db_index=True)
    conversation_id = models.CharField(max_length=512, blank=True, db_index=True)
    cc_addresses = models.JSONField(null=True, default=None, blank=True)
    scheduled_date = models.DateField()
    notices = models.ManyToManyField(Notification, related_name='emails')
    subject = models.CharField(max_length=240)
    body = models.TextField()
    status = models.CharField(max_length=20, default='pending')
    result = models.CharField(max_length=240, default='Awaiting explicit delivery.')
    request_id = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    attempted_at = models.DateTimeField(null=True)
    accepted_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ['-created_at']


class InvoiceReport(models.Model):
    """An ERP invoice report awaiting Accounts reconciliation, not a ledger entry."""
    scope = models.ForeignKey(Scope, on_delete=models.PROTECT, related_name='invoice_reports')
    invoice_number = models.CharField(max_length=180)
    normalized_number = models.CharField(max_length=180)
    invoice_date = models.DateField()
    amount = models.DecimalField(max_digits=19, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    reported_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    reported_at = models.DateTimeField(auto_now_add=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)

    class Meta:
        ordering = ['-reported_at','-pk']
        constraints = [
            models.UniqueConstraint(fields=['scope','normalized_number'], name='pending_invoice_report_unique'),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name='pending_invoice_report_positive'),
        ]


class MailSyncCursor(models.Model):
    mailbox = models.EmailField()
    folder = models.CharField(max_length=100)
    delta_url = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['mailbox','folder'],name='pending_mail_cursor_unique')]


class MailReply(models.Model):
    mailbox = models.EmailField()
    message_id = models.CharField(max_length=512)
    internet_message_id = models.CharField(max_length=998, blank=True)
    conversation_id = models.CharField(max_length=512, blank=True)
    in_reply_to = models.JSONField(default=list)
    delivery = models.ForeignKey(EmailDelivery, null=True, on_delete=models.PROTECT, related_name='replies')
    scope = models.ForeignKey(Scope, null=True, on_delete=models.PROTECT, related_name='mail_replies')
    sender = models.EmailField(blank=True)
    received_at = models.DateTimeField()
    subject = models.CharField(max_length=998, blank=True)
    body = models.TextField(blank=True)
    web_link = models.URLField(max_length=2000, blank=True)
    status = models.CharField(max_length=20, default='review', choices=[('review','Needs review'),('applied','Logged'),('ignored','Ignored')])
    classification = models.CharField(max_length=30, default='update', choices=[('update','Progress update'),('billing_done','Billing reported done — Accounts review')])
    reason = models.CharField(max_length=500, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name='+')
    reviewed_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ['-received_at','-pk']
        constraints = [models.UniqueConstraint(fields=['mailbox','message_id'],name='pending_reply_message_unique')]
