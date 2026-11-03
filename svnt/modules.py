"""Platform module catalogue. Registration does not grant access."""
from dataclasses import dataclass
from functools import wraps
from django.contrib.auth.decorators import login_required
from django.shortcuts import render


@dataclass(frozen=True)
class FinanceModule:
    slug: str
    title: str
    description: str
    home_url: str
    permission: str


MODULES = (
    FinanceModule('pending_billing', 'Pending billing',
                  'Track pending supply billing for Supply and SITC projects, blockers and internal follow-ups.',
                  'pending_billing:dashboard', 'pending_billing.access_pending'),
    FinanceModule('receivables', 'Receivables and retention',
                  'Manage balances, assignments and customer follow-ups.',
                  'receivables:dashboard', 'receivables.access_tracker'),
    FinanceModule('reconciliation', 'Bank reconciliation',
                  'Compare bank receipts with outstanding invoices, review the calculations and download a workbook.',
                  'reconciliation:home', 'webapp.access_reconciliation'),
)


def get_module(slug):
    return next(module for module in MODULES if module.slug == slug)


def can_access(user, module):
    return user.is_authenticated and user.is_active and user.has_perm(module.permission)


def available_modules(user):
    return [module for module in MODULES if can_access(user, module)]


def module_required(slug):
    module = get_module(slug)

    def decorate(view):
        @login_required
        @wraps(view)
        def guarded(request, *args, **kwargs):
            if not can_access(request.user, module):
                return render(request, 'module_denied.html', {'module': module}, status=403)
            return view(request, *args, **kwargs)
        return guarded
    return decorate
