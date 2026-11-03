"""Detail sheets only. Preview preserves source cells; commit creates, never overwrites."""
import hashlib
import io
import zipfile
from collections import Counter
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from openpyxl import load_workbook
from .models import Scope, ImportBatch, ImportRow
from .access import require
from .services import audit
from .receivables_gateway import normalize

COMMON = {'Project No': 'project_no', 'Finacial Year': 'financial_year', 'Financial Year': 'financial_year',
    'Company': 'company', 'PO Date': 'po_date', 'Customer': 'customer', 'Project Name': 'project_name',
    'Salesperson': 'source_salesperson', 'Status': 'source_status', 'Followuped Person': 'source_followup_person',
    'Last Followup Date': 'last_follow_up', 'Expected Closure date': 'expected_billing_date',
    'Closure date': 'expected_billing_date', 'Remarks': 'remarks', 'Remarks by Project Managers': 'pm_remarks',
    'Customer PO Number': 'customer_po_number'}
SHEETS = {'Supply Project List': ('supply', {**COMMON, 'PO Basic Value': 'supply_po', 'Invoice Basic': 'opening_supply_billed'}),
    'SITC 26-27 Project List': ('sitc', {**COMMON, 'Supply PO Basic': 'supply_po', 'Service PO Basic': 'service_po',
                                               'Supply Invoice Basic': 'opening_supply_billed'})}
MONEY = {'supply_po', 'service_po', 'opening_supply_billed'}
DATES = {'po_date', 'last_follow_up', 'expected_billing_date'}


def missing(value):
    return value is None or isinstance(value, str) and value.strip().casefold() in ['', '-', 'not updated', 'n/a', 'na']


def raw_value(value):
    return value.isoformat() if isinstance(value, (datetime, date)) else value


def parse_date(value):
    if isinstance(value, datetime): return value.date().isoformat()
    if isinstance(value, date): return value.isoformat()
    # ISO and unambiguous written dates only. Numeric/text Excel serials are not guessed.
    if isinstance(value, str):
        for fmt in ['%Y-%m-%d', '%d %b %Y', '%d %B %Y']:
            try: return datetime.strptime(value.strip(), fmt).date().isoformat()
            except ValueError: pass
    raise ValueError('Invalid or ambiguous date')


def amount(value):
    if isinstance(value, bool): raise ValueError()
    result = Decimal(str(value))
    if not result.is_finite() or result < 0 or result >= Decimal('100000000000000000'): raise ValueError()
    return str(result.quantize(Decimal('.01'), rounding=ROUND_HALF_UP))


def parse_workbook(data):
    if len(data) > 10*1024*1024: raise ValidationError('Workbook exceeds 10 MB.')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if len(archive.infolist()) > 3000 or sum(i.file_size for i in archive.infolist()) > 100*1024*1024:
                raise ValidationError('Expanded workbook exceeds import limits.')
        values = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
        formulas = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
    except ValidationError: raise
    except Exception as exc: raise ValidationError('Could not read this XLSX workbook.') from exc
    rows, mappings, warnings = [], {}, []
    try:
        recognized = [s for s in values if s.title.strip() in SHEETS]
        if not recognized: raise ValidationError('No recognized detailed project-list sheets found.')
        if len({s.title.strip() for s in recognized}) != len(recognized): raise ValidationError('Repeated detail-sheet names after trimming.')
        warnings = ['Ignored summary/reference sheet: '+s.title for s in values if s not in recognized]
        for sheet in recognized:
            if sheet.max_row > 10000 or sheet.max_column > 100: raise ValidationError('Detail sheet exceeds row/column limits.')
            kind, mapping = SHEETS[sheet.title.strip()]
            records, expressions = list(sheet.values), list(formulas[sheet.title].values)
            headers = [str(v).strip() if v is not None else '' for v in records[0]]
            required = ['Project No', 'Customer', 'PO Basic Value' if kind == 'supply' else 'Supply PO Basic']
            if any(headers.count(h) != 1 for h in required): raise ValidationError('Missing/repeated required headers in '+sheet.title)
            fields = [mapping[h] for h in headers if h in mapping]
            if len(fields) != len(set(fields)): raise ValidationError('Ambiguous duplicate column mappings in '+sheet.title)
            mappings[sheet.title] = [{'column': i+1, 'header': h, 'field': mapping.get(h, 'Source only')} for i,h in enumerate(headers)]
            for number, record in enumerate(records[1:], 2):
                if not any(not missing(v) for v in record): continue
                if any(str(v).strip().casefold() in ['total', 'grand total', 'project no'] for v in record[:3]):
                    warnings.append(f'Excluded total/header row {sheet.title}:{number}'); continue
                raw = {str(i+1): {'header': headers[i], 'value': raw_value(v),
                    'formula': expressions[number-1][i] if isinstance(expressions[number-1][i], str) and expressions[number-1][i].startswith('=') else None}
                    for i,v in enumerate(record)}
                proposed, issues = {'project_type': kind}, []
                for i,header in enumerate(headers):
                    field = mapping.get(header)
                    if not field: continue
                    v = record[i]
                    if missing(v):
                        if raw[str(i+1)]['formula']: issues.append('Formula has no cached result: '+header)
                        continue
                    try:
                        if field in MONEY: v = amount(v)
                        elif field in DATES: v = parse_date(v)
                        else: v = str(v).strip()
                        limit = Scope._meta.get_field(field).max_length
                        if limit and len(v) > limit: raise ValueError()
                        if field in DATES and field == 'last_follow_up' and date.fromisoformat(v) > timezone.localdate(): raise ValueError()
                        proposed[field] = v
                    except (ValueError, InvalidOperation, OverflowError): issues.append('Invalid or ambiguous '+header+'; source preserved')
                source_status = normalize(proposed.get('source_status', ''))
                proposed['status'] = {'need to followup': 'open', 'hold': 'on_hold'}.get(source_status, '')
                if source_status in ['completed', 'short closed']: issues.append('Closure label requires balance review; not automatically closed')
                elif source_status and source_status not in ['need to followup', 'hold']: issues.append('Unrecognized status; choose a tracker status')
                if not proposed.get('customer_po_number'): issues.append('Missing Customer PO Number')
                if not proposed.get('project_no'): issues.append('Missing Project No')
                if not proposed.get('customer'): issues.append('Missing customer')
                issues.extend(['Assign internal owner and next follow-up', 'Verify opening basic values and as-of date'])
                if all(k in proposed for k in ['supply_po', 'opening_supply_billed']):
                    calculated = Decimal(proposed['supply_po'])-Decimal(proposed['opening_supply_billed'])
                    if calculated < 0: issues.append('Supply invoices exceed PO value')
                    if 'Balance to be billed' in headers:
                        try:
                            reported = Decimal(amount(record[headers.index('Balance to be billed')]))
                            if abs(calculated-reported) > Decimal('.02'): issues.append('Source balance differs from PO minus invoices; do not force a balancing adjustment')
                        except (ValueError, InvalidOperation): issues.append('Source balance missing or invalid')
                rows.append(dict(sheet=sheet.title, row_number=number, raw=raw, proposed=proposed, issues=issues))
        counts = Counter(normalize(r['proposed'].get('project_no', '')) for r in rows)
        fingerprints = Counter(tuple(normalize(str(r['proposed'].get(f,''))) for f in ['company','customer','project_name','supply_po','service_po']) for r in rows)
        existing = {normalize(x) for x in Scope.objects.exclude(project_no='').values_list('project_no', flat=True)}
        for row in rows:
            p = row['proposed']; ref = normalize(p.get('project_no', ''))
            fingerprint = tuple(normalize(str(p.get(f,''))) for f in ['company','customer','project_name','supply_po','service_po'])
            if ref and counts[ref] > 1: row['issues'].append('Repeated Project No in this workbook; review scopes separately')
            if ref and ref in existing: row['issues'].append('Project No already exists in tracker; exclude unless a distinct scope')
            if fingerprints[fingerprint] > 1: row['issues'].append('Likely duplicate scope values; review before inclusion')
        return rows, mappings, warnings
    finally:
        values.close(); formulas.close()


