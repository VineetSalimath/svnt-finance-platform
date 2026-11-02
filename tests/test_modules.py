"""Platform navigation, module authorization and backward-compatible URLs."""
import io
import secrets
from uuid import uuid4
from unittest.mock import patch
from django.test import TestCase, Client
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission, Group
from django.core.management import call_command
from django.core.management.base import CommandError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from webapp.models import Run


class ModuleTests(TestCase):
    def setUp(self):
        self.password=secrets.token_urlsafe(24)
        self.user=get_user_model().objects.create_user('synthetic-module-reviewer',password=self.password)
        self.permission=Permission.objects.get(content_type__app_label='webapp',codename='access_reconciliation')
        self.client.force_login(self.user)

    def grant(self):
        self.user.user_permissions.add(self.permission)

    def run_record(self, user=None):
        return Run.objects.create(user=user or self.user,status='completed',bank_name='Synthetic bank.xlsx',
                                  ar_name='Synthetic receivables.xlsx',bank_hash='a'*64,ar_hash='b'*64,config_hash='c'*64)

    def test_sign_in_lands_on_module_chooser_without_upload_fields(self):
        self.grant();self.client.logout()
        response=self.client.post('/login/',{'username':self.user.username,'password':self.password})
        assert response.status_code==302 and response.url=='/'
        home=self.client.get('/')
        assert b'Your finance workspace' in home.content
        assert b'/reconciliation/' in home.content
        assert b'id_bank_file' not in home.content
        assert 'no-store' in home['Cache-Control']
        module=self.client.get('/reconciliation/')
        assert module.status_code==200 and b'id_bank_file' in module.content
        assert b'Finance home' in module.content

    def test_new_user_has_no_module_and_direct_paths_are_denied(self):
        run=self.run_record()
        home=self.client.get('/')
        assert home.status_code==200 and b'No modules assigned yet' in home.content
        assert b'View run' not in home.content
        for path in ['/reconciliation/',f'/reconciliation/runs/{run.id}/',
                     f'/reconciliation/runs/{run.id}/download/',f'/runs/{run.id}/',f'/runs/{run.id}/download/']:
            response=self.client.get(path)
            assert response.status_code==403 and b'Access needed' in response.content
        for path in ['/','/reconciliation/']:
            assert self.client.post(path,{}).status_code==403
        assert Run.objects.count()==1

    def test_anonymous_is_redirected_on_platform_module_and_legacy_paths(self):
        client=Client()
        for path in ['/','/reconciliation/',f'/runs/{uuid4()}/',f'/reconciliation/runs/{uuid4()}/download/']:
            response=client.get(path)
            assert response.status_code==302 and response.url.startswith('/login/')

    def test_activity_is_owned_and_permission_scoped_and_old_links_work(self):
        self.grant();mine=self.run_record()
        other=get_user_model().objects.create_user('synthetic-other-module')
        theirs=self.run_record(other)
        home=self.client.get('/')
        assert str(mine.id).encode() in home.content and str(theirs.id).encode() not in home.content
        for path in [f'/runs/{mine.id}/',reverse('reconciliation:detail',args=[mine.id])]:
            response=self.client.get(path+'?view=all&q=test')
            assert response.status_code==200 and b'download has expired' in response.content
        for prefix in ['/runs/','/reconciliation/runs/']:
            assert self.client.get(f'{prefix}{theirs.id}/').status_code==404
        self.user.user_permissions.remove(self.permission)
        assert self.client.get(f'/runs/{mine.id}/').status_code==403
        assert str(mine.id).encode() not in self.client.get('/').content

    def test_stale_root_upload_form_uses_guarded_module_pipeline(self):
        self.grant()
        response=self.client.post('/',{'bank_file':SimpleUploadedFile('synthetic.xlsx',b'bad'),
                                      'receivables_file':SimpleUploadedFile('synthetic-ar.xlsx',b'bad')})
        assert response.status_code==302 and response.url.startswith('/reconciliation/runs/')
        assert Run.objects.get().status=='failed'

    def test_explicit_access_command_grants_and_revokes(self):
        call_command('set_module_access',user=self.user.username,module='reconciliation',grant=True,stdout=io.StringIO())
        assert self.client.get('/reconciliation/').status_code==200
        call_command('set_module_access',user=self.user.username,module='reconciliation',revoke=True,stdout=io.StringIO())
        assert self.client.get('/reconciliation/').status_code==403
        group=Group.objects.create(name='Synthetic reviewers');group.permissions.add(self.permission);self.user.groups.add(group)
        with self.assertRaises(CommandError):
            call_command('set_module_access',user=self.user.username,module='reconciliation',revoke=True)

    def test_existing_superuser_access_needs_no_new_grants(self):
        self.user.is_superuser=True;self.user.save()
        assert self.client.get('/reconciliation/').status_code==200
        assert not self.user.user_permissions.exists()

    def test_create_reviewer_grants_only_reconciliation_permission(self):
        password=secrets.token_urlsafe(24)
        with patch('builtins.input',return_value='synthetic-command-reviewer'), patch(
                'webapp.management.commands.create_reviewer.getpass',side_effect=[password,password]):
            call_command('create_reviewer',stdout=io.StringIO())
        user=get_user_model().objects.get(username='synthetic-command-reviewer')
        assert user.has_perm('webapp.access_reconciliation') and not user.is_superuser and not user.is_staff
        assert user.user_permissions.count()==1

    def test_local_file_command_does_not_bypass_module_permission(self):
        with self.assertRaisesMessage(CommandError,'needs Bank reconciliation access'):
            call_command('reconcile_files',user=self.user.username,bank='missing.xlsx',receivables='missing.xlsx')

    def test_home_does_not_depend_on_reconciliation_configuration(self):
        self.grant()
        with patch('modules.bank_reconciliation.views.load_config',side_effect=ValueError('bad rules')):
            assert self.client.get('/').status_code==200
            assert self.client.get('/reconciliation/').status_code==503
