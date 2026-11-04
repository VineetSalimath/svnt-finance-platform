"""Reviewed, version-checked workbook creates and updates with source history."""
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
from .models import Scope, ImportBatch, ImportRow, ImportLock
from .access import require
from .services import audit, claim, serialize
from .receivables_gateway import normalize

COMMON = {'Project No': 'project_no', 'Finacial Year': 'financial_year', 'Financial Year': 'financial_year',
    'Company': 'company', 'PO Date': 'po_date', 'Customer': 'customer', 'Project Name': 'project_name',
    'Salesperson': 'source_salesperson', 'Status': 'source_status', 'Followuped Person': 'source_followup_person',
    'Last Followup Date': 'last_follow_up', 'Expected Closure date': 'expected_billing_date',
    'Closure date': 'expected_billing_date', 'Remarks': 'remarks', 'Remarks by Project Managers': 'pm_remarks',
    'Customer PO Number': 'customer_po_number', 'PO Number': 'customer_po_number'}
SHEETS = {'Supply Project List': ('supply', {**COMMON, 'PO Basic Value': 'supply_po', 'Invoice Basic': 'opening_supply_billed'}),
    'SITC 26-27 Project List': ('sitc', {**COMMON, 'Supply PO Basic': 'supply_po', 'Service PO Basic': 'service_po',
                                               'Supply Invoice Basic': 'opening_supply_billed'})}
MONEY = {'supply_po', 'service_po', 'opening_supply_billed'}
DATES = {'po_date', 'last_follow_up', 'expected_billing_date'}
PO_CONFIRMATION_NOTES = {'mail confimation', 'mail confirmation', 'verbal confirmation', 'customer confirmation'}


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
    result = result.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)
    if result >= Decimal('100000000000000000'): raise ValueError()
    return str(result)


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
                elif normalize(proposed['customer_po_number']) in PO_CONFIRMATION_NOTES:
                    issues.append('PO field contains a confirmation note; supply an actual PO reference or review individually')
                if not proposed.get('project_no'): issues.append('Missing Project No')
                if not proposed.get('customer'): issues.append('Missing customer')
                if not proposed.get('company'): issues.append('Missing company')
                if not source_status: issues.append('Missing status')
                for field, label in [('supply_po', 'supply PO basic'), ('opening_supply_billed', 'opening supply billed')]:
                    if field not in proposed: issues.append('Missing '+label)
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
        counts = Counter(identity(r['proposed']) for r in rows)
        fingerprints = Counter(tuple(normalize(str(r['proposed'].get(f,''))) for f in ['project_type','company','customer','customer_po_number','project_name','supply_po','service_po']) for r in rows)
        for row in rows:
            p = row['proposed']; ref = normalize(p.get('project_no', ''))
            fingerprint = tuple(normalize(str(p.get(f,''))) for f in ['project_type','company','customer','customer_po_number','project_name','supply_po','service_po'])
            if ref and counts[identity(p)] > 1: row['issues'].append('Repeated Project No and PO identity in this workbook; include only one row')
            if fingerprints[fingerprint] > 1: row['issues'].append('Likely duplicate scope values; review before inclusion')
        return rows, mappings, warnings
    finally:
        values.close(); formulas.close()


IDENTITY_FIELDS = ('project_type', 'company', 'customer', 'project_no', 'customer_po_number')
FINANCIAL_FIELDS = {'supply_po', 'service_po', 'opening_supply_billed'}
WORKFLOW_FIELDS = {'status', 'last_follow_up', 'expected_billing_date', 'remarks', 'pm_remarks'}


def identity(proposed):
    return tuple(normalize(str(proposed.get(field, ''))) for field in IDENTITY_FIELDS)


def scope_values(scope):
    return {field: getattr(scope, field) for field in IDENTITY_FIELDS}


def candidates():
    return list(Scope.objects.filter(is_sample=False).prefetch_related('allocations', 'adjustments', 'source_rows__batch'))


