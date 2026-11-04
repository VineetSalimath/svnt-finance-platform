"""Conservative invoice matching and versioned, history-aware update plans."""
from collections import defaultdict
from uuid import UUID
from django.utils import timezone
from .models import Receivable, Retention

IDENTITY = {'company','reference','customer','invoice_date','po_number','voucher_number'}
FINANCIAL = {'opening_balance','balance_as_of','basic_value','gst','original_invoice_amount','original_retention_amount','tds','retention_deduction','miscellaneous_charges','ld'}
WORKFLOW = {'next_follow_up','remarks'}
def normalize(value): return ' '.join(str(value or '').split()).casefold()
def display(value): return '' if value is None else str(value)

class Candidates:
    def __init__(self):
        self.by_id, self.by_key, self.by_reference = {}, defaultdict(list), defaultdict(list)
        for cls in [Receivable,Retention]:
            qs=cls.objects.prefetch_related('movements','source_rows__batch')
            if cls is Receivable: qs=qs.select_related('pending_billing_link')
            for item in qs:
                self.by_id[str(item.pk)]=item
                self.by_key[(item.kind,normalize(item.company),normalize(item.reference))].append(item)
                self.by_reference[(item.kind,normalize(item.reference))].append(item)

def new_key(kind, proposed):
    return (kind,normalize(proposed.get('company')),normalize(proposed.get('reference')),
            normalize(proposed.get('voucher_number')) if kind=='retention' else '')

def make_plan(kind, proposed, existing, snapshot_date=None):
    target, blocked = None, []
    record_id=proposed.get('_record_id')
    if record_id:
        try: target=existing.by_id.get(str(UUID(record_id)))
        except (ValueError,TypeError,AttributeError): blocked.append('Invalid Record ID.')
        if not target or target.kind!=kind:
            target=None; blocked.append('Record ID does not identify an existing record of this type. It will not create a new record.')
    else:
        key=new_key(kind,proposed)
        if not key[1] or not key[2]: blocked.append('Supply Record ID, or complete company and invoice/reference fields.')
        else:
            matches=existing.by_key.get(key[:3],[])
            if kind=='retention' and key[3]:
                matches=[item for item in matches if normalize(item.voucher_number)==key[3]]
                if not matches and any(not item.voucher_number for item in existing.by_key.get(key[:3],[])):
                    blocked.append('A retention with no voucher exists for this invoice. Use its Record ID to add the voucher after review.')
            if len(matches)==1: target=matches[0]
            elif len(matches)>1: blocked.append('Multiple existing records match. Use the exact Record ID after reviewing duplicates.')
            if not target and any(not item.company for item in existing.by_reference.get((kind,key[2]),[])):
                blocked.append('An existing reference has no company. Resolve its identity before creating another record.')
    fields={k:v for k,v in proposed.items() if not k.startswith('_')}
    if snapshot_date and 'opening_balance' in fields: fields.setdefault('balance_as_of',str(snapshot_date))
    changes,preserved={},[]
    if target:
        if proposed.get('_version'):
            try:
                if int(proposed['_version'])!=target.version: blocked.append('Record Version is stale; export or review the current record.')
            except (ValueError,TypeError): blocked.append('Invalid Record Version.')
        previous=target.source_row
        for name,value in fields.items():
            converted=type(target)._meta.get_field(name).to_python(value)
            current=getattr(target,name)
            if current==converted or name in IDENTITY and normalize(current)==normalize(converted): continue
            if name in IDENTITY and current and normalize(current)!=normalize(converted):
                blocked.append('Existing '+name.replace('_',' ')+' differs. Correct identity on the record before importing; no duplicate will be created.');continue
            if name in WORKFLOW and current and (not previous or name not in previous.proposed or current!=type(target)._meta.get_field(name).to_python(previous.proposed[name])):
                preserved.append(name);continue
            changes[name]={'before':display(current),'after':display(converted)}
        if target.movements.all() and {'opening_balance','balance_as_of'}.intersection(changes):
            blocked.append('Payment or adjustment history exists. Keep the opening snapshot and reconcile the reported balance using an audited adjustment.')
        if target.kind=='receivable' and getattr(target,'pending_billing_link',None) and (IDENTITY|{'basic_value'}).intersection(changes):
            blocked.append('This invoice is linked to Pending Billing. Review its saved invoice snapshot and allocations before changing linked values.')
        if target.status=='closed' and FINANCIAL.intersection(changes): blocked.append('Reopen and review the closed record before changing financial values.')
        incoming_as_of=fields.get('balance_as_of')
        if incoming_as_of and target.balance_as_of and str(incoming_as_of)<str(target.balance_as_of): blocked.append('The incoming balance snapshot predates the current snapshot.')
        if 'opening_balance' in changes and target.balance_as_of and not incoming_as_of:
            blocked.append('Supply Snapshot as of, or a batch snapshot date, when replacing a dated opening balance.')
    else:
        for name in ['company','customer','reference','opening_balance']:
            if fields.get(name) is None or fields.get(name)=='': blocked.append('New records require '+name.replace('_',' ')+'.')
        if kind=='retention' and not fields.get('voucher_number'): blocked.append('New retention records require a voucher number; use Record ID for an existing retention.')
        if proposed.get('_version'): blocked.append('Record Version is only valid for an existing matched record.')
        changes={k:{'before':'','after':display(v)} for k,v in fields.items()}
    if fields.get('balance_as_of') and str(fields['balance_as_of'])>str(timezone.localdate()): blocked.append('Balance snapshot date cannot be in the future.')
    return {'action':('update' if changes else 'unchanged') if target else 'create','target':str(target.pk) if target else None,
        'version':target.version if target else None,'changes':changes,'preserved':preserved,'blocked':list(dict.fromkeys(blocked)),
        'resets_balance_verification':bool(target and FINANCIAL.intersection(changes)), 'resets_due_verification':bool(target and 'due_date' in changes)}
