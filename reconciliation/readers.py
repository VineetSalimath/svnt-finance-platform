"""Bounded, local parsers. No spreadsheet engine or external links are executed."""
import csv
import io
import re
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import openpyxl
import xlrd

from .types import Receipt, Invoice, issue


class InputError(ValueError):
    pass


class InvalidCell:
    pass


def norm(value):
    return re.sub(r'[^\w]+', ' ', str(value or '').upper(), flags=re.UNICODE).strip()


def text(value):
    if isinstance(value, InvalidCell):
        raise ValueError('Formula or error in a required input field.')
    return '' if value is None else str(value).strip()


def money(value, profile, blank=False):
    if value is None or (isinstance(value, str) and not value.strip()):
        if blank:
            return Decimal('0.00')
        raise ValueError('Missing amount.')
    if isinstance(value, (bool, InvalidCell)):
        raise ValueError('Invalid amount or formula.')
    v = str(value).strip()
    if v == '-':
        return Decimal('0.00')
    if v.startswith('(') and v.endswith(')'):
        v = '-' + v[1:-1]
    group, decimal = profile['group_separator'], profile['decimal_separator']
    # Excel numbers are already locale independent; separators apply only to text.
    if isinstance(value, str):
        if group:
            v = v.replace(group, '')
        if decimal != '.':
            v = v.replace(decimal, '.')
    try:
        amount = Decimal(v)
        if not amount.is_finite() or abs(amount) >= Decimal('1000000000000'):
            raise ValueError('Amount is outside supported bounds.')
        rounded = amount.quantize(Decimal('.01'))
        if rounded != amount:
            raise ValueError('Amount contains more than two decimal places.')
        return rounded
    except InvalidOperation as exc:
        raise ValueError('Amount is not numeric.') from exc


def business_date(value, profile, cfg):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    for fmt in profile['date_formats']:
        try:
            parsed = datetime.strptime(text(value), fmt)
            if '%y' in fmt and '%Y' not in fmt:
                start = cfg['two_digit_year_start']
                year = start + (parsed.year % 100 - start % 100) % 100
                parsed = parsed.replace(year=year)
            return parsed.date()
        except ValueError:
            pass
    raise ValueError('Missing or invalid date for the configured date format.')