def display(value):
    return '' if value is None else str(value)


def make_plan(proposed, existing):
    key = identity(proposed)
    same_project = [scope for scope in existing if identity(scope_values(scope))[:4] == key[:4]]
    exact = [scope for scope in same_project if identity(scope_values(scope)) == key]
    target, blocked = None, []
    if len(exact) == 1:
        target = exact[0]
    elif len(exact) > 1:
        blocked.append('Multiple existing records match this project and PO. Resolve the duplicate records before importing this row.')
    elif len(same_project) == 1 and (not key[-1] or not same_project[0].customer_po_number):
        target = same_project[0]
    elif same_project:
        blocked.append('Project found, but its PO does not match uniquely. Correct the PO or create a distinct scope explicitly before re-uploading.')
    elif key[3] and any(normalize(scope.project_no) == key[3] and scope.project_type == key[0] for scope in existing):
        blocked.append('Project number already exists with different company or customer details. Correct the identity before re-uploading.')
    changes, preserved = {}, []
    if target:
        previous = target.source_row
        for field, value in proposed.items():
            converted = Scope._meta.get_field(field).to_python(value)
            current = getattr(target, field)
            if current == converted:
                continue
            if field in IDENTITY_FIELDS and normalize(display(current)) == normalize(display(converted)):
                continue
            # Keep the platform's workflow. Spreadsheet notes/dates update only
            # when they still agree with the last imported snapshot.
            if field == 'status' or (field in WORKFLOW_FIELDS and (not previous or field not in previous.proposed or
                    current != Scope._meta.get_field(field).to_python(previous.proposed[field]))):
                preserved.append(Scope._meta.get_field(field).verbose_name.title())
                continue
            changes[field] = {'before': display(current), 'after': display(converted)}
        financial_change = bool(FINANCIAL_FIELDS.intersection(changes))
        if financial_change and (target.allocations.all() or target.adjustments.all()):
            blocked.append('Financial history exists. Opening values and PO amounts cannot be replaced by a workbook; reconcile linked invoices or use an audited adjustment.')
        if financial_change and target.status == 'closed':
            blocked.append('This record is closed. Reopen and review it before changing financial values.')
        if target.allocations.all() and {'company', 'customer', 'customer_po_number'}.intersection(changes):
            blocked.append('Linked invoice history locks the company, customer and PO identity.')
    else:
        changes = {field: {'before': '', 'after': display(value)} for field, value in proposed.items()}
    return {'action': 'update' if target else 'create', 'target': str(target.pk) if target else None,
            'version': target.version if target else None, 'changes': changes, 'preserved': preserved,
            'blocked': blocked, 'resets_verification': bool(target and FINANCIAL_FIELDS.intersection(changes))}


@transaction.atomic
def preview_import(data, filename, actor):
    require(actor, 'manage')
    rows, mappings, warnings = parse_workbook(data)
    digest = hashlib.sha256(data).hexdigest()
    if ImportBatch.objects.filter(sha256=digest, committed_at__isnull=False).exists():
        raise ValidationError('This exact workbook was already committed. Review existing records instead of importing it twice.')
    batch = ImportBatch.objects.create(filename=Path(filename).name[:240], sha256=digest, actor=actor, mappings=mappings, warnings=warnings)
    existing = candidates()
    ImportRow.objects.bulk_create([ImportRow(batch=batch, plan=make_plan(r['proposed'], existing), **r) for r in rows])
    audit(None, actor, 'import_preview', {'batch': str(batch.pk), 'rows': len(rows)})
    return batch


def editable_batch(batch):
    if not ImportBatch.objects.filter(pk=batch.pk, committed_at__isnull=True).update(filename=batch.filename):
        raise ValidationError('Import already committed.')


