import copy
import hashlib
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook

from reconciliation.config import load_config
from reconciliation.matcher import reconcile, fingerprint
from reconciliation.readers import read_bank, read_receivables, money, business_date, InputError
from reconciliation.service import run_reconciliation, safe_filename
from reconciliation.types import Invoice, Receipt
from scripts.generate_synthetic import create_inputs

SPEC = json.loads((Path(__file__).parent / 'fixtures' / 'synthetic_cases.json').read_text())


def records(case):
    invoices = [Invoice(index+2, i.get('customer', case.get('customer', '')), i['id'],
        date.fromisoformat(i.get('invoice_date', '2026-10-01')[:10]), Decimal(i['outstanding_amount']),
        Decimal(i.get('voucher_amount', i['outstanding_amount'])), i.get('po_number', ''))
        for index, i in enumerate(case['invoices'])]
    from datetime import datetime
    credits = [Receipt(index+21, datetime.strptime(c.get('date', '21/10/26'), '%d/%m/%y').date(),
        c['narration'], c['reference'], Decimal(c['amount'])) for index, c in enumerate(case['credits'])]
    return credits, invoices


@pytest.mark.parametrize('case', SPEC['cases'], ids=lambda c: c['id'])
def test_synthetic_business_cases(case):
    bank, invoices = records(case)
    cfg = load_config()
    excluded = [i for i in invoices if i.id.startswith(('JV', 'DB'))]
    invoices = [i for i in invoices if i not in excluded]
    outcomes, issues, summary = reconcile(bank, invoices, cfg)
    expected = case['expected']
    first = outcomes[0]
    status = expected['status']
    if status.startswith('Clear'):
        assert first.status == 'Clear proposal'
    elif status.startswith('Unmatched') or status.startswith('No clear'):
        assert first.status == 'Unmatched'
    else:
        assert all(o.status == 'Review required' for o in outcomes)
    if 'rate' in expected:
        c = first.candidates[0]
        assert c.rate == Decimal(expected['rate'])
        assert c.deduction == Decimal(expected['deduction'])
        assert c.net == Decimal(expected['expected_net'])
        assert c.difference == Decimal(expected['difference'])
        assert 'possible deduction' in c.calculation
    if 'candidate_count_at_least' in expected:
        assert len(first.candidates) >= expected['candidate_count_at_least']
    if 'clear_allocations' in expected:
        assert summary['clear_count'] == expected['clear_allocations']
    if 'reference_exact' in expected:
        assert first.receipt.reference == expected['reference_exact']
    if 'duplicate_count' in expected:
        assert summary['duplicate_count'] == expected['duplicate_count']
        assert summary['unique_credit_count'] == expected['unique_credit_count']


def test_allocation_independent_of_row_order():
    case = next(c for c in SPEC['cases'] if c['id'] == 'competing_credits_for_one_invoice')
    bank, invoices = records(case)
    for order in (bank, bank[::-1]):
        out, _, stats = reconcile(order, invoices, load_config())
        assert stats['clear_count'] == 0
        assert all(o.status == 'Review required' for o in out)


def test_search_limits_never_create_false_clear_or_unmatched():
    case = SPEC['cases'][0]
    bank, invoices = records(case)
    cfg = load_config(); cfg['max_evaluations'] = 1
    out, _, _ = reconcile(bank, invoices, cfg)
    assert out[0].status == 'Review required'
    assert 'Search incomplete' in out[0].reason


def test_cross_run_overlap_is_review():
    bank, invoices = records(SPEC['cases'][0])
    cfg = load_config()
    seen = {fingerprint(bank[0], cfg['bank_profile'], 'synthetic-fixture-key')}
    out, _, _ = reconcile(bank, invoices, cfg, seen, 'synthetic-fixture-key')
    assert out[0].status == 'Review required'
    assert 'previous completed run' in out[0].reason


