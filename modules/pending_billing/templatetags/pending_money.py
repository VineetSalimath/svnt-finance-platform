from decimal import Decimal, InvalidOperation
from django import template

register = template.Library()


@register.filter
def inr(value):
    if value is None or value == '': return 'Unknown'
    try:
        number = Decimal(str(value))
        if not number.is_finite(): return 'Unknown'
        number = number.quantize(Decimal('.01'))
    except (InvalidOperation, ValueError, TypeError): return 'Unknown'
    whole, fraction = format(abs(number), '.2f').split('.')
    tail, head = whole[-3:], whole[:-3]
    groups = []
    while head:
        groups.insert(0, head[-2:]); head = head[:-2]
    grouped = ','.join(groups + [tail])
    return ('−' if number < 0 else '') + '₹ ' + grouped + '.' + fraction


@register.filter
def crore(value):
    if value is None: return ''
    return f'₹ {Decimal(str(value))/Decimal("10000000"):.2f} crore'
