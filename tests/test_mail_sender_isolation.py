import io
import json
import os
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch
from django.conf import settings
from django.test import TestCase, override_settings
from django.utils import timezone
from modules.pending_billing import outlook as pending
from modules.receivables import outlook as receivables, notifications
from modules.receivables.models import ReminderPolicy, Notification, Activity, Retention
import test_tracker as fixtures


def mail_env(prefix, sender, secret):
    return {prefix+'SENDER':sender, prefix+'CLIENT_SECRET':secret, prefix+'ENABLED':'1', prefix+'MODE':'live',
        prefix+'TENANT_ID':'11111111-1111-1111-1111-111111111111',
        prefix+'CLIENT_ID':'22222222-2222-2222-2222-222222222222', prefix+'INTERNAL_DOMAINS':'example.test'}


ENV = {**mail_env('SVNT_PENDING_MAIL_', 'billing@example.test', 'synthetic-billing-secret'),
       **mail_env('SVNT_RECEIVABLES_MAIL_', 'rehman@example.test', 'synthetic-receivables-secret')}


class MailSenderIsolationTests(TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, ENV)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.auth = patch('svnt.outlook_mail.msal.ConfidentialClientApplication').start()
        self.post = patch('svnt.outlook_mail.requests.post').start()
        self.addCleanup(patch.stopall)
        self.auth.return_value.acquire_token_for_client.return_value = {'access_token':'synthetic-token'}
        self.post.return_value.status_code = 202
        self.post.return_value.headers = {'request-id':'synthetic-request'}

    def test_each_module_uses_its_own_sender_and_secret(self):
        for module, sender, secret in [(pending,'billing@example.test','synthetic-billing-secret'),
                                        (receivables,'rehman@example.test','synthetic-receivables-secret')]:
            self.assertEqual(module.configuration()['sender'], sender)
            state, _, _ = module.OutlookTransport().send(sender,'staff@example.test','Subject','Body',request_id=uuid.uuid4())
            self.assertEqual(state,'accepted')
            self.assertIn('/users/'+sender.replace('@','%40')+'/sendMail', self.post.call_args.args[0])
            self.assertEqual(self.auth.call_args.kwargs['client_credential'], secret)

    def test_cross_sender_and_cross_credentials_are_rejected(self):
        for module, wrong_sender in [(pending,'rehman@example.test'),(receivables,'billing@example.test')]:
            self.assertEqual(module.OutlookTransport().send(wrong_sender,'staff@example.test','S','B',request_id=uuid.uuid4())[0], 'blocked')
        with patch.dict(os.environ, {'SVNT_RECEIVABLES_MAIL_CLIENT_SECRET':''}):
            self.assertFalse(receivables.configuration()['ready'])
            self.assertTrue(pending.configuration()['ready'])
            self.assertEqual(notifications.EmailTransport().send('staff@example.test','S','B')[0], 'blocked')
        self.post.assert_not_called()
        self.auth.assert_not_called()

    def test_billing_cc_does_not_apply_to_receivables(self):
        with patch.dict(os.environ, {'SVNT_PENDING_MAIL_REQUIRED_CC':'oversight@example.test,admin@example.test',
                                   'SVNT_RECEIVABLES_MAIL_REQUIRED_CC':'oversight@example.test,admin@example.test'}):
            pending.OutlookTransport().send('billing@example.test','staff@example.test','S','B',request_id=uuid.uuid4())
            self.assertEqual(len(self.post.call_args.kwargs['json']['message']['ccRecipients']),2)
            receivables.OutlookTransport().send('rehman@example.test','staff@example.test','S','B',request_id=uuid.uuid4())
            self.assertNotIn('ccRecipients', self.post.call_args.kwargs['json']['message'])

    def test_global_pause_blocks_both_modules_including_tests_and_smtp(self):
        with tempfile.TemporaryDirectory(dir=settings.DATA_DIR) as temporary, override_settings(DATA_DIR=Path(temporary)):
            marker = Path(temporary)/'mail-paused'
            marker.touch()
            for module, sender in [(pending,'billing@example.test'),(receivables,'rehman@example.test')]:
                self.assertFalse(module.configuration()['ready'])
                self.assertFalse(module.configuration()['enabled'])
                for test in (False, True):
                    self.assertEqual(module.OutlookTransport().send(sender,'staff@example.test','S','B',
                        request_id=uuid.uuid4(),test=test)[0], 'blocked')
            with patch('modules.receivables.notifications.outlook_selected',return_value=False), \
                 patch('modules.receivables.notifications.get_connection') as smtp:
                self.assertEqual(notifications.EmailTransport().send('staff@example.test','S','B')[0],'blocked')
                self.assertEqual(notifications.deliver_pending(),0)
                smtp.assert_not_called()
            self.auth.assert_not_called()
            self.post.assert_not_called()
            marker.unlink()
            self.assertTrue(pending.configuration()['ready'])

    def test_receivables_graph_never_falls_back_to_smtp(self):
        with patch.dict(os.environ, {'SVNT_RECEIVABLES_MAIL_ENABLED':'0','SVNT_TRACKER_EMAIL_ENABLED':'1',
                                   'SVNT_TRACKER_SMTP_HOST':'smtp.example.test','SVNT_TRACKER_EMAIL_FROM':'wrong@example.test'}), \
             patch('modules.receivables.notifications.get_connection') as smtp:
            self.assertEqual(notifications.EmailTransport().send('staff@example.test','S','B')[0], 'blocked')
            smtp.assert_not_called()
            self.post.assert_not_called()

    def test_profile_files_are_separate_and_ui_displays_receivables_sender(self):
        with tempfile.TemporaryDirectory(dir=settings.DATA_DIR) as temporary:
            root = Path(temporary)
            (root/'pending-mail.local.json').write_text(json.dumps({'sender':'billing@example.test',
                'required_cc':['oversight@example.test','admin@example.test']}))
            (root/'receivables-mail.local.json').write_text(json.dumps({'sender':'rehman@example.test'}))
            with patch.dict(os.environ, {k:v for k,v in os.environ.items() if not k.startswith(('SVNT_PENDING_MAIL_', 'SVNT_RECEIVABLES_MAIL_'))}, clear=True), override_settings(DATA_DIR=root):
                self.assertEqual(pending.configuration()['sender'],'billing@example.test')
                self.assertEqual(pending.configuration()['required_cc'],['oversight@example.test','admin@example.test'])
                self.assertEqual(receivables.configuration()['sender'],'rehman@example.test')
                self.assertEqual(receivables.configuration()['required_cc'],[])
                (root/'receivables-mail.local.json').unlink()
                self.assertEqual(receivables.configuration()['sender'],'')


