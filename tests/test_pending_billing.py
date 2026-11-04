import io
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.test import TestCase, Client
from django.shortcuts import render
from django.utils import timezone
from openpyxl import Workbook
from modules.receivables.models import Receivable, Movement, WorkItem, Activity
from modules.pending_billing.models import Scope, Allocation, Audit, ReminderPolicy, Notification, ImportBatch
from modules.pending_billing.forms import ScopeForm, LinkForm, AdjustmentForm, FollowUpForm, ReasonForm
from modules.pending_billing.services import save_scope, link_invoice, void_allocation, add_adjustment, add_followup
from modules.pending_billing.importing import parse_workbook, preview_import, review_row, commit_import
from modules.pending_billing.notifications import enqueue


def sample_workbook():
    wb = Workbook(); s = wb.active; s.title = 'Supply Project List'
    s.append(['Project No','Customer','Company','PO Basic Value','Invoice Basic','Balance to be billed','Status','PO Date','Project Name'])
    s.append(['P-1','Synthetic','Entity',100,40,50,'Short Closed',date(2026,1,1),'One scope'])
    s.append(['P-1','Synthetic','Entity',200,0,200,'Not Updated','03/04/26','Other scope'])
    t = wb.create_sheet('SITC 26-27 Project List')
    t.append(['Project No','Customer','Supply PO Basic','Service PO Basic','Supply Invoice Basic','Balance to be billed'])
    t.append(['S-1','Synthetic',100,50,20,80])
    wb.create_sheet('New Consolidated').append(['Total',99999999])
    data = io.BytesIO(); wb.save(data); return data.getvalue()


class PendingBillingTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.opening = self.today-timedelta(days=20)
        self.admin = get_user_model().objects.create_user('pending-admin')
        self.assigned = get_user_model().objects.create_user('pending-assigned')
        self.other = get_user_model().objects.create_user('pending-other')
        self.manager = get_user_model().objects.create_user('pending-management')
        for user,role in [(self.admin,'admin'),(self.assigned,'assigned'),(self.other,'assigned'),(self.manager,'management')]:
            call_command('set_pending_billing_role', user=user.username, role=role, stdout=io.StringIO())
        call_command('set_tracker_role', user=self.admin.username, role='admin', stdout=io.StringIO())
        self.scope = self.make_scope()
        self.invoice = self.make_invoice()
        self.client.force_login(self.admin)

    def make_scope(self, **kwargs):
        data = dict(project_no='P-1', company='Entity', customer='Synthetic', customer_po_number='PO-1', project_type='sitc',
            supply_po=1000, service_po=300, opening_supply_billed=200, opening_service_billed=0,
            supply_verified=True, service_verified=True, opening_as_of=self.opening, status='open',
            owner=self.assigned, created_by=self.admin)
        return Scope.objects.create(**{**data, **kwargs})

    def make_invoice(self, **kwargs):
        data = dict(kind='receivable', reference='INV-1', customer='Synthetic', company='Entity', po_number='PO-1',
            basic_value=400, gst=72, opening_balance=472, invoice_date=self.today-timedelta(days=2), created_by=self.admin)
        return Receivable.objects.create(**{**data, **kwargs})

    def link_form(self, scope=None, invoice=None, **kwargs):
        scope = scope or self.scope; scope.refresh_from_db()
        form = LinkForm({'version': scope.version, 'invoice': str((invoice or self.invoice).pk), 'component': 'supply',
            'amount': '400', 'confirmed': True, 'reason': 'Verified invoice and allocation', **kwargs}, user=self.admin)
        assert form.is_valid(), form.errors
        return form

    def edit_data(self, scope):
        from django.forms.models import model_to_dict
        data = model_to_dict(scope, fields=ScopeForm.Meta.fields)
        return {**data, 'version': scope.version, 'reason': 'Verified scope and opening history'}

    def test_permissions_and_module_isolation(self):
        path = f'/pending-billing/scopes/{self.scope.pk}/'
        for user, status in [(self.admin,200),(self.assigned,200),(self.other,404),(self.manager,200)]:
            self.client.force_login(user)
            self.assertEqual(self.client.get(path).status_code, status)
        self.client.force_login(self.assigned)
        self.assertEqual(self.client.get(path+'edit/').status_code,403)
        self.assertEqual(self.client.get('/pending-billing/imports/').status_code,403)
        self.assertEqual(self.client.get('/pending-billing/settings/').status_code,403)
        self.assertEqual(self.client.get('/receivables/').status_code,403)
        self.assertEqual(self.client.get('/reconciliation/').status_code,403)
        stranger = get_user_model().objects.create_user('no-pending-role'); self.client.force_login(stranger)
        self.assertEqual(self.client.get('/pending-billing/').status_code,403)
        self.assertEqual(Client().get('/pending-billing/').status_code,302)

    def test_pages_render_and_csrf(self):
        paths = ['/pending-billing/','/pending-billing/new/','/pending-billing/imports/','/pending-billing/settings/','/pending-billing/notifications/']
        paths += [f'/pending-billing/scopes/{self.scope.pk}/'+suffix for suffix in ['', 'edit/','follow-up/','adjustment/','link/']]
        for path in paths: self.assertEqual(self.client.get(path).status_code,200,path)
        client = Client(enforce_csrf_checks=True); client.force_login(self.admin)
        self.assertEqual(client.post('/pending-billing/new/',{}).status_code,403)

    def test_manual_incomplete_record_and_edit_conflict(self):
        form = ScopeForm({'project_type':'supply','reason':'New record, details pending','version':0})
        self.assertTrue(form.is_valid(), form.errors)
        item = save_scope(form,self.admin)
        self.assertIsNone(item.components[0]['balance'])
        self.assertIn('Missing Customer PO Number',item.issues)
        data = self.edit_data(item); data['customer_po_number'] = 'NEW-PO'
        first = ScopeForm(data,instance=Scope.objects.get(pk=item.pk)); self.assertTrue(first.is_valid(),first.errors)
        save_scope(first,self.admin,item)
        stale = ScopeForm(data,instance=Scope.objects.get(pk=item.pk)); self.assertTrue(stale.is_valid())
        with self.assertRaises(ValidationError): save_scope(stale,self.admin,item)

    def test_basic_allocation_preserves_receivables_and_service(self):
        before = list(WorkItem.objects.values()); audit_count = Activity.objects.count()
        link_invoice(self.scope,self.link_form(),self.admin)
        self.scope.refresh_from_db()
        self.assertEqual(self.scope.components[0]['balance'],Decimal('400'))
        self.assertEqual(len(self.scope.components),1)
        self.assertEqual(self.scope.service_po,300)
        self.assertEqual(self.scope.opening_service_billed,0)
        self.assertEqual(list(WorkItem.objects.values()),before)
        self.assertEqual(Activity.objects.count(),audit_count)
        self.assertFalse(Movement.objects.exists())
        self.assertEqual(self.invoice.balance,472)

    def test_duplicate_link_and_duplicate_invoice_record_rejected(self):
        link_invoice(self.scope,self.link_form(),self.admin)
        with self.assertRaises(ValidationError): link_invoice(self.scope,self.link_form(),self.admin)
        duplicate = self.make_invoice()
        other_scope = self.make_scope()
        with self.assertRaisesMessage(ValidationError, 'already represented'):
            link_invoice(other_scope,self.link_form(scope=other_scope,invoice=duplicate),self.admin)
        self.assertEqual(Allocation.objects.filter(active=True).count(),1)

    def test_supply_invoice_split_across_scopes_cap(self):
        link_invoice(self.scope,self.link_form(amount='250'),self.admin)
        second = self.make_scope()
        link_invoice(second,self.link_form(scope=second,amount='150'),self.admin)
        third=self.make_scope()
        with self.assertRaisesMessage(ValidationError,'exceed the invoice basic value'):
            link_invoice(third,self.link_form(scope=third,amount='1'),self.admin)
        self.assertEqual(sum(a.amount for a in Allocation.objects.filter(active=True)),400)

    def test_historical_invoice_replaces_opening_once(self):
        historical = self.make_invoice(reference='OLD',invoice_date=self.opening,basic_value=200)
        with self.assertRaises(ValidationError): link_invoice(self.scope,self.link_form(invoice=historical,amount='200'),self.admin)
        link_invoice(self.scope,self.link_form(invoice=historical,amount='200',replaces_opening=True),self.admin)
        self.scope.refresh_from_db()
        self.assertEqual(self.scope.components[0]['balance'],800)
        self.assertEqual(self.scope.components[0]['unlinked_opening'],0)
        extra = self.make_invoice(reference='OLD2',invoice_date=self.opening,basic_value=1)
        with self.assertRaises(ValidationError): link_invoice(self.scope,self.link_form(invoice=extra,amount='1',replaces_opening=True),self.admin)

    def test_no_auto_link_and_mismatch_rejected(self):
        self.make_invoice(reference='INV-2')
        response = self.client.get(f'/pending-billing/scopes/{self.scope.pk}/link/')
        self.assertContains(response,'INV-1'); self.assertContains(response,'INV-2')
        self.assertFalse(Allocation.objects.exists())
        mismatch = self.make_invoice(reference='BAD',po_number='OTHER')
        with self.assertRaises(ValidationError): link_invoice(self.scope,self.link_form(invoice=mismatch),self.admin)

    def test_invoice_access_required(self):
        call_command('set_tracker_role', user=self.admin.username,role='none',stdout=io.StringIO())
        actor = get_user_model().objects.get(pk=self.admin.pk)
        form = LinkForm({'version':self.scope.version,'invoice':self.invoice.pk,'component':'supply','amount':'1','confirmed':True,'reason':'test'},user=actor)
        self.assertFalse(form.is_valid())

    def test_reversal_and_stale_invoice_source(self):
        allocation = link_invoice(self.scope,self.link_form(amount='200'),self.admin)
        Receivable.objects.filter(pk=self.invoice.pk).update(basic_value=500)
        second = self.make_scope()
        with self.assertRaises(ValidationError): link_invoice(second,self.link_form(scope=second,amount='100'),self.admin)
        self.assertContains(self.client.get(f'/pending-billing/scopes/{self.scope.pk}/'),'Receivables source changed')
        self.scope.refresh_from_db()
        form = ReasonForm({'version':self.scope.version,'reason':'Incorrect allocation, reversing'}); self.assertTrue(form.is_valid())
        void_allocation(self.scope,allocation,form,self.admin)
        self.scope.refresh_from_db(); self.assertEqual(self.scope.components[0]['balance'],800)
        allocation.refresh_from_db(); self.assertFalse(allocation.active)
        self.assertTrue(Audit.objects.filter(action='invoice_link_reversed').exists())

    def test_close_requires_zero_and_adjustments_are_audited(self):
        Scope.objects.filter(pk=self.scope.pk).update(service_verified=False,opening_service_billed=None)
        self.scope.refresh_from_db()
        data = self.edit_data(self.scope); data['status']='closed'
        form = ScopeForm(data,instance=self.scope); self.assertTrue(form.is_valid(),form.errors)
        with self.assertRaises(ValidationError): save_scope(form,self.admin,self.scope)
        self.scope.refresh_from_db(); self.assertEqual(self.scope.status,'open')
        for key,amount in [('supply','-800')]:
            self.scope.refresh_from_db()
            form = AdjustmentForm({'version':self.scope.version,'component':key,'amount':amount,'effective_date':self.today,'reason':'Approved short closure'})
            self.assertTrue(form.is_valid(),form.errors); add_adjustment(self.scope,form,self.admin)
        self.scope.refresh_from_db(); data=self.edit_data(self.scope); data['status']='closed'
        form = ScopeForm(data,instance=self.scope); self.assertTrue(form.is_valid(),form.errors)
        save_scope(form,self.admin,self.scope)
        self.assertEqual(Scope.objects.get(pk=self.scope.pk).known_pending,0)

    def test_negative_balance_and_financial_rewrite_rejected(self):
        Scope.objects.filter(pk=self.scope.pk).update(supply_po=300)
        with self.assertRaises(ValidationError): link_invoice(self.scope,self.link_form(),self.admin)
        Scope.objects.filter(pk=self.scope.pk).update(supply_po=1000)
        link_invoice(self.scope,self.link_form(),self.admin); self.scope.refresh_from_db()
        data=self.edit_data(self.scope);data['opening_supply_billed']=0
        form=ScopeForm(data,instance=self.scope); self.assertTrue(form.is_valid(),form.errors)
        with self.assertRaises(ValidationError): save_scope(form,self.admin,self.scope)

    def test_followup_backdate_preserves_latest_schedule(self):
        def follow(when,next_date,outcome):
            self.scope.refresh_from_db()
            form=FollowUpForm({'version':self.scope.version,'followed_up_on':when,'outcome':outcome,'next_action':'Call project manager','next_date':next_date,'blocker':'Awaiting approval'})
            self.assertTrue(form.is_valid(),form.errors);add_followup(self.scope,form,self.assigned)
        follow(self.today,self.today+timedelta(days=3),'Current outcome')
        follow(self.today-timedelta(days=2),self.today,'Historical outcome')
        self.scope.refresh_from_db();self.assertEqual(self.scope.last_outcome,'Current outcome')
        self.assertEqual(self.scope.next_follow_up,self.today+timedelta(days=3))
        self.assertEqual(self.scope.followups.count(),2)

    def test_import_source_mapping_duplicates_and_service_reference(self):
        rows,mappings,warnings=parse_workbook(sample_workbook())
        self.assertEqual(len(rows),3)
        self.assertEqual(len(mappings),2)
        self.assertTrue(any('New Consolidated' in w for w in warnings))
        self.assertTrue(any('Repeated Project' in i for i in rows[0]['issues']))
        self.assertTrue(any('differs' in i for i in rows[0]['issues']))
        self.assertEqual(rows[0]['proposed']['status'],'')
        self.assertNotIn('po_date',rows[1]['proposed'])
        self.assertNotIn('opening_service_billed',rows[2]['proposed'])
        self.assertEqual(rows[0]['raw']['6']['value'],50)

    def test_import_review_commit_rejects_duplicate_rows_and_repeat(self):
        before=self.scope.remarks
        workbook=sample_workbook()
        batch=preview_import(workbook,'sample.xlsx',self.admin)
        with self.assertRaises(ValidationError):commit_import(batch,self.admin)
        for row in batch.rows.all():review_row(batch,row.pk,'include','Reviewed as separate scope; balances to verify',self.admin)
        with self.assertRaisesMessage(ValidationError, 'Two included rows'):
            commit_import(batch,self.admin)
        duplicate = batch.rows.get(sheet='Supply Project List', row_number=3)
        review_row(batch,duplicate.pk,'exclude','Duplicate identity; correct source before inclusion',self.admin)
        self.assertEqual(commit_import(batch,self.admin),2)
        self.assertEqual(Scope.objects.count(),3)
        self.scope.refresh_from_db();self.assertEqual(self.scope.remarks,before)
        imported=batch.rows.filter(scope__project_type='sitc').get().scope
        self.assertEqual(len(imported.components),1);self.assertEqual(imported.service_po,50);self.assertEqual(imported.known_pending,0)
        with self.assertRaises(ValidationError):commit_import(batch,self.admin)
        with self.assertRaises(ValidationError):preview_import(workbook,'renamed.xlsx',self.admin)
        self.assertEqual(self.client.get(f'/pending-billing/imports/{batch.pk}/').status_code,200)

    def test_malformed_and_summary_only_import_rejected(self):
        with self.assertRaises(ValidationError):parse_workbook(b'not xlsx')
        wb=Workbook();wb.active.title='Summary';data=io.BytesIO();wb.save(data)
        with self.assertRaises(ValidationError):parse_workbook(data.getvalue())

    def test_reminders_disabled_deduplicated_and_access_rechecked(self):
        Scope.objects.filter(pk=self.scope.pk).update(next_follow_up=self.today-timedelta(days=5))
        self.assertEqual(enqueue(),0)
        ReminderPolicy.objects.create(pk=1,enabled=True,summary_weekday=(self.today.weekday()+2)%7)
        with patch('django.core.mail.EmailMessage.send',side_effect=AssertionError('must not send')):
            self.assertEqual(enqueue(),1);self.assertEqual(enqueue(),0)
            self.assertEqual(enqueue(self.today+timedelta(days=1)),0)
            self.assertEqual(enqueue(self.today+timedelta(days=5)),1)
        call_command('set_pending_billing_role',user=self.assigned.username,role='none',stdout=io.StringIO())
        self.assertEqual(enqueue(self.today+timedelta(days=10)),0)
        self.assertEqual(Notification.objects.count(),2)

    def test_dashboard_totals_period_traceability_and_filters(self):
        def get_dashboard(params=None):
            with patch('modules.pending_billing.views.render', wraps=render) as renderer:
                response=self.client.get('/pending-billing/',params or {})
                response.context=renderer.call_args.args[2]
                return response
        link_invoice(self.scope,self.link_form(),self.admin)
        self.make_scope(project_no='Unverified',supply_verified=False,service_verified=False)
        response=get_dashboard()
        self.assertEqual(response.context['total'],400)
        self.assertEqual(response.context['unknown'],1)
        # Explicit period includes invoice dated two days earlier, even over a month boundary.
        response=get_dashboard({'period_from':self.opening.isoformat(),'period_to':self.today.isoformat()})
        self.assertEqual(response.context['total_invoiced'],400)
        self.assertContains(response,'INV-1')
        response=get_dashboard({'q':'Unverified'})
        self.assertEqual(response.context['count'],1);self.assertEqual(response.context['total'],0)
        response=get_dashboard({'period_from':'invalid'})
        self.assertEqual(response.status_code,200);self.assertEqual(response.context['total_invoiced'],0)

    def test_web_create_followup_link_and_reverse(self):
        response=self.client.post('/pending-billing/new/',{'project_type':'supply','customer':'Manual customer','version':0,'reason':'Initial incomplete scope'})
        self.assertEqual(response.status_code,302)
        self.assertEqual(self.client.get(response.url).status_code,200)
        path=f'/pending-billing/scopes/{self.scope.pk}/'
        response=self.client.post(path+'follow-up/',{'version':self.scope.version,'followed_up_on':str(self.today),'outcome':'Ready for billing','next_action':'Confirm invoice','next_date':str(self.today+timedelta(days=1))})
        self.assertEqual(response.status_code,302)
        self.scope.refresh_from_db()
        response=self.client.post(path+'link/',{'version':self.scope.version,'invoice':str(self.invoice.pk),'component':'supply','amount':'400','confirmed':'on','reason':'Invoice checked'})
        self.assertEqual(response.status_code,302)
        self.scope.refresh_from_db(); allocation=Allocation.objects.get()
        response=self.client.post(path+f'allocations/{allocation.pk}/reverse/',{'version':self.scope.version,'reason':'Reverse test allocation'})
        self.assertEqual(response.status_code,302)
        self.scope.refresh_from_db();self.assertEqual(self.scope.components[0]['balance'],800)

    def test_assigned_salesperson_filter_and_unknown_total_po(self):
        Scope.objects.filter(pk=self.scope.pk).update(salesperson=self.assigned,source_salesperson='Historical name')
        self.assertContains(self.client.get('/pending-billing/',{'effective_salesperson':self.assigned.username}),'P-1')
        response=self.client.get('/pending-billing/',{'effective_salesperson':'Historical name'})
        self.assertContains(response,'No scopes match')
        self.assertEqual(self.scope.total_po,1300)
        self.scope.service_po=None
        self.assertIsNone(self.scope.total_po)

    def dashboard_context(self, params=None):
        with patch('modules.pending_billing.views.render', wraps=render) as renderer:
            response = self.client.get('/pending-billing/', params or {})
            self.assertEqual(response.status_code, 200)
            return response, renderer.call_args.args[2]

    def test_sample_hidden_by_flag_from_all_dashboard_totals(self):
        sample = self.make_scope(project_no='SAMPLE-ONLY', is_sample=True)
        invoice = self.make_invoice(reference='SAMPLE-INVOICE')
        link_invoice(sample, self.link_form(scope=sample, invoice=invoice), self.admin)
        response, ctx = self.dashboard_context({'period_from': self.opening.isoformat()})
        self.assertEqual(ctx['count'], 1)
        self.assertEqual(ctx['total'], 800)
        self.assertEqual(ctx['total_invoiced'], 0)
        self.assertNotContains(response, 'SAMPLE-ONLY')
        self.assertEqual(ctx['sample_count'], 1)
        response, ctx = self.dashboard_context({'include_samples':'1','period_from':self.opening.isoformat()})
        self.assertEqual(ctx['count'], 2)
        self.assertEqual(ctx['total'], 1200)
        self.assertEqual(ctx['total_invoiced'], 400)
        self.assertContains(response, 'SAMPLE-ONLY')
        # Direct links remain usable; hiding a sample never deletes it.
        self.assertEqual(self.client.get(f'/pending-billing/scopes/{sample.pk}/').status_code, 200)

    def test_provisional_and_unknown_not_rendered_as_zero(self):
        Scope.objects.filter(pk=self.scope.pk).update(supply_verified=False, service_verified=False, opening_service_billed=None)
        self.make_scope(project_no='MISSING-SUPPLY-INVOICE',opening_supply_billed=None,supply_verified=False)
        response, ctx = self.dashboard_context()
        self.assertEqual(len(ctx['component_summaries']),1)
        supply = ctx['component_summaries'][0]
        self.assertEqual(supply['calculated'],800)
        self.assertEqual(supply['provisional'],800)
        self.assertIsNone(supply['verified'])
        self.assertEqual(supply['unknown_count'],1)
        self.assertEqual(supply['unverified_count'],1)
        self.assertNotContains(response,'Service calculated')
        self.assertNotContains(response,'service-invoice history needed')
        self.assertContains(response,'₹ 800.00')
        self.assertContains(response,'Provisional · unverified')
        self.assertContains(response,'No verified balances')
        self.assertContains(response,'Unknown')
        type_group = next(g for g in ctx['groups'] if g['label']=='Type')['buckets'][0]
        self.assertEqual(type_group['supply'],800)
        self.assertNotIn('service',type_group)
        self.assertEqual(type_group['unknown'],1)

    def test_source_snapshot_discrepancy_and_closure_are_visible(self):
        from modules.pending_billing.models import ImportRow
        batch=ImportBatch.objects.create(filename='test.xlsx',sha256='a'*64,actor=self.admin)
        Scope.objects.filter(pk=self.scope.pk).update(status='',source_status='Short Closed',supply_verified=False,service_verified=False)
        ImportRow.objects.create(batch=batch,sheet='Supply Project List',row_number=104,scope=self.scope,
            raw={'11':{'header':'Balance to be billed','value':700}},
            issues=['Source balance differs from PO minus invoices; review','Likely duplicate scope values; review before inclusion'])
        response,ctx=self.dashboard_context()
        self.assertEqual(ctx['source_total'],700)
        self.assertEqual(ctx['source_difference'],100)
        self.assertEqual(ctx['duplicate_count'],1)
        self.assertContains(response,'Workbook pending supply at import')
        self.assertContains(response,'Short Closed')
        self.assertContains(response,'Closure needs review')
        cards={c['key']:c['count'] for c in ctx['cards']}
        self.assertEqual(cards['missing_status'],0)
        self.assertEqual(cards['closure_review'],1)
        self.assertEqual(cards['balance_review'],1)
        self.scope.refresh_from_db()
        self.assertNotIn('Missing status',self.scope.issues)
        # Snapshot remains historical after a legitimate verified adjustment.
        Scope.objects.filter(pk=self.scope.pk).update(supply_verified=True)
        self.scope.refresh_from_db()
        form=AdjustmentForm({'version':self.scope.version,'component':'supply','amount':'-50','effective_date':self.today,'reason':'Approved scope reduction'})
        self.assertTrue(form.is_valid(),form.errors);add_adjustment(self.scope,form,self.admin)
        _,ctx=self.dashboard_context()
        self.assertEqual(ctx['source_total'],700)
        self.assertEqual(ctx['source_difference'],50)

    def test_data_review_does_not_inflate_billing_action_queues(self):
        Scope.objects.filter(pk=self.scope.pk).update(status='',source_status='',owner=None,next_follow_up=None,last_follow_up=None)
        _,ctx=self.dashboard_context()
        self.assertTrue(all(c['count']==0 for c in ctx['action_cards']))
        quality={c['key']:c['count'] for c in ctx['quality_cards']}
        self.assertEqual(quality['missing_status'],1)
        self.assertEqual(quality['missing_owner'],1)
        self.assertEqual(quality['missing_followup'],1)

    def test_complete_workbook_followup_does_not_require_duplicate_entry(self):
        from modules.pending_billing.models import ImportRow
        from modules.pending_billing.presentation import prepare
        batch = ImportBatch.objects.create(filename='complete.xlsx',sha256='c'*64,actor=self.admin)
        original_issues = ['Assign internal owner and next follow-up', 'Verify opening basic values and as-of date']
        row = ImportRow.objects.create(batch=batch,sheet='Supply Project List',row_number=17,
            scope=self.scope,issues=original_issues)
        Scope.objects.filter(pk=self.scope.pk).update(supply_verified=False,opening_as_of=None,
            last_follow_up=self.today,remarks='Follow up with purchase about power cable',last_outcome='',
            next_follow_up=None,expected_billing_date=self.today+timedelta(days=8))
        self.scope.refresh_from_db(); scope=prepare(self.scope)
        self.assertEqual(scope.visible_issues,[])
        self.assertEqual(scope.finance_notes,['Supply balance needs verification'])
        self.assertFalse(scope.supply_verified)
        self.assertIsNone(scope.next_follow_up)
        row.refresh_from_db();self.assertEqual(row.issues,original_issues)
        response,ctx=self.dashboard_context()
        self.assertEqual(next(c['count'] for c in ctx['quality_cards'] if c['key']=='missing_followup'),0)
        self.assertContains(response,'Uses expected billing date')
        self.assertContains(response,'Follow up with purchase about power cable')
        self.assertNotContains(response,'Assign internal owner and next follow-up')
        self.assertNotContains(response,'0 review notes')
        detail=self.client.get(f'/pending-billing/scopes/{scope.pk}/')
        self.assertNotContains(detail,'Needs attention')
        self.assertContains(detail,'Finance review')
        self.assertContains(detail,'From workbook remarks')

    def test_followup_notes_prefer_logged_outcome_and_require_actual_date(self):
        self.scope.last_follow_up=None
        self.scope.last_outcome='Latest manager discussion'
        self.scope.remarks='Earlier workbook note'
        self.assertEqual(self.scope.followup_note,'Latest manager discussion')
        self.assertIn('Last follow-up date not recorded',self.scope.issues)
        self.assertNotIn('Follow-up note not recorded',self.scope.issues)
        self.scope.last_outcome='';self.scope.remarks='Not Updated'
        self.assertIn('Follow-up note not recorded',self.scope.issues)
        self.scope.last_follow_up=self.today;self.scope.remarks='Discussed with manager'
        self.scope.next_follow_up=self.today+timedelta(days=2)
        self.assertFalse(any('reminder date' in x for x in self.scope.issues))

    def test_finance_unknown_and_source_discrepancy_still_require_review(self):
        from modules.pending_billing.models import ImportRow
        from modules.pending_billing.presentation import prepare
        batch=ImportBatch.objects.create(filename='review.xlsx',sha256='d'*64,actor=self.admin)
        ImportRow.objects.create(batch=batch,sheet='Supply Project List',row_number=2,scope=self.scope,
            issues=['Missing Customer PO Number','Source balance differs from PO minus invoices; review'])
        self.scope.opening_supply_billed=None;self.scope.supply_verified=False
        scope=prepare(self.scope)
        self.assertIn('Supply balance needs verification',scope.visible_issues)
        self.assertIn('Source balance differs from PO minus invoices; review',scope.visible_issues)
        self.assertNotIn('Missing Customer PO Number',scope.visible_issues)

    def test_zero_is_real_balance_and_empty_dashboard_is_unknown(self):
        from modules.pending_billing.templatetags.pending_money import inr
        self.assertEqual(inr(None),'Unknown')
        self.assertEqual(inr(0),'₹ 0.00')
        self.assertEqual(inr(Decimal('324665213.92')),'₹ 32,46,65,213.92')
        self.assertEqual(inr(Decimal('-3981281')),'−₹ 39,81,281.00')
        Scope.objects.filter(pk=self.scope.pk).update(opening_supply_billed=1000,opening_service_billed=300)
        response,ctx=self.dashboard_context()
        self.assertEqual(ctx['component_summaries'][0]['verified'],0)
        self.assertContains(response,'₹ 0.00')
        response,ctx=self.dashboard_context({'q':'absent-project'})
        self.assertTrue(all(s['calculated'] is None for s in ctx['component_summaries']))
        self.assertContains(response,'No scopes match')

    def test_provisional_sort_and_display_status_filter(self):
        self.make_scope(project_no='LARGEST',supply_po=10000,supply_verified=False,status='',source_status='Completed')
        response,ctx=self.dashboard_context()
        self.assertEqual(list(ctx['page'])[0].project_no,'LARGEST')
        response,ctx=self.dashboard_context({'display_status':'Completed'})
        self.assertEqual(ctx['count'],1)
        self.assertContains(response,'LARGEST')
        self.assertNotContains(response,'Status missing')

    def test_source_comparison_uses_only_comparable_rows(self):
        from modules.pending_billing.models import ImportRow
        batch=ImportBatch.objects.create(filename='partial.xlsx',sha256='b'*64,actor=self.admin)
        ImportRow.objects.create(batch=batch,sheet='Supply Project List',row_number=2,scope=self.scope,
            raw={'11':{'header':'Balance to be billed','value':700}})
        unknown=self.make_scope(project_no='MISSING-INVOICE',opening_supply_billed=None,supply_verified=False)
        ImportRow.objects.create(batch=batch,sheet='Supply Project List',row_number=3,scope=unknown,
            raw={'11':{'header':'Balance to be billed','value':1000}})
        _,ctx=self.dashboard_context()
        self.assertEqual(ctx['source_total'],1700)
        self.assertEqual(ctx['source_difference'],100)
        self.assertEqual(ctx['source_comparison_count'],1)
        self.assertEqual(ctx['source_comparison_excluded'],1)
        self.assertEqual(ctx['component_summaries'][0]['unknown_count'],1)

    def test_service_actions_rejected_for_sitc_in_form_and_service(self):
        form=LinkForm({'version':self.scope.version,'invoice':self.invoice.pk,'component':'service','amount':'100',
                      'confirmed':True,'reason':'Attempt service allocation'},user=self.admin)
        self.assertFalse(form.is_valid());self.assertIn('component',form.errors)
        form=AdjustmentForm({'version':self.scope.version,'component':'service','amount':'-100',
                             'effective_date':self.today,'reason':'Attempt service adjustment'})
        self.assertFalse(form.is_valid());self.assertIn('component',form.errors)
        # Defense in depth even if a caller bypasses the public form choices.
        forged=self.link_form(amount='100');forged.cleaned_data['component']='service'
        with self.assertRaisesMessage(ValidationError,'supply billing only'):
            link_invoice(self.scope,forged,self.admin)
        self.assertFalse(Allocation.objects.exists())
        edit_form=ScopeForm(instance=self.scope)
        self.assertNotIn('opening_service_billed',edit_form.fields)
        self.assertNotIn('service_verified',edit_form.fields)
        self.assertIn('reference only',edit_form.fields['service_po'].label)

    def test_legacy_service_allocations_preserved_but_excluded_from_supply(self):
        supply=link_invoice(self.scope,self.link_form(amount='200'),self.admin)
        historical=Allocation.objects.create(invoice=supply.invoice,scope=self.scope,component='service',amount=50,
            reason='Pre-existing service event retained for audit',actor=self.admin)
        self.scope.refresh_from_db()
        self.assertEqual(self.scope.known_pending,600)
        response,ctx=self.dashboard_context({'period_from':self.opening.isoformat()})
        self.assertEqual(ctx['total_invoiced'],200)
        self.assertEqual(ctx['total'],600)
        self.assertEqual(len(ctx['component_summaries']),1)
        self.assertTrue(Allocation.objects.filter(pk=historical.pk,active=True).exists())
        self.assertContains(self.client.get(f'/pending-billing/scopes/{self.scope.pk}/'),
                            'historical reference; excluded from supply totals')
        other=self.make_scope()
        with self.assertRaisesMessage(ValidationError,'exceed the invoice basic value'):
            link_invoice(other,self.link_form(scope=other,amount='151'),self.admin)

    def test_legacy_service_import_warning_hidden_without_rewriting_source(self):
        from modules.pending_billing.models import ImportRow
        batch=ImportBatch.objects.create(filename='legacy.xlsx',sha256='c'*64,actor=self.admin)
        warning='Service invoice history absent; service pending remains unknown'
        row=ImportRow.objects.create(batch=batch,sheet='SITC 26-27 Project List',row_number=2,scope=self.scope,
                                     issues=[warning,'Missing Customer PO Number'])
        response,ctx=self.dashboard_context()
        self.assertNotContains(response,warning)
        self.assertNotContains(self.client.get(f'/pending-billing/imports/{batch.pk}/'),warning)
        row.refresh_from_db();self.assertIn(warning,row.issues)
        self.assertEqual(row.current_issues,['Missing Customer PO Number'])
        parsed,_,_=parse_workbook(sample_workbook())
        self.assertFalse(any(warning in r['issues'] for r in parsed))

    def test_platform_superuser_login_shows_all_three_modules(self):
        from svnt.modules import available_modules
        self.admin.is_superuser=True
        self.admin.is_staff=True
        self.admin.set_password('Synthetic-platform-integration-password!')
        self.admin.save()
        self.client.logout()
        response=self.client.post('/login/',{'username':self.admin.username,'password':'Synthetic-platform-integration-password!'})
        self.assertEqual(response.status_code,302)
        self.assertEqual(response.url,'/')
        home=self.client.get('/')
        self.assertEqual(home.status_code,200)
        for path in ['/receivables/','/reconciliation/','/pending-billing/']:
            self.assertContains(home,'href="'+path+'"')
            self.assertEqual(self.client.get(path).status_code,200,path)
        self.assertEqual({m.slug for m in available_modules(self.admin)}, {'receivables','reconciliation','pending_billing'})

    def test_module_admin_role_does_not_grant_platform_superuser_access(self):
        # A module administrator still needs explicit access to other modules.
        home=self.client.get('/')
        self.assertContains(home,'href="/pending-billing/"')
        self.assertContains(home,'href="/receivables/"')
        self.assertNotContains(home,'href="/reconciliation/"')
        self.assertEqual(self.client.get('/reconciliation/').status_code,403)
