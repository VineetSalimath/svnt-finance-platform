"""Behavioral tests for reviewed workbook updates and exception-only review."""
import io
from datetime import timedelta
from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.utils import timezone
from openpyxl import Workbook
from modules.pending_billing import importing
from modules.pending_billing.models import Scope, ImportRow, Audit, Adjustment
from modules.pending_billing.presentation import prepare
from modules.pending_billing.services import link_invoice
import test_pending_billing as fixtures


def workbook(rows, kind='supply', po_header='Customer PO Number', both_po_headers=False):
    book = Workbook()
    sheet = book.active
    sheet.title = 'Supply Project List' if kind == 'supply' else 'SITC 26-27 Project List'
    headers = ['Project No', 'Company', 'Customer', po_header,
               'PO Basic Value' if kind == 'supply' else 'Supply PO Basic',
               'Invoice Basic' if kind == 'supply' else 'Supply Invoice Basic',
               'Balance to be billed', 'Status', 'Project Name', 'Remarks']
    sheet.append(headers+(['Customer PO Number'] if both_po_headers else []))
    defaults = dict(zip(headers, ['NEW-1', 'Entity', 'Synthetic', 'PO-NEW', 1000, 200, 800,
                                 'Need to Followup', 'New project', 'Workbook note']))
    for changes in rows:
        values = {**defaults, **changes}
        sheet.append([values.get(header) for header in headers])
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


