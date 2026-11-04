"""Shared workbook and clipboard parsing; preserves original source cells."""
import io
import csv
import re
import zipfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django.core.exceptions import ValidationError
from openpyxl import load_workbook
from .models import Receivable, Retention


COMMON = {'Customer':'customer', 'Customer Code':'customer_code', 'Invoice No.':'reference',
          'Due date':'due_date', 'Sales Person':'source_salesperson', 'Follow up date':'next_follow_up',
          'Status':'source_status', 'Remarks':'remarks', 'Record ID':'_record_id', 'Record Version':'_version',
          'Company':'company', 'Invoice Number':'reference', 'Invoice No':'reference',
          'Project':'project', 'Snapshot as of':'balance_as_of'}
AR = {**COMMON, 'Company Name':'company','Invoice Date':'invoice_date','PO Number':'po_number','PO Date':'po_date',
      'Outstanding Amount (₹)':'opening_balance','Basic Value':'basic_value','GST':'gst','Payment Terms':'payment_terms',
      'PO Type':'po_type','Person Name':'contact_name','Mail ID':'contact_email','Contact No.':'contact_phone','WCC':'wcc',
      'Amount Received':'historical_received_amount','Amount Received Date':'historical_received_date',
      'TDS':'tds','Retention':'retention_deduction','Miscellaneous Charges':'miscellaneous_charges',
      'Remarks for Misc.Charges':'miscellaneous_remarks','LD':'ld'}
AR.update({'Original Invoice Amount':'original_invoice_amount','Outstanding Amount':'opening_balance'})
RET = {**COMMON, 'Company Code':'company','Invoice date':'invoice_date','PO No.':'po_number',
       'Retention Amount (₹)':'opening_balance','Voucher No':'voucher_number','Voucher Date':'voucher_date','Account Name':'account_name',
       'Amount received':'historical_received_amount','Amount received date':'historical_received_date'}
RET.update({'Original Retention Amount':'original_retention_amount','Retention Amount':'opening_balance'})
DATE_FIELDS = {'invoice_date','po_date','due_date','next_follow_up','voucher_date','historical_received_date','balance_as_of'}
MONEY_FIELDS = {'opening_balance','basic_value','gst','historical_received_amount','tds','retention_deduction','miscellaneous_charges','ld','original_invoice_amount','original_retention_amount'}


def missing(v):
    return v is None or isinstance(v,str) and v.strip() in ('','-')


def raw_value(v):
    return v.isoformat() if isinstance(v,(date,datetime)) else v


def parse_date(v):
    if isinstance(v, datetime): return v.date().isoformat()
    if isinstance(v, date): return v.isoformat()
    if not isinstance(v, str): raise ValueError('Expected a date')
    text = re.sub(r'(\d)(st|nd|rd|th)\b', r'\1', v.strip().rstrip('.'), flags=re.I)
    for fmt in ['%Y-%m-%d','%d-%m-%Y','%d %B %Y','%d %b %Y']:
        try: return datetime.strptime(text,fmt).date().isoformat()
        except ValueError: pass
    parts = text.split('/')
    if len(parts)==3 and all(p.isdigit() for p in parts):
        a,b,y = map(int,parts)
        if a > 12: return date(y,b,a).isoformat()
        if b > 12: return date(y,a,b).isoformat()
    raise ValueError('Ambiguous or invalid date')


SHEETS = {'Total Receivables':'receivable', 'Total Retention':'retention'}
SOURCE_ONLY = {'sl. no','sl.no','sl.no.','sl. no.','s.no','s. no','s.no.'}


def money(value, field):
    if isinstance(value, bool): raise ValueError()
    text = str(value).strip().removeprefix('₹').strip()
    if not re.fullmatch(r'-?(?:\d+|\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})*,\d{3})(?:\.\d+)?', text): raise ValueError()
    result = Decimal(text.replace(',','')).quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    if not result.is_finite() or abs(result)>=Decimal('100000000000000000') or result<0 and field!='miscellaneous_charges': raise ValueError()
    return str(result)


