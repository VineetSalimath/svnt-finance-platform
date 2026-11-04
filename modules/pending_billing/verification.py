"""One recorded confirmation for an imported opening snapshot; no repeated attestation."""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from .models import Scope
from .access import require
from .services import claim,audit


def verification_issues(scope):
    if scope.supply_verified:return ['Already verified; no repeat confirmation needed.']
    if scope.is_sample or scope.status=='closed':return ['Only active, real scopes can be confirmed.']
    if scope.allocations.exists() or scope.adjustments.exists():return ['Financial history exists; use the individual Finance review.']
    source=scope.source_row
    if not source or source.review_issues:return ['Resolve workbook issues before confirming this opening snapshot.']
    if scope.supply_po is None or scope.opening_supply_billed is None or scope.opening_supply_billed>scope.supply_po:
        return ['Opening amounts are incomplete or inconsistent.']
    return []


@transaction.atomic
def confirm_snapshot(versions,snapshot_date,evidence,actor):
    require(actor,'admin')
    if not evidence.strip():raise ValidationError('Record who verified the source workbook.')
    if snapshot_date>timezone.localdate():raise ValidationError('Snapshot date cannot be in the future.')
    if not versions:raise ValidationError('Select at least one record.')
    count=0
    for pk,version in versions.items():
        current=Scope.objects.get(pk=pk)
        issues=verification_issues(current)
        if issues:raise ValidationError(f'{current.project_no}: '+'; '.join(issues))
        current=claim(current,int(version),actor)
        current.supply_verified=True;current.opening_as_of=snapshot_date
        current.save(update_fields=['supply_verified','opening_as_of'])
        audit(current,actor,'opening_snapshot_confirmed',{'snapshot_date':str(snapshot_date),'evidence':evidence,
            'source_batch':str(current.source_row.batch_id),'supply_po':str(current.supply_po),
            'opening_supply_billed':str(current.opening_supply_billed)})
        count+=1
    return count