def read_rows(path, kind, cfg, metadata=None):
    path, profile = Path(path), cfg[kind]
    if path.stat().st_size > cfg['max_file_bytes']:
        raise InputError('File exceeds the configured size limit.')
    ext = path.suffix.lower()
    rows = []
    try:
        if ext == '.xlsx':
            with zipfile.ZipFile(path) as archive:
                if len(archive.infolist()) > 10000 or sum(i.file_size for i in archive.infolist()) > cfg['max_uncompressed_bytes']:
                    raise InputError('Workbook exceeds decompressed-size limits.')
                if any('vbaproject' in i.filename.lower() for i in archive.infolist()):
                    raise InputError('Macro-enabled workbooks are not supported.')
            book = openpyxl.load_workbook(path, read_only=True, data_only=False, keep_links=False)
            try:
                if profile['sheet'] not in book.sheetnames:
                    raise InputError(f'Expected sheet: {profile["sheet"]}. Check the input profile.')
                sheet = book[profile['sheet']]
                if sheet.max_row > cfg['max_rows'] or sheet.max_column > cfg['max_columns']:
                    raise InputError('Workbook dimensions exceed configured limits.')
                for row in sheet:
                    rows.append([InvalidCell() if c.data_type in ('f', 'e') else c.value for c in row])
            finally:
                book.close()
        elif ext == '.xls':
            if path.read_bytes()[:8] != bytes.fromhex('d0cf11e0a1b11ae1'):
                raise InputError('Expected a genuine binary XLS file.')
            book = xlrd.open_workbook(path, on_demand=True)
            try:
                if profile['sheet'] not in book.sheet_names():
                    raise InputError(f'Expected sheet: {profile["sheet"]}. Check the input profile.')
                sheet = book.sheet_by_name(profile['sheet'])
                if sheet.nrows > cfg['max_rows'] or sheet.ncols > cfg['max_columns']:
                    raise InputError('Workbook dimensions exceed configured limits.')
                for row in sheet.get_rows():
                    rows.append([xlrd.xldate_as_datetime(c.value, book.datemode) if c.ctype == 3
                                 else InvalidCell() if c.ctype == 5 else c.value for c in row])
            finally:
                book.release_resources()
        elif ext == '.csv':
            with path.open(encoding=profile['csv_encoding'], newline='') as stream:
                for row in csv.reader(stream, delimiter=profile['csv_delimiter']):
                    if len(rows) >= cfg['max_rows'] or len(row) > cfg['max_columns']:
                        raise InputError('CSV dimensions exceed configured limits.')
                    rows.append(row)
        else:
            raise InputError('Use XLSX, XLS or CSV. Password-protected files are not supported.')
    except InputError:
        raise
    except Exception as exc:
        raise InputError('Unable to read this file. Check its format and remove password protection.') from exc
    required = ('date', 'description', 'reference', 'debit', 'credit') if kind == 'bank' else ('customer', 'invoice_id', 'date', 'outstanding')
    required_headers = {profile['columns'][k] for k in required}
    if metadata is not None and kind == 'bank':
        # Read only the labelled account field, never account-like digits in a
        # transaction narration or the uploaded filename. Retain the suffix only.
        suffixes = set()
        for row in rows[:50]:
            if required_headers <= {str(v).strip() if v is not None else '' for v in row}:
                break
            for value in row:
                match = re.search(r'\bAccount\s+No\s*:\s*([Xx*\d]+)', str(value or ''), re.I)
                if match and re.fullmatch(r'\d{4}', match[1][-4:]):
                    suffixes.add(match[1][-4:])
        if len(suffixes) > 1:
            raise InputError('More than one bank account appears in the statement header. Upload one account at a time.')
        metadata['bank_account_suffix'] = next(iter(suffixes), '')
    for number, row in enumerate(rows[:50]):
        headers = [str(v).strip() if v is not None else '' for v in row]
        if required_headers <= set(headers):
            mapped = set(profile['columns'].values())
            if any(headers.count(h) > 1 for h in mapped if h in headers):
                raise InputError('Duplicate mapped column headers; correct the export.')
            positions = {key: headers.index(label) for key, label in profile['columns'].items() if label in headers}
            result = []
            for source_row, values in enumerate(rows[number + 1:], number + 2):
                labels = [str(v).strip() if v is not None else '' for v in values]
                if kind == 'receivables' and required_headers <= set(labels):
                    if any(labels.count(h) > 1 for h in mapped if h in labels):
                        raise InputError('Duplicate mapped column headers; correct the export.')
                    positions = {k: labels.index(h) for k, h in profile['columns'].items() if h in labels}
                    continue
                if kind == 'receivables' and next((v for v in labels if v), '') in ('Report Name', 'Company Name'):
                    continue
                result.append((source_row, {k: values[j] if j < len(values) else None for k, j in positions.items()}))
            return result
    raise InputError('Required headers were not found in the first 50 rows. Check the input profile.')


def read_bank(path, cfg):
    records, issues = [], []
    stats = {'raw_credit_count': 0, 'raw_credit_total': Decimal('0'), 'invalid_credit_count': 0,
             'invalid_credit_total': Decimal('0'), 'debit_count': 0, 'debit_total': Decimal('0'),
             'unquantified_bank_rows': 0}
    p = cfg['bank']
    for row, data in read_rows(path, 'bank', cfg, metadata=stats):
        if all(v in ('', None) for v in data.values()):
            continue
        d = str(data.get('date') or '').strip()
        if d.upper().startswith('STATEMENT SUMMARY'):
            break
        # Bank exports use star-only rows both below headings and between pages.
        # Skip only decorative rows; a bad date alongside an amount is an error.
        if d and set(d) == {'*'} and all(
                v is None or (isinstance(v, str) and (not v.strip() or set(v.strip()) == {'*'}))
                for v in data.values()):
            continue
        if d == p['columns']['date'] and data.get('description') == p['columns']['description']:
            continue
        credit = None
        try:
            credit = money(data.get('credit'), p, blank=True)
            if credit > 0:
                stats['raw_credit_count'] += 1
                stats['raw_credit_total'] += credit
            debit = money(data.get('debit'), p, blank=True)
            if credit < 0 or debit < 0 or (credit > 0 and debit > 0) or (credit == 0 and debit == 0):
                raise ValueError('Expected exactly one positive credit or debit.')
            dt = business_date(data.get('date'), p, cfg)
            record = Receipt(row, dt, text(data.get('description')), text(data.get('reference')), credit, debit)
            if not record.description:
                record.flags.append('Missing narration; customer identity uncertain.')
            if not norm(record.reference).strip('0 '):
                record.flags.append('Missing or placeholder bank reference.')
            if data.get('value_date') not in (None, ''):
                try:
                    business_date(data['value_date'], p, cfg)
                except ValueError:
                    record.flags.append('Invalid value date.')
            records.append(record)
            if debit:
                stats['debit_count'] += 1
                stats['debit_total'] += debit
        except ValueError as exc:
            issues.append(issue('Bank', row, 'invalid_bank_row', str(exc)))
            if credit is not None and credit > 0:
                stats['invalid_credit_count'] += 1
                stats['invalid_credit_total'] += credit
            else:
                stats['unquantified_bank_rows'] += 1
    if stats['raw_credit_count'] > cfg['max_credits']:
        raise InputError('Statement exceeds the configured credit-transaction limit.')
    if not records:
        raise InputError('No valid transactions were found. Review headers and dates.')
    refs = defaultdict(list)
    for record in records:
        if norm(record.reference).strip('0 '):
            refs[record.reference.upper()].append(record)
    for group in refs.values():
        if len(group) > 1:
            for r in group:
                r.flags.append('Bank reference reused; inspect all associated rows.')
            issues.append(issue('Bank', ', '.join(str(r.row) for r in group), 'reused_reference',
                                'Reference occurs on multiple transaction rows; do not infer duplicate or reversal from reference alone.'))
    return records, issues, stats