def parse_tables(tables):
    """tables contains (sheet name, value rows, formula rows, kind)."""
    result, mappings, warnings = [], {}, []
    for title, rows, expressions, kind in tables:
        if len(rows)>10000 or any(len(r)>100 for r in rows): raise ValidationError('Sheet dimensions exceed the import limits.')
        headers = [str(v).strip() if v is not None else '' for v in rows[0]] if rows else []
        mapping = AR if kind=='receivable' else RET
        if kind:
            mapped = [mapping[h] for h in headers if h in mapping]
            if len(mapped)!=len(set(mapped)): raise ValidationError('Duplicate mapped column headers in '+title)
            if not ('_record_id' in mapped or {'company','reference'} <= set(mapped)):
                raise ValidationError('Include Record ID, or Company and Invoice No., in '+title)
            mappings[title] = [{'column':i+1,'header':h,'field':mapping.get(h,'Source history only')} for i,h in enumerate(headers)]
        for number, row in enumerate(rows,1):
            if not any(v is not None and v!='' for v in row): continue
            if len(row)>len(headers): raise ValidationError(f'Row {number} has more cells than the header in {title}.')
            row = list(row)+[None]*(len(headers)-len(row))
            expression = list(expressions[number-1])+[None]*(len(headers)-len(expressions[number-1]))
            raw = {str(i+1):{'header':headers[i] if kind else '', 'value':raw_value(v),
                'formula':expression[i] if isinstance(expression[i],str) and expression[i].startswith('=') else None}
                for i,v in enumerate(row) if v is not None or expression[i] is not None}
            reference = not kind or number==1 or any(str(v).strip().lower() in ('total','grand total') for v in row[:3])
            proposed, issues = {}, []
            if not reference:
                for i, header in enumerate(headers):
                    field, value = mapping.get(header), row[i]
                    if not field:
                        if not missing(value) and header.casefold() not in SOURCE_ONLY:
                            issues.append('Unmapped column retained as source only: '+(header or f'Column {i+1}'))
                        continue
                    if missing(value):
                        if raw.get(str(i+1),{}).get('formula'):
                            issues.append('Formula has no cached result: '+header)
                            if field in {'_record_id','_version'}: proposed[field]='INVALID FORMULA'
                        continue
                    if isinstance(value,str) and value.startswith('='):
                        issues.append('Pasted formula is not evaluated: '+header)
                        if field in {'_record_id','_version'}: proposed[field]=value
                        continue
                    try:
                        if field in DATE_FIELDS: value = parse_date(value)
                        elif field in MONEY_FIELDS: value = money(value,field)
                        else: value = str(value).strip()
                        if field not in {'_record_id','_version'}:
                            model = Receivable if kind=='receivable' else Retention
                            limit = model._meta.get_field(field).max_length
                            if limit and len(str(value))>limit: raise ValueError()
                        proposed[field] = value
                    except (ValueError,InvalidOperation,OverflowError): issues.append(f'Invalid or ambiguous {header}; retained in source values')
                if proposed.get('contact_email'):
                    from django.core.validators import validate_email
                    try: validate_email(proposed['contact_email'])
                    except ValidationError:
                        proposed.pop('contact_email'); issues.append('Invalid email; retained in source values')
                issues += ['Internal owner needs assignment','Balance needs review; historical receipts are not deducted again']
                if not proposed.get('due_date'): issues.append('Missing due date')
                else: issues.append('Due date needs verification')
                if not proposed.get('contact_email') and not proposed.get('contact_phone'): issues.append('Missing customer contact')
            result.append(dict(sheet=title,row_number=number,kind=kind if not reference else '',raw=raw,
                proposed=proposed,issues=issues,disposition='reference' if reference else 'pending'))
    warnings += ['Summary and Note are preserved as reference rows, not transactions. Summary may be stale.',
        'Blank cells and omitted columns preserve existing values. Missing rows are not deleted or closed.',
        'The filename is not a verified balance as-of date. Financial updates remain provisional until verified.']
    return result,mappings,warnings


def parse_workbook(data):
    if len(data)>10*1024*1024: raise ValidationError('Workbook exceeds 10 MB.')
    values = formulas = None
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info=archive.infolist()
            if sum(x.file_size for x in info)>100*1024*1024 or len(info)>3000: raise ValidationError('Workbook expanded size is too large.')
        values=load_workbook(io.BytesIO(data),read_only=True,data_only=True,keep_links=False)
        formulas=load_workbook(io.BytesIO(data),read_only=True,data_only=False,keep_links=False)
        recognized=[s.title.strip() for s in values if s.title.strip() in SHEETS]
        if not recognized or len(recognized)!=len(set(recognized)):
            raise ValidationError('Include Total Receivables or Total Retention once each; either sheet can be uploaded alone.')
        tables=[]
        for sheet in values:
            if sheet.max_row>10000 or sheet.max_column>100: raise ValidationError('Sheet dimensions exceed the import limits.')
            tables.append((sheet.title,list(sheet.values),list(formulas[sheet.title].values),SHEETS.get(sheet.title.strip(),'')))
        return parse_tables(tables)
    except ValidationError: raise
    except Exception as exc: raise ValidationError('Could not read this XLSX workbook.') from exc
    finally:
        if values: values.close()
        if formulas: formulas.close()


def parse_paste(text, kind):
    if kind not in {'receivable','retention'}: raise ValidationError('Choose Receivables or Retention for the pasted data.')
    if not text.strip(): raise ValidationError('Paste the header row and data copied from Excel.')
    if len(text.encode('utf-8'))>2*1024*1024: raise ValidationError('Pasted data exceeds 2 MB.')
    try: rows=list(csv.reader(io.StringIO(text.removeprefix('\ufeff')),delimiter='\t',strict=True))
    except csv.Error as exc: raise ValidationError('Could not read the pasted cells. Copy a rectangular range including headers.') from exc
    if len(rows)<2: raise ValidationError('Include a header and at least one data row.')
    title='Total Receivables' if kind=='receivable' else 'Total Retention'
    return parse_tables([(title,rows,rows,kind)])


