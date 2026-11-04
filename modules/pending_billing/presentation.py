"""Read-only dashboard projections. Unknown values never become zero balances."""
from decimal import Decimal, InvalidOperation

ZERO = Decimal('0')


def total_known(values):
    present = [v for v in values if v is not None]
    return sum(present, ZERO) if present else None


def source_amount(source, header):
    if source is None:
        return None
    for cell in source.raw.values():
        if cell.get('header') == header:
            try:
                value = Decimal(str(cell.get('value')))
                return value.quantize(Decimal('.01')) if value.is_finite() else None
            except (InvalidOperation, ValueError, TypeError):
                return None
    return None


def prepare(scope):
    source = getattr(scope, 'source_row', None)
    scope.billing_components = scope.components
    scope.source_pending_supply = source_amount(source, 'Balance to be billed')
    # Original import warnings stay in provenance. Generic setup instructions
    # are replaced by current field checks, not shown as fresh problems forever.
    setup_notes = {'Assign internal owner and next follow-up', 'Verify opening basic values and as-of date'}
    scope.import_issues = [issue for issue in source.current_issues if issue not in setup_notes] if source else []
    resolved = {
        'Missing Customer PO Number': bool(scope.customer_po_number),
        'Missing customer': bool(scope.customer), 'Missing company': bool(scope.company),
        'Missing Project No': bool(scope.project_no), 'Missing status': bool(scope.status or scope.source_status),
        'Missing supply PO basic': scope.supply_po is not None,
        'Missing opening supply billed': scope.opening_supply_billed is not None,
        'Closure label requires balance review; not automatically closed': scope.status == 'closed',
    }
    scope.import_issues = [issue for issue in scope.import_issues if not resolved.get(issue, False)]
    scope.duplicate_review = any('Repeated Project' in i or 'Likely duplicate' in i for i in scope.import_issues)
    scope.balance_review = any('differs' in i or 'exceed PO' in i for i in scope.import_issues)
    for component in scope.billing_components:
        component['verification'] = ('Unknown' if component['balance'] is None else
                                      'Verified' if component['verified'] else 'Provisional · unverified')
    scope.finance_notes = [c['label'] + ' balance needs verification' for c in scope.billing_components
                           if not c['verified'] and c['balance'] is not None]
    scope.visible_issues = list(dict.fromkeys([issue for issue in scope.issues if issue not in scope.finance_notes] + scope.import_issues))
    scope.calculated_pending = total_known(c['balance'] for c in scope.billing_components)
    scope.provisional_pending = total_known(c['balance'] for c in scope.billing_components if not c['verified'])
    scope.verified_pending = total_known(c['balance'] for c in scope.billing_components if c['verified'])
    return scope


def summary(rows, key):
    components = [c for row in rows for c in row.billing_components if c['key'] == key]
    return dict(key=key, label=key.title(), count=len(components),
        calculated=total_known(c['balance'] for c in components),
        provisional=total_known(c['balance'] for c in components if not c['verified']),
        verified=total_known(c['balance'] for c in components if c['verified']),
        unverified_count=sum(c['balance'] is not None and not c['verified'] for c in components),
        unknown_count=sum(c['balance'] is None for c in components),
        verified_count=sum(c['balance'] is not None and c['verified'] for c in components))
