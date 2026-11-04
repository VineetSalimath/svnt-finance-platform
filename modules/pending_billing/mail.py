"""Independent summary, due-date and overdue email schedules with audited delivery."""
from collections import defaultdict
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from .access import allowed, require, visible_scopes
from .models import EmailDelivery, Notification, ReminderPolicy, Scope
from .notifications import KINDS, LABELS, dates_snapshot, eligible, reason_for_kind
from .outlook import OutlookTransport, configuration, internal_address, effective_cc
from .services import audit

TEST_SUBJECT = 'SVNT Finance — Outlook reminder connection test'
TEST_BODY = ('This is a test of SVNT Finance internal email reminders.\n\n'
             'No project or billing data is included.\n'
             'Please confirm receipt with your Finance administrator.\n\nSVNT Finance')


def content(recipient, scopes, policy, today, config, kind):
    lines = [f'Hello {recipient.get_full_name() or recipient.get_username()},', '', LABELS[kind].upper(), '']
    if kind == 'summary':
        components = [scope.components[0] for scope in scopes]
        verified = sum((c['balance'] for c in components if c['balance'] is not None and c['verified']), Decimal('0'))
        provisional = sum((c['balance'] for c in components if c['balance'] is not None and not c['verified']), Decimal('0'))
        unknown = sum(c['balance'] is None for c in components)
        lines.extend([f'Open billing records: {len(scopes)}', f'Verified pending supply: INR {verified:,.2f} basic',
                      f'Provisional / unverified pending supply: INR {provisional:,.2f} basic',
                      f'Records with unknown supply balance: {unknown}',
                      'This is your weekly overview. Due-date reminders and overdue follow-ups are separate emails.', ''])
    else:
        lines.extend(['Please review the following records and update the next action in SVNT Finance.', ''])
    for scope in scopes:
        component = scope.components[0]
        balance = component['balance']
        amount = ('Unknown — opening values need review' if balance is None else
                  f'{"Verified" if component["verified"] else "Provisional / unverified"}: INR {balance:,.2f} basic')
        lines.extend([f'Project: {scope.project_no or scope.pk}', f'Customer: {scope.customer or "Missing"}',
                      f'Customer PO: {scope.customer_po_number or "Missing"}', f'Pending supply: {amount}'])
        if scope.accounts_review_pending: lines.append('Invoice or billing update reported — awaiting Accounts review. Balance remains pending until reconciled.')
        if kind != 'summary': lines.append(f'Action: {reason_for_kind(scope, policy, today, kind)}')
        lines.append(f'Billing date: {scope.expected_billing_date or "Not set"}; next follow-up: {scope.next_follow_up or "Not set"}')
        if config['base_url']: lines.append(f'Open record: {config["base_url"]}/pending-billing/scopes/{scope.pk}/')
        lines.append('')
    lines.extend(['Internal staff email — supply billing only.', 'SVNT Finance'])
    return f'SVNT Finance — {LABELS[kind]} — {len(scopes)} records — {today}', '\n'.join(lines)


def preview(policy, today=None):
    """Read-only previews grouped by recipient AND purpose, never merged."""
    today = today or timezone.localdate()
    config, groups = configuration(), {}
    scopes = Scope.objects.filter(is_sample=False).exclude(status='closed').select_related('owner').prefetch_related('allocations', 'adjustments')
    missing_owner = 0
    for scope in scopes:
        if not scope.owner_id:
            missing_owner += 1
            continue
        if not allowed(scope.owner) or not visible_scopes(scope.owner).filter(pk=scope.pk).exists(): continue
        for kind in KINDS:
            if not reason_for_kind(scope, policy, today, kind): continue
            if kind != 'summary' and hasattr(scope, 'followup_assignment'): continue
            group = groups.setdefault((scope.owner_id, kind), {'recipient': scope.owner, 'kind': kind,
                                                              'kind_label': LABELS[kind], 'scopes': []})
            group['scopes'].append(scope)
    for group in groups.values():
        group['subject'], group['body'] = content(group['recipient'], group['scopes'], policy, today, config, group['kind'])
        group['address'] = group['recipient'].email
        group['blocked'] = not internal_address(group['address'], config)
    from .assigned_mail import previews
    return list(groups.values()) + previews(policy, today), missing_owner


def current_scopes(notices, recipient, policy, today, kind):
    scopes = []
    for notice in notices:
        scope = notice.scope
        # Assignment-aware delivery is a separate rollout. Never fall back to
        # emailing the owner when a reviewed follow-up assignment now exists.
        if kind != 'summary' and hasattr(scope, 'followup_assignment'):
            continue
        dates_unchanged = kind == 'summary' or notice.trigger_dates == dates_snapshot(scope)
        if (notice.kind == kind and notice.scheduled_date == today and scope.owner_id == recipient.pk and
                dates_unchanged and eligible(scope, policy, today, kind)):
            scopes.append(scope)
    return scopes


