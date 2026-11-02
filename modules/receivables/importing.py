"""Review-first snapshot import. Never rewrites a workbook or an existing tracker record."""
import hashlib
import io
import re
import zipfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from openpyxl import load_workbook
from .access import allowed
from .models import ImportBatch, ImportRow, Receivable, Retention, WorkItem
from .services import audit, track_date_changes


COMMON = {'Customer':'customer', 'Customer Code':'customer_code', 'Invoice No.':'reference',
          'Due date':'due_date', 'Sales Person':'source_salesperson', 'Follow up date':'next_follow_up',
          'Status':'source_status', 'Remarks':'remarks'}
AR = {**COMMON, 'Company Name':'company','Invoice Date':'invoice_date','PO Number':'po_number','PO Date':'po_date',
      'Outstanding Amount (₹)':'opening_balance','Basic Value':'basic_value','GST':'gst','Payment Terms':'payment_terms',
      'PO Type':'po_type','Person Name':'contact_name','Mail ID':'contact_email','Contact No.':'contact_phone','WCC':'wcc',
      'Amount Received':'historical_received_amount','Amount Received Date':'historical_received_date',
      'TDS':'tds','Retention':'retention_deduction','Miscellaneous Charges':'miscellaneous_charges',
      'Remarks for Misc.Charges':'miscellaneous_remarks','LD':'ld'}
RET = {**COMMON, 'Company Code':'company','Invoice date':'invoice_date','PO No.':'po_number',
       'Retention Amount (₹)':'opening_balance','Voucher No':'voucher_number','Voucher Date':'voucher_date','Account Name':'account_name',
       'Amount received':'historical_received_amount','Amount received date':'historical_received_date'}
DATE_FIELDS = {'invoice_date','po_date','due_date','next_follow_up','voucher_date','historical_received_date'}
MONEY_FIELDS = {'opening_balance','basic_value','gst','historical_received_amount','tds','retention_deduction','miscellaneous_charges','ld'}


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


def parse_workbook(data):
    if len(data)>10*1024*1024: raise ValidationError('Workbook exceeds 10 MB.')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info = archive.infolist()
            if sum(x.file_size for x in info)>100*1024*1024 or len(info)>3000:
                raise ValidationError('Workbook expanded size is too large.')
        values = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
        formulas = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
    except ValidationError: raise
    except Exception: raise ValidationError('Could not read this XLSX workbook.')
    result, mappings, warnings = [], {}, []
    try:
        names = [s.title.strip() for s in values]
        if names.count('Total Receivables') != 1 or names.count('Total Retention') != 1:
            raise ValidationError('Expected exactly one Total Receivables and one Total Retention sheet.')
        for sheet in values:
            if sheet.max_row>10000 or sheet.max_column>100: raise ValidationError('Sheet dimensions exceed the import limits.')
            rows = list(sheet.values)
            expressions = list(formulas[sheet.title].values)
            kind = {'Total Receivables':'receivable','Total Retention':'retention'}.get(sheet.title.strip(),'')
            headers = [str(v).strip() if v is not None else '' for v in rows[0]] if rows else []
            mapping = AR if kind=='receivable' else RET
            if kind:
                required = ['Customer','Invoice No.','Outstanding Amount (₹)' if kind=='receivable' else 'Retention Amount (₹)']
                if any(headers.count(h)!=1 for h in required): raise ValidationError('Required headers missing or repeated in '+sheet.title)
                mappings[sheet.title] = [{'column':i+1,'header':h,'field':mapping.get(h,'Source history only')} for i,h in enumerate(headers)]
            for number, row in enumerate(rows,1):
                if not any(v is not None for v in row) and not any(v is not None for v in expressions[number-1]): continue
                raw = {str(i+1):{'header':headers[i] if kind else '', 'value':raw_value(v),
                       'formula':expressions[number-1][i] if isinstance(expressions[number-1][i],str) and expressions[number-1][i].startswith('=') else None}
                       for i,v in enumerate(row) if v is not None or expressions[number-1][i] is not None}
                is_reference = not kind or number==1 or any(str(v).strip().lower() in ('total','grand total') for v in row[:3])
                proposed, issues = {}, []
                if not is_reference:
                    for i, header in enumerate(headers):
                        field = mapping.get(header)
                        if not field or missing(row[i]): continue
                        value = row[i]
                        try:
                            if field in DATE_FIELDS: value = parse_date(value)
                            elif field in MONEY_FIELDS:
                                amount = Decimal(str(value))
                                if not amount.is_finite() or abs(amount)>=Decimal('100000000000000000') or amount<0 and field!='miscellaneous_charges': raise ValueError()
                                value = str(amount.quantize(Decimal('.01'), rounding=ROUND_HALF_UP))
                            else: value = str(value).strip()
                            proposed[field] = value
                        except (ValueError, InvalidOperation, OverflowError): issues.append(f'Invalid or ambiguous {header}; retained in source values')
                    for field in ['customer','reference','due_date','opening_balance']:
                        if not proposed.get(field): issues.append('Missing '+field.replace('_',' '))
                    if not proposed.get('contact_email') and not proposed.get('contact_phone'): issues.append('Missing customer contact')
                    issues += ['Internal owner needs assignment','Balance needs review; historical receipts are not deducted again']
                    if proposed.get('due_date'): issues.append('Due date needs verification')
                    if proposed.get('contact_email'):
                        from django.core.validators import validate_email
                        try: validate_email(proposed['contact_email'])
                        except ValidationError:
                            proposed.pop('contact_email'); issues.append('Invalid email; retained in source values')
                    model = Receivable if kind=='receivable' else Retention
                    # Length errors are visible and reviewed. Original values remain intact.
                    for name,value in list(proposed.items()):
                        limit = model._meta.get_field(name).max_length
                        if limit and len(str(value))>limit:
                            proposed.pop(name); issues.append('Value too long: '+name+'; retained in source values')
                result.append({'sheet':sheet.title,'row_number':number,'kind':kind if not is_reference else '',
                               'raw':raw,'proposed':proposed,'issues':issues,'disposition':'reference' if is_reference else 'pending'})
        seen = {}
        for row in result:
            p = row['proposed']
            if not row['kind'] or not p.get('reference'): continue
            key = (row['kind'],p.get('company','').casefold(),p.get('customer','').casefold(),p['reference'].casefold())
            if key in seen:
                issue = 'Possible duplicate invoice key; review dates, vouchers and source rows individually'
                row['issues'].append(issue)
                if issue not in seen[key]['issues']: seen[key]['issues'].append(issue)
            else: seen[key]=row
        warnings.append('Summary and Note are preserved as reference rows, not transactions. Summary may be stale.')
        warnings.append('The filename is not a verified balance as-of date. Verify dates and balance meaning before using totals or reminders.')
        return result,mappings,warnings
    finally:
        values.close(); formulas.close()


