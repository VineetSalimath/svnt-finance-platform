import io
import os
import uuid
from datetime import date, datetime, time, timedelta
from unittest.mock import Mock, patch
import requests
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command, CommandError
from django.test import TestCase
from django.utils import timezone
from modules.pending_billing import mail, outlook
from modules.pending_billing.models import Scope, ReminderPolicy, Notification, EmailDelivery
from modules.pending_billing.notifications import enqueue, reason_for_kind
import test_pending_billing as fixtures

MAIL_ENV = {'SVNT_PENDING_MAIL_SENDER': 'finance@example.com',
            'SVNT_PENDING_MAIL_TENANT_ID': '11111111-1111-1111-1111-111111111111',
            'SVNT_PENDING_MAIL_CLIENT_ID': '22222222-2222-2222-2222-222222222222',
            'SVNT_PENDING_MAIL_CLIENT_SECRET': 'synthetic-test-secret',
            'SVNT_PENDING_MAIL_ENABLED': '1', 'SVNT_PENDING_MAIL_MODE': 'live',
            'SVNT_PENDING_MAIL_INTERNAL_DOMAINS': 'example.com', 'SVNT_PENDING_MAIL_BASE_URL': ''}


class ReminderMailTests(TestCase):
    setUp_fixtures = fixtures.PendingBillingTests.setUp
    make_scope = fixtures.PendingBillingTests.make_scope
    make_invoice = fixtures.PendingBillingTests.make_invoice

    def setUp(self):
        self.setUp_fixtures()
        self.environment = patch.dict(os.environ, MAIL_ENV)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        for user in [self.admin, self.assigned, self.other]:
            user.email = user.username+'@example.com'
            user.save(update_fields=['email'])
        self.policy = ReminderPolicy.objects.create(pk=1, enabled=True, email_enabled=True,
                                                    summary_weekday=(self.today.weekday()+1) % 7, send_after=time(0, 0))
        self.scope.next_follow_up = self.today
        self.scope.save(update_fields=['next_follow_up'])
        self.transport = Mock()
        self.transport.send.return_value = ('accepted', 'Accepted by Microsoft', 'provider-reference')

    def queued(self):
        enqueue()
        mail.queue_digests()
        return EmailDelivery.objects.get(kind='reminder')

    def test_preview_is_read_only_and_marks_provisional_amounts(self):
        Scope.objects.filter(pk=self.scope.pk).update(supply_verified=False)
        self.make_scope(project_no='Unassigned', owner=None)
        before = (Notification.objects.count(), EmailDelivery.objects.count())
        groups, missing = mail.preview(self.policy)
        self.assertEqual(missing, 1)
        self.assertEqual(len(groups), 1)
        self.assertIn('Provisional / unverified: INR 800.00', groups[0]['body'])
        self.assertNotIn('localhost', groups[0]['body'])
        self.assertEqual(before, (Notification.objects.count(), EmailDelivery.objects.count()))
        response = self.client.get('/pending-billing/settings/')
        self.assertContains(response, 'finance@example.com')
        self.assertContains(response, 'Preview owner emails')
        self.assertNotContains(response, 'synthetic-test-secret')

    def test_queue_groups_by_owner_and_deduplicates(self):
        self.make_scope(project_no='P-2', next_follow_up=self.today)
        self.make_scope(project_no='OTHER-OWNER', owner=self.other, next_follow_up=self.today)
        self.assertEqual(enqueue(), 3)
        self.assertEqual(mail.queue_digests(), 2)
        self.assertEqual(mail.queue_digests(), 0)
        email = EmailDelivery.objects.get(recipient=self.assigned)
        self.assertEqual(email.notices.count(), 2)
        self.assertNotIn('OTHER-OWNER', email.body)
        self.assertEqual(email.status, 'pending')

    def test_closed_samples_excluded_but_weekend_due_dates_send(self):
        Scope.objects.filter(pk=self.scope.pk).update(is_sample=True)
        self.make_scope(project_no='CLOSED', status='closed', next_follow_up=self.today)
        self.assertEqual(enqueue(), 0)
        Scope.objects.filter(pk=self.scope.pk).update(is_sample=False)
        self.policy.weekdays_only = True
        self.policy.save()
        saturday = self.today+timedelta(days=(5-self.today.weekday()) % 7)
        self.policy.summary_weekday = 4
        self.policy.save()
        Scope.objects.filter(pk=self.scope.pk).update(next_follow_up=saturday)
        self.assertEqual(enqueue(saturday), 1)
        self.assertEqual(mail.queue_digests(saturday), 1)

    def test_stale_followup_without_due_date_is_only_in_weekly_summary(self):
        Scope.objects.filter(pk=self.scope.pk).update(next_follow_up=None, last_follow_up=self.today-timedelta(days=15))
        self.assertEqual(enqueue(), 0)
        summary_day = self.today+timedelta(days=1)
        self.assertEqual(enqueue(summary_day), 1)
        self.assertEqual(Notification.objects.get().kind, 'summary')

    def test_delivery_records_acceptance_without_claiming_inbox_delivery(self):
        email = self.queued()
        self.assertEqual(mail.deliver_pending(self.transport), 1)
        email.refresh_from_db()
        self.assertEqual(email.status, 'accepted')
        self.assertIsNotNone(email.accepted_at)
        self.assertEqual(email.request_id, 'provider-reference')
        self.assertEqual(mail.deliver_pending(self.transport), 0)
        self.transport.send.assert_called_once()

    def test_reassigned_record_removed_before_summary_submission(self):
        second = self.make_scope(project_no='REASSIGNED', next_follow_up=self.today)
        email = self.queued()
        Scope.objects.filter(pk=second.pk).update(owner=self.other)
        mail.deliver_pending(self.transport)
        self.assertNotIn('REASSIGNED', self.transport.send.call_args.args[3])
        email.refresh_from_db()
        self.assertNotIn('REASSIGNED', email.body)

    def test_rescheduled_record_suppressed_before_delivery(self):
        email = self.queued()
        Scope.objects.filter(pk=self.scope.pk).update(next_follow_up=self.today+timedelta(days=40))
        mail.deliver_pending(self.transport)
        email.refresh_from_db()
        self.assertEqual(email.status, 'suppressed')
        self.transport.send.assert_not_called()

    def test_removed_access_and_changed_email_never_redirect_mail(self):
        email = self.queued()
        self.assigned.email = 'new-address@example.com'
        self.assigned.save(update_fields=['email'])
        mail.deliver_pending(self.transport)
        email.refresh_from_db()
        self.assertEqual(email.status, 'suppressed')
        self.transport.send.assert_not_called()

    def test_revoked_access_suppresses_queued_summary(self):
        email = self.queued()
        call_command('set_pending_billing_role', user=self.assigned.username, role='none', stdout=io.StringIO())
        mail.deliver_pending(self.transport)
        email.refresh_from_db()
        self.assertEqual(email.status, 'suppressed')
        self.transport.send.assert_not_called()

    def test_uncertain_submission_is_not_automatically_retried(self):
        email = self.queued()
        self.transport.send.side_effect = RuntimeError('secret must not appear')
        mail.deliver_pending(self.transport)
        email.refresh_from_db()
        self.assertEqual(email.status, 'uncertain')
        self.assertNotIn('secret', email.result)
        self.assertEqual(mail.deliver_pending(self.transport), 0)
        self.transport.send.assert_called_once()

    def test_policy_time_and_test_mode_gate_scheduled_sending(self):
        email = self.queued()
        with patch.dict(os.environ, {'SVNT_PENDING_MAIL_MODE': 'test'}):
            self.assertEqual(mail.deliver_pending(self.transport), 0)
        self.policy.send_after = time(23, 59, 59)
        self.policy.save()
        self.assertEqual(mail.deliver_pending(self.transport), 0)
        self.policy.send_after = time(0, 0)
        self.policy.email_enabled = False
        self.policy.save()
        self.assertEqual(mail.deliver_pending(self.transport), 0)
        email.refresh_from_db()
        self.assertEqual(email.status, 'pending')
        self.transport.send.assert_not_called()

    def test_explicit_test_email_no_project_data_and_repeat_post_is_idempotent(self):
        key = uuid.uuid4()
        with patch.dict(os.environ, {'SVNT_PENDING_MAIL_MODE': 'test'}):
            first = mail.send_test(self.assigned, key, self.admin, self.transport)
            second = mail.send_test(self.assigned, key, self.admin, self.transport)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(first.status, 'accepted')
        self.assertNotIn('Synthetic', first.body)
        self.assertNotIn('800', first.body)
        self.transport.send.assert_called_once()
        self.assertTrue(self.transport.send.call_args.kwargs['test'])

    def test_test_email_requires_admin_and_internal_allowed_recipient(self):
        with self.assertRaises(PermissionDenied):
            mail.send_test(self.assigned, uuid.uuid4(), self.manager, self.transport)
        self.assigned.email = 'customer@external.com'
        self.assigned.save(update_fields=['email'])
        with self.assertRaises(ValidationError):
            mail.send_test(self.assigned, uuid.uuid4(), self.admin, self.transport)
        self.assertEqual(EmailDelivery.objects.count(), 0)
        self.transport.send.assert_not_called()

    def test_ui_requires_explicit_confirmation_and_hides_admin_history(self):
        path = '/pending-billing/settings/'
        data = {'action':'test', 'recipient': self.assigned.pk, 'request_key': str(uuid.uuid4())}
        with patch('modules.pending_billing.outlook.OutlookTransport.send') as send:
            self.assertEqual(self.client.post(path, data).status_code, 200)
            send.assert_not_called()
            self.assertEqual(EmailDelivery.objects.count(), 0)
        self.client.force_login(self.assigned)
        self.assertEqual(self.client.get(path).status_code, 403)
        self.assertEqual(self.client.post(path, {**data, 'confirmed':'on'}).status_code, 403)

    def test_policy_form_time_is_audited_and_saved(self):
        response = self.client.post('/pending-billing/settings/', {'action':'save', 'enabled':'on',
            'send_after':'09:30', 'summary_weekday':4, 'overdue_interval_days':5})
        self.assertEqual(response.status_code, 302)
        self.policy.refresh_from_db()
        self.assertEqual(self.policy.send_after, time(9,30))
        self.assertFalse(self.policy.email_enabled)

    def test_cli_preview_does_not_queue_and_default_command_never_sends(self):
        with patch('modules.pending_billing.outlook.OutlookTransport.send', side_effect=AssertionError('No external calls')):
            call_command('pending_billing_reminders', preview=True, stdout=io.StringIO())
            self.assertEqual(Notification.objects.count(), 0)
            self.assertEqual(EmailDelivery.objects.count(), 0)
            call_command('pending_billing_reminders', stdout=io.StringIO())
            self.assertEqual(EmailDelivery.objects.count(), 1)
            self.assertEqual(EmailDelivery.objects.get().status, 'pending')


    def test_all_email_types_record_required_cc_and_show_settings(self):
        self.policy.summary_weekday = self.today.weekday()
        self.policy.save()
        Scope.objects.filter(pk=self.scope.pk).update(expected_billing_date=self.today-timedelta(days=5))
        with patch.dict(os.environ, {'SVNT_PENDING_MAIL_REQUIRED_CC':'oversight@example.com,admin@example.com'}):
            enqueue()
            mail.queue_digests()
            self.assertEqual(mail.deliver_pending(self.transport), 3)
            mail.send_test(self.assigned, uuid.uuid4(), self.admin, self.transport)
            self.assertEqual(set(EmailDelivery.objects.values_list('kind',flat=True)), {'summary','reminder','overdue','test'})
            for email in EmailDelivery.objects.all():
                self.assertEqual(email.cc_addresses, ['oversight@example.com','admin@example.com'])
            for call in self.transport.send.call_args_list:
                self.assertEqual(call.kwargs['cc'], ['oversight@example.com','admin@example.com'])
            response = self.client.get('/pending-billing/settings/')
            self.assertContains(response, 'Always copy:')
            self.assertContains(response, 'oversight@example.com, admin@example.com')

    def test_calendar_due_dates_and_five_day_overdue_intervals(self):
        due = date(2026, 11, 2)
        self.scope.next_follow_up = due
        self.scope.expected_billing_date = due+timedelta(days=3)
        for offset in range(-2, 17):
            day = due+timedelta(days=offset)
            with self.subTest(offset=offset):
                self.assertEqual(bool(reason_for_kind(self.scope, self.policy, day, 'reminder')), offset in (0, 3))
                self.assertEqual(bool(reason_for_kind(self.scope, self.policy, day, 'overdue')), offset in (5, 10, 15))
        # Day five is Saturday; the five-day interval is calendar days.
        self.assertEqual((due+timedelta(days=5)).weekday(), 5)
        self.scope.status = 'closed'
        self.assertFalse(reason_for_kind(self.scope, self.policy, due+timedelta(days=10), 'overdue'))

    def test_friday_summary_includes_all_open_records_and_separate_alerts(self):
        friday = date(2026, 11, 6)
        self.policy.summary_weekday = 4
        self.policy.save()
        Scope.objects.filter(pk=self.scope.pk).update(next_follow_up=friday, expected_billing_date=friday-timedelta(days=5))
        self.make_scope(project_no='NO-DATES', next_follow_up=None, expected_billing_date=None)
        self.make_scope(project_no='OTHER-OWNER', owner=self.other)
        self.make_scope(project_no='CLOSED', status='closed')
        self.make_scope(project_no='SAMPLE', is_sample=True)
        for day in (friday-timedelta(days=1), friday+timedelta(days=1)):
            groups, _ = mail.preview(self.policy, day)
            self.assertNotIn('summary', [g['kind'] for g in groups])
        self.assertEqual(enqueue(friday), 5)
        self.assertEqual(enqueue(friday), 0)
        self.assertEqual(mail.queue_digests(friday), 4)
        self.assertEqual(mail.queue_digests(friday), 0)
        self.assertEqual(set(EmailDelivery.objects.filter(recipient=self.assigned).values_list('kind', flat=True)),
                         {'summary', 'reminder', 'overdue'})
        summary = EmailDelivery.objects.get(recipient=self.assigned, kind='summary')
        self.assertIn('NO-DATES', summary.body)
        self.assertNotIn('OTHER-OWNER', summary.body)
        with patch('modules.pending_billing.mail.timezone.localdate', return_value=friday), \
             patch('modules.pending_billing.mail.timezone.localtime', return_value=timezone.make_aware(datetime(2026, 11, 6, 10))):
            self.assertEqual(mail.deliver_pending(self.transport), 4)
            self.assertEqual(mail.deliver_pending(self.transport), 0)
        self.assertEqual(self.transport.send.call_count, 4)
        # The weekly email does not reset the original overdue cadence.
        self.assertEqual(enqueue(friday+timedelta(days=5)), 1)
        self.assertEqual(Notification.objects.filter(scheduled_date=friday+timedelta(days=5)).get().kind, 'overdue')

    def test_changed_dates_still_on_interval_invalidate_queued_overdue(self):
        Scope.objects.filter(pk=self.scope.pk).update(next_follow_up=self.today-timedelta(days=5))
        enqueue()
        mail.queue_digests()
        Scope.objects.filter(pk=self.scope.pk).update(next_follow_up=self.today-timedelta(days=10))
        mail.deliver_pending(self.transport)
        self.assertEqual(EmailDelivery.objects.get().status, 'suppressed')
        self.transport.send.assert_not_called()

    def test_closed_record_suppresses_queued_email(self):
        email = self.queued()
        Scope.objects.filter(pk=self.scope.pk).update(status='closed')
        mail.deliver_pending(self.transport)
        email.refresh_from_db()
        self.assertEqual(email.status, 'suppressed')
        self.transport.send.assert_not_called()

    def test_submission_refreshes_financial_values(self):
        email = self.queued()
        Scope.objects.filter(pk=self.scope.pk).update(supply_po=2000)
        mail.deliver_pending(self.transport)
        email.refresh_from_db()
        self.assertIn('1,800.00', email.body)
        self.assertIn('1,800.00', self.transport.send.call_args.args[3])

    def test_local_schedule_configuration_does_not_queue_or_send(self):
        with patch('modules.pending_billing.outlook.OutlookTransport.send', side_effect=AssertionError('No sends')):
            call_command('configure_pending_billing_schedule', stdout=io.StringIO())
        self.policy.refresh_from_db()
        self.assertEqual((self.policy.enabled, self.policy.email_enabled, self.policy.summary_weekday,
                          self.policy.overdue_interval_days, self.policy.send_after), (True, True, 4, 5, time(9, 30)))
        self.assertEqual(Notification.objects.count(), 0)
        self.assertEqual(EmailDelivery.objects.count(), 0)

    def test_preview_date_is_read_only_and_delivery_cannot_use_future_date(self):
        self.policy.summary_weekday = 4
        self.policy.save()
        response = self.client.get('/pending-billing/settings/?preview_date=2026-11-06')
        self.assertContains(response, 'Weekly summary')
        self.assertEqual(Notification.objects.count(), 0)
        self.assertEqual(EmailDelivery.objects.count(), 0)
        response = self.client.get('/pending-billing/settings/?preview_date=bad')
        self.assertContains(response, 'Enter a valid preview date')
        with self.assertRaises(CommandError):
            call_command('pending_billing_reminders', deliver=True, date=date(2026, 11, 6))
        with self.assertRaises(CommandError):
            call_command('pending_billing_reminders', date=date(2026, 11, 6))

    def test_migration_suppresses_only_unsubmitted_legacy_emails(self):
        import importlib
        from django.apps import apps
        from django.db import connection
        for kind, status in [('digest', 'pending'), ('digest', 'accepted'), ('test', 'pending')]:
            EmailDelivery.objects.create(kind=kind, status=status, recipient=self.assigned,
                recipient_address=self.assigned.email, sender='finance@example.com',
                scheduled_date=self.today, dedupe_key=f'{kind}:{status}', subject='Old', body='Old')
        migration = importlib.import_module('modules.pending_billing.migrations.0006_separate_email_schedules')
        migration.suppress_legacy_pending(apps, Mock(connection=connection))
        self.assertEqual(EmailDelivery.objects.get(dedupe_key='digest:pending').status, 'suppressed')
        self.assertEqual(EmailDelivery.objects.get(dedupe_key='digest:accepted').status, 'accepted')
        self.assertEqual(EmailDelivery.objects.get(dedupe_key='test:pending').status, 'pending')