def queue_digests(today=None):
    from svnt.outlook_mail import mail_paused
    if mail_paused(): return 0
    today = today or timezone.localdate()
    policy = ReminderPolicy.objects.filter(pk=1, enabled=True, email_enabled=True).first()
    config = configuration()
    if not policy or not config['sender']: return 0
    groups = defaultdict(list)
    for notice in Notification.objects.filter(scheduled_date=today, kind__in=KINDS).select_related('recipient', 'scope__owner').prefetch_related('scope__allocations', 'scope__adjustments'):
        groups[(notice.recipient_id, notice.kind)].append(notice)
    count = 0
    for (recipient_id, kind), notices in groups.items():
        recipient = notices[0].recipient
        scopes = current_scopes(notices, recipient, policy, today, kind)
        if not scopes or not internal_address(recipient.email, config): continue
        subject, body = content(recipient, scopes, policy, today, config, kind)
        with transaction.atomic():
            email, created = EmailDelivery.objects.get_or_create(dedupe_key=f'{kind}:{recipient_id}:{today}', defaults={
                'kind': kind, 'recipient': recipient, 'recipient_address': recipient.email, 'sender': config['sender'],
                'scheduled_date': today, 'subject': subject, 'body': body})
            if created:
                email.notices.set([notice for notice in notices if notice.scope_id in {scope.pk for scope in scopes}])
                audit(None, None, 'email_queued', {'email': str(email.pk), 'kind': kind,
                    'recipient': recipient_id, 'records': len(scopes)})
                count += 1
    from .assigned_mail import queue
    return count + queue(policy, today)


def deliver_one(email_id, transport=None):
    from svnt.outlook_mail import mail_paused
    if mail_paused(): return False
    if EmailDelivery.objects.filter(pk=email_id, scope__isnull=False).exists():
        from .assigned_mail import deliver
        return deliver(email_id, transport)
    # Never reclaim accepted, failed, uncertain or interrupted sending attempts.
    if not EmailDelivery.objects.filter(pk=email_id, status='pending').update(status='sending', attempted_at=timezone.now()):
        return False
    email = EmailDelivery.objects.select_related('recipient').get(pk=email_id)
    config = configuration()
    today = timezone.localdate()
    state, result, provider_id = 'suppressed', 'Recipient, sender or reminder eligibility changed.', ''
    recipient = email.recipient
    permitted = (allowed(recipient) and recipient.email == email.recipient_address and
                 internal_address(recipient.email, config) and email.sender == config['sender'])
    if email.kind != 'test':
        policy = ReminderPolicy.objects.filter(pk=1, enabled=True, email_enabled=True).first()
        if not policy:
            permitted = False
        else:
            now = timezone.localtime()
            permitted = permitted and email.scheduled_date == today and email.kind in KINDS and now.time() >= policy.send_after
            notices = email.notices.select_related('scope__owner').prefetch_related('scope__allocations', 'scope__adjustments')
            scopes = current_scopes(notices, recipient, policy, today, email.kind)
            permitted = permitted and bool(scopes)
            if permitted:
                email.subject, email.body = content(recipient, scopes, policy, today, config, email.kind)
    if permitted:
        # Persist exactly what is submitted; changes after this point are never retried automatically.
        email.cc_addresses = effective_cc(email.recipient_address, config)
        EmailDelivery.objects.filter(pk=email.pk).update(subject=email.subject, body=email.body, cc_addresses=email.cc_addresses)
        try:
            state, result, provider_id = (transport or OutlookTransport()).send(
                email.sender, email.recipient_address, email.subject, email.body, request_id=email.pk,
                test=email.kind == 'test', cc=email.cc_addresses)
        except Exception:
            state, result = 'uncertain', 'Submission outcome is uncertain. Check Microsoft message trace before any resend.'
    with transaction.atomic():
        EmailDelivery.objects.filter(pk=email.pk).update(status=state, result=result, request_id=provider_id,
            accepted_at=timezone.now() if state == 'accepted' else None)
        audit(None, email.actor, 'email_delivery_result', {'email': str(email.pk), 'kind': email.kind,
            'recipient': recipient.pk, 'cc': email.cc_addresses, 'status': state, 'result': result, 'request_id': provider_id})
    return True


def deliver_pending(transport=None):
    policy = ReminderPolicy.objects.filter(pk=1, enabled=True, email_enabled=True).first()
    now = timezone.localtime()
    config = configuration()
    if not policy or not config['ready'] or config['mode'] != 'live' or now.time() < policy.send_after: return 0
    return sum(deliver_one(pk, transport) for pk in list(EmailDelivery.objects.filter(kind__in=KINDS, status='pending').values_list('pk', flat=True)[:200]))


def send_test(recipient, request_key, actor, transport=None):
    require(actor, 'admin')
    config = configuration()
    if not config['ready']: raise ValidationError('Complete the Microsoft mail connection before sending a test email.')
    if not allowed(recipient) or not internal_address(recipient.email, config):
        raise ValidationError('Choose an active internal staff member with an allowed company email address.')
    with transaction.atomic():
        email, created = EmailDelivery.objects.get_or_create(dedupe_key=f'test:{request_key}', defaults={
            'kind': 'test', 'actor': actor, 'recipient': recipient, 'recipient_address': recipient.email,
            'sender': config['sender'], 'scheduled_date': timezone.localdate(), 'subject': TEST_SUBJECT, 'body': TEST_BODY})
        if created:
            audit(None, actor, 'test_email_requested', {'email': str(email.pk), 'recipient': recipient.pk})
    if created: deliver_one(email.pk, transport)
    email.refresh_from_db()
    return email