@transaction.atomic
def preview_import(data, filename, actor):
    require(actor, 'manage')
    rows, mappings, warnings = parse_workbook(data)
    digest = hashlib.sha256(data).hexdigest()
    if ImportBatch.objects.filter(sha256=digest, committed_at__isnull=False).exists():
        raise ValidationError('This exact workbook was already committed. Review existing records instead of importing it twice.')
    batch = ImportBatch.objects.create(filename=Path(filename).name[:240], sha256=digest, actor=actor, mappings=mappings, warnings=warnings)
    ImportRow.objects.bulk_create([ImportRow(batch=batch, **r) for r in rows])
    audit(None, actor, 'import_preview', {'batch': str(batch.pk), 'rows': len(rows)})
    return batch


@transaction.atomic
def review_row(batch, row_id, decision, note, actor):
    require(actor, 'manage')
    if not ImportBatch.objects.filter(pk=batch.pk, committed_at__isnull=True).update(filename=batch.filename):
        raise ValidationError('Import already committed.')
    if decision not in ['include', 'exclude', 'pending']: raise ValidationError('Invalid row decision.')
    row = batch.rows.get(pk=row_id)
    if decision != 'pending' and not note.strip(): raise ValidationError('Explain the row decision, including any duplicate or balance issues.')
    row.decision, row.review_note = decision, note.strip(); row.save(update_fields=['decision','review_note'])
    audit(None, actor, 'import_row_reviewed', {'batch': str(batch.pk), 'row': row.pk, 'decision': decision, 'note': note})


@transaction.atomic
def commit_import(batch, actor):
    require(actor, 'manage')
    if not ImportBatch.objects.filter(pk=batch.pk, committed_at__isnull=True).update(committed_at=timezone.now()):
        raise ValidationError('Import already committed.')
    if ImportBatch.objects.filter(sha256=batch.sha256, committed_at__isnull=False).exclude(pk=batch.pk).exists():
        raise ValidationError('This exact workbook was already committed.')
    rows = list(batch.rows.all())
    if any(r.decision == 'pending' for r in rows): raise ValidationError('Review every row before committing.')
    count = 0
    for row in rows:
        if row.decision != 'include': continue
        scope = Scope(created_by=actor, **row.proposed)
        scope.full_clean(); scope.save()
        row.scope = scope; row.save(update_fields=['scope'])
        audit(scope, actor, 'imported_unverified', {'batch': str(batch.pk), 'sheet': row.sheet, 'row': row.row_number,
             'review_note': row.review_note, 'issues': row.issues})
        count += 1
    audit(None, actor, 'import_committed', {'batch': str(batch.pk), 'count': count})
    return count
