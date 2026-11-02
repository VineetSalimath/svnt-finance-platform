from django.contrib.auth import get_user_model
from django.db.models import Q
from .models import WorkItem


ROLE_PERMISSIONS = {
    'admin': ['access_tracker','view_all_tracker','manage_tracker','admin_tracker','followup_tracker'],
    'team': ['access_tracker','view_all_tracker','manage_tracker','followup_tracker'],
    'assigned': ['access_tracker','followup_tracker'],
    'management': ['access_tracker','view_all_tracker'],
}


def allowed(user, permission='access_tracker'):
    return user.is_authenticated and user.is_active and user.has_perm('receivables.' + permission)


def visible_items(user):
    qs = WorkItem.objects.select_related('owner', 'salesperson').prefetch_related('movements')
    if not allowed(user): return qs.none()
    if allowed(user, 'view_all_tracker') or allowed(user, 'admin_tracker'): return qs
    return qs.filter(Q(owner=user) | Q(salesperson=user))


def tracker_users():
    ids = [u.pk for u in get_user_model().objects.filter(is_active=True) if allowed(u)]
    return get_user_model().objects.filter(pk__in=ids)
