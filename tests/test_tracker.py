import io
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase, Client
from django.utils import timezone
from django.shortcuts import render
from openpyxl import Workbook
from modules.receivables.models import WorkItem, Receivable, Retention, Movement, Activity, ImportBatch, ReminderPolicy, Notification
from modules.receivables.forms import ReceivableForm, MovementForm, FollowUpForm, suggested_due_date
from modules.receivables.services import save_item, add_movement, add_followup
from modules.receivables.importing import preview_import, review_rows, commit_import, parse_workbook
from modules.receivables.notifications import enqueue, deliver_pending, WhatsAppTransport


def workbook_bytes(duplicate=False):
    wb=Workbook(); ar=wb.active;ar.title='Total Receivables '
    ar.append(['SL. No','Customer','Company Name','Invoice No.','Invoice Date','Outstanding Amount (₹)','Amount Received','Due date','Mail ID'])
    ar.append([1,'Synthetic Customer','Synthetic Company','SYN-001',date(2026,1,1),100,50,'7days','-'])
    if duplicate: ar.append([2,'Synthetic Customer','Synthetic Company','SYN-001',date(2026,1,1),100,50,None,None])
    ar.append([None,'Total',None,None,None,200 if duplicate else 100])
    rt=wb.create_sheet('Total Retention  ')
    rt.append(['Sl. No','Customer','Company Code','Invoice No.','Retention Amount (₹)','Voucher No','Due date'])
    rt.append([1,'Synthetic Customer','Synthetic Company',1,25,'JV-SYN',None])
    note=wb.create_sheet('Note');note.append(['Synthetic exception'])
    summary=wb.create_sheet('Summary');summary.append(['Synthetic totals',999])
    output=io.BytesIO();wb.save(output);return output.getvalue()


