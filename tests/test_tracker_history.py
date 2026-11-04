import importlib
import io
from datetime import timedelta
from decimal import Decimal
from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError, PermissionDenied
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.utils import timezone
from modules.receivables.forms import ReceivableForm, RetentionForm, RescheduleForm, FollowUpForm
from modules.receivables.models import Receivable, Retention, Activity, DateChange, FollowUp
from modules.receivables.services import save_item, reschedule_followup, add_followup
from modules.receivables.history import followup_summary
from modules.receivables.importing import preview_import,review_rows,commit_import
from test_tracker import workbook_bytes


class HistoryTests(TestCase):
    def setUp(self):
        self.admin=get_user_model().objects.create_user('history-admin')
        self.assigned=get_user_model().objects.create_user('history-assigned')
        self.other=get_user_model().objects.create_user('history-other')
        for user,role in [(self.admin,'admin'),(self.assigned,'assigned'),(self.other,'assigned')]:
            call_command('set_tracker_role',user=user.username,role=role,stdout=io.StringIO())
        self.today=timezone.localdate()
        self.item=Receivable.objects.create(kind='receivable',created_by=self.admin,owner=self.assigned,
            customer='History synthetic',reference='HIST-1',opening_balance=100,balance_confirmed=True,
            balance_as_of=self.today, due_date=self.today, next_follow_up=self.today)
        self.client.force_login(self.admin)

    def data(self):
        self.item.refresh_from_db()
        return {'version':self.item.version,'customer':self.item.customer,'reference':self.item.reference,'status':'open',
                'opening_balance':'100','balance_confirmed':'on','balance_as_of':str(self.today),'owner':self.assigned.pk,
                'due_date':str(self.item.due_date or ''),'next_follow_up':str(self.item.next_follow_up or '')}

    def test_edit_all_missing_accounting_fields_keeps_balance_and_audit(self):
        data=self.data()
        data.update(historical_received_amount='500.25',historical_received_date=str(self.today),tds='25',
            retention_deduction='10',miscellaneous_charges='-2.50',miscellaneous_remarks='Historical credit',ld='4',
            source_status='Customer awaiting confirmation',payment_terms='30 days from invoice date',wcc='Awaiting certificate')
        form=ReceivableForm(data,instance=self.item);assert form.is_valid(),form.errors
        save_item(form,self.admin,'receivable',self.item)
        self.item.refresh_from_db()
        assert self.item.historical_received_amount==Decimal('500.25') and self.item.tds==25
        assert self.item.miscellaneous_charges==Decimal('-2.50') and self.item.balance==100
        assert self.item.movements.count()==0
        event=self.item.activities.get(action='edited')
        assert event.details['before']['tds']=='None' and event.details['after']['tds']=='25'
        response=self.client.get(f'/receivables/items/{self.item.pk}/')
        assert response.status_code==200 and b'#id_tds' in response.content and b'Historical credit' in response.content

    def test_retention_receipts_are_editable_independently(self):
        item=Retention.objects.create(kind='retention',created_by=self.admin,reference='RET-HISTORY')
        form=RetentionForm({'version':1,'status':'open','reference':'RET-HISTORY','historical_received_amount':'22',
            'historical_received_date':str(self.today),'voucher_number':'V-1','release_conditions':'Certificate required'},instance=item)
        assert form.is_valid(),form.errors
        save_item(form,self.admin,'retention',item)
        item.refresh_from_db();assert item.historical_received_amount==22 and item.release_conditions=='Certificate required'
        assert item.due_date is None and item.balance is None

    def test_date_edit_requires_reason_and_records_old_new_actor_timestamp(self):
        data=self.data();data['due_date']=str(self.today+timedelta(days=10))
        form=ReceivableForm(data,instance=self.item);assert not form.is_valid()
        assert 'date_change_reason' in form.errors
        self.item.refresh_from_db();data['date_change_reason']='Customer accepted revised release date'
        form=ReceivableForm(data,instance=self.item);assert form.is_valid(),form.errors
        save_item(form,self.admin,'receivable',self.item)
        change=self.item.date_changes.get()
        assert change.field=='due_date' and change.previous_date==self.today and change.new_date==self.today+timedelta(days=10)
        assert change.actor==self.admin and change.previous_date_known and change.change_time_known
        assert change.reason==data['date_change_reason'] and change.activity.action=='edited'

    def test_rescheduling_does_not_invent_customer_contact_and_stale_replay_fails(self):
        form=RescheduleForm({'version':1,'next_follow_up':str(self.today+timedelta(days=3)),'reason':'Waiting for PM documents'})
        assert form.is_valid()
        reschedule_followup(self.item,form,self.assigned)
        assert self.item.followups.count()==0 and self.item.date_changes.count()==1
        summary=followup_summary(self.item)
        assert summary['count']==0 and summary['followup_date_changes']==1 and summary['average_gap_days'] is None
        with self.assertRaises(ValidationError):reschedule_followup(self.item,form,self.assigned)
        assert self.item.date_changes.count()==1

    def test_schedule_clearing_is_audited_and_requires_reason(self):
        form=RescheduleForm({'version':1,'next_follow_up':'','reason':'No agreed next date yet'})
        assert form.is_valid();reschedule_followup(self.item,form,self.assigned)
        change=self.item.date_changes.get();assert change.previous_date==self.today and change.new_date is None
        blank=RescheduleForm({'version':2,'next_follow_up':str(self.today),'reason':'  '});assert not blank.is_valid()

    def test_unchanged_schedule_is_not_counted_as_a_change(self):
        form=RescheduleForm({'version':1,'next_follow_up':str(self.today),'reason':'Same date'})
        assert form.is_valid()
        with self.assertRaises(ValidationError):reschedule_followup(self.item,form,self.assigned)
        self.item.refresh_from_db();assert self.item.version==1 and self.item.date_changes.count()==0

    def test_assigned_users_cannot_reschedule_other_records(self):
        form=RescheduleForm({'version':1,'next_follow_up':'','reason':'Not my record'});assert form.is_valid()
        with self.assertRaises(PermissionDenied):reschedule_followup(self.item,form,self.other)
        self.client.force_login(self.other)
        assert self.client.post(f'/receivables/items/{self.item.pk}/reschedule/',form.data).status_code==404
        assert self.client.get(f'/receivables/items/{self.item.pk}/reschedule/').status_code==405

    def test_followup_frequency_uses_contact_times_not_entry_times_or_reschedules(self):
        now=timezone.now()-timedelta(minutes=1)
        # Enter older contacts out of order; metrics must follow the actual contact times.
        for days in [2,10,6]:
            self.item.refresh_from_db()
            form=FollowUpForm({'version':self.item.version,'contacted_at':(now-timedelta(days=days)).isoformat(),
                'channel':'phone','outcome':'Synthetic response','next_action':'Review documents','next_date':str(self.today+timedelta(days=2))})
            assert form.is_valid(),form.errors;add_followup(self.item,form,self.assigned)
        summary=followup_summary(self.item)
        assert summary['count']==3 and summary['contacts_30_days']==3 and summary['average_gap_days']==4
        assert summary['last_contact']==now-timedelta(days=2)
        assert summary['followup_date_changes']==1
        assert [entry['gap_days'] for entry in summary['entries']]==[4,4,None]

    def test_upgrade_recovers_known_history_without_inventing_unknown_dates(self):
        activity=Activity.objects.create(item=self.item,actor=self.assigned,action='follow_up',details={
            'next_date':str(self.today),'next_action':'Old recorded next action'})
        migration=importlib.import_module('modules.receivables.migrations.0003_preserve_existing_history')
        migration.recover(apps,connection.schema_editor())
        historical=self.item.date_changes.get(activity=activity)
        assert not historical.previous_date_known and historical.new_date==self.today
        assert historical.changed_at==activity.created_at and historical.change_time_known
        baseline=self.item.date_changes.get(field='due_date')
        assert baseline.source=='baseline' and not baseline.change_time_known
        assert followup_summary(self.item)['due_date_changes']==0
        migration.recover(apps,connection.schema_editor())
        assert self.item.date_changes.count()==2

    def test_existing_import_source_populates_only_new_information_fields(self):
        batch=preview_import(workbook_bytes(),'synthetic.xlsx',self.admin)
        for row in batch.rows.exclude(kind=''): review_rows(batch,self.admin,row.pk,'include','Reviewed synthetic snapshot')
        commit_import(batch,self.admin)
        imported=Receivable.objects.get(reference='SYN-001')
        assert imported.historical_received_amount==50 and imported.balance==100
        Receivable.objects.filter(pk=imported.pk).update(historical_received_amount=None)
        migration=importlib.import_module('modules.receivables.migrations.0003_preserve_existing_history')
        migration.recover(apps,connection.schema_editor())
        imported.refresh_from_db();assert imported.historical_received_amount==50 and imported.balance==100
        assert imported.movements.count()==0

    def test_finance_home_shows_both_independently_authorized_modules(self):
        call_command('set_module_access',user=self.admin.username,module='reconciliation',grant=True,stdout=io.StringIO())
        response=self.client.get('/')
        assert b'Bank reconciliation' in response.content and b'Receivables and retention' in response.content
        assert self.client.get('/reconciliation/').status_code==200