def read_receivables(path, cfg):
    invoices, issues = [], []
    seen = defaultdict(list)
    p = cfg['receivables']
    stats = {'receivable_rows': 0, 'eligible_invoice_count': 0, 'excluded_voucher_count': 0,
             'adjustment_voucher_count': 0,
             'outstanding_total': Decimal('0'), 'eligible_outstanding_total': Decimal('0')}
    for row, data in read_rows(path, 'receivables', cfg):
        if all(v in ('', None) for v in data.values()):
            continue
        if str(data.get('customer')).strip().upper() in ('TOTAL', 'GRAND TOTAL') and not data.get('invoice_id'):
            continue
        stats['receivable_rows'] += 1
        try:
            customer, identifier = text(data.get('customer')), text(data.get('invoice_id')).upper()
            if not customer or not identifier:
                raise ValueError('Customer and Voucher No are required.')
            seen[identifier].append(row)
            outstanding = money(data.get('outstanding'), p)
            stats['outstanding_total'] += outstanding
            original = money(data['original'], p) if data.get('original') not in (None, '') else None
            if outstanding <= 0:
                raise ValueError('Receivable is closed or has a nonpositive balance.')
            if original is not None and (original <= 0 or outstanding > original):
                raise ValueError('Outstanding exceeds the original amount or original amount is invalid.')
            if any(re.search(pattern, identifier, re.I) for pattern in cfg['exclude_voucher_patterns']):
                stats['excluded_voucher_count'] += 1
                issues.append(issue('Receivables', row, 'excluded_voucher', 'JV/DB voucher excluded by confirmed policy.'))
                continue
            if re.fullmatch(r'(?:SVNT|SVBLR|SVIN|SVINFO)/\d{2}-\d{2}/REC-\d+', identifier):
                stats['adjustment_voucher_count'] += 1
                issues.append(issue('Receivables', row, 'receipt_adjustment_review',
                                    'REC reference needs voucher-type and deduction-basis confirmation; excluded from invoice matching.'))
                continue
            if not any(re.fullmatch(pattern, identifier, re.I) for pattern in cfg['invoice_patterns']):
                raise ValueError('Voucher type is not an approved invoice pattern.')
            dt = business_date(data.get('date'), p, cfg)
            customer = cfg['customer_merge_map'].get(customer, customer)
            prefix = identifier.split('/')[0]
            entity = 'SVINFO' if prefix in ('SVIN', 'SVINFO') else prefix
            invoices.append(Invoice(row, customer, identifier, dt, outstanding, original, text(data.get('po')), entity))
            if data.get('po_date') not in (None, ''):
                try:
                    po_dt = business_date(data['po_date'], p, cfg)
                    if po_dt.year < 2020:
                        raise ValueError('Unusually old PO date.')
                except ValueError:
                    issues.append(issue('Receivables', row, 'po_date_warning', 'Invalid or unusually old optional PO date; not used for matching.'))
        except ValueError as exc:
            issues.append(issue('Receivables', row, 'invalid_receivable', str(exc)))
    duplicate_ids = {k for k, positions in seen.items() if len(positions) > 1}
    for k in duplicate_ids:
        issues.append(issue('Receivables', ', '.join(map(str, seen[k])), 'duplicate_invoice', 'Duplicate invoice identifier: all occurrences excluded.'))
    invoices = [i for i in invoices if i.id not in duplicate_ids]
    stats['eligible_invoice_count'] = len(invoices)
    stats['original_amount_missing_count'] = sum(i.original is None for i in invoices)
    stats['eligible_outstanding_total'] = sum((i.outstanding for i in invoices), Decimal('0'))
    return invoices, issues, stats
