from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from .models import Scope

ROLE_PERMISSIONS = {
    'admin': ['access', 'view_all', 'manage', 'followup', 'admin'],
    'team': ['access', 'view_all', 'manage', 'followup'],
    'assigned': ['access', 'followup'],
    'management': ['access', 'view_all'],
}


def allowed(user, permission='access'):
    return user.is_authenticated and user.is_active and user.has_perm(f'pending_billing.{permission}_pending')


def require(user, permission):
    if not allowed(user) or not allowed(user, permission): raise PermissionDenied


def visible_scopes(user):
    qs = Scope.objects.select_related('owner', 'salesperson', 'followup_assignment').prefetch_related('followup_assignment__recipients__person', 'followup_assignment__recipients__team', 'source_rows__batch', 'allocations__invoice', 'adjustments')
    if not allowed(user): return qs.none()
    if allowed(user, 'view_all') or allowed(user, 'manage') or allowed(user, 'admin'): return qs
    return qs.filter(Q(owner=user) | Q(salesperson=user) | Q(followup_assignment__recipients__person=user) |
                     Q(followup_assignment__recipients__team__active=True, followup_assignment__recipients__team__members=user)).distinct()


def users():
    return get_user_model().objects.filter(pk__in=[u.pk for u in get_user_model().objects.filter(is_active=True) if allowed(u)])