def test_no_cross_customer_combination():
    bank, invoices = records(SPEC['cases'][0])
    bank[0].description = 'PAYMENT'
    invoices[0].outstanding = Decimal('6000')
    invoices.append(Invoice(3, 'SYNTHETIC OTHER', 'SVIN/26-27/9999', date(2026,10,1), Decimal('4000')))
    out, _, _ = reconcile(bank, invoices, load_config())
    assert not out[0].candidates


def test_decimal_rounding_and_tolerance():
    from reconciliation.matcher import candidate
    invoice = Invoice(2, 'SYNTHETIC', 'SVIN/26-27/9999', date(2026,10,1), Decimal('118.59'))
    c = candidate((invoice,), Decimal('117.58'), Decimal('.01'), '', set())
    assert c.deduction == Decimal('1.01')
    assert c.net == Decimal('117.58')
    assert c.difference == 0
    cfg = load_config()
    out, _, _ = reconcile([Receipt(2, date(2026,10,21), 'SYNTHETIC', 'SYN-X', Decimal('119.60'))], [invoice], cfg)
    assert out[0].status == 'Unmatched'


def test_dates_and_money_do_not_guess():
    cfg = load_config()
    assert money('1,23,456.78', cfg['bank']) == Decimal('123456.78')
    assert business_date('01/02/26', cfg['bank'], cfg) == date(2026,2,1)
    assert business_date('01/02/75', cfg['bank'], cfg).year == 2075
    for value in ('NaN', '1.001', '=1+1', 'Infinity'):
        with pytest.raises(ValueError):
            money(value, cfg['bank'])


def test_readers_export_and_control_totals(tmp_path):
    bank, ar = create_inputs(tmp_path)
    hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in (bank,ar)]
    cfg = load_config()
    receipts, issues, stats = read_bank(bank,cfg)
    invoices, ar_issues, ar_stats = read_receivables(ar,cfg)
    assert ar_stats['excluded_voucher_count'] == 2
    assert stats['debit_count'] == 1
    csv_receipts, _, csv_stats = read_bank(tmp_path/'synthetic_bank.csv',cfg)
    csv_invoices, _, _ = read_receivables(tmp_path/'synthetic_receivables.csv',cfg)
    assert csv_stats == stats
    assert len(csv_invoices) == len(invoices)
    out, errors, summary = run_reconciliation(bank,ar,tmp_path/'result.xlsx',cfg,run_id='SYNTHETIC-TEST',user='Synthetic reviewer')
    assert summary['count_control'] == summary['value_control'] == 'OK'
    assert summary['raw_credit_count'] == summary['unique_credit_count'] + summary['duplicate_count']
    assert summary['unique_credit_count'] == summary['clear_count'] + summary['review_count'] + summary['unmatched_count']
    assert summary['unique_credit_total'] == summary['clear_total'] + summary['review_total'] + summary['unmatched_total']
    assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in (bank,ar)] == hashes
    wb=load_workbook(tmp_path/'result.xlsx', read_only=True)
    assert wb.sheetnames == ['Matched – Review','Unmatched','Exceptions','Run Summary']
    deduction_row = next(row for row in wb['Matched – Review'].iter_rows(min_row=2) if row[2].value == 'SYN-002')
    assert deduction_row[10].value == .001
    assert deduction_row[10].number_format == '0.0%'
    assert deduction_row[11].value == 10
    assert all(c.data_type != 'f' for s in wb for row in s for c in row)
    wb.close()


def test_invalid_records_and_duplicate_invoice_quarantine(tmp_path):
    bank, ar = create_inputs(tmp_path)
    w=load_workbook(ar);s=w.active;s['C3']=s['C2'].value;s['F4']='not-an-amount';w.save(ar);w.close()
    invoices, issues, _ = read_receivables(ar,load_config())
    assert any(i['code']=='duplicate_invoice' for i in issues)
    assert not any(i.id == 'SVIN/26-27/9001' for i in invoices)
    assert any(i['code']=='invalid_receivable' for i in issues)
    w=load_workbook(bank);s=w.active;s['A21']='bad date';w.save(bank);w.close()
    _, _, stats = read_bank(bank,load_config())
    assert stats['invalid_credit_count'] == 1