class ReceivablesOutlookDeliveryTests(TestCase):
    def setUp(self):
        fixtures.TrackerTests.setUp(self)
        self.environment = patch.dict(os.environ, ENV)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        ReminderPolicy.objects.create(pk=1, enabled=True, email_enabled=True)
        self.item.next_follow_up=timezone.localdate()
        self.item.save()

    def test_both_receivables_and_retention_use_rehman_and_audit_provider(self):
        Retention.objects.create(kind='retention',customer='Synthetic customer',reference='RET-1',
            created_by=self.admin,owner=self.assigned,next_follow_up=timezone.localdate())
        notifications.enqueue()
        with patch('modules.receivables.outlook.OutlookTransport.send',return_value=('accepted','Accepted by Microsoft','trace-reference')) as send:
            self.assertEqual(notifications.deliver_pending(),2)
            self.assertEqual(notifications.deliver_pending(),0)
        self.assertTrue(all(call.args[0]=='rehman@example.test' for call in send.call_args_list))
        self.assertEqual(Notification.objects.filter(channel='email',status='accepted').count(),2)
        for audit in Activity.objects.filter(action='notification_result'):
            self.assertEqual(audit.details['sender'],'rehman@example.test')
            self.assertEqual(audit.details['request_id'],'trace-reference')

    def test_disconnected_or_test_mode_does_not_consume_pending_notices(self):
        notifications.enqueue()
        for change in [{'SVNT_RECEIVABLES_MAIL_CLIENT_SECRET':''},{'SVNT_RECEIVABLES_MAIL_MODE':'test'}]:
            with patch.dict(os.environ,change), patch('modules.receivables.outlook.OutlookTransport.send') as send:
                self.assertEqual(notifications.deliver_pending(),0)
                send.assert_not_called()
        self.assertEqual(Notification.objects.filter(channel='email',status='pending').count(),1)

    def test_settings_show_module_sender_without_credentials(self):
        response=self.client.get('/receivables/settings/')
        self.assertContains(response,'rehman@example.test')
        self.assertNotContains(response,'billing@example.test')
        self.assertNotContains(response,'synthetic-receivables-secret')
