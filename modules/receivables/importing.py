"""Reviewed workbook and clipboard creates/updates with immutable source history."""
import hashlib
from pathlib import Path
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from .access import allowed
from .models import ImportBatch,ImportRow,ImportLock,Receivable,Retention
from .services import audit,track_date_changes,claim
from .import_parsing import AR,RET,parse_workbook,parse_paste,parse_date
from .import_matching import Candidates,make_plan,new_key

def require_manage(actor):
    if not allowed(actor,'manage_tracker'): raise PermissionDenied

def prepared_rows(rows,existing,snapshot_date=None):
    targets={}
    for row in rows:
        if not row['kind']: row['plan']={};continue
        row['plan']=make_plan(row['kind'],row['proposed'],existing,snapshot_date)
        key=('id',row['plan']['target']) if row['plan']['target'] else new_key(row['kind'],row['proposed'])
        if key in targets:
            issue='Possible duplicate invoice key in this input; include only one row.'
            row['issues'].append(issue)
            if issue not in targets[key]['issues']: targets[key]['issues'].append(issue)
        else: targets[key]=row
    return rows

@transaction.atomic
def preview_import(data,filename,actor,*,snapshot_date=None,input_kind='workbook',kind=None):
    require_manage(actor)
    if snapshot_date:
        try: snapshot_date=parse_date(str(snapshot_date))
        except ValueError as exc: raise ValidationError('Invalid snapshot date.') from exc
        if snapshot_date>str(timezone.localdate()): raise ValidationError('Snapshot date cannot be in the future.')
    if input_kind=='paste':
        rows,mappings,warnings=parse_paste(data,kind);payload=('paste\0'+kind+'\0'+data).encode('utf-8')
    elif input_kind=='workbook': rows,mappings,warnings=parse_workbook(data);payload=data
    else: raise ValidationError('Invalid import source.')
    digest=hashlib.sha256(payload).hexdigest()
    if ImportBatch.objects.filter(sha256=digest,committed_at__isnull=False).exists():
        raise ValidationError('This exact input was already committed. Upload changed data or review the existing records.')
    batch=ImportBatch.objects.create(filename=Path(filename).name[:240],sha256=digest,actor=actor,mappings=mappings,warnings=warnings,input_kind=input_kind,snapshot_date=snapshot_date)
    ImportRow.objects.bulk_create([ImportRow(batch=batch,**row) for row in prepared_rows(rows,Candidates(),snapshot_date)])
    audit(None,actor,'import_preview',{'batch':str(batch.pk),'sha256':digest,'rows':len(rows),'input_kind':input_kind})
    return batch

def editable(batch):
    if not ImportBatch.objects.filter(pk=batch.pk,committed_at__isnull=True).update(filename=batch.filename): raise ValidationError('This batch has already been committed.')

def check_plan(row,existing):
    if not row.plan or row.plan!=make_plan(row.kind,row.proposed,existing,row.batch.snapshot_date):
        raise ValidationError(f'Row {row.row_number}: records changed or this is an older preview. Refresh validation and review again.')

@transaction.atomic
def refresh_review(batch,actor):
    require_manage(actor);editable(batch)
    rows=list(batch.rows.all());existing=Candidates();payload=[]
    for row in rows:
        issues=[i for i in row.issues if 'duplicate' not in i.casefold() and 'existing tracker record' not in i.casefold()]
        issues=[i for i in issues if i not in {'Missing customer','Missing reference','Missing opening balance'}]
        payload.append({'kind':row.kind,'proposed':row.proposed,'issues':issues})
    plans=prepared_rows(payload,existing,batch.snapshot_date)
    for row,values in zip(rows,plans):
        row.plan,row.issues=values['plan'],values['issues']
        if row.kind: row.disposition,row.review_note='pending',''
        row.save(update_fields=['plan','issues','disposition','review_note'])
    audit(None,actor,'import_review_refreshed',{'batch':str(batch.pk)})

@transaction.atomic
def review_rows(batch,actor,row_id=None,disposition='include',note=''):
    require_manage(actor);editable(batch)
    if disposition not in ['include','exclude'] or not note.strip(): raise ValidationError('Choose include/exclude and explain the review decision.')
    rows=batch.rows.exclude(kind='');rows=rows.filter(pk=row_id) if row_id else rows.filter(disposition='pending')
    existing,count=Candidates(),0
    for row in rows:
        if disposition=='include':
            check_plan(row,existing)
            if not row_id and not row.bulk_eligible: continue
            if row.plan['blocked']: raise ValidationError(row.plan['blocked'])
        row.disposition,row.review_note=disposition,note.strip();row.save(update_fields=['disposition','review_note']);count+=1
    audit(None,actor,'import_review',{'batch':str(batch.pk),'row':row_id,'disposition':disposition,'count':count,'note':note})
    return count

@transaction.atomic
def commit_import(batch,actor):
    require_manage(actor)
    if not ImportBatch.objects.filter(pk=batch.pk,committed_at__isnull=True).update(committed_at=timezone.now()): raise ValidationError('This batch has already been committed.')
    ImportLock.objects.select_for_update().get(pk=1)
    if ImportBatch.objects.filter(sha256=batch.sha256,committed_at__isnull=False).exclude(pk=batch.pk).exists(): raise ValidationError('This identical input has already been committed.')
    rows=list(batch.rows.all())
    if any(row.disposition=='pending' for row in rows): raise ValidationError('Review every pending transaction before committing.')
    existing,seen_keys,seen_targets=Candidates(),set(),set()
    for row in rows:
        if row.disposition!='include': continue
        check_plan(row,existing)
        if row.plan['blocked']: raise ValidationError(row.plan['blocked'])
        target=row.plan['target']
        key=new_key(row.kind,row.proposed) if not target else new_key(row.kind,{'company':existing.by_id[target].company,
            'reference':existing.by_id[target].reference,'voucher_number':getattr(existing.by_id[target],'voucher_number','')})
        if key in seen_keys or target and target in seen_targets: raise ValidationError('Two included rows refer to the same invoice/retention. Include only one.')
        seen_keys.add(key)
        if target: seen_targets.add(target)
    count=0
    for row in rows:
        if row.disposition!='include': continue
        cls=Receivable if row.kind=='receivable' else Retention
        previous_dates={};before={}
        if row.plan['target']:
            obj=existing.by_id[row.plan['target']]
            previous_dates={field:getattr(obj,field) for field in ['due_date','next_follow_up']}
            before={field:change['before'] for field,change in row.plan['changes'].items()}
            if row.plan['changes']: claim(obj,row.plan['version']);obj.version+=1;obj.updated_at=timezone.now()
        else: obj=cls(kind=row.kind,created_by=actor)
        for field,change in row.plan['changes'].items(): setattr(obj,field,cls._meta.get_field(field).to_python(change['after']))
        if row.plan['resets_balance_verification']: obj.balance_confirmed=False
        if row.plan['resets_due_verification']: obj.due_date_verified=False
        if not row.plan['target'] or row.plan['changes']: obj.full_clean();obj.save()
        row.item=obj;row.save(update_fields=['item'])
        activity=audit(obj,actor,'import_updated' if row.plan['target'] else 'imported',{'batch':str(batch.pk),'sheet':row.sheet,
            'row':row.row_number,'before':before,'after':{field:change['after'] for field,change in row.plan['changes'].items()},
            'plan':row.plan,'issues':row.issues,'review_note':row.review_note})
        track_date_changes(obj,actor,previous_dates,row.review_note,'import_update' if row.plan['target'] else 'import',activity)
        count+=1
    audit(None,actor,'import_committed',{'batch':str(batch.pk),'records':count})
    return count
