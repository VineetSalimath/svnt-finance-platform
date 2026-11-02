import json
import secrets
from datetime import timedelta
from pathlib import Path
from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.conf import settings
from django.utils import timezone

from scripts.generate_synthetic import create_inputs
from webapp.models import Run, TransactionSeen
from webapp.storage import run_dir, cleanup
from reconciliation.config import load_config


class WebTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user('synthetic-owner', password=secrets.token_urlsafe(24))
        cls.other = get_user_model().objects.create_user('synthetic-other', password=secrets.token_urlsafe(24))
        permission = Permission.objects.get(content_type__app_label='webapp', codename='access_reconciliation')
        cls.owner.user_permissions.add(permission)
        cls.other.user_permissions.add(permission)

    def setUp(self):
        self.fixture_folder=Path(settings.DATA_DIR)/'synthetic-fixtures'
        self.bank,self.ar=create_inputs(self.fixture_folder)
        self.client.force_login(self.owner)

    def upload(self, rerun=False, corrupt=False):
        return self.client.post('/reconciliation/', {'bank_file':SimpleUploadedFile('bank.xlsx', b'bad' if corrupt else self.bank.read_bytes()),
            'receivables_file':SimpleUploadedFile('receivables.xlsx',self.ar.read_bytes()),'allow_rerun':rerun})

    def test_authentication_csrf_and_owner_isolation(self):
        anon=Client(enforce_csrf_checks=True)
        assert anon.get('/').status_code==302
        assert anon.post('/login/',{'username':'someone','password':'wrong'}).status_code==403
        response=self.upload();assert response.status_code==302
        run=Run.objects.get(user=self.owner)
        assert run.status=='completed'
        assert anon.get(f'/runs/{run.id}/download/').status_code==302
        self.client.force_login(self.other)
        assert self.client.get(f'/runs/{run.id}/').status_code==404
        assert self.client.get(f'/runs/{run.id}/download/').status_code==404

    def test_upload_summary_download_and_source_cleanup(self):
        response=self.upload()
        run=Run.objects.get(user=self.owner)
        assert run.status=='completed'
        assert not run_dir(settings.INPUT_DIR,run.id).exists()
        result=self.client.get(response.url)
        assert result.status_code==200
        assert b'Your receipt review' in result.content
        downloaded=self.client.get(f'/runs/{run.id}/download/')
        assert downloaded.status_code==200
        try:
            assert 'no-store' in downloaded['Cache-Control'] and 'private' in downloaded['Cache-Control']
            body=b''.join(downloaded.streaming_content)
        finally:
            if not downloaded.closed:
                downloaded.close()
        assert body.startswith(b'PK')
        assert TransactionSeen.objects.filter(run=run).exists()
        # Audit fields do not store the financial payload or raw narration.
        assert not hasattr(run,'summary')

    def test_duplicate_upload_and_explicit_rerun(self):
        self.upload()
        assert self.upload().status_code==200
        assert Run.objects.count()==1
        self.upload(rerun=True)
        assert Run.objects.count()==2
        run=Run.objects.first()
        result=json.loads((run_dir(settings.OUTPUT_DIR,run.id)/'result.json').read_text())
        assert result['summary']['clear_count']==0
        assert any('previous completed run' in x['reason'] for x in result['outcomes'])

    def test_failure_cleanup_and_audit(self):
        response=self.upload(corrupt=True)
        assert response.status_code==302
        run=Run.objects.get()
        assert run.status=='failed' and run.failure_code=='invalid_input'
        assert not run_dir(settings.INPUT_DIR,run.id).exists()
        assert not run_dir(settings.OUTPUT_DIR,run.id).exists()

    def test_report_expiry(self):
        self.upload();run=Run.objects.get()
        run.completed=timezone.now()-timedelta(hours=25);run.save()
        assert self.client.get(f'/runs/{run.id}/download/').status_code==404
        assert not run_dir(settings.OUTPUT_DIR,run.id).exists()
        assert Run.objects.filter(id=run.id).exists()

    def test_login_throttling(self):
        self.client.logout()
        for _ in range(5):
            assert self.client.post('/login/',{'username':'synthetic-owner','password':'wrong'}).status_code==200
        assert self.client.post('/login/',{'username':'synthetic-owner','password':'wrong'}).status_code==429

    def test_explicit_retention_and_cleanup(self):
        with override_settings(SOURCE_RETENTION_HOURS=1):
            self.upload();run=Run.objects.get()
            assert run_dir(settings.INPUT_DIR,run.id).exists()
            run.completed=timezone.now()-timedelta(hours=2);run.save()
            cleanup()
            assert not run_dir(settings.INPUT_DIR,run.id).exists()

    def test_account_selection_is_required_for_headerless_files_and_scopes_history(self):
        cfg = load_config()
        cfg['bank_accounts'] = {
            '1111': {'label':'Synthetic primary','bank_profile':cfg['bank_profile'], 'invoice_entities':['SVINFO','SVBLR']},
            '2222': {'label':'Synthetic network','bank_profile':'synthetic-network', 'invoice_entities':['SVNT']}}
        profile = self.fixture_folder/'account-config.json'
        profile.write_text(json.dumps(cfg))
        with override_settings(RECON_CONFIG=profile):
            self.upload()
            assert Run.objects.first().status == 'failed'
            response = self.client.post('/reconciliation/', {
                'bank_file':SimpleUploadedFile('bank.xlsx',self.bank.read_bytes()),
                'receivables_file':SimpleUploadedFile('receivables.xlsx',self.ar.read_bytes()),
                'bank_account':'1111'})
            run = Run.objects.first()
            assert run.status == 'completed'
            result = self.client.get(response.url)
            assert b'Synthetic primary' in result.content
            assert b'Matched + Check match' in result.content
            assert b'Show full calculation' in result.content
            payload = json.loads((run_dir(settings.OUTPUT_DIR,run.id)/'result.json').read_text())
            assert payload['summary']['bank_profile'] == cfg['bank_profile']
            assert payload['summary']['amount_fit_count'] + payload['summary']['no_amount_fit_count'] == payload['summary']['unique_credit_count']

    def test_review_filters_search_and_rerun_summary_parity(self):
        response=self.upload()
        first=Run.objects.first()
        original=json.loads((run_dir(settings.OUTPUT_DIR,first.id)/'result.json').read_text())
        for key in ('matched','check','unmatched'):
            result=self.client.get(response.url,{'view':key})
            assert result.status_code==200
            assert result.content.count(b'<article class="card receipt">')==original['summary'][f'display_{key}_count']
        result=self.client.get(response.url,{'view':'all','q':'<script>alert(1)</script>'})
        assert b'<script>alert(1)</script>' not in result.content
        assert b'No receipts in this view' in result.content
        self.upload(rerun=True)
        repeat=Run.objects.first()
        updated=json.loads((run_dir(settings.OUTPUT_DIR,repeat.id)/'result.json').read_text())
        for key in ('matched','check','unmatched','incomplete'):
            assert original['summary'][f'display_{key}_count']==updated['summary'][f'display_{key}_count']
        assert updated['summary']['config_hash']==repeat.config_hash
        assert updated['summary']['previously_seen_count']==updated['summary']['unique_credit_count']
        assert updated['summary']['explicit_rerun']=='Yes'

    def test_legacy_snapshots_still_open_without_reclassification(self):
        response=self.upload();run=Run.objects.first()
        path=run_dir(settings.OUTPUT_DIR,run.id)/'result.json'
        payload=json.loads(path.read_text());payload['summary'].pop('review_schema')
        path.write_text(json.dumps(payload))
        result=self.client.get(response.url)
        assert result.status_code==200 and b'Clear proposals' in result.content

    def test_invalid_receivable_warning_visible_above_receipts(self):
        from openpyxl import load_workbook
        wb=load_workbook(self.ar)
        wb.active.append([None,None,None,None,'=SUM(E2:E5)'])
        wb.save(self.ar);wb.close()
        response=self.upload()
        result=self.client.get(response.url)
        assert result.status_code==200
        assert b'1 input problem(s) excluded rows from matching' in result.content
        assert result.content.index(b'1 input problem(s)') < result.content.index(b'<article class="card receipt">')
