from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from .models import Scope, Audit, InvoiceLink, Allocation
from .access import require, visible_scopes
from .forms import SCOPE_FIELDS, FINANCIAL_FIELDS
from . import receivables_gateway as gateway


def audit(scope, actor, action, details):
    return Audit.objects.create(scope=scope, actor=actor, action=action, details=details)


def claim(scope, version, actor, permission='manage'):
    require(actor, permission)
    if not visible_scopes(actor).filter(pk=scope.pk).exists(): raise PermissionDenied
    if not Scope.objects.filter(pk=scope.pk, version=version).update(version=F('version')+1, updated_at=timezone.now()):
        raise ValidationError('This record changed. Reload and review the latest version.')
    return Scope.objects.get(pk=scope.pk)


def serialize(scope):
    return {f: str(getattr(scope, f+'_id' if f in ['owner', 'salesperson'] else f) or '') for f in SCOPE_FIELDS}


@transaction.atomic
def save_scope(form, actor, existing=None):
    require(actor, 'manage')
    obj = form.save(commit=False)
    before = {}
    if existing:
        old = claim(existing, form.cleaned_data['version'], actor)
        before = serialize(old)
        if old.allocations.exists() or old.adjustments.exists():
            if any(getattr(old, f) != getattr(obj, f) for f in FINANCIAL_FIELDS):
                raise ValidationError('Financial history exists. Use an audited adjustment; opening values and component type are locked.')
        if old.allocations.exists() and any(getattr(old,f) != getattr(obj,f) for f in ['company','customer','customer_po_number']):
            raise ValidationError('Invoice history exists. Customer, company and PO identity are locked; create a separate scope for another PO.')
        obj.version = old.version
    else:
        obj.created_by = actor
    obj.updated_at = timezone.now()
    obj.full_clean()
    obj.save()
    if obj.status == 'closed' and any(not c['verified'] or c['balance'] != 0 for c in obj.components):
        raise ValidationError('Supply billing closure requires a verified zero supply balance. Record an approved short-closure adjustment first.')
    audit(obj, actor, 'edited' if existing else 'created', {'before': before, 'after': serialize(obj), 'reason': form.cleaned_data['reason']})
    if not existing:
        from .assignments import initialize_assignment
        initialize_assignment(obj, actor)
    return obj


@transaction.atomic
def add_followup(scope, form, actor):
    obj = claim(scope, form.cleaned_data['version'], actor, 'followup')
    if obj.status == 'closed': raise ValidationError('Reopen the scope before following up.')
    entry = form.save(commit=False); entry.scope = obj; entry.actor = actor
    entry.full_clean(); entry.save()
    previous = {'next_follow_up': str(obj.next_follow_up), 'blocker': obj.blocker}
    # Backdated history must not replace a newer follow-up's current schedule.
    if not obj.last_follow_up or entry.followed_up_on >= obj.last_follow_up:
        Scope.objects.filter(pk=obj.pk).update(last_follow_up=entry.followed_up_on, last_outcome=entry.outcome,
            blocker=entry.blocker, next_follow_up=entry.next_date)
    audit(obj, actor, 'follow_up', {'entry': entry.pk, 'previous': previous, 'next_date': str(entry.next_date),
                                  'outcome': entry.outcome, 'next_action': entry.next_action})
    return entry


def component(scope, key):
    found = next((c for c in scope.components if c['key'] == key), None)
    if not found: raise ValidationError('This tracker supports supply billing only, including for SITC projects.')
    if not found['verified'] or found['balance'] is None: raise ValidationError('Verify this component and its opening snapshot first.')
    return found


@transaction.atomic
def add_adjustment(scope, form, actor):
    obj = claim(scope, form.cleaned_data['version'], actor)
    if obj.status == 'closed': raise ValidationError('Reopen the scope before adjusting it.')
    entry = form.save(commit=False)
    c = component(obj, entry.component)
    if c['balance'] + entry.amount < 0: raise ValidationError('Adjustment would create a negative pending balance.')
    entry.scope = obj; entry.actor = actor; entry.full_clean(); entry.save()
    audit(obj, actor, 'adjustment', {'id': entry.pk, 'component': entry.component, 'amount': str(entry.amount), 'reason': entry.reason})
    return entry


