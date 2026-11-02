"""Generate fictional fixtures and run them through the actual application engine."""
import csv
import json
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from openpyxl import Workbook
from reconciliation.config import load_config
from reconciliation.service import run_reconciliation


def create_inputs(destination):
    spec = json.loads((ROOT / 'tests' / 'fixtures' / 'synthetic_cases.json').read_text(encoding='utf-8'))
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    bank = Workbook(); bs = bank.active; bs.title = 'Sheet 1'
    bs.append(['SYNTHETIC TEST DATA — no real customer or payment details'])
    for _ in range(18):
        bs.append([])
    bs.append(spec['defaults']['bank_headers'])
    ar = Workbook(); ars = ar.active; ars.title = 'Accounts Receivable Report'
    ars.append(spec['defaults']['receivables_headers'])
    sequence, balance = 0, Decimal('50000.00')
    for case in spec['cases']:
        for i in case['invoices']:
            sequence += 1
            ars.append([sequence, i.get('customer', case.get('customer', '')), i['id'],
                datetime.fromisoformat(i.get('invoice_date', spec['defaults']['invoice_date'])),
                float(i.get('voucher_amount', i['outstanding_amount'])), float(i['outstanding_amount']),
                i.get('po_number', 'PO-SYNTHETIC-' + str(sequence)), None])
        for credit in case['credits']:
            balance += Decimal(credit['amount'])
            bs.append([credit.get('date', spec['defaults']['bank_date']), credit['narration'], credit['reference'],
                       credit.get('date', spec['defaults']['bank_date']), None, float(credit['amount']), float(balance)])
    bs.append(['21/10/26', 'SYNTHETIC OFFICE EXPENSE', 'SYN-DEBIT-001', '21/10/26', 100.0, None, float(balance - 100)])
    ars.append(['', 'Total', '', '', '', '', '', ''])
    for s, first in ((bs, 20), (ars, 1)):
        from openpyxl.styles import Font, PatternFill, Alignment
        from openpyxl.utils import get_column_letter
        s.freeze_panes = f'A{first+1}'
        s.sheet_view.showGridLines = False
        for cell in s[first]:
            cell.font = Font(bold=True, color='FFFFFF')
            cell.fill = PatternFill('solid', fgColor='173B4C')
        for row in s.iter_rows(min_row=first+1):
            for cell in row:
                if isinstance(cell.value, datetime):
                    cell.number_format = 'mm-dd-yy'
                elif isinstance(cell.value, float):
                    cell.number_format = '#,##0.00'
                elif isinstance(cell.value, str):
                    cell.data_type = 's'
        for col in range(1, s.max_column+1):
            s.column_dimensions[get_column_letter(col)].width = 22
        s.column_dimensions['B'].width = 60 if s is bs else 36
        s.column_dimensions['C'].width = 25
    bank_path, ar_path = destination / 'synthetic_bank.xlsx', destination / 'synthetic_receivables.xlsx'
    bank.save(bank_path); ar.save(ar_path)
    for sheet, filename, start in ((bs, 'synthetic_bank.csv', 20), (ars, 'synthetic_receivables.csv', 1)):
        with (destination / filename).open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.writer(stream)
            for row in sheet.iter_rows(min_row=start, values_only=True):
                writer.writerow([v.date().isoformat() if isinstance(v, datetime) else v for v in row])
    bank.close(); ar.close()
    return bank_path, ar_path


if __name__ == '__main__':
    destination = ROOT / 'examples'
    bank, ar = create_inputs(destination)
    outcomes, issues, summary = run_reconciliation(bank, ar, destination / 'synthetic_reconciliation.xlsx', load_config(),
        run_id='SYNTHETIC-DEMO', user='Synthetic reviewer', secret='synthetic-fixture-key')
    (destination / 'expected_summary.json').write_text(json.dumps(summary, default=str, indent=2), encoding='utf-8')
    print(json.dumps({k: summary[k] for k in ['raw_credit_count', 'unique_credit_count', 'clear_count', 'review_count', 'unmatched_count', 'duplicate_count', 'excluded_voucher_count']}, indent=2))