class WorkbookUpdateTests(TestCase):
    setUp = fixtures.PendingBillingTests.setUp
    make_scope = fixtures.PendingBillingTests.make_scope
    make_invoice = fixtures.PendingBillingTests.make_invoice
    link_form = fixtures.PendingBillingTests.link_form

    def test_po_number_alias_imports_and_matches_both_detail_types(self):
        for kind in ('supply', 'sitc'):
            with self.subTest(kind=kind):
                first=importing.preview_import(workbook([{'Project No':'ALIAS-'+kind}],kind,po_header='PO Number'),
                                               'alias.xlsx',self.admin)
                self.assertEqual(self.approve(first),1)
                importing.commit_import(first,self.admin)
                original=first.rows.get().scope
                self.assertEqual(original.customer_po_number,'PO-NEW')
                second=importing.preview_import(workbook([{'Project No':'ALIAS-'+kind,
                    'Invoice Basic' if kind=='supply' else 'Supply Invoice Basic':400,'Balance to be billed':600}],kind),
                    'updated-canonical.xlsx',self.admin)
                self.assertEqual(second.rows.get().plan['target'],str(original.pk))
                self.assertEqual(self.approve(second),1)
                importing.commit_import(second,self.admin)
                original.refresh_from_db()
                self.assertEqual(original.opening_supply_billed,Decimal('400'))
                self.assertEqual(Scope.objects.filter(project_no='ALIAS-'+kind).count(),1)

    def test_both_po_headers_are_rejected_as_ambiguous(self):
        with self.assertRaisesMessage(ValidationError,'Ambiguous duplicate column mappings'):
            importing.parse_workbook(workbook([{}],po_header='PO Number',both_po_headers=True))

    def test_confirmation_notes_require_individual_review(self):
        for note in ('Mail confimation','Mail confirmation','Verbal confirmation','Customer confirmation'):
            with self.subTest(note=note):
                batch=importing.preview_import(workbook([{'PO Number':note}],po_header='PO Number'),
                                              'confirmation.xlsx',self.admin)
                row=batch.rows.get()
                self.assertEqual(row.proposed['customer_po_number'],note)
                self.assertIn('confirmation note', ' '.join(row.review_issues))
                self.assertEqual(self.approve(batch),0)

    def preview(self, rows, kind='supply'):
        return importing.preview_import(workbook(rows, kind), 'updated.xlsx', self.admin)

    def approve(self, batch):
        return importing.approve_valid_rows(batch, self.admin)

    def existing_rows(self, **changes):
        return [{'Project No': self.scope.project_no, 'Customer PO Number': self.scope.customer_po_number, **changes}]

    def test_bulk_approval_across_pages_leaves_issues_and_explicit_exclusions(self):
        batch = self.preview([{'Project No': f'NEW-{i}', 'Project Name': f'Project {i}'} for i in range(23)] +
                             [{'Project No': 'MISSING-PO', 'Customer PO Number': None}])
        excluded = batch.rows.get(row_number=2)
        importing.review_row(batch, excluded.pk, 'exclude', 'Out of scope', self.admin)
        self.assertEqual(self.approve(batch), 22)
        self.assertEqual(batch.rows.filter(decision='pending').count(), 1)
        self.assertEqual(batch.rows.filter(decision='exclude').count(), 1)
        path = f'/pending-billing/imports/{batch.pk}/'
        response = self.client.get(path)
        self.assertContains(response, 'MISSING-PO')
        self.assertNotContains(response, 'NEW-20')
        self.assertContains(response, '1 rows need individual review')
        with self.assertRaisesMessage(ValidationError, 'Review every row'):
            importing.commit_import(batch, self.admin)
        issue = batch.rows.get(decision='pending')
        importing.review_row(batch, issue.pk, 'exclude', 'PO required from source', self.admin)
        response = self.client.post(path, {'action': 'commit'}, follow=True)
        self.assertRedirects(response, '/pending-billing/')
        self.assertContains(response, '22 records created, 0 records updated')
        self.assertEqual(Scope.objects.count(), 23)

    def test_update_keeps_uuid_history_owner_and_live_followup(self):
        first = self.preview([{}])
        self.approve(first)
        importing.commit_import(first, self.admin)
        scope = first.rows.get().scope
        Scope.objects.filter(pk=scope.pk).update(owner=self.assigned, status='blocked', remarks='Local note',
             next_follow_up=self.today+timedelta(days=3), last_outcome='Called today',
             supply_verified=True, opening_as_of=self.opening)
        second = self.preview([{'Invoice Basic': 400, 'Balance to be billed': 600, 'Remarks': 'Changed sheet note'}])
        row = second.rows.get()
        self.assertEqual(row.plan['target'], str(scope.pk))
        self.assertTrue(row.plan['resets_verification'])
        self.assertEqual(self.approve(second), 1)
        importing.commit_import(second, self.admin)
        scope.refresh_from_db()
        self.assertEqual(Scope.objects.count(), 2)
        self.assertEqual(scope.opening_supply_billed, Decimal('400'))
        self.assertEqual(scope.components[0]['balance'], Decimal('600'))
        self.assertFalse(scope.supply_verified)
        self.assertIsNone(scope.opening_as_of)
        self.assertEqual(scope.owner, self.assigned)
        self.assertEqual(scope.status, 'blocked')
        self.assertEqual(scope.remarks, 'Local note')
        self.assertEqual(scope.last_outcome, 'Called today')
        self.assertEqual(scope.source_rows.count(), 2)
        self.assertEqual(scope.source_row.batch_id, second.pk)
        self.assertEqual(prepare(scope).source_pending_supply, Decimal('600'))
        event = Audit.objects.get(scope=scope, action='import_updated')
        self.assertEqual(event.details['before']['opening_supply_billed'], '200.00')
        self.assertEqual(event.details['after']['opening_supply_billed'], '400.00')
        self.assertEqual(first.rows.get().raw['6']['value'], 200)

    def test_filling_missing_po_updates_unique_existing_record(self):
        self.scope.customer_po_number = ''
        self.scope.save()
        batch = self.preview(self.existing_rows(**{'Customer PO Number': 'PO-CORRECT'}), 'sitc')
        self.assertEqual(batch.rows.get().plan['target'], str(self.scope.pk))
        self.assertEqual(self.approve(batch), 1)
        importing.commit_import(batch, self.admin)
        self.scope.refresh_from_db()
        self.assertEqual(self.scope.customer_po_number, 'PO-CORRECT')
        self.assertEqual(Scope.objects.count(), 1)
        self.assertTrue(self.scope.supply_verified)

    def test_blank_cells_do_not_erase_existing_values(self):
        batch = self.preview(self.existing_rows(**{'Customer PO Number': None, 'Supply Invoice Basic': None}), 'sitc')
        row = batch.rows.get()
        self.assertFalse(row.bulk_eligible)
        importing.review_row(batch, row.pk, 'include', 'Keep existing PO and billing snapshot', self.admin)
        importing.commit_import(batch, self.admin)
        self.scope.refresh_from_db()
        self.assertEqual(self.scope.customer_po_number, 'PO-1')
        self.assertEqual(self.scope.opening_supply_billed, Decimal('200'))

    def test_multiple_matches_and_changed_identity_cannot_create_duplicates(self):
        self.make_scope()
        batch = self.preview(self.existing_rows(), 'sitc')
        row = batch.rows.get()
        self.assertTrue(row.plan['blocked'])
        self.assertEqual(self.approve(batch), 0)
        with self.assertRaises(ValidationError):
            importing.review_row(batch, row.pk, 'include', 'Do not guess', self.admin)
        for changed in [{'Customer PO Number': 'OTHER'}, {'Customer': 'Changed customer'}]:
            batch = self.preview(self.existing_rows(**changed), 'sitc')
            self.assertTrue(batch.rows.get().plan['blocked'])
        self.assertEqual(Scope.objects.count(), 2)

    def test_exact_po_disambiguates_scopes_for_same_project(self):
        self.make_scope(customer_po_number='PO-2')
        batch = self.preview(self.existing_rows(), 'sitc')
        self.assertEqual(batch.rows.get().plan['target'], str(self.scope.pk))
        self.assertEqual(self.approve(batch), 1)
        importing.commit_import(batch, self.admin)
        self.assertEqual(Scope.objects.count(), 2)

    def test_duplicate_rows_require_one_exclusion_even_after_manual_approval(self):
        batch = self.preview([{}, {}])
        self.assertEqual(self.approve(batch), 0)
        for row in batch.rows.all():
            importing.review_row(batch, row.pk, 'include', 'Reviewed duplicate', self.admin)
        with self.assertRaisesMessage(ValidationError, 'Two included rows'):
            importing.commit_import(batch, self.admin)
        self.assertEqual(Scope.objects.count(), 1)
        row = batch.rows.last()
        importing.review_row(batch, row.pk, 'exclude', 'Duplicate row', self.admin)
        self.assertEqual(importing.commit_import(batch, self.admin), 1)

    def test_two_distinct_new_pos_in_same_project_can_be_imported(self):
        batch = self.preview([{'Customer PO Number': 'A'}, {'Customer PO Number': 'B'}])
        self.assertEqual(self.approve(batch), 2)
        self.assertEqual(importing.commit_import(batch, self.admin), 2)

    def test_stale_update_rolls_back_and_refresh_requires_reapproval(self):
        batch = self.preview(self.existing_rows(**{'Supply Invoice Basic': 250, 'Balance to be billed': 750}), 'sitc')
        self.approve(batch)
        Scope.objects.filter(pk=self.scope.pk).update(version=2, opening_supply_billed=300)
        with self.assertRaisesMessage(ValidationError, 'changed'):
            importing.commit_import(batch, self.admin)
        batch.refresh_from_db()
        self.assertIsNone(batch.committed_at)
        self.assertFalse(batch.rows.exclude(scope=None).exists())
        importing.refresh_review(batch, self.admin)
        self.assertEqual(batch.rows.get().decision, 'pending')
        self.assertEqual(batch.rows.get().plan['version'], 2)
        self.approve(batch)
        importing.commit_import(batch, self.admin)
        self.scope.refresh_from_db()
        self.assertEqual(self.scope.opening_supply_billed, Decimal('250'))

    def test_other_batch_created_record_after_preview_is_not_duplicated(self):
        first = self.preview([{}])
        second = self.preview([{'Remarks': 'Second version'}])
        self.approve(first)
        self.approve(second)
        importing.commit_import(first, self.admin)
        with self.assertRaisesMessage(ValidationError, 'changed'):
            importing.commit_import(second, self.admin)
        importing.refresh_review(second, self.admin)
        self.assertEqual(second.rows.get().plan['action'], 'update')
        self.approve(second)
        importing.commit_import(second, self.admin)
        self.assertEqual(Scope.objects.count(), 2)

    def test_financial_history_blocks_snapshot_replacement_but_allows_metadata(self):
        link_invoice(self.scope, self.link_form(), self.admin)
        batch = self.preview(self.existing_rows(**{'Supply Invoice Basic': 300, 'Balance to be billed': 700}), 'sitc')
        row = batch.rows.get()
        self.assertTrue(row.plan['blocked'])
        self.assertEqual(self.approve(batch), 0)
        with self.assertRaisesMessage(ValidationError, 'Financial history'):
            importing.review_row(batch, row.pk, 'include', 'Cannot replace', self.admin)
        metadata = self.preview(self.existing_rows(**{'Project Name': 'Corrected project title'}), 'sitc')
        self.assertEqual(self.approve(metadata), 1)
        importing.commit_import(metadata, self.admin)
        self.scope.refresh_from_db()
        self.assertEqual(self.scope.project_name, 'Corrected project title')
        self.assertTrue(self.scope.supply_verified)
        self.assertEqual(self.scope.allocations.count(), 1)

    def test_adjustment_history_and_closed_records_block_financial_changes(self):
        Adjustment.objects.create(scope=self.scope, component='supply', amount=10, effective_date=self.today,
                                  reason='Approved variation', actor=self.admin)
        batch = self.preview(self.existing_rows(**{'Supply PO Basic': 1100, 'Balance to be billed': 900}), 'sitc')
        self.assertTrue(batch.rows.get().plan['blocked'])
        self.assertEqual(self.approve(batch), 0)
        closed = self.make_scope(project_no='CLOSED', customer_po_number='CLOSED', status='closed', opening_supply_billed=1000)
        batch = self.preview([{'Project No': 'CLOSED', 'Customer PO Number': 'CLOSED'}], 'sitc')
        self.assertTrue(batch.rows.get().plan['blocked'])

    def test_bulk_endpoint_permissions_and_validation(self):
        batch = self.preview([{}, {'Project No': 'BAD', 'Project Name': 'Bad amount project', 'Invoice Basic': 'not money'},
                              {'Project No': 'DISCREPANCY', 'Project Name': 'Different project', 'Balance to be billed': 1}])
        path = f'/pending-billing/imports/{batch.pk}/'
        self.client.force_login(self.manager)
        self.assertEqual(self.client.post(path, {'action': 'approve_valid'}).status_code, 403)
        with self.assertRaises(PermissionDenied):
            importing.approve_valid_rows(batch, self.manager)
        self.client.force_login(self.admin)
        response = self.client.post(path, {'action': 'approve_valid'}, follow=True)
        self.assertContains(response, '1 valid rows approved')
        self.assertEqual(batch.rows.filter(decision='pending').count(), 2)

    def test_legacy_preview_refresh_and_committed_batches_are_immutable(self):
        # Reuse the exact file bytes: XLSX ZIP timestamps can differ between saves.
        data = workbook([{}])
        batch = importing.preview_import(data, 'updated.xlsx', self.admin)
        batch.rows.update(plan={})
        response = self.client.get(f'/pending-billing/imports/{batch.pk}/')
        self.assertContains(response, 'Refresh validation first')
        importing.refresh_review(batch, self.admin)
        self.approve(batch)
        importing.commit_import(batch, self.admin)
        for operation in [importing.refresh_review, importing.approve_valid_rows, importing.commit_import]:
            with self.assertRaisesMessage(ValidationError, 'already committed'):
                operation(batch, self.admin)
        with self.assertRaisesMessage(ValidationError, 'already committed'):
            importing.preview_import(data, 'updated.xlsx', self.admin)
