import io
from datetime import date
from decimal import Decimal
from uuid import uuid4
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError, PermissionDenied
from django.test import TestCase, Client
from django.core.files.uploadedfile import SimpleUploadedFile
from django.conf import settings
from openpyxl import Workbook

from modules.receivables.models import Receivable, Retention, WorkItem, Movement, Notification, ImportBatch
from modules.receivables.importing import preview_import, review_rows, commit_import, refresh_review
from modules.receivables.import_parsing import parse_paste


HEADERS = 'Company Name\tCustomer\tInvoice No.\tOutstanding Amount\tRemarks\tDue date'
DATA = HEADERS + '\nSVNT\tCustomer A\tINV-A\t1,23,456.00\tOriginal note\t2026-11-10'


class ImportUpdateTests(TestCase):
    def setUp(self):
        self.actor = get_user_model().objects.create_superuser('import-admin', 'admin@example.test', 'synthetic')
        self.client.force_login(self.actor)

    def preview(self, text=DATA, **options):
        return preview_import(text, 'Excel cells.tsv', self.actor, input_kind='paste', kind=options.pop('kind','receivable'), **options)

    def apply(self, batch):
        review_rows(batch, self.actor, note='Reviewed valid values')
        return commit_import(batch, self.actor)

    def create_invoice(self):
        self.apply(self.preview())
        return Receivable.objects.get(reference='INV-A')

    def test_upload_then_paste_updates_same_id_with_complete_history(self):
        wb=Workbook(); ws=wb.active;ws.title='Total Receivables'
        for line in DATA.splitlines(): ws.append(line.split('\t'))
        output=io.BytesIO();wb.save(output)
        batch=preview_import(output.getvalue(),'one-sheet.xlsx',self.actor)
        self.apply(batch); item=Receivable.objects.get()
        batch2=self.preview(DATA.replace('1,23,456.00','90,000.00').replace('Original note','Updated note'))
        row=batch2.rows.get(kind='receivable')
        assert row.plan['action']=='update' and row.plan['target']==str(item.pk)
        assert self.apply(batch2)==1
        item.refresh_from_db()
        assert Receivable.objects.count()==1 and item.opening_balance==90000 and item.version==2
        assert item.source_rows.count()==2 and item.source_row.batch_id==batch2.pk
        assert item.source_rows.get(batch=batch).raw['4']['value']=='1,23,456.00'
        assert item.activities.filter(action='import_updated').count()==1

    def test_partial_columns_blanks_zero_and_manual_workflow_preserved(self):
        item=self.create_invoice(); item.remarks='Manually called customer';item.owner=self.actor;item.save()
        batch=self.preview(f'Record ID\tOutstanding Amount\tRemarks\tMail ID\n{item.pk}\t0\tOld note\t')
        row=batch.rows.get(kind='receivable');assert row.plan['preserved']==['remarks']
        self.apply(batch);item.refresh_from_db()
        assert item.balance==Decimal('0') and item.remarks=='Manually called customer'
        assert item.owner==self.actor and item.customer=='Customer A' and item.due_date==date(2026,11,10)

    def test_repeated_content_rejected_and_reordered_content_unchanged(self):
        item=self.create_invoice()
        with self.assertRaises(ValidationError): self.preview()
        batch=self.preview(f'Record ID\tOutstanding Amount\n{item.pk}\t123456')
        assert batch.rows.get(kind='receivable').plan['action']=='unchanged'
        self.apply(batch);item.refresh_from_db()
        assert item.version==1 and item.source_rows.count()==2 and Receivable.objects.count()==1

    def test_company_scopes_matching_and_identity_conflicts_are_blocked(self):
        self.create_invoice()
        self.apply(self.preview(DATA.replace('SVNT','Other company')))
        assert Receivable.objects.count()==2
        batch=self.preview(DATA.replace('Customer A','Different customer'))
        assert batch.rows.get(kind='receivable').plan['blocked']
        assert review_rows(batch,self.actor,note='Bulk approve')==0
        with self.assertRaises(ValidationError): self.apply(batch)
        assert Receivable.objects.count()==2

    def test_ambiguous_existing_and_invalid_record_id_do_not_create(self):
        item=self.create_invoice()
        Receivable.objects.create(kind='receivable',company='SVNT',reference='INV-A',created_by=self.actor)
        batch=self.preview(DATA.replace('123,456','123456')+'\n')
        assert any('Multiple existing' in msg for msg in batch.rows.get(kind='receivable').plan['blocked'])
        for record_id in ['bad-id',str(uuid4()),'=A2']:
            batch=self.preview('Record ID\t'+DATA.replace('\n','\n'+record_id+'\t',1))
            assert batch.rows.get(kind='receivable').plan['blocked']
        exact=self.preview(f'Record ID\tRemarks\n{item.pk}\tChanged')
        self.apply(exact);assert Receivable.objects.count()==2

    def test_stale_version_and_concurrent_edit_require_refresh(self):
        item=self.create_invoice()
        batch=self.preview(f'Record ID\tRecord Version\tDue date\n{item.pk}\t1\t2026-11-12')
        review_rows(batch,self.actor,note='Reviewed')
        WorkItem.objects.filter(pk=item.pk).update(version=2)
        with self.assertRaises(ValidationError): commit_import(batch,self.actor)
        batch.refresh_from_db();assert batch.committed_at is None
        refresh_review(batch,self.actor)
        assert batch.rows.get(kind='receivable').disposition=='pending'
        assert any('stale' in x for x in batch.rows.get(kind='receivable').plan['blocked'])

    def test_duplicate_included_rows_roll_back_even_after_individual_approval(self):
        batch=self.preview(DATA+'\n'+DATA.splitlines()[1])
        assert review_rows(batch,self.actor,note='Bulk')==0
        for row in batch.rows.exclude(kind=''): review_rows(batch,self.actor,row.pk,'include','Explicit review')
        with self.assertRaises(ValidationError): commit_import(batch,self.actor)
        assert not Receivable.objects.exists()
        batch.refresh_from_db();assert batch.committed_at is None

    def test_payment_history_blocks_opening_replacement_but_allows_contact_update(self):
        item=self.create_invoice()
        Movement.objects.create(item=item,kind='payment',amount=100,effective_date=date(2026,11,1),actor=self.actor,note='Paid')
        batch=self.preview(f'Record ID\tOutstanding Amount\n{item.pk}\t123356')
        assert any('Payment or adjustment' in x for x in batch.rows.get(kind='receivable').plan['blocked'])
        batch=self.preview(f'Record ID\tMail ID\n{item.pk}\tcontact@example.test');self.apply(batch)
        item.refresh_from_db();assert item.balance==123356 and item.opening_balance==123456 and item.movements.count()==1

    def test_snapshot_dates_and_verification_reset(self):
        item=self.create_invoice();item.balance_as_of=date(2026,1,1);item.balance_confirmed=True;item.due_date_verified=True;item.save()
        text=f'Record ID\tOutstanding Amount\tDue date\n{item.pk}\t100000\t2026-11-13'
        batch=self.preview(text)
        assert any('Supply Snapshot' in x for x in batch.rows.get(kind='receivable').plan['blocked'])
        batch=self.preview(text,snapshot_date='2026-01-02');self.apply(batch);item.refresh_from_db()
        assert not item.balance_confirmed and not item.due_date_verified and item.balance_as_of==date(2026,1,2)
        assert item.date_changes.filter(source='import_update',previous_date=date(2026,11,10),new_date=date(2026,11,13)).exists()
        batch=self.preview(text+'\n',snapshot_date='2025-12-31')
        assert any('predates' in x for x in batch.rows.get(kind='receivable').plan['blocked'])

    def test_retention_matches_voucher_and_cannot_match_wrong_kind(self):
        data='Company Code\tCustomer\tInvoice No.\tVoucher No\tRetention Amount\nSVNT\tA\tINV-A\tV-1\t100'
        self.apply(self.preview(data,kind='retention'))
        item=Retention.objects.get()
        self.apply(self.preview(data.replace('\t100','\t80'),kind='retention'))
        self.apply(self.preview(data.replace('V-1','V-2'),kind='retention'))
        assert Retention.objects.count()==2
        item.refresh_from_db();assert item.opening_balance==80
        batch=self.preview(f'Record ID\tRemarks\n{item.pk}\tWrong type')
        assert batch.rows.get(kind='receivable').plan['blocked']

    def test_valid_approval_leaves_unknown_columns_and_invalid_dates_for_review(self):
        batch=self.preview(DATA+'\nSVNT\tB\tINV-B\t100\tNote\t7days')
        assert review_rows(batch,self.actor,note='Bulk')==1
        invalid=batch.rows.get(proposed__reference='INV-B');assert invalid.disposition=='pending'
        review_rows(batch,self.actor,invalid.pk,'exclude','Fix the due date later');commit_import(batch,self.actor)
        assert Receivable.objects.count()==1
        batch=self.preview(DATA.replace('Remarks','New ERP field').replace('INV-A','INV-C'))
        assert review_rows(batch,self.actor,note='Bulk')==0
        row=batch.rows.get(kind='receivable');assert row.raw['5']['value']=='Original note'

    def test_legacy_preview_refresh_retains_raw_and_replans(self):
        batch=self.preview();raw=list(batch.rows.values_list('raw',flat=True))
        batch.rows.exclude(kind='').update(plan={},disposition='include')
        with self.assertRaises(ValidationError): commit_import(batch,self.actor)
        refresh_review(batch,self.actor)
        assert raw==list(batch.rows.values_list('raw',flat=True))
        assert batch.rows.get(kind='receivable').disposition=='pending'
        self.apply(batch);assert Receivable.objects.count()==1

    def test_parser_quoted_newline_unicode_bad_money_and_formulas(self):
        rows,_,_=parse_paste('Company\tCustomer\tInvoice Number\tOutstanding Amount\tRemarks\nSVNT\tनमस्ते\tA\t₹1,00,000\t"First\nSecond"','receivable')
        assert rows[1]['proposed']['remarks']=='First\nSecond' and rows[1]['proposed']['opening_balance']=='100000.00'
        for value in ['1,2,3','NaN','=SUM(A2:A3)','-1']:
            rows,_,_=parse_paste(DATA.replace('1,23,456.00',value),'receivable')
            assert 'opening_balance' not in rows[1]['proposed']
        with self.assertRaises(ValidationError): parse_paste('Record ID\tRecord ID\na\tb','receivable')

    def test_http_paste_review_apply_and_permissions_send_no_mail(self):
        pause=settings.DATA_DIR/'mail-paused'
        pause.write_text('Paused during synthetic import test')
        self.addCleanup(pause.unlink)
        with patch('svnt.outlook_mail.requests.post') as graph, patch('django.core.mail.EmailMessage.send') as smtp:
            response=self.client.post('/receivables/imports/',{'input_kind':'paste','kind':'receivable','pasted_data':DATA})
            assert response.status_code==302
            path=response.url
            page=self.client.get(path);assert b'Approve all 1 valid rows' in page.content
            assert self.client.post(path,{'action':'approve_valid'}).status_code==302
            assert self.client.post(path,{'action':'commit','acknowledge':'yes'}).status_code==302
            graph.assert_not_called();smtp.assert_not_called()
        assert not Notification.objects.exists()
        assert pause.exists()
        outsider=get_user_model().objects.create_user('not-allowed');self.client.force_login(outsider)
        assert self.client.post('/receivables/imports/',{'input_kind':'paste','pasted_data':DATA}).status_code==403
        with self.assertRaises(PermissionDenied): preview_import(DATA,'x',outsider,input_kind='paste',kind='receivable')
        client=Client(enforce_csrf_checks=True);client.force_login(self.actor)
        assert client.post('/receivables/imports/',{}).status_code==403

    def test_two_previews_cannot_create_same_record(self):
        first=self.preview();second=self.preview(DATA+'\n')
        review_rows(first,self.actor,note='First');review_rows(second,self.actor,note='Second')
        commit_import(first,self.actor)
        with self.assertRaises(ValidationError): commit_import(second,self.actor)
        refresh_review(second,self.actor);self.apply(second)
        assert Receivable.objects.count()==1

    def test_linked_invoice_financial_snapshot_cannot_drift(self):
        from modules.pending_billing.models import InvoiceLink
        item=self.create_invoice();item.basic_value=100;item.save()
        link=InvoiceLink.objects.create(receivable=item,identity_key='test-invoice',invoice_number=item.reference,
            invoice_date=date(2026,1,1),basic_value=100,company=item.company,customer=item.customer,po_number='PO-A')
        batch=self.preview(f'Record ID\tBasic Value\n{item.pk}\t200')
        row=batch.rows.get(kind='receivable')
        assert any('Pending Billing' in x for x in row.plan['blocked'])
        with self.assertRaises(ValidationError): review_rows(batch,self.actor,row.pk,'include','Review')
        item.refresh_from_db();link.refresh_from_db();assert item.basic_value==link.basic_value==100

    def test_http_upload_errors_and_unknown_source_validation(self):
        response=self.client.post('/receivables/imports/',{'input_kind':'paste','kind':'receivable','pasted_data':'not a table'})
        assert response.status_code==200 and b'not a table</textarea>' in response.content
        response=self.client.post('/receivables/imports/',{'input_kind':'invalid'})
        assert b'Choose upload or paste' in response.content
        wb=Workbook();ws=wb.active;ws.title='Total Receivables'
        for line in DATA.splitlines():ws.append(line.split('\t'))
        output=io.BytesIO();wb.save(output)
        upload=SimpleUploadedFile('data.xlsx',output.getvalue())
        response=self.client.post('/receivables/imports/',{'workbook':upload})
        assert response.status_code==302
