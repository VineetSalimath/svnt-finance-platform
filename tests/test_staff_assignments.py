import os
import json
import tempfile
from pathlib import Path
from django.conf import settings
from unittest.mock import patch, Mock
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import transaction, IntegrityError
from django.test import TestCase
from django.utils import timezone
from django.core.management import call_command, CommandError
from webapp.models import StaffAlias, InternalTeam
from modules.pending_billing.models import Scope, FollowUpAssignment, FollowUpRecipient, Audit, Notification, ReminderPolicy
from modules.pending_billing.assignments import initialize_assignment, recipient_preview, save_assignment, resolve_source_assignees
from modules.pending_billing.assignment_forms import AssignmentForm
from modules.pending_billing.access import visible_scopes
from modules.pending_billing import mail


class StaffAssignmentTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser('administrator', 'admin@svntech.com', 'test-only')
        self.owner = get_user_model().objects.create_user('owner', email='owner@svntech.com')
        self.worker = get_user_model().objects.create_user('worker', email='worker@svntech.com')
        perms = Permission.objects.filter(content_type__app_label='pending_billing', codename__in=['access_pending','followup_pending'])
        for u in [self.owner, self.worker]: u.user_permissions.add(*perms)
        self.scope = Scope.objects.create(project_no='SYNTHETIC-1', source_salesperson='Known Owner',
            source_followup_person='Purchase colleague', created_by=self.admin, status='open', next_follow_up=timezone.localdate())
        self.team = InternalTeam.objects.create(name='Purchase', email='purchase@svntech.com', email_verified=True)
        StaffAlias.objects.create(normalized_name='known owner', source_name='Known Owner', user=self.owner)
        StaffAlias.objects.create(normalized_name='purchase colleague', source_name='Purchase colleague', team=self.team)
        self.env = patch.dict(os.environ, {'SVNT_PENDING_MAIL_SENDER':'billing@svntech.com', 'SVNT_PENDING_MAIL_INTERNAL_DOMAINS':'svntech.com'})
        self.env.start(); self.addCleanup(self.env.stop)

    def test_mappings_keep_project_owner_separate_and_are_idempotent(self):
        self.assertTrue(initialize_assignment(self.scope, self.admin))
        self.scope.refresh_from_db()
        self.assertEqual(self.scope.owner, self.owner)
        self.assertEqual(self.scope.salesperson, self.owner)
        self.assertEqual(self.scope.followup_assignment.recipients.get().team, self.team)
        version, audits = self.scope.version, Audit.objects.count()
        self.assertFalse(initialize_assignment(self.scope, self.admin))
        self.scope.refresh_from_db()
        self.assertEqual((self.scope.version, Audit.objects.count()), (version, audits))

    def test_preview_uses_assignee_and_all_required_cc_without_sending(self):
        initialize_assignment(self.scope, self.admin)
        with patch('svnt.outlook_mail.requests.post') as network:
            route = recipient_preview(self.scope)
        self.assertEqual(route['to'], ['purchase@svntech.com'])
        self.assertEqual(set(route['cc']), {'owner@svntech.com','vineet@svntech.com','amcsupport@svntech.com'})
        self.assertFalse(route['issues'])
        self.assertTrue(route['preview_only'])
        network.assert_not_called()

    def test_blank_followup_defaults_to_owner_but_unknown_name_does_not(self):
        self.scope.source_followup_person = ''
        initialize_assignment(self.scope, self.admin)
        self.assertEqual(self.scope.followup_assignment.recipients.get().person_id, self.owner.pk)
        self.assertNotIn(self.owner.email, recipient_preview(self.scope)['cc'])
        other = Scope.objects.create(project_no='SYNTHETIC-2', owner=self.owner, source_followup_person='Unresolved', created_by=self.admin)
        initialize_assignment(other, self.admin)
        self.assertFalse(other.followup_assignment.recipients.exists())
        self.assertTrue(recipient_preview(other)['issues'])

    def test_assignment_updates_are_audited_and_do_not_change_owner(self):
        initialize_assignment(self.scope, self.admin)
        form = AssignmentForm({'version':self.scope.version,'people':[self.worker.pk],'reason':'Next action changed'})
        self.assertTrue(form.is_valid(),form.errors)
        save_assignment(self.scope,form,self.admin)
        self.scope.refresh_from_db()
        self.assertEqual(self.scope.owner_id,self.owner.pk)
        self.assertEqual(self.scope.followup_assignment.recipients.get().person_id,self.worker.pk)
        self.assertTrue(Audit.objects.filter(action='followup_assignment_changed').exists())
        with self.assertRaises(ValidationError): save_assignment(self.scope,form,self.admin)
        initialize_assignment(self.scope,self.admin)
        self.scope.refresh_from_db()
        self.assertEqual(self.scope.followup_assignment.recipients.get().person_id,self.worker.pk)

    def test_all_named_people_are_assigned_and_receive_one_copy(self):
        StaffAlias.objects.create(normalized_name='known worker',source_name='Known Worker',user=self.worker)
        for separator in [' & ', ' and ', ', ', '; ', ' + ']:
            people,teams,unresolved=resolve_source_assignees('Known Owner'+separator+'Known Worker'+separator+'Known Owner')
            self.assertEqual({p.pk for p in people},{self.owner.pk,self.worker.pk})
            self.assertFalse(teams or unresolved)
        self.scope.source_followup_person='Known Owner & Known Worker'
        initialize_assignment(self.scope,self.admin)
        self.assertEqual(self.scope.followup_assignment.recipients.count(),2)
        route=recipient_preview(self.scope)
        self.assertEqual(set(route['to']),{self.owner.email,self.worker.email})
        self.assertEqual(set(route['cc']),{'vineet@svntech.com','amcsupport@svntech.com'})
        self.assertFalse(route['issues'])
        self.assertTrue(visible_scopes(self.worker).filter(pk=self.scope.pk).exists())

    def test_unknown_person_does_not_silently_reduce_multi_person_assignment(self):
        people,teams,unresolved=resolve_source_assignees('Known Owner & Unknown Person')
        self.assertEqual(unresolved,['Unknown Person'])
        self.assertFalse(people or teams)
        self.scope.source_followup_person='Known Owner & Unknown Person'
        initialize_assignment(self.scope,self.admin)
        self.assertFalse(self.scope.followup_assignment.recipients.exists())
        self.assertTrue(recipient_preview(self.scope)['issues'])

    def test_database_rejects_duplicate_and_mixed_recipient_rows(self):
        initialize_assignment(self.scope,self.admin)
        assignment=self.scope.followup_assignment
        with self.assertRaises(IntegrityError), transaction.atomic():
            FollowUpRecipient.objects.create(assignment=assignment,team=self.team)
        with self.assertRaises(IntegrityError), transaction.atomic():
            FollowUpRecipient.objects.create(assignment=assignment,person=self.owner,team=self.team)
        with self.assertRaises(IntegrityError), transaction.atomic():
            FollowUpRecipient.objects.create(assignment=assignment)

    def test_multi_person_reassignment_revokes_removed_person_access(self):
        initialize_assignment(self.scope,self.admin)
        form=AssignmentForm({'version':self.scope.version,'people':[self.owner.pk,self.worker.pk],'reason':'Joint follow-up'})
        self.assertTrue(form.is_valid(),form.errors)
        save_assignment(self.scope,form,self.admin)
        self.scope.refresh_from_db()
        self.assertEqual(self.scope.followup_assignment.recipients.count(),2)
        self.assertTrue(visible_scopes(self.worker).filter(pk=self.scope.pk).exists())
        form=AssignmentForm({'version':self.scope.version,'people':[self.owner.pk],'reason':'Owner now following up'})
        self.assertTrue(form.is_valid(),form.errors)
        save_assignment(self.scope,form,self.admin)
        self.assertFalse(visible_scopes(self.worker).filter(pk=self.scope.pk).exists())

    def test_assignment_visibility_is_limited_to_current_person_or_team_member(self):
        initialize_assignment(self.scope,self.admin)
        self.assertFalse(visible_scopes(self.worker).filter(pk=self.scope.pk).exists())
        self.team.members.add(self.worker)
        self.assertTrue(visible_scopes(self.worker).filter(pk=self.scope.pk).exists())
        self.team.members.remove(self.worker)
        self.assertFalse(visible_scopes(self.worker).filter(pk=self.scope.pk).exists())

    def test_people_and_teams_can_be_combined_but_unverified_mailbox_is_flagged(self):
        form=AssignmentForm({'version':1,'people':[self.worker.pk],'teams':[str(self.team.pk)],'reason':'Invalid'})
        self.assertTrue(form.is_valid(),form.errors)
        initialize_assignment(self.scope,self.admin)
        self.team.email_verified=False; self.team.save()
        self.scope.refresh_from_db()
        self.assertTrue(recipient_preview(self.scope)['issues'])

    def test_legacy_delivery_cannot_email_owner_after_assignment_added(self):
        policy=ReminderPolicy.objects.create(enabled=True,email_enabled=True)
        self.scope.owner=self.owner; self.scope.save()
        notice=Notification.objects.create(scope=self.scope,recipient=self.owner,scheduled_date=timezone.localdate(),kind='reminder')
        initialize_assignment(self.scope,self.admin)
        self.assertEqual(mail.current_scopes([notice],self.owner,policy,timezone.localdate(),'reminder'),[])

    def test_assignment_ui_is_manage_only(self):
        initialize_assignment(self.scope,self.admin)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(f'/pending-billing/scopes/{self.scope.pk}/assign/').status_code,403)
        self.assertEqual(self.client.get('/pending-billing/staff/').status_code,403)
        self.client.force_login(self.admin)
        response=self.client.get(f'/pending-billing/scopes/{self.scope.pk}/')
        self.assertContains(response,'Follow-up assigned to:')
        self.assertContains(response,'purchase@svntech.com')

    def test_staff_import_creates_unusable_password_and_no_login_identity(self):
        from webapp.models import StaffContact, EntraIdentity
        data={'staff':[{'name':'Synthetic Contact','email':'synthetic.contact@svntech.com',
            'directory_object_id':'11111111-2222-3333-4444-555555555555','aliases':['Synthetic Source'],
            'evidence':{'source':'synthetic directory fixture'}}],'teams':[]}
        with tempfile.TemporaryDirectory(dir=settings.DATA_DIR) as folder:
            path=Path(folder)/'manifest.json'; path.write_text(json.dumps(data))
            with patch('webapp.management.commands.import_staff_contacts.mail_paused',return_value=True):
                call_command('import_staff_contacts',manifest=str(path),actor=self.admin.username)
                call_command('import_staff_contacts',manifest=str(path),actor=self.admin.username)
        user=get_user_model().objects.get(email='synthetic.contact@svntech.com')
        self.assertFalse(user.has_usable_password())
        self.assertFalse(user.is_staff or user.is_superuser)
        self.assertFalse(EntraIdentity.objects.filter(user=user).exists())
        self.assertTrue(user.has_perm('pending_billing.access_pending'))
        self.assertFalse(user.has_perm('pending_billing.manage_pending'))
        self.assertEqual(StaffContact.objects.filter(user=user).count(),1)

    def test_conflicting_alias_rolls_back_contact_import(self):
        data={'staff':[{'name':'Synthetic Contact','email':'synthetic.contact@svntech.com',
            'directory_object_id':'11111111-2222-3333-4444-555555555555','aliases':['Known Owner'],'evidence':{}}],'teams':[]}
        with tempfile.TemporaryDirectory(dir=settings.DATA_DIR) as folder:
            path=Path(folder)/'manifest.json'; path.write_text(json.dumps(data))
            with patch('webapp.management.commands.import_staff_contacts.mail_paused',return_value=True):
                with self.assertRaises(CommandError):
                    call_command('import_staff_contacts',manifest=str(path),actor=self.admin.username)
        self.assertFalse(get_user_model().objects.filter(email='synthetic.contact@svntech.com').exists())
