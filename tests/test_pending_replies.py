import os,uuid,io
from datetime import timedelta,time
from unittest.mock import Mock,patch
from django.test import TestCase
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.core.management import call_command
from modules.pending_billing.models import Scope,ReminderPolicy,EmailDelivery,FollowUpAssignment,FollowUpRecipient,MailReply,MailSyncCursor,ImportBatch,ImportRow
from modules.pending_billing import mail,replies,assigned_mail
from modules.pending_billing.notifications import enqueue,reason_for_kind
from modules.pending_billing.verification import confirm_snapshot
from modules.pending_billing.graph_mail import GraphMailbox,send_project
from webapp.models import InternalTeam


class AssignedReplyTests(TestCase):
    def setUp(self):
        self.env=patch.dict(os.environ,{'SVNT_PENDING_MAIL_SENDER':'billing@svntech.com',
            'SVNT_PENDING_MAIL_TENANT_ID':'11111111-1111-1111-1111-111111111111',
            'SVNT_PENDING_MAIL_CLIENT_ID':'22222222-2222-2222-2222-222222222222',
            'SVNT_PENDING_MAIL_CLIENT_SECRET':'synthetic-only','SVNT_PENDING_MAIL_ENABLED':'1','SVNT_PENDING_MAIL_MODE':'live',
            'SVNT_PENDING_MAIL_INTERNAL_DOMAINS':'svntech.com','SVNT_PENDING_MAIL_REQUIRED_CC':'vineet@svntech.com,amcsupport@svntech.com'})
        self.env.start();self.addCleanup(self.env.stop)
        self.admin=get_user_model().objects.create_superuser('qa-admin','vineet@svntech.com','test-only')
        self.owner=get_user_model().objects.create_user('owner',email='owner@svntech.com')
        self.worker=get_user_model().objects.create_user('worker',email='worker@svntech.com')
        for u in (self.owner,self.worker):u.user_permissions.add(*Permission.objects.filter(content_type__app_label='pending_billing',codename__in=['access_pending','followup_pending']))
        self.today=timezone.localdate()
        self.scope=Scope.objects.create(project_no='QA-1',customer='Customer',company='SVNT',customer_po_number='PO-1',
            supply_po=1000,opening_supply_billed=200,owner=self.owner,status='open',created_by=self.admin,next_follow_up=self.today)
        self.assignment=FollowUpAssignment.objects.create(scope=self.scope,updated_by=self.admin)
        FollowUpRecipient.objects.create(assignment=self.assignment,person=self.worker)
        self.policy=ReminderPolicy.objects.create(pk=1,enabled=True,email_enabled=True,send_after=time(0),summary_weekday=(self.today.weekday()+1)%7)
        self.client.force_login(self.admin)

    def queue(self):
        mail.queue_digests()
        return EmailDelivery.objects.get(scope=self.scope)

    def sent(self):
        email=self.queue()
        transport=Mock();transport.send_project.return_value=('accepted','accepted','request')
        self.assertTrue(mail.deliver_one(email.pk,transport));email.refresh_from_db()
        self.assertEqual(email.status,'accepted')
        message={'id':'sent-id','subject':email.subject,'from':{'emailAddress':{'address':email.sender}},
            'toRecipients':[{'emailAddress':{'address':a}} for a in email.to_addresses],
            'ccRecipients':[{'emailAddress':{'address':a}} for a in email.cc_addresses],
            'sentDateTime':timezone.now().isoformat(),'isDraft':False,'internetMessageId':'<sent@svntech.com>',
            'conversationId':'thread-one','internetMessageHeaders':[{'name':'x-svnt-delivery-id','value':str(email.pk)}]}
        replies.register_sent(message,email.sender);email.refresh_from_db()
        self.assertEqual(email.internet_message_id,'<sent@svntech.com>')
        return email

    def message(self,text='Power cable arriving Monday.',**kwargs):
        return {'id':'reply-one','internetMessageId':'<reply@svntech.com>','conversationId':'thread-one',
            'internetMessageHeaders':[{'name':'In-Reply-To','value':'<sent@svntech.com>'}],
            'from':{'emailAddress':{'address':self.worker.email}},'receivedDateTime':timezone.now().isoformat(),
            'subject':'Re: SVNT Finance QA-1','uniqueBody':{'contentType':'text','content':text},'isDraft':False,**kwargs}

    def test_joint_assignees_and_team_receive_single_project_message(self):
        team=InternalTeam.objects.create(name='Purchase',email='purchase@svntech.com',email_verified=True)
        FollowUpRecipient.objects.create(assignment=self.assignment,team=team)
        FollowUpRecipient.objects.create(assignment=self.assignment,person=self.owner)
        email=self.queue()
        self.assertEqual(set(email.to_addresses),{'worker@svntech.com','owner@svntech.com','purchase@svntech.com'})
        self.assertEqual(set(email.cc_addresses),{'vineet@svntech.com','amcsupport@svntech.com'})
        self.assertIn('[PB:',email.subject)
        self.assertEqual(mail.queue_digests(),0)
        enqueue();self.assertEqual(set(self.scope.notifications.values_list('recipient_id',flat=True)),{self.worker.pk,self.owner.pk})

    def test_assignment_or_date_change_suppresses_stale_message(self):
        email=self.queue();self.scope.next_follow_up=self.today+timedelta(days=1);self.scope.save()
        transport=Mock();mail.deliver_one(email.pk,transport);transport.send_project.assert_not_called()
        email.refresh_from_db();self.assertEqual(email.status,'suppressed')

    def test_recipient_email_change_suppresses(self):
        email=self.queue();self.worker.email='changed@svntech.com';self.worker.save()
        transport=Mock();mail.deliver_one(email.pk,transport);transport.send_project.assert_not_called()

    def test_paused_queue_send_sync_and_http_make_no_network_calls(self):
        marker=settings.DATA_DIR/'mail-paused';marker.write_text('paused')
        sync_marker=settings.DATA_DIR/'pending-reply-sync-enabled';sync_marker.touch()
        try:
            with patch('modules.pending_billing.graph_mail.requests.request') as network:
                self.assertEqual(mail.queue_digests(),0)
                with self.assertRaises(ValidationError):replies.sync()
                with self.assertRaises(ValidationError):GraphMailbox(reading=True).get('https://graph.microsoft.com/v1.0/users/billing%40svntech.com/messages')
                network.assert_not_called()
        finally:marker.unlink();sync_marker.unlink()

    def test_reply_logs_text_date_once_without_financial_changes(self):
        self.sent();before=(self.scope.supply_po,self.scope.opening_supply_billed,self.scope.owner_id)
        message=self.message();reply=replies.ingest(message,'billing@svntech.com');reply.refresh_from_db()
        self.assertEqual(reply.status,'applied');self.scope.refresh_from_db()
        self.assertEqual(self.scope.last_follow_up,self.today)
        self.assertIn('Power cable',self.scope.last_outcome)
        version=self.scope.version
        replies.ingest(message,'billing@svntech.com');replies.ingest({**message,'id':'moved-id'},'billing@svntech.com')
        self.scope.refresh_from_db();self.assertEqual(self.scope.version,version);self.assertEqual(MailReply.objects.count(),1)
        self.assertEqual((self.scope.supply_po,self.scope.opening_supply_billed,self.scope.owner_id),before)

    def test_completion_is_accounts_review_not_closure(self):
        self.sent();replies.ingest(self.message('Invoice raised.'),'billing@svntech.com')
        self.scope.refresh_from_db();self.assertTrue(self.scope.accounts_review_pending)
        self.assertEqual(self.scope.status,'open');self.assertEqual(self.scope.components[0]['balance'],800)
        self.assertFalse(reason_for_kind(self.scope,self.policy,self.today,'reminder'))
        summary_day=self.today+timedelta(days=1)
        self.assertTrue(reason_for_kind(self.scope,self.policy,summary_day,'summary'))
        response=self.client.get('/pending-billing/?queue=accounts_review');self.assertContains(response,'QA-1')
        response=self.client.get(f'/pending-billing/scopes/{self.scope.pk}/');self.assertContains(response,'Invoice raised.')
        replies.review_accounts(self.scope,self.scope.version,'Invoice checked; awaiting remaining billing.',self.admin)
        self.scope.refresh_from_db();self.assertFalse(self.scope.accounts_review_pending)

    def test_classifier_avoids_negated_future_partial_quoted_and_question_text(self):
        for text in ['Done','Billing done.','Invoice raised','Billing has been done']:
            self.assertEqual(replies.classify(text),'billing_done',text)
        for text in ['Not done','Invoice not raised','Invoice will be raised','Billing partially done','Is billing done?',
                     'Done with cable discussion','Please confirm invoice raised','Invoice hasn’t been raised yet']:
            self.assertEqual(replies.classify(text),'update',text)
        m=self.message('Still discussing.\nFrom: Owner\nInvoice raised.')
        self.assertEqual(replies.classify(replies.reply_text(m)),'update')

    def test_unknown_sender_automatic_reply_and_subject_only_never_update_scope(self):
        self.sent()
        cases=[self.message('Done',**{'from':{'emailAddress':{'address':'outsider@svntech.com'}}}),
            self.message('Done',id='auto',internetMessageId='<auto@svntech.com>',internetMessageHeaders=[{'name':'Auto-Submitted','value':'auto-replied'}]),
            self.message('Done',id='no-ref',internetMessageId='<noref@svntech.com>',internetMessageHeaders=[])]
        for m in cases:replies.ingest(m,'billing@svntech.com')
        self.scope.refresh_from_db();self.assertIsNone(self.scope.last_follow_up);self.assertFalse(self.scope.accounts_review_pending)
        self.assertEqual(MailReply.objects.filter(status='review').count(),2)
        self.assertEqual(MailReply.objects.filter(status='ignored').count(),1)

    def test_out_of_order_reply_does_not_replace_latest_update(self):
        email=self.sent();EmailDelivery.objects.filter(pk=email.pk).update(created_at=timezone.now()-timedelta(days=4))
        replies.ingest(self.message('Latest update'),'billing@svntech.com')
        replies.ingest(self.message('Done',id='old',internetMessageId='<old@svntech.com>',receivedDateTime=(timezone.now()-timedelta(days=2)).isoformat()),'billing@svntech.com')
        self.scope.refresh_from_db();self.assertIn('Latest update',self.scope.last_outcome);self.assertFalse(self.scope.accounts_review_pending)
        self.assertEqual(self.scope.mail_replies.count(),2)

    def test_newer_manual_discussion_is_not_replaced_by_older_email_same_day(self):
        from modules.pending_billing.models import FollowUp
        self.sent()
        Scope.objects.filter(pk=self.scope.pk).update(last_follow_up=self.today,last_outcome='Manual discussion')
        FollowUp.objects.create(scope=self.scope,actor=self.admin,followed_up_on=self.today,outcome='Manual discussion',next_action='Review')
        replies.ingest(self.message('Earlier email',receivedDateTime=(timezone.now()-timedelta(minutes=1)).isoformat()),'billing@svntech.com')
        self.scope.refresh_from_db();self.assertEqual(self.scope.last_outcome,'Manual discussion')

    def test_paused_delivery_does_not_consume_queued_record(self):
        email=self.queue();marker=settings.DATA_DIR/'mail-paused';marker.touch()
        try:
            transport=Mock();self.assertFalse(mail.deliver_one(email.pk,transport));transport.send_project.assert_not_called()
            email.refresh_from_db();self.assertEqual(email.status,'pending')
        finally:marker.unlink()

    def test_sync_failure_retains_cursor_and_rejects_external_continuation_url(self):
        self.sent();marker=settings.DATA_DIR/'pending-reply-sync-enabled';marker.touch()
        try:
            fake=Mock();fake.mailbox='billing@svntech.com';fake.root='https://graph.microsoft.com/v1.0/users/billing%40svntech.com'
            fake.get.side_effect=ValidationError('Temporary failure')
            with self.assertRaises(ValidationError):replies.sync(fake)
            self.assertEqual(MailSyncCursor.objects.get().delta_url,'')
            with patch('modules.pending_billing.graph_mail.requests.request') as network:
                with self.assertRaises(ValidationError):GraphMailbox(reading=True).get('https://example.com/steal')
                network.assert_not_called()
        finally:marker.unlink()

    def test_weekly_summary_stays_separate_and_recipient_change_checks_apply(self):
        self.policy.summary_weekday=self.today.weekday();self.policy.save()
        enqueue();mail.queue_digests()
        self.assertEqual(set(EmailDelivery.objects.values_list('kind',flat=True)),{'summary','reminder'})
        email=EmailDelivery.objects.get(scope=self.scope)
        self.worker.is_active=False;self.worker.save()
        transport=Mock();mail.deliver_one(email.pk,transport);transport.send_project.assert_not_called()

    def test_unchanged_import_plan_retains_financial_verification(self):
        from modules.pending_billing.importing import make_plan,commit_import,scope_values
        self.scope.supply_verified=True;self.scope.opening_as_of=self.today;self.scope.save()
        proposal={'project_no':self.scope.project_no,'project_type':self.scope.project_type,'company':self.scope.company,
            'customer':self.scope.customer,'customer_po_number':self.scope.customer_po_number,
            'supply_po':'1000.00','opening_supply_billed':'200.00','status':'open'}
        plan=make_plan(proposal,[self.scope]);self.assertFalse(plan['resets_verification'])
        batch=ImportBatch.objects.create(filename='same-values.xlsx',sha256='f'*64,actor=self.admin)
        ImportRow.objects.create(batch=batch,sheet='Supply Project List',row_number=2,proposed=proposal,plan=plan,decision='include')
        commit_import(batch,self.admin);self.scope.refresh_from_db()
        self.assertTrue(self.scope.supply_verified);self.assertEqual(self.scope.opening_as_of,self.today)

    def test_sync_sent_then_inbox_and_continuation_dedup(self):
        email=self.sent();message=self.message('Billing done')
        marker=settings.DATA_DIR/'pending-reply-sync-enabled';marker.touch()
        fake=Mock();fake.mailbox='billing@svntech.com';fake.root='https://graph.microsoft.com/v1.0/users/billing%40svntech.com'
        fake.get.side_effect=[{'value':[],'@odata.deltaLink':fake.root+'/mailFolders/sentitems/messages/delta?x=1'},
            {'value':[{'id':'reply-one'}],'@odata.deltaLink':fake.root+'/mailFolders/inbox/messages/delta?x=2'}]
        fake.message.return_value=message
        try:replies.sync(fake)
        finally:marker.unlink()
        self.assertEqual(MailSyncCursor.objects.count(),2)
        self.assertEqual(MailReply.objects.get().status,'applied')

    def test_graph_envelope_keeps_all_to_cc_and_correlation_header(self):
        email=self.queue()
        response=Mock(status_code=202,headers={})
        with patch.object(GraphMailbox,'request',return_value=response) as request:
            self.assertEqual(send_project(email)[0],'accepted')
        payload=request.call_args.kwargs['json']['message']
        self.assertEqual(payload['internetMessageHeaders'],[{'name':'x-svnt-delivery-id','value':str(email.pk)}])
        self.assertEqual({a['emailAddress']['address'] for a in payload['ccRecipients']},{self.owner.email,'vineet@svntech.com','amcsupport@svntech.com'})

    def test_bulk_confirmation_records_snapshot_and_preserves_amounts(self):
        batch=ImportBatch.objects.create(filename='verified.xlsx',sha256='x'*64,actor=self.admin)
        ImportRow.objects.create(batch=batch,sheet='Supply Project List',row_number=2,scope=self.scope)
        self.assertEqual(confirm_snapshot({str(self.scope.pk):self.scope.version},self.today,'User confirmed workbook verified through today',self.admin),1)
        self.scope.refresh_from_db();self.assertTrue(self.scope.supply_verified);self.assertEqual(self.scope.opening_as_of,self.today)
        self.assertEqual(self.scope.components[0]['balance'],800)
        with self.assertRaises(ValidationError):confirm_snapshot({str(self.scope.pk):self.scope.version},self.today,'Repeat',self.admin)
        self.client.force_login(self.worker)
        for p in ['/pending-billing/replies/','/pending-billing/finance-review/',f'/pending-billing/scopes/{self.scope.pk}/accounts-review/']:
            self.assertEqual(self.client.get(p).status_code,403)

    def test_review_pages_and_manual_matching_do_not_send(self):
        self.sent();reply=replies.ingest(self.message(internetMessageHeaders=[]),'billing@svntech.com')
        self.assertEqual(self.client.get('/pending-billing/replies/').status_code,200)
        self.assertEqual(self.client.get('/pending-billing/finance-review/').status_code,200)
        self.assertEqual(self.client.get(f'/pending-billing/replies/{reply.pk}/').status_code,200)
        response=self.client.post(f'/pending-billing/replies/{reply.pk}/',{'action':'match','scope':str(self.scope.pk),'reason':'Checked this project with sender'})
        self.assertEqual(response.status_code,302);reply.refresh_from_db();self.assertEqual(reply.status,'applied')
