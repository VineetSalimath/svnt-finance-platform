"""Reviewed ownership mapping and read-only previews. Never sends email."""
import re
from django.core.exceptions import ValidationError
from django.db import transaction
from webapp.models import StaffAlias
from .models import FollowUpAssignment, FollowUpRecipient
from .access import allowed
from .services import claim, audit
from .outlook import configuration, internal_address


def normalize_name(value):
    return ' '.join(value.split()).casefold()


def alias_for(value):
    return StaffAlias.objects.select_related('user', 'team').filter(normalized_name=normalize_name(value)).first()


def staff_label(user):
    return f'{user.get_full_name() or user.username} — {user.email or "Email missing"}'


def assignment_values(assignment):
    recipients = list(assignment.recipients.all())
    return {'person_ids': sorted(r.person_id for r in recipients if r.person_id),
            'team_ids': sorted(str(r.team_id) for r in recipients if r.team_id),
            'review_note': assignment.review_note}


def resolve_source_assignees(source):
    """Resolve every name, or hold the entire set; never drop an unknown person."""
    source = source.strip()
    if not source: return [], [], []
    parts = [source] if alias_for(source) else re.split(r'\s*(?:&|;|,|\+|\band\b)\s*', source, flags=re.I)
    people, teams, unresolved = {}, {}, []
    for part in parts:
        match = alias_for(part)
        if match and match.user_id and allowed(match.user): people[match.user_id] = match.user
        elif match and match.team_id and match.team.active: teams[match.team_id] = match.team
        else: unresolved.append(part or '(empty name)')
    if unresolved: return [], [], unresolved
    return list(people.values()), list(teams.values()), []


def replace_recipients(assignment, people, teams):
    assignment.recipients.all().delete()
    FollowUpRecipient.objects.bulk_create(
        [FollowUpRecipient(assignment=assignment, person=user) for user in people] +
        [FollowUpRecipient(assignment=assignment, team=team) for team in teams])
    # Do not retain a prefetched old recipient list after editing.
    getattr(assignment, '_prefetched_objects_cache', {}).pop('recipients', None)


@transaction.atomic
def initialize_assignment(scope, actor):
    """Use only approved aliases. Existing assignments and ownership are preserved."""
    owner_alias = alias_for(scope.source_salesperson)
    previous = {'owner_id': scope.owner_id, 'salesperson_id': scope.salesperson_id}
    if owner_alias and owner_alias.user_id and allowed(owner_alias.user):
        if not scope.owner_id: scope.owner = owner_alias.user
        if not scope.salesperson_id: scope.salesperson = owner_alias.user
    after = {'owner_id': scope.owner_id, 'salesperson_id': scope.salesperson_id}
    changed = before_changed = previous != after
    if not FollowUpAssignment.objects.filter(scope=scope).exists():
        source = scope.source_followup_person.strip()
        people, teams, unresolved = resolve_source_assignees(source)
        if not source and scope.owner_id: people = [scope.owner]
        note = ('Mapped from approved workbook names.' if people or teams else
                'Source follow-up name needs review: '+source if source else 'Assign an owner or follow-up recipient.')
        assignment = FollowUpAssignment.objects.create(scope=scope, updated_by=actor, review_note=note)
        replace_recipients(assignment, people, teams)
        audit(scope, actor, 'followup_assignment_initialized', {'source_name': source, **assignment_values(assignment)})
        changed = True
    if changed:
        scope.version += 1
        from django.utils import timezone
        scope.updated_at = timezone.now()
        scope.save(update_fields=['owner', 'salesperson', 'version', 'updated_at'])
    if before_changed:
        audit(scope, actor, 'source_owner_mapped', {'source_name': scope.source_salesperson, 'before': previous, 'after': after})
    return changed


@transaction.atomic
def save_assignment(scope, form, actor):
    current = claim(scope, form.cleaned_data['version'], actor)
    if current.status == 'closed':
        raise ValidationError('Reopen the scope before changing its follow-up assignment.')
    assignment, created = FollowUpAssignment.objects.get_or_create(scope=current, defaults={'updated_by': actor})
    before = {} if created else assignment_values(assignment)
    assignment.review_note = form.cleaned_data['reason']
    assignment.updated_by = actor
    assignment.full_clean()
    assignment.save()
    replace_recipients(assignment, form.cleaned_data['people'], form.cleaned_data['teams'])
    audit(current, actor, 'followup_assignment_changed', {'before': before, 'after': assignment_values(assignment),
        'owner_id': current.owner_id, 'reason': form.cleaned_data['reason']})
    return assignment


def recipient_preview(scope):
    """Show future routing without queueing, invoking Graph or authorizing delivery."""
    config = configuration()
    assignment = getattr(scope, 'followup_assignment', None)
    issues, addresses, names = [], [], []
    owner = scope.owner
    if not owner or not allowed(owner) or not internal_address(owner.email, config):
        issues.append('Assign a project owner with Pending Billing access and a valid internal email.')
    if not assignment:
        issues.append('Choose a follow-up assignee; source names have not been confirmed.')
    else:
        recipients = list(assignment.recipients.all())
        if not recipients: issues.append(assignment.review_note or 'Follow-up assignment needs review.')
        for recipient in recipients:
            if recipient.person_id:
                person = recipient.person
                name, address = person.get_full_name() or person.username, person.email.strip().lower()
                if not allowed(person): issues.append(name+': active Pending Billing access is required.')
            else:
                team = recipient.team
                name, address = team.name, team.email.strip().lower()
                if not team.active or not team.email_verified: issues.append(name+': an active, verified team mailbox is required.')
            names.append(name)
            if not address or not internal_address(address, config): issues.append(name+': a valid internal email is required.')
            if address and address not in addresses: addresses.append(address)
    if not addresses: issues.append('A valid internal follow-up recipient is required.')
    cc = []
    for value in [owner.email if owner else '', 'vineet@svntech.com', 'amcsupport@svntech.com', *config['required_cc']]:
        value = value.strip().lower()
        if value and value not in addresses and value not in cc:
            cc.append(value)
            if not internal_address(value, config): issues.append('A required CC address is outside the allowed internal domain.')
    return {'name': ', '.join(names), 'to': addresses, 'cc': cc, 'issues': issues,
            'sender': config['sender'], 'paused': not config['ready'], 'preview_only': True}
