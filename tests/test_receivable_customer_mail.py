import os
from datetime import date,timedelta,time
from unittest.mock import patch,Mock
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase,Client
from django.utils import timezone
from modules.receivables.models import Receivable,Retention,ReminderPolicy,Notification,CustomerMailProfile,CustomerDraft,Movement,WorkItem
from modules.receivables import customer_mail as customer
from modules.receivables.notifications import reason_for_kind,enqueue,deliver_pending
from modules.receivables.draft_transport import DraftTransport


TODAY=date(2026,11,6) # Friday


class CustomerMailTests(TestCase):
    def setUp(self):
        self.admin=get_user_model().objects.create_superuser('reviewer','vineet@svntech.com','synthetic')
        self.owner=get_user_model().objects.create_superuser('owner','owner@svntech.com','synthetic')
        self.client.force_login(self.admin)
        self.clock=patch('django.utils.timezone.localdate',return_value=TODAY);self.clock.start();self.addCleanup(self.clock.stop)
        self.profile=CustomerMailProfile.objects.create(company='SVNT',customer='Customer A',to_addresses=['customer@example.test'],enabled=True,
            verification_note='Verified customer AP contact',verified_by=self.admin)
        self.item=Receivable.objects.create(kind='receivable',company='SVNT',customer='Customer A',reference='INV-1',po_number='PO-1',
            invoice_date=TODAY-timedelta(days=40),due_date=TODAY,due_date_verified=True,opening_balance=100,balance_confirmed=True,
            balance_as_of=TODAY-timedelta(days=10),owner=self.owner,created_by=self.admin,contact_email='customer@example.test',remarks='PRIVATE INTERNAL NOTE')

    def draft(self):
        customer.prepare_drafts(self.admin);return CustomerDraft.objects.get()

    def test_three_cadences_and_zero_early_reminders(self):
        policy=ReminderPolicy()
        assert reason_for_kind(self.item,policy,TODAY,'summary')
        assert reason_for_kind(self.item,policy,TODAY,'reminder')
        assert not reason_for_kind(self.item,policy,TODAY,'overdue')
        assert not reason_for_kind(self.item,policy,TODAY-timedelta(days=1),'reminder')
        for days in range(1,16):
            assert bool(reason_for_kind(self.item,policy,TODAY+timedelta(days=days),'overdue'))==(days%5==0)
        self.item.due_date_verified=False
        assert not reason_for_kind(self.item,policy,TODAY,'reminder')

    def test_prepare_is_local_idempotent_and_uses_current_balance(self):
        Movement.objects.create(item=self.item,kind='payment',amount=25,effective_date=TODAY,actor=self.admin,note='Verified paid')
        with patch('svnt.outlook_mail.requests.post') as post:
            draft=self.draft();assert customer.prepare_drafts(self.admin)==(0,0);post.assert_not_called()
        assert draft.snapshot['rows'][0]['outstanding']=='75.00'
        assert draft.snapshot['rows'][0]['days_outstanding']==40 and draft.snapshot['rows'][0]['days_overdue']==0
        assert draft.cc_addresses==['owner@svntech.com']
        assert 'PRIVATE INTERNAL NOTE' not in draft.body_html and 'PO-1' in draft.body_html
        assert 'Days since invoice' in draft.body_html and 'Days overdue' in draft.body_html
        assert Notification.objects.count()==0

    def test_no_cross_customer_company_owner_or_type_grouping(self):
        other=get_user_model().objects.create_user('other-owner',email='other@svntech.com')
        self.item.pk=None;self.item.id=None;self.item.workitem_ptr_id=None;self.item.owner=other;self.item.reference='INV-2';self.item.save()
        plans,_=customer.candidates();assert len(plans)==2
        assert all(len(plan['snapshot']['rows'])==1 for plan in plans)

    def test_block_unverified_wrong_recipient_paid_and_missing_po(self):
        for field,value in [('balance_confirmed',False),('contact_email','wrong@example.test'),('opening_balance',0),('po_number',''),
            ('status','disputed'),('status','on_hold'),('due_date_verified',False),('invoice_date',None),('owner',None)]:
            original=getattr(self.item,field);setattr(self.item,field,value);self.item.save()
            assert not customer.candidates()[0],field
            setattr(self.item,field,original);self.item.save()
        self.profile.enabled=False;self.profile.save();assert not customer.candidates()[0]

    def test_retention_needs_verified_release_evidence(self):
        item=Retention.objects.create(kind='retention',company='SVNT',customer='Customer A',reference='RET-1',po_number='PO-1',voucher_number='JV1',
            invoice_date=TODAY-timedelta(days=200),due_date=TODAY,due_date_verified=True,opening_balance=40,balance_confirmed=True,
            balance_as_of=TODAY-timedelta(days=1),owner=self.owner,created_by=self.admin)
        plans,blocked=customer.candidates();assert len(plans)==1 and any(x['item'].pk==item.pk for x in blocked)
        item.release_conditions='Warranty completed';item.release_evidence='Acceptance certificate checked';item.save()
        plans,_=customer.candidates();assert len(plans)==2
        assert 'JV1' in next(p['body_html'] for p in plans if p['kind']=='retention')

    def test_stale_balance_contact_date_and_profile_block_approval(self):
        draft=self.draft();customer.review_draft(draft.pk,self.admin,'Checked ledger and recipients')
        self.item.opening_balance=90;self.item.version+=1;self.item.save()
        with self.assertRaises(ValidationError):customer.check_current(draft)
        draft=customer.review_draft(draft.pk,self.admin,'Refresh',refresh=True)
        assert draft.reviewed_at is None and draft.snapshot['rows'][0]['outstanding']=='90.00'
        customer.review_draft(draft.pk,self.admin,'Checked again')
        self.profile.version+=1;self.profile.save()
        with self.assertRaises(ValidationError):customer.check_current(draft)

    def test_resolved_cycle_not_recreated_and_unsent_blocks_next_cycle(self):
        self.item.due_date=TODAY-timedelta(days=5);self.item.save();draft=self.draft()
        assert customer.prepare_drafts(self.admin,TODAY+timedelta(days=5))[0]==0
        customer.resolve_draft(draft.pk,self.admin,'Discarded locally, no Outlook copy')
        assert customer.prepare_drafts(self.admin)[0]==0
        assert customer.prepare_drafts(self.admin,TODAY+timedelta(days=5))[0]==1

    def test_global_pause_blocks_export_and_network(self):
        draft=self.draft();customer.review_draft(draft.pk,self.admin,'Checked')
        marker=settings.DATA_DIR/'mail-paused';marker.touch();self.addCleanup(marker.unlink)
        with patch('svnt.outlook_mail.requests.post') as post,patch('svnt.outlook_mail.msal.ConfidentialClientApplication') as auth:
            assert DraftTransport().create(draft)[0]=='blocked'
            with self.assertRaises(ValidationError):customer.export_draft(draft.pk,self.admin)
            post.assert_not_called();auth.assert_not_called()
        assert marker.exists()

    def test_export_create_only_and_no_retry_after_uncertain(self):
        draft=self.draft();customer.review_draft(draft.pk,self.admin,'Reviewed current ledger')
        with patch('modules.receivables.draft_transport.draft_connection',return_value={'ready':True}):
            fake=Mock();fake.create.return_value=('uncertain','Timeout','','')
            assert customer.export_draft(draft.pk,self.admin,fake)=='uncertain'
            with self.assertRaises(ValidationError):customer.export_draft(draft.pk,self.admin,fake)
            assert fake.create.call_count==1
        assert customer.prepare_drafts(self.admin)[0]==0

    def test_graph_transport_only_posts_draft_and_records_provider_id(self):
        draft=self.draft()
        config={'ready':True,'sender':'rehman@svntech.com','client_id':'app','tenant_id':'tenant'}
        with patch('modules.receivables.draft_transport.draft_connection',return_value=config),patch.dict(os.environ,{'SVNT_RECEIVABLES_MAIL_CLIENT_SECRET':'fake'}),\
            patch('svnt.outlook_mail.msal.ConfidentialClientApplication') as auth,patch('svnt.outlook_mail.requests.post') as post:
            auth.return_value.acquire_token_for_client.return_value={'access_token':'fake'}
            post.return_value.status_code=201;post.return_value.json.return_value={'id':'draft-id','isDraft':True,'webLink':'https://outlook.office.com/mail/draft-id'}
            assert DraftTransport().create(draft)[0]=='saved'
            assert post.call_args.args[0].endswith('/users/rehman%40svntech.com/mailFolders/drafts/messages')
            payload=post.call_args.kwargs['json'];assert 'message' not in payload and 'saveToSentItems' not in payload
            assert payload['body']['contentType']=='HTML'
            post.return_value.status_code=503;assert DraftTransport().create(draft)[0]=='uncertain'

    def test_html_escaped_and_ui_permissions(self):
        self.item.po_number='<script>alert(1)</script>';self.item.save();draft=self.draft()
        assert '<script>' not in draft.body_html and '&lt;script&gt;' in draft.body_html
        for path in ['/receivables/customer-drafts/',f'/receivables/customer-drafts/{draft.pk}/','/receivables/customer-drafts/recipients/new/']:
            assert self.client.get(path).status_code==200
        nobody=get_user_model().objects.create_user('no-role');self.client.force_login(nobody)
        assert self.client.get('/receivables/customer-drafts/').status_code==403
        csrf=Client(enforce_csrf_checks=True);csrf.force_login(self.admin)
        assert csrf.post('/receivables/customer-drafts/',{'action':'prepare'}).status_code==403

    def test_summary_reminder_are_separate_digests_with_owner_cc(self):
        ReminderPolicy.objects.create(pk=1,enabled=True,email_enabled=True,send_after=time(0))
        assert enqueue()==4 and enqueue()==0
        class Fake:
            calls=[]
            def send(self,address,subject,body,*,cc):
                self.calls.append((address,subject,body,cc));return 'sent','Test fake'
        fake=Fake();assert deliver_pending(fake)==2 and deliver_pending(fake)==0
        assert len(fake.calls)==2
        assert any('Friday summary' in c[1] for c in fake.calls) and any('Due-date reminder' in c[1] for c in fake.calls)
        # Owner already receives these notices in To, so no duplicate CC.
        assert all(c[3]==[] for c in fake.calls)

    def test_pause_does_not_queue_email_or_outlook_drafts(self):
        ReminderPolicy.objects.create(pk=1,enabled=True,email_enabled=True)
        marker=settings.DATA_DIR/'mail-paused';marker.touch();self.addCleanup(marker.unlink)
        assert enqueue()==2
        assert Notification.objects.filter(channel='email').count()==0
        assert deliver_pending()==0

    def test_late_records_cannot_repeat_friday_digest(self):
        ReminderPolicy.objects.create(pk=1,enabled=True,email_enabled=True,send_after=time(0))
        fake=Mock(sender='rehman@svntech.com',request_id='synthetic');fake.send.return_value=('sent','Accepted')
        enqueue();deliver_pending(fake);assert fake.send.call_count==2
        Receivable.objects.create(kind='receivable',company='SVNT',customer='Another',reference='LATE',owner=self.owner,created_by=self.admin)
        enqueue();assert deliver_pending(fake)==0 and fake.send.call_count==2

    def test_profile_create_edit_and_stale_review(self):
        data={'company':'SVNT','customer':'Other Customer','customer_code':'','enabled':'on','verification_note':'Checked AP directory',
            'recipients':'AP@customer.test;finance@customer.test','confirm':'on','version':0}
        response=self.client.post('/receivables/customer-drafts/recipients/new/',data)
        assert response.status_code==302
        profile=CustomerMailProfile.objects.get(customer='Other Customer')
        assert profile.to_addresses==['ap@customer.test','finance@customer.test']
        data['version']=1;data['recipients']='new@customer.test'
        assert self.client.post(f'/receivables/customer-drafts/recipients/{profile.pk}/',data).status_code==302
        response=self.client.post(f'/receivables/customer-drafts/recipients/{profile.pk}/',data)
        assert b'profile changed' in response.content
        profile.refresh_from_db();assert profile.version==2

    def test_sample_is_read_only_and_definitive_failure_requires_fresh_review(self):
        response=self.client.get('/receivables/customer-drafts/sample/')
        assert b'Synthetic example only' in response.content and CustomerDraft.objects.count()==0
        draft=self.draft();CustomerDraft.objects.filter(pk=draft.pk).update(status='failed')
        draft=customer.review_draft(draft.pk,self.admin,'Permission corrected',refresh=True)
        assert draft.status=='local' and draft.reviewed_at is None
        CustomerDraft.objects.filter(pk=draft.pk).update(status='uncertain')
        with self.assertRaises(ValidationError):customer.review_draft(draft.pk,self.admin,'Retry',refresh=True)

    def test_internal_date_changes_suppress_stale_notices(self):
        ReminderPolicy.objects.create(pk=1,enabled=True,email_enabled=True,send_after=time(0))
        enqueue();self.item.due_date+=timedelta(days=1);self.item.save()
        fake=Mock(sender='rehman@svntech.com',request_id='synthetic');fake.send.return_value=('sent','Accepted')
        assert deliver_pending(fake)==1
        assert 'Friday summary' in fake.send.call_args.args[1]
        assert Notification.objects.filter(channel='email',kind='reminder',status='suppressed').exists()

    def test_legacy_extra_cc_is_blocked_before_graph(self):
        draft=self.draft();draft.cc_addresses.append('amcsupport@svntech.com')
        with patch('modules.receivables.draft_transport.draft_connection',return_value={'ready':True,'sender':'rehman@svntech.com'}),\
            patch('svnt.outlook_mail.requests.post') as post,patch('svnt.outlook_mail.msal.ConfidentialClientApplication') as auth:
            assert DraftTransport().create(draft)[0]=='blocked'
            post.assert_not_called();auth.assert_not_called()

    def test_internal_followup_only_copies_owner_for_team_recipient(self):
        policy=ReminderPolicy.objects.create(pk=1,enabled=True,email_enabled=True,send_after=time(0),required_cc='amcsupport@svntech.com,vineet@svntech.com')
        policy.team.add(self.admin)
        fake=Mock(sender='rehman@svntech.com',request_id='synthetic');fake.send.return_value=('sent','Accepted')
        enqueue();deliver_pending(fake)
        team_reminder=next(call for call in fake.send.call_args_list if call.args[0]=='vineet@svntech.com' and 'Due-date reminder' in call.args[1])
        assert team_reminder.kwargs['cc']==['owner@svntech.com']
        assert all('amcsupport@svntech.com' not in call.kwargs['cc'] for call in fake.send.call_args_list)