def claim_invoice(link):
    if not InvoiceLink.objects.filter(pk=link.pk, version=link.version).update(version=F('version')+1):
        raise ValidationError('Invoice allocations changed. Reload before allocating again.')


@transaction.atomic
def link_invoice(scope, form, actor):
    obj = claim(scope, form.cleaned_data['version'], actor)
    if obj.status == 'closed': raise ValidationError('Reopen the scope before linking an invoice.')
    # Re-read through both access boundaries; never trust the form's stale instance.
    invoice = gateway.invoices(actor).select_for_update().filter(pk=form.cleaned_data['invoice'].pk).first()
    if invoice is None: raise PermissionDenied
    snapshot = gateway.snapshot(invoice)
    if invoice.invoice_date > timezone.localdate(): raise ValidationError('Cannot link a future invoice.')
    for field, source in [('customer', 'customer'), ('company', 'company'), ('customer_po_number', 'po_number')]:
        if not getattr(obj, field) or gateway.normalize(getattr(obj, field)) != gateway.normalize(getattr(invoice, source)):
            raise ValidationError('Customer, company and Customer PO Number must match the selected invoice. Correct the references first.')
    identity_key = gateway.identity(invoice)
    if InvoiceLink.objects.filter(identity_key=identity_key).exclude(receivable=invoice).exists():
        raise ValidationError('This company and invoice number is already represented by another Receivables record. Resolve the duplicate first.')
    link, _ = InvoiceLink.objects.get_or_create(receivable=invoice, defaults={'identity_key': identity_key, **snapshot})
    if any(getattr(link,k) != v for k,v in snapshot.items()):
        raise ValidationError('The Receivables invoice changed after linking. Review its source and existing allocations; the saved billing snapshot was not changed.')
    claim_invoice(link)
    c = component(obj, form.cleaned_data['component'])
    amount = form.cleaned_data['amount']
    active = list(link.allocations.filter(active=True))
    if any(a.scope_id == obj.pk and a.component == c['key'] for a in active):
        raise ValidationError('This invoice is already linked to this scope component. Reverse that allocation before correcting it.')
    if sum((a.amount for a in active), Decimal('0')) + amount > link.basic_value:
        raise ValidationError('Combined scope allocations exceed the invoice basic value.')
    replaces = form.cleaned_data['replaces_opening']
    if (invoice.invoice_date <= obj.opening_as_of) != replaces:
        raise ValidationError('Invoices on/before the opening date must explicitly replace opening billed value. Later invoices must be new billing.')
    if replaces and amount > c['unlinked_opening']:
        raise ValidationError('Allocation exceeds the opening billed value still awaiting invoice links.')
    if not replaces and amount > c['balance']:
        raise ValidationError('Allocation exceeds this component’s pending balance.')
    allocation = Allocation.objects.create(invoice=link, scope=obj, component=c['key'], amount=amount,
        replaces_opening=replaces, reason=form.cleaned_data['reason'], actor=actor)
    audit(obj, actor, 'invoice_linked', {'allocation': allocation.pk, 'invoice': str(invoice.pk), 'number': link.invoice_number,
        'date': str(link.invoice_date), 'basic': str(amount), 'component': c['key'], 'replaces_opening': replaces, 'reason': allocation.reason})
    return allocation


@transaction.atomic
def void_allocation(scope, allocation, form, actor):
    obj = claim(scope, form.cleaned_data['version'], actor)
    if obj.status == 'closed': raise ValidationError('Reopen the scope before reversing an allocation.')
    if allocation.scope_id != obj.pk: raise PermissionDenied
    claim_invoice(InvoiceLink.objects.get(pk=allocation.invoice_id))
    if not Allocation.objects.filter(pk=allocation.pk, active=True).update(active=False, voided_at=timezone.now()):
        raise ValidationError('This allocation was already reversed.')
    audit(obj, actor, 'invoice_link_reversed', {'allocation': allocation.pk, 'reason': form.cleaned_data['reason']})
