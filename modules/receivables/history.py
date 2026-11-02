from datetime import timedelta
from django.utils import timezone


def followup_summary(item):
    """Customer contact frequency and administrative rescheduling stay separate."""
    contacts = list(item.followups.select_related('actor').order_by('contacted_at','pk'))
    cutoff = timezone.now()-timedelta(days=30)
    count = len(contacts)
    gap = ((contacts[-1].contacted_at-contacts[0].contacted_at).total_seconds()/86400/(count-1)) if count>1 else None
    entries = []
    for index,contact in enumerate(contacts):
        entries.append({'contact':contact,'gap_days':(contact.contacted_at-contacts[index-1].contacted_at).total_seconds()/86400 if index else None})
    date_changes = item.date_changes.exclude(source='baseline')
    return {
        'count':count,'last_contact':contacts[-1].contacted_at if count else None,
        'contacts_30_days':sum(contact.contacted_at>=cutoff for contact in contacts),
        'average_gap_days':gap,
        'days_since_last':(timezone.localdate()-timezone.localtime(contacts[-1].contacted_at).date()).days if count else None,
        'followup_date_changes':date_changes.filter(field='next_follow_up').count(),
        'due_date_changes':date_changes.filter(field='due_date').count(),
        'date_changes_30_days':date_changes.filter(changed_at__gte=cutoff).count(),
        'last_date_change':date_changes.first(),
        'entries':list(reversed(entries)),
    }
