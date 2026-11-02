"""Recover only dates supported by existing audit/source evidence; never infer missing facts."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from django.db import migrations
from django.utils import timezone


def as_date(value):
    if value is None or value in ('', 'None', '-'): return True, None
    if isinstance(value, datetime): return True, value.date()
    if isinstance(value, date): return True, value
    if isinstance(value, str):
        for fmt in ('%Y-%m-%d', '%d-%m-%Y'):
            try: return True, datetime.strptime(value[:10] if fmt=='%Y-%m-%d' else value, fmt).date()
            except ValueError: pass
    return False, None


def recover(apps, schema_editor):
    alias = schema_editor.connection.alias
    WorkItem = apps.get_model('receivables', 'WorkItem')
    Receivable = apps.get_model('receivables', 'Receivable')
    Activity = apps.get_model('receivables', 'Activity')
    DateChange = apps.get_model('receivables', 'DateChange')
    ImportRow = apps.get_model('receivables', 'ImportRow')
    fields = ('due_date','next_follow_up')
    for item in WorkItem.objects.using(alias).all().iterator():
        state = {}
        source = ImportRow.objects.using(alias).filter(item_id=item.pk).first()
        for event in Activity.objects.using(alias).filter(item_id=item.pk).order_by('created_at','pk').iterator():
            details = event.details or {}
            before, after = details.get('before',{}), details.get('after',{})
            if event.action=='imported' and source:
                after = {field:source.proposed.get(field) for field in fields}
            elif event.action=='follow_up' and 'next_date' in details:
                after = {'next_follow_up':details['next_date']}
                if 'previous_next_date' in details: before = {'next_follow_up':details['previous_next_date']}
            for field in fields:
                if field not in after: continue
                valid,new = as_date(after[field])
                if not valid: continue
                old_known = field in state
                old = state.get(field)
                if field in before: old_known,old = as_date(before[field])
                elif event.action in ('created','imported'): old_known,old = True,None
                if not old_known or old!=new:
                    DateChange.objects.using(alias).get_or_create(activity_id=event.pk,field=field,defaults={
                        'item_id':item.pk,'previous_date':old,'previous_date_known':old_known,'new_date':new,
                        'actor_id':event.actor_id,'changed_at':event.created_at,'change_time_known':True,'source':'historical_audit',
                        'reason':details.get('date_change_reason') or details.get('next_action') or 'Recovered from the existing audit event; no reason was recorded.'})
                state[field] = new
        for field in fields:
            current = getattr(item,field)
            if current is not None and (field not in state or state[field]!=current):
                if not DateChange.objects.using(alias).filter(item_id=item.pk,field=field,source='baseline').exists():
                    DateChange.objects.using(alias).create(item_id=item.pk,field=field,previous_date=None,
                        previous_date_known=False,new_date=current,changed_at=timezone.now(),change_time_known=False,source='baseline',
                        reason='Current date captured during upgrade. Its original update time and previous value are not present in the old audit history.')
        # Populate newly introduced informational fields only from preserved source cells.
        # No financial movement is created and the opening balance is unchanged.
        if not source: continue
        raw = {str(cell.get('header','')).strip():cell.get('value') for cell in source.raw.values() if isinstance(cell,dict)}
        mapping = {'Amount Received':'historical_received_amount','Amount received':'historical_received_amount',
                   'Amount Received Date':'historical_received_date','Amount received date':'historical_received_date',
                   'TDS':'tds','Retention':'retention_deduction','Miscellaneous Charges':'miscellaneous_charges',
                   'Remarks for Misc.Charges':'miscellaneous_remarks','LD':'ld'}
        shared, receivable = {}, {}
        typed = Receivable.objects.using(alias).filter(pk=item.pk).first() if item.kind=='receivable' else None
        for header,name in mapping.items():
            if header not in raw or raw[header] is None or str(raw[header]).strip() in ('','-'): continue
            target = item if name.startswith('historical_') else typed
            if target is None or getattr(target,name) not in (None,''): continue
            value = raw[header]
            if name=='historical_received_date':
                valid,value = as_date(value)
                if not valid: continue
            elif name=='miscellaneous_remarks': value=str(value)
            else:
                try:
                    value=Decimal(str(value))
                    if not value.is_finite() or abs(value)>=Decimal('100000000000000000') or value<0 and name!='miscellaneous_charges': continue
                    value=value.quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
                except (InvalidOperation,ValueError): continue
            (shared if name.startswith('historical_') else receivable)[name]=value
        if shared: WorkItem.objects.using(alias).filter(pk=item.pk).update(**shared)
        if receivable: Receivable.objects.using(alias).filter(pk=item.pk).update(**receivable)
        if shared or receivable:
            Activity.objects.using(alias).create(item_id=item.pk,action='historical_fields_initialized',details={
                'source':'schema upgrade from preserved import snapshot','fields':{k:str(v) for k,v in {**shared,**receivable}.items()}})


class Migration(migrations.Migration):
    dependencies = [('receivables','0002_editable_accounting_and_date_history')]
    operations = [migrations.RunPython(recover,migrations.RunPython.noop)]