class TrackerTests(TestCase):
    def setUp(self):
        users=get_user_model()
        self.admin=users.objects.create_user('tracker-admin',email='admin@example.test')
        self.team=users.objects.create_user('tracker-team',email='team@example.test')
        self.assigned=users.objects.create_user('tracker-assigned',email='assigned@example.test')
        self.other=users.objects.create_user('tracker-other',email='other@example.test')
        self.manager=users.objects.create_user('tracker-management')
        for user,role in [(self.admin,'admin'),(self.team,'team'),(self.assigned,'assigned'),(self.other,'assigned'),(self.manager,'management')]:
            call_command('set_tracker_role',user=user.username,role=role,stdout=io.StringIO())
        self.item=Receivable.objects.create(kind='receivable',customer='Synthetic customer',reference='SYN-1',
            opening_balance=100,balance_confirmed=True,balance_as_of=timezone.localdate()-timedelta(days=10),
            created_by=self.admin,owner=self.assigned,invoice_date=date(2026,1,1))
        self.client.force_login(self.admin)

    def item_data(self, item=None):
        item=item or self.item
        return {'version':item.version,'customer':item.customer,'reference':item.reference,'opening_balance':'100.00',
                'balance_confirmed':'on','balance_as_of':str(item.balance_as_of),'status':'open','owner':str(self.assigned.pk)}

    def payment_form(self,amount='25',version=None):
        form=MovementForm({'version':version or self.item.version,'kind':'payment','amount':amount,
                           'effective_date':str(timezone.localdate()),'reference':'SYN-PAY','note':'Synthetic partial payment'})
        assert form.is_valid(),form.errors
        return form

    def test_role_boundaries_and_object_isolation(self):
        path=f'/receivables/items/{self.item.pk}/'
        for user,expected in [(self.admin,200),(self.team,200),(self.assigned,200),(self.other,404),(self.manager,200)]:
            self.client.force_login(user);assert self.client.get(path).status_code==expected
        for user in [self.assigned,self.other,self.manager]:
            self.client.force_login(user)
            assert self.client.get(path+'edit/').status_code==403
            assert self.client.get('/receivables/imports/').status_code==403
            assert self.client.get('/receivables/settings/').status_code==403
        self.client.force_login(self.team);assert self.client.get('/receivables/settings/').status_code==403
        anon=Client();assert anon.get('/receivables/').status_code==302
        unassigned=get_user_model().objects.create_user('tracker-no-permission');self.client.force_login(unassigned)
        assert self.client.get('/receivables/').status_code==403

    def test_dashboard_and_detail_render_for_all_roles(self):
        for user in [self.admin,self.team,self.assigned,self.other,self.manager]:
            self.client.force_login(user)
            response=self.client.get('/receivables/');assert response.status_code==200
            assert b'SYN-1' in response.content if user!=self.other else b'SYN-1' not in response.content
        self.client.force_login(self.admin)
        for path in [f'/receivables/items/{self.item.pk}/','/receivables/new/retention/','/receivables/new/receivable/',
                     '/receivables/settings/','/receivables/imports/','/receivables/notifications/']:
            assert self.client.get(path).status_code==200,path

    def test_manual_create_edit_and_stale_version(self):
        response=self.client.post('/receivables/new/receivable/',{'version':0,'customer':'New synthetic','status':'open'})
        assert response.status_code==302
        assert Receivable.objects.filter(customer='New synthetic',opening_balance__isnull=True).exists()
        data=self.item_data();data['customer']='Updated synthetic'
        response=self.client.post(f'/receivables/items/{self.item.pk}/edit/',data)
        assert response.status_code==302
        self.item.refresh_from_db();assert self.item.customer=='Updated synthetic' and self.item.version==2
        data['customer']='Stale update'
        response=self.client.post(f'/receivables/items/{self.item.pk}/edit/',data)
        assert b'changed while you were editing' in response.content
        self.item.refresh_from_db();assert self.item.customer=='Updated synthetic'
        assert self.item.activities.filter(action='edited').count()==1

    def test_partial_payment_preserves_opening_and_audit_and_blocks_replay(self):
        form=self.payment_form();add_movement(self.item,form,self.admin)
        self.item.refresh_from_db();assert self.item.balance==Decimal('75') and self.item.opening_balance==100
        with self.assertRaises(ValidationError):add_movement(self.item,form,self.admin)
        assert Movement.objects.count()==1
        assert self.item.activities.filter(action='payment').count()==1

    def test_overpayment_and_unverified_balance_rollback(self):
        with self.assertRaises(ValidationError):add_movement(self.item,self.payment_form('101'),self.admin)
        self.item.refresh_from_db();assert self.item.version==1 and Movement.objects.count()==0
        self.item.balance_confirmed=False;self.item.save()
        with self.assertRaises(ValidationError):add_movement(self.item,self.payment_form(),self.admin)
        self.item.refresh_from_db();assert self.item.version==1

    def test_opening_balance_locked_after_payment(self):
        add_movement(self.item,self.payment_form(),self.admin);self.item.refresh_from_db()
        data=self.item_data();data['opening_balance']='999'
        form=ReceivableForm(data,instance=self.item);assert form.is_valid(),form.errors
        save_item(form,self.admin,'receivable',self.item)
        self.item.refresh_from_db();assert self.item.opening_balance==100 and self.item.balance==75

    def test_followup_records_actor_response_next_action_and_history(self):
        now=timezone.now()-timedelta(minutes=1)
        form=FollowUpForm({'version':1,'contacted_at':now.isoformat(),'channel':'phone','outcome':'Customer requested documents',
                           'next_action':'Send completion certificate','next_date':str(timezone.localdate()+timedelta(days=2))})
        assert form.is_valid(),form.errors
        add_followup(self.item,form,self.assigned)
        self.item.refresh_from_db();assert self.item.version==2
        assert self.item.followups.get().actor==self.assigned
        assert self.item.next_follow_up==timezone.localdate()+timedelta(days=2)

    def test_retention_due_is_independent_and_terms_are_conservative(self):
        r=Retention.objects.create(kind='retention',created_by=self.admin,invoice_date=date(2020,1,1),release_conditions='WCC accepted')
        assert r.due_date is None
        assert suggested_due_date(date(2026,1,1),'30 days from invoice date')==date(2026,1,31)
        for terms in ['30 DAYS','30 days after installation','90% and 10% within 45 days']:
            assert suggested_due_date(date(2026,1,1),terms) is None

    def test_close_requires_verified_zero(self):
        d=self.item_data();d['status']='closed'
        form=ReceivableForm(d,instance=self.item);assert not form.is_valid()

    def test_csrf_and_mutation_methods(self):
        client=Client(enforce_csrf_checks=True);client.force_login(self.admin)
        assert client.post('/receivables/new/receivable/',{}).status_code==403
        for suffix in ['payment/','follow-up/','draft/']:
            assert self.client.get(f'/receivables/items/{self.item.pk}/'+suffix).status_code==405

    def test_preview_preserves_rows_and_does_not_create_records(self):
        batch=preview_import(workbook_bytes(), 'synthetic.xlsx', self.admin)
        assert WorkItem.objects.count()==1
        assert batch.rows.filter(kind='receivable').count()==1
        assert batch.rows.filter(kind='retention').count()==1
        assert batch.rows.filter(disposition='reference').count()==5
        row=batch.rows.get(kind='receivable')
        assert row.proposed['opening_balance']=='100.00'
        assert 'due_date' not in row.proposed
        assert row.raw['7']['value']==50
        response=self.client.get(f'/receivables/imports/{batch.pk}/');assert response.status_code==200

    def test_review_commit_idempotency_and_no_double_subtraction(self):
        data=workbook_bytes()
        batch=preview_import(data,'synthetic.xlsx',self.admin)
        with self.assertRaises(ValidationError):commit_import(batch,self.admin)
        batch.refresh_from_db();assert batch.committed_at is None
        review_rows(batch,self.admin,disposition='include',note='Synthetic review; incomplete fields remain flagged')
        review_rows(batch,self.admin,batch.rows.get(kind='receivable').pk,'include','Reviewed invalid due date; preserve it for later correction')
        assert commit_import(batch,self.admin)==2
        imported=Receivable.objects.get(reference='SYN-001');assert imported.balance==100
        assert not imported.balance_confirmed and imported.balance_as_of is None and imported.movements.count()==0
        with self.assertRaises(ValidationError):commit_import(batch,self.admin)
        with self.assertRaises(ValidationError):preview_import(data,'synthetic.xlsx',self.admin)
        assert Receivable.objects.filter(reference='SYN-001').count()==1

    def test_duplicate_candidates_require_individual_decisions(self):
        batch=preview_import(workbook_bytes(True),'synthetic.xlsx',self.admin)
        review_rows(batch,self.admin,disposition='include',note='Review nonduplicates')
        assert batch.rows.filter(disposition='pending').count()==2
        for i,row in enumerate(batch.rows.filter(disposition='pending')):
            review_rows(batch,self.admin,row.pk,'include' if i==0 else 'exclude','Verified duplicate review')
        assert commit_import(batch,self.admin)==2

    def test_notifications_disabled_by_default_and_no_missing_date_reminders(self):
        assert enqueue()==0
        p=ReminderPolicy.objects.create(pk=1,enabled=True,email_enabled=True);p.team.add(self.team)
        assert enqueue()==0
        self.item.due_date=timezone.localdate();self.item.due_date_verified=False;self.item.save()
        assert enqueue()==0

    def test_idempotent_internal_notifications_and_dispatch(self):
        p=ReminderPolicy.objects.create(pk=1,enabled=True,email_enabled=True);p.team.add(self.team)
        self.item.next_follow_up=timezone.localdate();self.item.contact_email='customer@example.test';self.item.save()
        assert enqueue()==4 and enqueue()==0
        class Fake:
            sent=[]
            def send(self,address,subject,body):
                self.sent.append(address);assert 'Contact the customer' in body
                return 'sent','Synthetic accepted'
        fake=Fake();assert deliver_pending(fake)==2 and deliver_pending(fake)==0
        assert set(fake.sent)=={'team@example.test','assigned@example.test'}
        assert Notification.objects.filter(status='sent').count()==2

    def test_delivery_revocation_and_uncertain_sends_are_not_retried(self):
        p=ReminderPolicy.objects.create(pk=1,enabled=True,email_enabled=True)
        self.item.next_follow_up=timezone.localdate();self.item.save();enqueue()
        class Broken:
            def send(self,*args):raise TimeoutError('Do not log provider secret')
        assert deliver_pending(Broken())==1
        assert Notification.objects.filter(status='uncertain').count()==1
        assert deliver_pending(Broken())==0
        assert not Activity.objects.filter(details__icontains='provider secret').exists()
        assert WhatsAppTransport().send('x','x','x')[0]=='blocked'

    def test_draft_requires_verification_and_sends_nothing(self):
        self.item.contact_email='customer@example.test';self.item.save()
        with patch('django.core.mail.EmailMessage.send') as send:
            response=self.client.post(f'/receivables/items/{self.item.pk}/draft/',{'verified':'yes'})
            assert response.status_code==200 and b'Nothing has been sent' in response.content
            send.assert_not_called()
        assert self.item.activities.filter(action='customer_draft_created').count()==1

    def test_bad_workbook_is_rejected(self):
        with self.assertRaises(ValidationError):parse_workbook(b'not a workbook')

    def test_new_duplicate_after_preview_blocks_atomic_commit(self):
        batch=preview_import(workbook_bytes(),'synthetic.xlsx',self.admin)
        review_rows(batch,self.admin,batch.rows.get(kind='receivable').pk,'include','Reviewed invalid date separately')
        review_rows(batch,self.admin,disposition='include',note='Synthetic review')
        Receivable.objects.create(kind='receivable',created_by=self.admin,reference='SYN-001')
        with self.assertRaises(ValidationError):commit_import(batch,self.admin)
        batch.refresh_from_db();assert batch.committed_at is None
        assert not batch.rows.filter(item__isnull=False).exists()

    def test_dashboard_totals_and_age_filters_are_traceable(self):
        self.item.due_date=timezone.localdate()-timedelta(days=45);self.item.due_date_verified=True;self.item.save()
        Receivable.objects.create(kind='receivable',created_by=self.admin,opening_balance=999,balance_confirmed=False,reference='UNVERIFIED')
        with patch('modules.receivables.views.render',wraps=render) as rendered:
            response=self.client.get('/receivables/?age=31-60&queue=overdue')
        assert response.status_code==200 and b'UNVERIFIED' not in response.content
        payload=rendered.call_args.args[2]
        assert payload['row_count']==1 and payload['total']==Decimal('100')
        overdue=next(card for card in payload['cards'] if card['label']=='Overdue receivables')
        assert overdue['count']==1 and overdue['total']==Decimal('100')

    def test_changed_followup_or_revoked_access_suppresses_queued_mail(self):
        ReminderPolicy.objects.create(pk=1,enabled=True,email_enabled=True)
        self.item.next_follow_up=timezone.localdate();self.item.save();enqueue()
        self.item.next_follow_up=timezone.localdate()+timedelta(days=2);self.item.save()
        class Never:
            def send(self,*args):raise AssertionError('Should not deliver obsolete work')
        deliver_pending(Never())
        assert Notification.objects.filter(channel='email').get().status=='suppressed'

    def test_reminder_timing_and_explicit_escalation(self):
        policy=ReminderPolicy.objects.create(pk=1,enabled=True,before_days=3,overdue_interval_days=4)
        self.item.due_date=timezone.localdate()+timedelta(days=3);self.item.due_date_verified=True;self.item.save()
        assert enqueue()==1
        assert enqueue(timezone.localdate()+timedelta(days=1))==0
        assert enqueue(timezone.localdate()+timedelta(days=3))==1
        policy.escalation_enabled=True;policy.escalation_after_days=4;policy.save();policy.managers.add(self.manager)
        assert enqueue(timezone.localdate()+timedelta(days=7))==2

    def test_payment_cannot_predate_snapshot_and_no_hidden_customer_send(self):
        form=MovementForm({'version':1,'kind':'payment','amount':'1','effective_date':str(self.item.balance_as_of-timedelta(days=1)),'note':'Old receipt'})
        assert form.is_valid()
        with self.assertRaises(ValidationError):add_movement(self.item,form,self.admin)
        self.item.refresh_from_db();assert self.item.version==1 and self.item.balance==100
        self.client.force_login(self.manager)
        assert self.client.post(f'/receivables/items/{self.item.pk}/draft/',{'verified':'yes'}).status_code==403
