"""Reviewed ownership mapping and read-only previews. Never sends email."""
from django.core.exceptions import ValidationError
from django.db import transaction
from webapp.models import StaffAlias
from .models import FollowUpAssignment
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
    return {'person_id': assignment.person_id, 'team_id': str(assignment.team_id) if assignment.team_id else None,
            'review_note': assignment.review_note}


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
        match = alias_for(source) if source else None
        person, team = None, None
        if match and match.user_id and allowed(match.user): person = match.user
        elif match and match.team_id and match.team.active: team = match.team
        elif not source and scope.owner_id: person = scope.owner
        note = ('Mapped from approved workbook name.' if person or team else
                'Source follow-up name needs review: '+source if source else 'Assign an owner or follow-up recipient.')
        assignment = FollowUpAssignment.objects.create(scope=scope, person=person, team=team, updated_by=actor, review_note=note)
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
    assignment.person = form.cleaned_data['person']
    assignment.team = form.cleaned_data['team']
    assignment.review_note = form.cleaned_data['reason']
    assignment.updated_by = actor
    assignment.full_clean()
    assignment.save()
    audit(current, actor, 'followup_assignment_changed', {'before': before, 'after': assignment_values(assignment),
        'owner_id': current.owner_id, 'reason': form.cleaned_data['reason']})
    return assignment


def recipient_preview(scope):
    """Show future routing without queueing, invoking Graph or authorizing delivery."""
    config = configuration()
    assignment = getattr(scope, 'followup_assignment', None)
    issues, address, name = [], '', ''
    owner = scope.owner
    if not owner or not allowed(owner) or not internal_address(owner.email, config):
        issues.append('Assign a project owner with Pending Billing access and a valid internal email.')
    if not assignment:
        issues.append('Choose a follow-up assignee; source names have not been confirmed.')
    elif assignment.person_id:
        person = assignment.person
        name, address = person.get_full_name() or person.username, person.email.strip().lower()
        if not allowed(person): issues.append('The follow-up assignee must have active Pending Billing access.')
    elif assignment.team_id:
        team = assignment.team
        name, address = team.name, team.email.strip().lower()
        if not team.active or not team.email_verified: issues.append('The team needs an active, verified mailbox.')
    else:
        issues.append(assignment.review_note or 'Follow-up assignment needs review.')
    if not address or not internal_address(address, config): issues.append('A valid internal follow-up recipient is required.')
    cc = []
    for value in [owner.email if owner else '', 'vineet@svntech.com', 'amcsupport@svntech.com', *config['required_cc']]:
        value = value.strip().lower()
        if value and value != address and value not in cc:
            cc.append(value)
            if not internal_address(value, config): issues.append('A required CC address is outside the allowed internal domain.')
    return {'name': name, 'to': address, 'cc': cc, 'issues': issues,
            'sender': config['sender'], 'paused': not config['ready'], 'preview_only': True}
