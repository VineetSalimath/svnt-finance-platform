"""Portable XLSX report writer for the self-hosted application."""
from datetime import datetime
from decimal import Decimal
from pathlib import Path
import textwrap

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo
from .review import review_details, review_leads, candidate_details


def cell_value(value):
    return float(value) if isinstance(value, Decimal) else value


def write_sheet(book, name, headers, rows, widths, money_columns=(), rate_columns=(), date_columns=()):
    sheet = book.create_sheet(name)
    sheet.sheet_view.showGridLines = False
    sheet.append(headers)
    for row in rows:
        sheet.append([cell_value(v) for v in row])
        for cell in sheet[sheet.max_row]:
            # Explicit string type prevents formulas even if input starts with '='.
            if isinstance(cell.value, str):
                cell.data_type = 's'
    for cell in sheet[1]:
        cell.font = Font(name='Calibri', size=11, bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='173B4C')
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    sheet.row_dimensions[1].height = 48
    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.font = Font(name='Calibri', size=11, color='20323D')
            cell.alignment = Alignment(vertical='top', wrap_text=True)
        lines = 1
        for index, cell in enumerate(row):
            width = max(8, int(widths[index] * .9))
            count = sum(max(1, len(textwrap.wrap(line, width))) for line in str(cell.value or '').splitlines())
            lines = max(lines, count)
        sheet.row_dimensions[row[0].row].height = min(409, max(30, 16 * (lines + 1)))
    for col in money_columns:
        for cells in sheet.iter_rows(min_row=2, min_col=col, max_col=col):
            cells[0].number_format = '#,##0.00;[Red](#,##0.00);0.00'
    for col in rate_columns:
        for cells in sheet.iter_rows(min_row=2, min_col=col, max_col=col):
            cells[0].number_format = '0.0%'
    for col in date_columns:
        for cells in sheet.iter_rows(min_row=2, min_col=col, max_col=col):
            cells[0].number_format = 'dd-mmm-yyyy'
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = 'D2' if name != 'Run Summary' else 'A2'
    sheet.auto_filter.ref = sheet.dimensions
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = 'landscape'
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A3
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_title_rows = '1:1'
    return sheet