class OutlookTransportTests(TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, MAIL_ENV)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.client = patch('modules.pending_billing.outlook.msal.ConfidentialClientApplication').start()
        self.addCleanup(patch.stopall)
        self.client.return_value.acquire_token_for_client.return_value = {'access_token': 'synthetic-access-token'}
        self.post = patch('modules.pending_billing.outlook.requests.post').start()
        self.post.return_value.status_code = 202
        self.post.return_value.headers = {'request-id':'microsoft-reference'}

    def send(self, **kwargs):
        return outlook.OutlookTransport().send(kwargs.get('sender','finance@example.com'), kwargs.get('recipient','owner@example.com'),
            'Subject', 'Internal body', request_id=uuid.uuid4(), test=kwargs.get('test',False))

    def test_disabled_or_missing_configuration_never_contacts_microsoft(self):
        for change in [{'SVNT_PENDING_MAIL_ENABLED':'0'}, {'SVNT_PENDING_MAIL_CLIENT_SECRET':''}, {'SVNT_PENDING_MAIL_TENANT_ID':'bad'}]:
            with patch.dict(os.environ, change):
                self.assertEqual(self.send()[0], 'blocked')
        self.client.assert_not_called()
        self.post.assert_not_called()

    def test_graph_payload_scoped_sender_sent_items_and_accepted_result(self):
        result = self.send()
        self.assertEqual(result[0], 'accepted')
        self.assertIn('not yet confirmed', result[1])
        self.assertEqual(self.post.call_args.args[0], 'https://graph.microsoft.com/v1.0/users/finance%40example.com/sendMail')
        payload = self.post.call_args.kwargs['json']
        self.assertTrue(payload['saveToSentItems'])
        self.assertEqual(payload['message']['toRecipients'], [{'emailAddress':{'address':'owner@example.com'}}])
        self.assertFalse(self.post.call_args.kwargs['allow_redirects'])
        self.client.return_value.acquire_token_for_client.assert_called_once_with(scopes=['https://graph.microsoft.com/.default'])

    def test_external_recipient_wrong_sender_and_test_mode_block_digests(self):
        self.assertEqual(self.send(recipient='client@outside.com')[0], 'blocked')
        self.assertEqual(self.send(sender='other@example.com')[0], 'blocked')
        with patch.dict(os.environ, {'SVNT_PENDING_MAIL_MODE':'test'}):
            self.assertEqual(self.send()[0], 'blocked')
            self.assertEqual(self.send(test=True)[0], 'accepted')
        self.post.assert_called_once()

    def test_required_cc_applies_to_regular_and_test_mail_without_duplicates(self):
        with patch.dict(os.environ, {'SVNT_PENDING_MAIL_REQUIRED_CC':
                'Oversight@example.com, owner@example.com,oversight@example.com,admin@example.com'}):
            for test in (False, True):
                with self.subTest(test=test):
                    self.assertEqual(self.send(test=test)[0], 'accepted')
                    payload = self.post.call_args.kwargs['json']['message']
                    self.assertEqual(payload['ccRecipients'], [{'emailAddress':{'address':'oversight@example.com'}},
                                                              {'emailAddress':{'address':'admin@example.com'}}])
                    self.assertEqual(payload['toRecipients'], [{'emailAddress':{'address':'owner@example.com'}}])

    def test_invalid_or_external_required_cc_blocks_submission(self):
        for value in ('bad-address', 'reviewer@outside.com', 'reviewer@example.com,'):
            with self.subTest(value=value), patch.dict(os.environ, {'SVNT_PENDING_MAIL_REQUIRED_CC':value}):
                self.assertFalse(outlook.configuration()['ready'])
                self.assertEqual(self.send()[0], 'blocked')
        self.client.assert_not_called()
        self.post.assert_not_called()

    def test_caller_cannot_omit_required_cc(self):
        with patch.dict(os.environ, {'SVNT_PENDING_MAIL_REQUIRED_CC':'oversight@example.com'}):
            result = outlook.OutlookTransport().send('finance@example.com','owner@example.com','Subject','Body',
                request_id=uuid.uuid4(),cc=[])
            self.assertEqual(result[0], 'blocked')
        self.post.assert_not_called()

    def test_token_failure_does_not_submit_email_or_expose_details(self):
        self.client.return_value.acquire_token_for_client.return_value = {'error':'synthetic-private-error'}
        state, result, _ = self.send()
        self.assertEqual(state,'blocked')
        self.assertNotIn('synthetic-private-error',result)
        self.post.assert_not_called()

    def test_rejections_and_ambiguous_failures_have_no_automatic_retries(self):
        for code, expected in [(403,'failed'), (429,'failed'), (500,'uncertain'), (302,'failed')]:
            self.post.reset_mock()
            self.post.return_value.status_code = code
            self.assertEqual(self.send()[0],expected)
            self.post.assert_called_once()
        self.post.reset_mock()
        self.post.side_effect = requests.Timeout('private request details')
        state, result, _ = self.send()
        self.assertEqual(state,'uncertain')
        self.assertNotIn('private request details',result)
        self.post.assert_called_once()
