from decimal import Decimal
from datetime import timedelta
from unittest.mock import Mock
from django.test import TestCase,Client
from django.utils import timezone
from django.core.exceptions import ValidationError
from modules.pending_billing.models import InvoiceReport,Scope
from modules.pending_billing.invoice_reports import InvoiceRaisedForm,report_invoice
from modules.pending_billing.replies import review_accounts
from modules.pending_billing.notifications import reason_for_kind
from modules.pending_billing import mail
from modules.pending_billing.forms import ScopeForm
from modules.pending_billing.services import save_scope,link_invoice
import test_pending_replies as fixtures


class InvoiceReportTests(TestCase):
    setUp=fixtures.AssignedReplyTests.setUp

    def data(self,**kw):
        self.scope.refresh_from_db()
        return {'version':self.scope.version,'invoice_number':'ERP-101','invoice_date':self.today,'amount':'300.00',**kw}

    def report(self,**kw):
        form=InvoiceRaisedForm(self.data(**kw));self.assertTrue(form.is_valid(),form.errors)
        return report_invoice(self.scope,form,self.worker)

    def test_report_pauses_existing_and_future_reminders_without_closing_or_changing_balance(self):
        mail.queue_digests();email=self.scope.project_emails.get()
        report=self.report();self.scope.refresh_from_db()
        self.assertTrue(self.scope.accounts_review_pending)
        self.assertEqual(self.scope.components[0]['balance'],800)
        self.assertEqual(self.scope.status,'open')
        self.assertFalse(reason_for_kind(self.scope,self.policy,self.today,'reminder'))
        self.assertFalse(reason_for_kind(self.scope,self.policy,self.today+timedelta(days=5),'overdue'))
        self.assertTrue(reason_for_kind(self.scope,self.policy,self.today+timedelta(days=1),'summary'))
        transport=Mock();mail.deliver_one(email.pk,transport);transport.send_project.assert_not_called()
        email.refresh_from_db();self.assertEqual(email.status,'suppressed')
        self.assertEqual(report.reported_by,self.worker)

    def test_duplicate_and_stale_submission_roll_back(self):
        data=self.data();self.report()
        form=InvoiceRaisedForm(data);self.assertTrue(form.is_valid())
        with self.assertRaises(ValidationError):report_invoice(self.scope,form,self.worker)
        with self.assertRaises(ValidationError):self.report(invoice_number=' erp-101 ')
        self.assertEqual(InvoiceReport.objects.count(),1)

    def test_invalid_date_amount_and_number_are_rejected(self):
        for override in [{'invoice_date':self.today+timedelta(days=1)},{'amount':'0'},{'amount':'-1'},
                         {'amount':'NaN'},{'amount':'1.001'},{'invoice_number':'   '}]:
            form=InvoiceRaisedForm(self.data(**override));self.assertFalse(form.is_valid(),override)

    def test_partial_invoice_link_and_accounts_review_leave_project_open(self):
        from modules.receivables.models import Receivable
        from modules.pending_billing.forms import LinkForm
        self.report();self.scope.refresh_from_db()
        self.scope.supply_verified=True;self.scope.opening_as_of=self.today-timedelta(days=1);self.scope.save()
        invoice=Receivable.objects.create(kind='receivable',reference='ERP-101',customer=self.scope.customer,company=self.scope.company,
            po_number=self.scope.customer_po_number,basic_value=300,gst=54,opening_balance=354,invoice_date=self.today,created_by=self.admin)
        form=LinkForm({'version':self.scope.version,'invoice':str(invoice.pk),'component':'supply','amount':'300','confirmed':True,'reason':'Checked ERP invoice'},user=self.admin)
        self.assertTrue(form.is_valid(),form.errors);link_invoice(self.scope,form,self.admin)
        self.scope.refresh_from_db();review_accounts(self.scope,self.scope.version,'Partial invoice checked and linked.',self.admin)
        self.scope.refresh_from_db();self.assertEqual(self.scope.components[0]['balance'],500);self.assertEqual(self.scope.status,'open')
        self.assertFalse(self.scope.accounts_review_pending);self.assertTrue(reason_for_kind(self.scope,self.policy,self.today,'reminder'))
        report=InvoiceReport.objects.get();self.assertEqual(report.reviewed_by,self.admin);self.assertIsNotNone(report.reviewed_at)
        from django.forms.models import model_to_dict
        data=model_to_dict(self.scope,fields=ScopeForm.Meta.fields)
        data.update(version=self.scope.version,status='closed',reason='Attempt premature closure')
        form=ScopeForm(data,instance=self.scope);self.assertTrue(form.is_valid(),form.errors)
        with self.assertRaises(ValidationError):save_scope(form,self.admin,self.scope)

    def test_view_permissions_csrf_and_report_history(self):
        path=f'/pending-billing/scopes/{self.scope.pk}/invoice-raised/'
        self.client.force_login(self.worker)
        self.assertEqual(self.client.get(path).status_code,200)
        response=self.client.post(path,self.data());self.assertEqual(response.status_code,302)
        response=self.client.get(f'/pending-billing/scopes/{self.scope.pk}/');self.assertContains(response,'ERP-101')
        self.client.force_login(self.admin)
        response=self.client.get(f'/pending-billing/scopes/{self.scope.pk}/accounts-review/');self.assertContains(response,'ERP-101')
        secure=Client(enforce_csrf_checks=True);secure.force_login(self.worker)
        self.assertEqual(secure.post(path,self.data()).status_code,403)
        Scope.objects.filter(pk=self.scope.pk).update(owner=None)
        self.scope.followup_assignment.recipients.all().delete()
        self.assertEqual(secure.get(path).status_code,404)

    def test_closed_or_sample_report_rejected(self):
        for changes in [{'status':'closed'},{'status':'open','is_sample':True}]:
            Scope.objects.filter(pk=self.scope.pk).update(**changes)
            with self.assertRaises(ValidationError):self.report()
        self.assertFalse(InvoiceReport.objects.exists())
