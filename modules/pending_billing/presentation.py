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
    scope.import_issues = source.current_issues if source else []
    scope.duplicate_review = any('Repeated Project' in i or 'Likely duplicate' in i for i in scope.import_issues)
    scope.balance_review = any('differs' in i or 'exceed PO' in i for i in scope.import_issues)
    for component in scope.billing_components:
        component['verification'] = ('Unknown' if component['balance'] is None else
                                      'Verified' if component['verified'] else 'Provisional · unverified')
    scope.visible_issues = list(dict.fromkeys(scope.issues + scope.import_issues))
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
