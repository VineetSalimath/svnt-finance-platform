"""The only Pending Billing reader of Receivables. Never writes its records."""
import hashlib
from django.core.exceptions import ValidationError
from modules.receivables.access import visible_items
from modules.receivables.models import Receivable


def normalize(value):
    return ' '.join(value.split()).casefold()


def invoices(user):
    return Receivable.objects.filter(pk__in=visible_items(user).filter(kind='receivable').values('pk'))


def candidates(user, scope):
    if not scope.customer or not scope.customer_po_number: return []
    # Exact normalized customer and PO only; never fuzzy names or automatic links.
    return [r for r in invoices(user) if normalize(r.customer) == normalize(scope.customer)
            and normalize(r.po_number) == normalize(scope.customer_po_number)]


def snapshot(invoice):
    if not all([invoice.reference, invoice.company, invoice.customer, invoice.po_number, invoice.invoice_date]) or invoice.basic_value is None or invoice.basic_value <= 0:
        raise ValidationError('Complete invoice number, company, customer, PO, date and positive basic value in Receivables first.')
    return dict(invoice_number=invoice.reference, company=invoice.company, customer=invoice.customer,
                po_number=invoice.po_number, invoice_date=invoice.invoice_date, basic_value=invoice.basic_value)


def identity(invoice):
    # Company + full invoice number identifies the invoice, independent of duplicate Receivables rows.
    return hashlib.sha256((normalize(invoice.company)+'\0'+normalize(invoice.reference)).encode()).hexdigest()
