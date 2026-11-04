from datetime import date, timedelta
from decimal import Decimal
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST
from svnt.modules import module_required
from .access import allowed, require, visible_scopes, users
from .models import Scope, Allocation, ImportBatch, ReminderPolicy, Notification, EmailDelivery
from .forms import ScopeForm, FollowUpForm, AdjustmentForm, LinkForm, ReasonForm, PolicyForm, TestEmailForm
from . import services, importing, mail, outlook, receivables_gateway as gateway
from .presentation import prepare, summary, total_known


def context(request, **kwargs):
    return dict(can_manage=allowed(request.user, 'manage'), can_followup=allowed(request.user, 'followup'),
                can_admin=allowed(request.user, 'admin'), **kwargs)


def error_message(exc):
    return '; '.join(exc.messages) if isinstance(exc, ValidationError) else 'A concurrent or duplicate change was rejected. Reload and review the latest records.'


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET'])
def dashboard(request):
    params = request.GET
    qs = visible_scopes(request.user)
    sample_count = qs.filter(is_sample=True).count()
    if params.get('include_samples') != '1': qs = qs.filter(is_sample=False)
    if params.get('q'):
        q = params['q'].strip()
        qs = qs.filter(Q(project_no__icontains=q) | Q(project_name__icontains=q) | Q(customer__icontains=q) | Q(customer_po_number__icontains=q))
    dimensions = [('project_type', 'Type'), ('financial_year', 'Financial year'), ('effective_salesperson', 'Salesperson'),
                  ('display_status', 'Status'), ('customer', 'Customer'), ('blocker', 'Blocker')]
    for field, _ in dimensions:
        if field not in ['effective_salesperson', 'display_status'] and field in params and not (field == 'project_type' and params[field] == 'all'):
            qs = qs.filter(**{field: params[field]})
    if params.get('owner', '').isdigit(): qs = qs.filter(owner_id=params['owner'])
    today = timezone.localdate()
    policy = ReminderPolicy.objects.filter(pk=1).first()
    stale_days = policy.stale_days if policy else 14
    rows = [prepare(r) for r in qs]
    for field in ['effective_salesperson', 'display_status']:
        if field in params: rows = [r for r in rows if getattr(r, field) == params[field]]
    def active(r): return r.status != 'closed' and not r.closure_needs_review
    predicates = {
        'accounts_review': ('Awaiting Accounts review', lambda r: r.accounts_review_pending),
        'needs_update': ('Stale follow-ups', lambda r: active(r) and r.last_follow_up and r.last_follow_up < today-timedelta(days=stale_days)),
        'overdue_billing': ('Billing overdue', lambda r: active(r) and r.expected_billing_date and r.expected_billing_date < today),
        'upcoming_billing': ('Billing in 7 days', lambda r: active(r) and r.expected_billing_date and today <= r.expected_billing_date <= today+timedelta(days=7)),
        'overdue_followup': ('Follow-up overdue', lambda r: active(r) and r.next_follow_up and r.next_follow_up < today),
        'upcoming_followup': ('Follow-up in 7 days', lambda r: active(r) and r.next_follow_up and today <= r.next_follow_up <= today+timedelta(days=7)),
        'blocked': ('Blocked / on hold', lambda r: active(r) and (r.status in ['blocked', 'on_hold'] or bool(r.blocker))),
        'missing_po': ('Missing customer PO', lambda r: not r.customer_po_number),
        'missing_owner': ('Missing owner', lambda r: not r.owner_id),
        'missing_status': ('Missing status', lambda r: not r.status and not r.source_status),
        'missing_followup': ('No reminder date', lambda r: r.status != 'closed' and not (r.next_follow_up or r.expected_billing_date)),
        'closure_review': ('Closure needs review', lambda r: r.closure_needs_review),
        'duplicates': ('Possible duplicate rows', lambda r: r.duplicate_review),
        'balance_review': ('Balance discrepancies', lambda r: r.balance_review),
        'unverified': ('Unverified billing records', lambda r: any(not c['verified'] for c in r.billing_components)),
    }
    quality_keys = {'missing_po','missing_owner','missing_status','missing_followup','closure_review','duplicates','balance_review','unverified'}
    cards = []
    for key, (label, predicate) in predicates.items():
        query = params.copy(); query['queue'] = key; query.pop('page', None)
        cards.append(dict(key=key, label=label, count=sum(bool(predicate(r)) for r in rows), url='?'+query.urlencode(), quality=key in quality_keys))
    selected = params.get('queue')
    if selected in predicates: rows = [r for r in rows if predicates[selected][1](r)]
    rows.sort(key=lambda r: (r.calculated_pending is None, -(r.calculated_pending or Decimal('0')), r.project_no, str(r.pk)))
    period_from, period_to = None, None
    period_valid = True
    try:
        period_from = date.fromisoformat(params['period_from']) if params.get('period_from') else today.replace(day=1)
        period_to = date.fromisoformat(params['period_to']) if params.get('period_to') else today
        if period_from > period_to: raise ValueError()
    except ValueError:
        period_valid = False; messages.error(request, 'Invalid invoice period. Enter a valid start and end date.')
    allocations = Allocation.objects.filter(active=True, component='supply', scope_id__in=[r.pk for r in rows]).select_related('invoice', 'scope').order_by('-invoice__invoice_date', '-pk')
    allocations = allocations.filter(invoice__invoice_date__range=(period_from, period_to)) if period_valid else allocations.none()
    total_invoiced = sum((a.amount for a in allocations), Decimal('0'))
    component_summaries = [summary(rows, 'supply')]
    totals = {s['key']: s['verified'] or Decimal('0') for s in component_summaries}
    unknown = sum(not c['verified'] or c['balance'] is None for r in rows for c in r.billing_components)
    source_rows = [r for r in rows if getattr(r, 'source_row', None)]
    source_total = total_known(r.source_pending_supply for r in source_rows)
    comparable_rows = [r for r in source_rows if r.source_pending_supply is not None and r.billing_components[0]['balance'] is not None]
    source_difference = sum((r.billing_components[0]['balance']-r.source_pending_supply for r in comparable_rows), Decimal('0')) if comparable_rows else None
    groups = []
    for field, label in dimensions:
        buckets = {}
        for row in rows:
            value = getattr(row, field)
            bucket = buckets.setdefault(value, {'value': value or 'Missing', 'count': 0, 'supply_values': [], 'verified_values': [], 'unknown': 0})
            bucket['count'] += 1
            for c in row.billing_components:
                bucket[c['key']+'_values'].append(c['balance'])
                if c['verified']: bucket['verified_values'].append(c['balance'])
                if c['balance'] is None: bucket['unknown'] += 1
        for value, bucket in buckets.items():
            query = params.copy(); query[field] = value; query.pop('page', None)
            bucket['url'] = '?'+query.urlencode()
            bucket.update(supply=total_known(bucket['supply_values']), verified=total_known(bucket['verified_values']))
        groups.append({'label': label, 'buckets': sorted(buckets.values(), key=lambda x: x['supply'] or Decimal('0'), reverse=True)})
    query = params.copy(); query.pop('page', None)
    return render(request, 'pending_billing/dashboard.html', context(request, page=Paginator(rows, 40).get_page(params.get('page')),
        page_query=query.urlencode(), cards=cards, action_cards=[c for c in cards if not c['quality']], quality_cards=[c for c in cards if c['quality']],
        count=len(rows), totals=totals, total=sum(totals.values()), unknown=unknown, component_summaries=component_summaries,
        source_total=source_total, source_count=len(source_rows), source_known_count=sum(r.source_pending_supply is not None for r in source_rows),
        source_difference=source_difference, source_comparison_count=len(comparable_rows), source_comparison_excluded=len(source_rows)-len(comparable_rows),
        sample_count=sample_count, duplicate_count=sum(r.duplicate_review for r in rows),
        selected_label=predicates[selected][0] if selected in predicates else 'All billing records',
        groups=groups, params=params, as_of=timezone.now(), users=users(), period_from=period_from, period_to=period_to,
        total_invoiced=total_invoiced, invoice_page=Paginator(allocations, 40).get_page(params.get('invoice_page')),
        last_updated=max((r.updated_at for r in rows), default=None)))


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET'])
def detail(request, pk):
    scope = prepare(get_object_or_404(visible_scopes(request.user), pk=pk))
    from .assignments import recipient_preview
    allocations = list(scope.allocations.select_related('invoice__receivable'))
    for allocation in allocations:
        try: allocation.source_changed = any(getattr(allocation.invoice,k) != v for k,v in gateway.snapshot(allocation.invoice.receivable).items())
        except ValidationError: allocation.source_changed = True
        allocation.can_view_receivable = gateway.invoices(request.user).filter(pk=allocation.invoice.receivable_id).exists()
    return render(request, 'pending_billing/detail.html', context(request, scope=scope, allocations=allocations,
        fields=[(field.label, getattr(scope, key)) for key,field in ScopeForm(instance=scope).fields.items() if key not in ['version','reason']],
        source=getattr(scope, 'source_row', None), routing=recipient_preview(scope),
        email_replies=Paginator(scope.mail_replies.filter(status='applied'),20).get_page(request.GET.get('reply_page')),
        invoice_reports=Paginator(scope.invoice_reports.select_related('reported_by','reviewed_by'),20).get_page(request.GET.get('report_page')),
        history=Paginator(scope.audit.select_related('actor'), 30).get_page(request.GET.get('history_page')),
        followups=Paginator(scope.followups.select_related('actor'), 20).get_page(request.GET.get('followup_page'))))


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET', 'POST'])
def edit(request, pk=None):
    require(request.user, 'manage')
    scope = get_object_or_404(visible_scopes(request.user), pk=pk) if pk else None
    form = ScopeForm(request.POST or None, instance=scope)
    if request.method == 'POST' and form.is_valid():
        try:
            result = services.save_scope(form, request.user, scope)
            return redirect('pending_billing:detail', pk=result.pk)
        except (ValidationError, IntegrityError) as exc: form.add_error(None, error_message(exc))
    return render(request, 'pending_billing/form.html', context(request, form=form, scope=scope, title='Edit billing scope' if pk else 'Add billing scope'))


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET', 'POST'])
def assign_followup(request, pk):
    require(request.user, 'manage')
    from .assignment_forms import AssignmentForm
    from .assignments import save_assignment
    scope = get_object_or_404(visible_scopes(request.user), pk=pk)
    assignment = getattr(scope, 'followup_assignment', None)
    initial = {'version': scope.version,
               'people': list(assignment.recipients.exclude(person=None).values_list('person_id', flat=True)) if assignment else ([scope.owner_id] if scope.owner_id else []),
               'teams': list(assignment.recipients.exclude(team=None).values_list('team_id', flat=True)) if assignment else []}
    form = AssignmentForm(request.POST if request.method == 'POST' else None, initial=initial)
    if request.method == 'POST' and form.is_valid():
        try:
            save_assignment(scope, form, request.user)
            messages.success(request, 'Follow-up assignment saved. Project ownership was not changed. No email was sent.')
            return redirect('pending_billing:detail', pk=scope.pk)
        except (ValidationError, IntegrityError) as exc: form.add_error(None, error_message(exc))
    return render(request, 'pending_billing/form.html', context(request, scope=scope, form=form, title='Assign follow-up'))


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET'])
def staff_directory(request):
    require(request.user, 'admin')
    from webapp.models import StaffContact, StaffAlias, InternalTeam
    from .assignments import normalize_name, resolve_source_assignees
    aliases = {a.normalized_name: a for a in StaffAlias.objects.select_related('user', 'team')}
    source_names = set(name for name in Scope.objects.exclude(source_salesperson='').values_list('source_salesperson', flat=True) if normalize_name(name) not in aliases)
    source_names.update(name for name in Scope.objects.exclude(source_followup_person='').values_list('source_followup_person', flat=True) if resolve_source_assignees(name)[2])
    return render(request, 'pending_billing/staff_directory.html', context(request,
        contacts=StaffContact.objects.select_related('user').order_by('user__first_name'),
        teams=InternalTeam.objects.order_by('name'),
        unresolved=sorted(source_names)))


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET', 'POST'])
def action(request, pk, kind):
    require(request.user, 'followup' if kind == 'followup' else 'manage')
    scope = get_object_or_404(visible_scopes(request.user), pk=pk)
    cls, handler, title = {'followup': (FollowUpForm, services.add_followup, 'Log internal follow-up'),
        'adjustment': (AdjustmentForm, services.add_adjustment, 'Adjust billing scope / short closure'),
        'link': (LinkForm, services.link_invoice, 'Link Receivables invoice')}[kind]
    initial = {'version': scope.version, 'followed_up_on': timezone.localdate(), 'effective_date': timezone.localdate()}
    form = cls(request.POST or None, initial=initial, **({'user': request.user} if kind == 'link' else {}))
    if request.method == 'POST' and form.is_valid():
        try:
            handler(scope, form, request.user)
            return redirect('pending_billing:detail', pk=scope.pk)
        except (ValidationError, IntegrityError) as exc: form.add_error(None, error_message(exc))
    return render(request, 'pending_billing/form.html', context(request, form=form, scope=scope, title=title, link_mode=kind == 'link',
        candidates=gateway.candidates(request.user, scope) if kind == 'link' else [],
        can_create_receivable=request.user.has_perm('receivables.manage_tracker') and request.user.has_perm('receivables.access_tracker')))


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET', 'POST'])
def reverse_link(request, pk, allocation_id):
    require(request.user, 'manage')
    scope = get_object_or_404(visible_scopes(request.user), pk=pk)
    allocation = get_object_or_404(Allocation, pk=allocation_id, scope=scope)
    form = ReasonForm(request.POST or None, initial={'version': scope.version})
    if request.method == 'POST' and form.is_valid():
        try:
            services.void_allocation(scope, allocation, form, request.user)
            return redirect('pending_billing:detail', pk=scope.pk)
        except (ValidationError, IntegrityError) as exc: form.add_error(None, error_message(exc))
    return render(request, 'pending_billing/form.html', context(request, form=form, scope=scope, title='Reverse invoice allocation', allocation=allocation))


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET', 'POST'])
def imports(request):
    require(request.user, 'manage')
    if request.method == 'POST':
        file = request.FILES.get('workbook')
        try:
            if not file: raise ValidationError('Choose an XLSX workbook.')
            if file.size > 10*1024*1024: raise ValidationError('Workbook exceeds 10 MB.')
            batch = importing.preview_import(file.read(), file.name, request.user)
            return redirect('pending_billing:import_review', pk=batch.pk)
        except (ValidationError, IntegrityError) as exc: messages.error(request, error_message(exc))
    return render(request, 'pending_billing/imports.html', context(request, batches=ImportBatch.objects.order_by('-created_at')[:50]))


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET', 'POST'])
def import_review(request, pk):
    require(request.user, 'manage')
    batch = get_object_or_404(ImportBatch, pk=pk)
    if request.method == 'POST':
        try:
            if request.POST.get('action') == 'commit':
                count = importing.commit_import(batch, request.user)
                updated = sum(bool(row.plan.get('target')) for row in batch.rows.filter(decision='include'))
                messages.success(request, f'Import applied: {count-updated} records created, {updated} records updated. New or changed financial values remain unverified.')
                return redirect('pending_billing:dashboard')
            elif request.POST.get('action') == 'approve_valid':
                count = importing.approve_valid_rows(batch, request.user)
                messages.success(request, f'{count} valid rows approved. Review the remaining issues, then apply the import.')
                return redirect(request.path+'?view=issues')
            elif request.POST.get('action') == 'refresh':
                importing.refresh_review(batch, request.user)
                messages.success(request, 'Validation refreshed. Previous decisions were cleared so you can review the current changes.')
            else:
                row = get_object_or_404(batch.rows, pk=request.POST.get('row_id'))
                importing.review_row(batch, row.pk, request.POST.get('decision'), request.POST.get('note',''), request.user)
            return redirect(request.get_full_path())
        except (ValidationError, IntegrityError) as exc: messages.error(request, error_message(exc))
    rows = list(batch.rows.all())
    pending_rows = [row for row in rows if row.decision == 'pending']
    selected_view = request.GET.get('view', 'issues')
    shown = rows if selected_view == 'all' or batch.committed_at else [row for row in pending_rows if not row.bulk_eligible]
    return render(request, 'pending_billing/import_review.html', context(request, batch=batch,
        page=Paginator(shown, 20).get_page(request.GET.get('page')), pending=len(pending_rows), selected_view=selected_view,
        valid_count=sum(row.bulk_eligible for row in pending_rows), issue_count=sum(not row.bulk_eligible for row in pending_rows),
        approved_count=sum(row.decision == 'include' for row in rows), needs_refresh=any(not row.plan for row in rows),
        update_count=sum(bool(row.plan.get('target')) for row in rows), create_count=sum(row.plan.get('action') == 'create' and not row.plan.get('blocked') for row in rows)))


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET', 'POST'])
def settings_view(request):
    require(request.user, 'admin')
    policy = ReminderPolicy.objects.filter(pk=1).first() or ReminderPolicy(pk=1)
    action = request.POST.get('action', 'save')
    form = PolicyForm(request.POST if request.method == 'POST' and action == 'save' else None, instance=policy)
    test_form = TestEmailForm(request.POST if request.method == 'POST' and action == 'test' else None)
    if request.method == 'POST' and action == 'test' and test_form.is_valid():
        try:
            email = mail.send_test(test_form.cleaned_data['recipient'], test_form.cleaned_data['request_key'], request.user)
            messages.info(request, f'Test email: {email.status}. {email.result}')
            return redirect('pending_billing:settings')
        except ValidationError as exc: test_form.add_error(None, exc)
    if request.method == 'POST' and action == 'save' and form.is_valid():
        from django.db import transaction
        with transaction.atomic():
            form.save()
            services.audit(None, request.user, 'reminder_policy_changed', {**form.cleaned_data, 'send_after': str(form.cleaned_data['send_after'])})
        messages.success(request, 'Reminder rules saved. Outlook delivery also requires an authorized mail connection and a running server schedule.')
        return redirect('pending_billing:settings')
    preview_date = timezone.localdate()
    if request.GET.get('preview_date'):
        try: preview_date = date.fromisoformat(request.GET['preview_date'])
        except ValueError: messages.error(request, 'Enter a valid preview date (YYYY-MM-DD).')
    next_summary_date = timezone.localdate() + timedelta(days=(policy.summary_weekday-timezone.localdate().weekday()) % 7)
    groups, missing_owner = mail.preview(policy, preview_date)
    return render(request, 'pending_billing/reminder_settings.html', context(request, form=form, test_form=test_form,
        connection=outlook.configuration(), previews=groups, missing_owner=missing_owner,
        preview_date=preview_date, next_summary_date=next_summary_date,
        deliveries=EmailDelivery.objects.select_related('recipient')[:30], test_subject=mail.TEST_SUBJECT, test_body=mail.TEST_BODY))


@never_cache
@module_required('pending_billing')
@require_http_methods(['GET'])
def notifications(request):
    notices = Notification.objects.filter(recipient=request.user, scope__in=visible_scopes(request.user)).select_related('scope').order_by('-scheduled_date', '-pk')
    return render(request, 'pending_billing/notifications.html', context(request, page=Paginator(notices, 40).get_page(request.GET.get('page'))))