def export_workbook(path, outcomes, issues, summary, cfg):
    book = Workbook()
    book.remove(book.active)
    common = ['Bank row', 'Transaction date', 'Bank reference', 'Description / counterparty', 'Bank credit', 'Customer indicated by bank text']
    matched = []
    unmatched = []
    component_headers = ['Scenario', 'Reconstructed basic', 'GST component', 'GST held',
                         'Possible GST TDS rate on basic', 'Possible GST TDS amount',
                         'Earlier receipt basic', 'Possible deferred deduction', 'Earlier bank reference',
                         'Earlier bank row', 'Earlier invoices (context only)', 'Basis / review notes', 'Candidate invoice customer', 'Invoice entity']
    def components(c):
        return ([c.scenario, c.basic, c.gst, c.gst_withheld, c.additional_rate, c.additional_withheld,
                 c.deferred_basic, c.deferred_deduction, c.prior_reference, c.prior_row,
                 c.prior_invoices, c.review_notes, c.invoices[0].customer, ' + '.join(sorted({i.entity for i in c.invoices}))] if c else [''] * len(component_headers))
    for o in outcomes:
        review = review_details(o)
        explanation = ' '.join([review['match_explanation'], *review['checks'], review['history_note']]).strip()
        bank = [o.receipt.row, o.receipt.date, o.receipt.reference, o.receipt.description, o.receipt.credit, o.customer]
        if o.candidates:
            for index, c in enumerate(o.candidates or [None], 1):
                details = [f'C{index}', '; '.join(i.id for i in c.invoices),
                           '; '.join(f'{i.id}: {i.outstanding:.2f}' for i in c.invoices), c.base,
                           c.rate if c.rate is not None else 'Mixed; see calculation', c.deduction, c.net, c.difference,
                           '; '.join(f'{i.id}: {i.original:.2f}' if i.original is not None else f'{i.id}: unavailable' for i in c.invoices),
                           c.calculation] if c else ['', '', '', None, None, None, None, None, '', 'No valid candidate selected.']
                matched.append(bank + details + [o.evidence, review['match_label'], explanation,
                               'Not recorded by this tool', ''] + components(c))
        else:
            for c in review_leads(o) or [None]:
                details = ['; '.join(i.id for i in c.invoices), c.base, c.rate if c.rate is not None else 'Mixed; see calculation', c.deduction, c.net, c.difference,
                           candidate_details(c)['lead_kind'] + '. ' + candidate_details(c)['residual_note'] + ' ' + c.calculation] if c else ['', None, None, None, None, None, '']
                unmatched.append(bank + details + [explanation, review['next_action'] + ' Closest amounts are not matches.'] + components(c) + [review['match_label']])
    write_sheet(book, 'Matched – Review', common + ['Candidate', 'Invoice numbers', 'Individual outstanding amounts',
                'Outstanding total before deduction', 'Possible deduction rate', 'Possible deduction amount', 'Expected net',
                'Difference: credit minus net', 'Original voucher amounts (context)', 'Calculation', 'Customer / reference evidence',
                'Proposal status', 'Explanation', 'Reviewer status', 'Reviewer notes'] + component_headers, matched,
                [10, 17, 24, 48, 18, 34, 12, 34, 44, 22, 18, 20, 18, 20, 40, 100, 40, 22, 70, 26, 40] + [34, 20, 20, 20, 20, 20, 20, 20, 26, 12, 34, 70, 44, 16],
                money_columns=(5, 10, 12, 13, 14, 23, 24, 25, 27, 28, 29), rate_columns=(11, 26), date_columns=(2,))
    write_sheet(book, 'Unmatched', common + ['Closest invoice numbers', 'Closest outstanding base', 'Tested possible deduction rate',
                'Possible deduction amount', 'Expected net', 'Difference: credit minus net', 'Calculation', 'Reason unmatched', 'Information to request'] + component_headers + ['Review status'],
                unmatched, [10, 17, 24, 48, 18, 34, 36, 22, 20, 20, 18, 20, 100, 70, 64] + [34, 20, 20, 20, 20, 20, 20, 20, 26, 12, 34, 70, 44, 16, 22],
                money_columns=(5, 8, 10, 11, 12, 17, 18, 19, 21, 22, 23), rate_columns=(9, 20), date_columns=(2,))
    write_sheet(book, 'Exceptions', ['Source', 'Source row(s)', 'Exception', 'Reason / action'],
                [[i['source'], str(i['row']), i['code'], i['reason']] for i in issues], [18, 28, 28, 110])
    hidden = {'review_schema', 'clear_count', 'clear_total', 'review_count', 'review_total', 'unmatched_count', 'unmatched_total'}
    labels = {'display_matched_count': 'Matched receipts', 'display_check_count': 'Check match receipts',
              'display_unmatched_count': 'No match receipts', 'display_incomplete_count': 'Search incomplete receipts',
              'display_matched_total': 'Matched value', 'display_check_total': 'Check match value',
              'display_unmatched_total': 'No match value', 'display_incomplete_total': 'Search incomplete value',
              'previously_seen_count': 'Receipts seen in earlier uploads'}
    primary = ['unique_credit_count', 'unique_credit_total', *labels]
    keys = [k for k in primary if k in summary] + [k for k in summary if k not in primary and k not in hidden]
    rows = [[labels.get(k, k.replace('_', ' ').capitalize()), summary[k]] for k in keys]
    rows += [['Matching balance', 'Outstanding Amount only; possible deductions apply to reconstructed basic'], ['Currency', cfg['currency']],
             ['Original amount availability', 'Missing original Voucher Amount prevents identifying partly settled balances. Confirm basic/GST proportions before accepting a deduction.' if summary.get('original_amount_missing_count') else 'Original amounts are context; outstanding remains the matching balance.'],
             ['Configured default GST rate', cfg['gst_rate']],
             ['Invoice GST rate overrides', str(len(cfg['invoice_gst_rates']))],
             ['GST withholding scenarios', str(cfg['test_gst_withheld'])],
             ['Possible GST TDS rate on basic', cfg['gst_tds_rate']],
             ['Approved central-government customer count', len(cfg['central_government_customers'])],
             ['Deferred deductions', 'Earlier unique 0% proposals in this upload only; review required' if cfg['test_deferred_deductions'] else 'Disabled'],
             ['Possible deduction rates', ', '.join(f'{Decimal(r)*100:g}%' for r in cfg['rates'])],
             ['Different rates per invoice', 'Enabled for ordinary deduction combinations; per-invoice rounding; review required. GST holding and deferred scenarios use uniform rates.' if cfg.get('test_mixed_invoice_rates', True) else 'Disabled'],
             ['Unmatched leads', 'Up to two distinct single invoices and one combination, each showing its best tested scenario. Leads are unallocated; other fitting candidates remain in Matched - Review.'],
             ['Tolerance', Decimal(cfg['tolerance'])], ['Maximum invoices per combination', cfg['max_combination']],
             ['Maximum evaluations per credit', cfg['max_evaluations']], ['Shared combination budget (seconds)', cfg['max_run_seconds']],
             ['Per-credit combination budget (seconds)', cfg['max_receipt_seconds']],
             ['Search order', 'Bank account first, then indicated customer/branches. Unnamed payments produce unverified amount-only leads. Mixed-entity combinations require account permission and review.'],
             ['Workbook placement', 'Matched - Review contains amount-fitting candidates. Unmatched contains every receipt without an amount fit, including review flags.'],
             ['Config version', cfg['version']], ['Rounding', 'Half up; basic per invoice = outstanding / (1 + configured GST). Uniform rates: deduction on summed basic. Mixed rates: round each invoice deduction then sum. Current/deferred deductions rounded separately.'],
             ['Interpretation', 'Proposals for human review. No ERP updates. Possible deductions are not confirmed TDS.'],
             ['Result labels', 'Matched: one option fits with reliable identity and no unresolved match checks. Check match: amount fits but confirmation is needed. No match: completed bounded search found no fit. Search incomplete: no fit yet and a search limit was reached.'],
             ['Upload history', 'Seen before is independent of the match result. This tool does not know whether a payment was booked. Check accounting records before posting again.'],
             ['Counting', 'Outcome totals count unique transactions once. Exception events may overlap those transactions.'],
             ['Data retention', 'Source uploads deleted after processing unless retention was explicitly configured.']]
    write_sheet(book, 'Run Summary', ['Metric / setting', 'Value'], rows, [46, 100])
    for row in book['Run Summary'].iter_rows(min_row=2):
        if isinstance(row[1].value, float):
            row[1].number_format = '#,##0.00'
    # Open the compact summary first, preserving the requested sheet names/order.
    book.active = 3
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
    book.close()