@transaction.atomic
def refresh_review(batch, actor):
    require(actor, 'manage')
    editable_batch(batch)
    existing = candidates()
    for row in batch.rows.all():
        row.plan = make_plan(row.proposed, existing)
        row.decision, row.review_note = 'pending', ''
        # Retire the former create-only warning in saved previews.
        row.issues = [i for i in row.issues if i != 'Project No already exists in tracker; exclude unless a distinct scope']
        for field, label in [('company', 'company'), ('supply_po', 'supply PO basic'), ('opening_supply_billed', 'opening supply billed')]:
            issue = 'Missing '+label
            if row.proposed.get(field) is None or row.proposed.get(field) == '':
                if issue not in row.issues: row.issues.append(issue)
        row.save(update_fields=['plan', 'decision', 'review_note', 'issues'])
    audit(None, actor, 'import_review_refreshed', {'batch': str(batch.pk)})


def check_plan(row, existing):
    if not row.plan or row.plan != make_plan(row.proposed, existing):
        raise ValidationError(f'Row {row.row_number}: matching records changed. Refresh validation and review the batch again.')


@transaction.atomic
def approve_valid_rows(batch, actor):
    require(actor, 'manage')
    editable_batch(batch)
    existing, count = candidates(), 0
    for row in batch.rows.filter(decision='pending'):
        check_plan(row, existing)
        if row.bulk_eligible:
            row.decision, row.review_note = 'include', 'Bulk approved: workbook validation and unique matching passed.'
            row.save(update_fields=['decision', 'review_note'])
            count += 1
    audit(None, actor, 'import_valid_rows_approved', {'batch': str(batch.pk), 'count': count})
    return count


@transaction.atomic
def review_row(batch, row_id, decision, note, actor):
    require(actor, 'manage')
    editable_batch(batch)
    if decision not in ['include', 'exclude', 'pending']: raise ValidationError('Invalid row decision.')
    row = batch.rows.get(pk=row_id)
    if decision == 'include':
        check_plan(row, candidates())
        if row.plan['blocked']: raise ValidationError(row.plan['blocked'])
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
    # Serialize commits before resolving identities, including concurrent new
    # rows. SQLite is serialized by the batch write above; PostgreSQL uses this.
    ImportLock.objects.select_for_update().get(pk=1)
    rows = list(batch.rows.all())
    if any(r.decision == 'pending' for r in rows): raise ValidationError('Review every row before committing.')
    existing, seen_keys, seen_targets = candidates(), set(), set()
    for row in rows:
        if row.decision != 'include': continue
        check_plan(row, existing)
        if row.plan['blocked']: raise ValidationError(row.plan['blocked'])
        key, target = identity(row.proposed), row.plan['target']
        overlapping_po = any(other[:4] == key[:4] and (not other[-1] or not key[-1]) for other in seen_keys)
        if key in seen_keys or overlapping_po or (target and target in seen_targets):
            raise ValidationError('Two included rows refer to the same project/PO record. Include only one and exclude the duplicate.')
        seen_keys.add(key)
        if target: seen_targets.add(target)
    count = 0
    for row in rows:
        if row.decision != 'include': continue
        before = {}
        if row.plan['target']:
            scope = claim(Scope.objects.get(pk=row.plan['target']), row.plan['version'], actor)
            before = serialize(scope)
            for field in row.plan['changes']:
                setattr(scope, field, Scope._meta.get_field(field).to_python(row.proposed[field]))
            if row.plan['resets_verification']:
                scope.supply_verified, scope.opening_as_of = False, None
        else:
            scope = Scope(created_by=actor, **row.proposed)
        scope.full_clean(); scope.save()
        row.scope = scope; row.save(update_fields=['scope'])
        if not before:
            from .assignments import initialize_assignment
            initialize_assignment(scope, actor)
        audit(scope, actor, 'import_updated' if before else 'imported_unverified', {'batch': str(batch.pk), 'sheet': row.sheet, 'row': row.row_number,
             'before': before, 'after': serialize(scope), 'plan': row.plan,
             'review_note': row.review_note, 'issues': row.issues})
        count += 1
    audit(None, actor, 'import_committed', {'batch': str(batch.pk), 'count': count})
    return count