def test_formula_inputs_and_output_injection(tmp_path):
    from reconciliation.reporting import export_workbook
    from reconciliation.types import Outcome
    bank, ar = create_inputs(tmp_path)
    w=load_workbook(ar);w.active['F2']='=1+1';w.save(ar);w.close()
    invoices, issues, _ = read_receivables(ar,load_config())
    assert not any(i.id=='SVIN/26-27/9001' for i in invoices)
    receipt=Receipt(2,date(2026,10,21),'=HYPERLINK("https://example.invalid")','SYN-X',Decimal('1'))
    export_workbook(tmp_path/'safe.xlsx',[Outcome(receipt,'Unmatched','','','No match')],[],{},load_config())
    w=load_workbook(tmp_path/'safe.xlsx');assert w['Unmatched']['D2'].data_type=='s';w.close()


def test_repeated_reference_different_credit_is_not_removed(tmp_path):
    bank, _=create_inputs(tmp_path)
    w=load_workbook(bank);s=w.active;s['C22']=s['C21'].value;w.save(bank);w.close()
    rows, issues, stats=read_bank(bank,load_config())
    assert len([r for r in rows if r.reference=='SYN-001']) == 2
    assert any(i['code']=='reused_reference' for i in issues)


def test_signature_and_headers(tmp_path):
    bogus=tmp_path/'bad.xls';bogus.write_text('<html>not an XLS</html>')
    with pytest.raises(InputError): read_bank(bogus,load_config())
    bank,_=create_inputs(tmp_path)
    w=load_workbook(bank);w.active['H20']='Deposit Amt.';w.save(bank);w.close()
    with pytest.raises(InputError): read_bank(bank,load_config())


def test_account_numbers_are_redacted_from_filenames():
    assert '123456789012' not in safe_filename('Acct_123456789012.xlsx')
    assert '1234-5678-9012' not in safe_filename('Acct_1234-5678-9012.xlsx')


def test_bank_separator_rows_do_not_end_statement(tmp_path):
    import csv
    path = tmp_path / 'synthetic_separators.csv'
    with path.open('w', newline='', encoding='utf-8') as stream:
        csv.writer(stream).writerows([
            ['Date', 'Narration', 'Chq./Ref.No.', 'Withdrawal Amt.', 'Deposit Amt.'],
            ['********'] * 5,
            ['21/10/26', 'SYNTHETIC FIRST', 'SYN-FIRST', '', '118.00'],
            ['********', '', '', '', ''],
            ['Date', 'Narration', 'Chq./Ref.No.', 'Withdrawal Amt.', 'Deposit Amt.'],
            ['22/10/26', 'SYNTHETIC SECOND', 'SYN-SECOND', '', '236.00'],
            ['********', 'SYNTHETIC INVALID DATE', 'SYN-BAD', '', '50.00'],
            ['********'] * 5,
            ['STATEMENT SUMMARY  :-', '', '', '', ''],
            ['22/10/26', 'FOOTER MUST NOT BE READ', 'SYN-FOOTER', '', '999.00'],
        ])
    receipts, issues, stats = read_bank(path, load_config())
    assert [r.reference for r in receipts] == ['SYN-FIRST', 'SYN-SECOND']
    assert [r.row for r in receipts] == [3, 6]
    assert stats['raw_credit_count'] == 3
    assert stats['raw_credit_total'] == Decimal('404.00')
    assert stats['invalid_credit_count'] == 1
    assert stats['invalid_credit_total'] == Decimal('50.00')
    assert len(issues) == 1 and issues[0]['code'] == 'invalid_bank_row'