@transaction.atomic
def preview_import(data, filename, actor):
    if not allowed(actor,'manage_tracker'): raise PermissionDenied
    rows,mappings,warnings = parse_workbook(data)
    digest = hashlib.sha256(data).hexdigest()
    if ImportBatch.objects.filter(sha256=digest).exists(): warnings.append('This exact file has already been previewed. Review previous batches before committing.')
    batch = ImportBatch.objects.create(filename=Path(filename).name[:240],sha256=digest,actor=actor,mappings=mappings,warnings=warnings)
    for row in rows:
        p = row['proposed']
        if row['kind'] and p.get('reference') and WorkItem.objects.filter(kind=row['kind'],reference__iexact=p['reference']).exists():
            row['issues'].append('Possible duplicate of an existing tracker record; import never overwrites it')
        ImportRow.objects.create(batch=batch,**row)
    audit(None,actor,'import_preview',{'batch':str(batch.pk),'sha256':digest,'rows':len(rows)})
    return batch


@transaction.atomic
def review_rows(batch, actor, row_id=None, disposition='include', note=''):
    if not allowed(actor,'manage_tracker'): raise PermissionDenied
    batch = ImportBatch.objects.select_for_update().get(pk=batch.pk)
    if batch.committed_at: raise ValidationError('This batch has already been committed.')
    if disposition not in ['include','exclude'] or not note.strip(): raise ValidationError('Choose include/exclude and explain the review decision.')
    rows = batch.rows.exclude(kind='')
    if row_id: rows=rows.filter(pk=row_id)
    else: rows=rows.filter(disposition='pending')
    count=0
    for row in rows:
        if not row_id and any('duplicate' in issue.lower() for issue in row.issues): continue
        row.disposition, row.review_note = disposition,note
        row.save(update_fields=['disposition','review_note']); count+=1
    audit(None,actor,'import_review',{'batch':str(batch.pk),'row':row_id,'disposition':disposition,'count':count,'note':note})
    return count


@transaction.atomic
def commit_import(batch, actor):
    if not allowed(actor,'manage_tracker'): raise PermissionDenied
    if not ImportBatch.objects.filter(pk=batch.pk,committed_at__isnull=True).update(committed_at=timezone.now()):
        raise ValidationError('This batch has already been committed.')
    if batch.rows.filter(disposition='pending').exists(): raise ValidationError('Review every pending transaction before committing.')
    if ImportBatch.objects.filter(sha256=batch.sha256,committed_at__isnull=False).exclude(pk=batch.pk).exists():
        raise ValidationError('This identical workbook has already been committed. Existing records will not be overwritten.')
    count=0
    for row in batch.rows.filter(disposition='include'):
        reference=row.proposed.get('reference')
        if reference and WorkItem.objects.filter(kind=row.kind,reference__iexact=reference).exclude(source_row__batch=batch).exists():
            if not any('existing tracker record' in issue for issue in row.issues):
                raise ValidationError('A matching tracker reference was added after preview. Create a fresh preview and review the new duplicate before committing.')
        cls = Receivable if row.kind=='receivable' else Retention
        obj = cls.objects.create(kind=row.kind,created_by=actor,**row.proposed)
        row.item=obj; row.save(update_fields=['item'])
        # Typed DateField values may still be strings immediately after create().
        obj.refresh_from_db()
        activity = audit(obj,actor,'imported',{'batch':str(batch.pk),'sheet':row.sheet,'row':row.row_number,'issues':row.issues,'review_note':row.review_note})
        track_date_changes(obj,actor,{},'Initial unverified schedule from reviewed workbook','import',activity)
        count+=1
    audit(None,actor,'import_committed',{'batch':str(batch.pk),'records':count})
    return count
