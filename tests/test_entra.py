import io
import json
import secrets
import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import jwt
import msal
import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, SimpleTestCase, TestCase, override_settings

from svnt.entra_config import validate_entra_config
from webapp.entra import FLOW_KEY
from webapp.models import EntraIdentity, Run

TENANT = '11111111-1111-4111-8111-111111111111'
APP = '22222222-2222-4222-8222-222222222222'
OID = '33333333-3333-4333-8333-333333333333'
CALLBACK = 'http://localhost:8000/auth/microsoft/callback/'
START = '/auth/microsoft/start/'
RETURN = '/auth/microsoft/callback/'
ENTRA = dict(ENTRA_ENABLED=True, ENTRA_TENANT_ID=TENANT, ENTRA_CLIENT_ID=APP,
             ENTRA_CLIENT_SECRET='synthetic-only', ENTRA_REDIRECT_URI=CALLBACK)


def claims(**changes):
    return {'tid': TENANT, 'oid': OID, 'aud': APP,
            'iss': f'https://login.microsoftonline.com/{TENANT}/v2.0',
            'exp': time.time()+3600, 'nbf': time.time()-10, **changes}


@override_settings(**ENTRA)
class EntraTests(TestCase):
    def setUp(self):
        self.password = secrets.token_urlsafe(20)
        self.user = get_user_model().objects.create_user('synthetic-sso-user', password=self.password)
        EntraIdentity.objects.create(user=self.user, tenant_id=TENANT, object_id=OID)

    def pending(self, age=0):
        session = self.client.session
        session[FLOW_KEY] = {'flow': {'state': 'test-state', 'nonce': 'synthetic-nonce', 'code_verifier': 'synthetic-verifier'},
                             'started': time.time()-age}
        session.save()

    def finish(self, identity=None):
        with patch('webapp.entra.microsoft_client') as factory:
            factory.return_value.acquire_token_by_auth_code_flow.return_value = {
                'id_token_claims': identity if identity is not None else claims(),
                'access_token': 'synthetic-token-never-store', 'refresh_token': 'synthetic-refresh-never-store'}
            return self.client.get(RETURN, {'state':'test-state','code':'synthetic-code','next':'https://invalid.example'})

    def test_start_csrf_canonical_origin_pkce_session_and_no_get_login(self):
        csrf = Client(enforce_csrf_checks=True)
        assert csrf.post(START).status_code == 403
        assert self.client.get(START).status_code == 405
        with patch('webapp.entra.microsoft_client') as factory:
            assert self.client.post(START).url == 'http://localhost:8000/login/'
            factory.assert_not_called()
            factory.return_value.initiate_auth_code_flow.return_value = {'state':'test-state','nonce':'n',
                'code_verifier':'v','auth_uri':f'https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/authorize?state=test-state'}
            response = self.client.post(START, HTTP_HOST='localhost:8000')
            assert response.status_code == 302 and response.url.startswith('https://login.microsoftonline.com/')
            assert 'no-store' in response['Cache-Control']
            assert self.client.session[FLOW_KEY]['flow']['code_verifier'] == 'v'
            assert factory.return_value.initiate_auth_code_flow.call_args.kwargs['scopes'] == []

    def test_form_referrer_policy_and_real_csrf_validation(self):
        import re
        client = Client(enforce_csrf_checks=True)
        page = client.get('/login/', HTTP_HOST='localhost:8000')
        assert page['Referrer-Policy'] == 'same-origin'
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode()).group(1)
        assert 'csrftoken' in client.cookies
        with patch('webapp.entra.microsoft_client') as factory:
            factory.return_value.initiate_auth_code_flow.return_value = {'state':'state','nonce':'nonce',
                'auth_uri':f'https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/authorize'}
            # null Origin reproduces the old no-referrer policy's browser POST.
            for origin in ['null', 'https://untrusted.example']:
                rejected = client.post(START, {'csrfmiddlewaretoken': token},
                    HTTP_HOST='localhost:8000', HTTP_ORIGIN=origin)
                assert rejected.status_code == 403
            factory.assert_not_called()
            accepted = client.post(START, {'csrfmiddlewaretoken': token},
                HTTP_HOST='localhost:8000', HTTP_ORIGIN='http://localhost:8000',
                HTTP_REFERER='http://localhost:8000/login/')
            assert accepted.status_code == 302 and accepted.url.startswith('https://login.microsoftonline.com/')
        response = client.get(RETURN, HTTP_HOST='localhost:8000')
        assert response['Referrer-Policy'] == 'no-referrer' and 'no-store' in response['Cache-Control']
        assert client.get('/login/', HTTP_HOST='localhost:8000')['Referrer-Policy'] == 'same-origin'

    def test_local_login_and_logout_preserve_https_csrf_checks(self):
        import re
        client = Client(enforce_csrf_checks=True)
        page = client.get('/login/', secure=True)
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode()).group(1)
        assert page['Referrer-Policy'] == 'same-origin'
        # Browsers without Origin still pass strict HTTPS referer validation.
        response = client.post('/login/', {'csrfmiddlewaretoken':token,
            'username':self.user.username,'password':self.password}, secure=True,
            HTTP_REFERER='https://testserver/login/')
        assert response.status_code == 302 and response.url == '/'
        fresh = client.get('/', secure=True)
        fresh_token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', fresh.content.decode()).group(1)
        assert client.post('/logout/', {'csrfmiddlewaretoken':token}, secure=True,
            HTTP_ORIGIN='https://testserver').status_code == 403
        assert client.post('/logout/', {'csrfmiddlewaretoken':fresh_token}, secure=True,
            HTTP_ORIGIN='https://testserver').status_code == 302

    def test_mapped_signin_keeps_ownership_without_granting_permissions(self):
        run = Run.objects.create(user=self.user, bank_name='synthetic.xlsx', ar_name='synthetic.xlsx',
            bank_hash='a'*64, ar_hash='b'*64, config_hash='c'*64, status='completed')
        self.pending(); old_key=self.client.session.session_key
        response=self.finish()
        assert response.url == '/'
        assert self.client.session.session_key != old_key
        session=dict(self.client.session)
        assert session['_auth_user_id'] == str(self.user.pk) and FLOW_KEY not in session
        assert 'synthetic-token' not in json.dumps(session) and 'synthetic-refresh' not in json.dumps(session)
        assert self.client.get('/reconciliation/').status_code == 403
        self.user.refresh_from_db()
        assert not self.user.is_staff and not self.user.is_superuser and not self.user.user_permissions.exists()
        permission=Permission.objects.get(codename='access_reconciliation')
        self.user.user_permissions.add(permission)
        assert self.client.get(f'/runs/{run.pk}/').status_code == 200
        other=get_user_model().objects.create_user('synthetic-sso-other')
        run.user=other;run.save()
        assert self.client.get(f'/runs/{run.pk}/').status_code == 404

    def test_invalid_or_missing_identity_claims_cannot_login(self):
        for bad in [claims(tid=str(uuid4())), claims(aud=str(uuid4())), claims(oid=''), claims(exp=1),
                    claims(nbf=time.time()+600), claims(iss='https://invalid.example'), {}]:
            with self.subTest(claims=bad):
                self.pending(); assert self.finish(bad).url == '/login/'
                assert '_auth_user_id' not in self.client.session

    def test_no_auto_link_by_email_and_inactive_user_denied(self):
        self.user.email='same@example.test';self.user.save()
        self.pending();self.finish(claims(oid=str(uuid4()), preferred_username=self.user.email, email=self.user.email))
        assert '_auth_user_id' not in self.client.session
        assert get_user_model().objects.count() == 1
        self.user.is_active=False;self.user.save()
        self.pending();self.finish()
        assert '_auth_user_id' not in self.client.session

    def test_missing_expired_mismatched_and_duplicate_state_no_network(self):
        with patch('webapp.entra.microsoft_client') as factory:
            self.client.get(RETURN, {'state':'test-state','code':'code'})
            self.pending(age=601); self.client.get(RETURN, {'state':'test-state','code':'code'})
            self.pending();self.client.get(RETURN, {'state':'wrong-state','code':'code'})
            self.pending();self.client.get(RETURN, {'state':'invalid-\u2603','code':'code'})
            self.pending();self.client.get(RETURN+'?state=test-state&state=other&code=code')
            factory.assert_not_called()
        assert FLOW_KEY not in self.client.session and '_auth_user_id' not in self.client.session

    def test_provider_errors_are_safe_and_flow_is_consumed(self):
        self.pending()
        response=self.client.get(RETURN,{'state':'test-state','error':'access_denied','error_description':'PRIVATE-PROVIDER-DATA'},follow=True)
        assert b'PRIVATE-PROVIDER-DATA' not in response.content
        self.pending()
        with patch('webapp.entra.microsoft_client',side_effect=RuntimeError('PRIVATE-SECRET')):
            response=self.client.get(RETURN,{'state':'test-state','code':'code'},follow=True)
            assert b'PRIVATE-SECRET' not in response.content
        with patch('webapp.entra.microsoft_client') as factory:
            self.client.get(RETURN,{'state':'test-state','code':'code'})
            factory.assert_not_called()

    def test_logout_and_disabled_link_end_access(self):
        self.pending();self.finish()
        assert self.client.get('/logout/').status_code == 405
        self.client.post('/logout/')
        assert '_auth_user_id' not in self.client.session
        self.pending();self.finish()
        EntraIdentity.objects.all().delete()
        assert self.client.get('/').status_code == 302

    def test_local_disable_blocks_form_authentication_and_existing_local_session(self):
        self.client.post('/login/', {'username':self.user.username,'password':self.password})
        with override_settings(LOCAL_LOGIN_ENABLED=False):
            assert self.client.get('/').status_code == 302
            page=self.client.get('/login/')
            assert b'Sign in with Microsoft' in page.content and b'id_password' not in page.content
            assert self.client.post('/login/',{'username':self.user.username,'password':self.password}).status_code == 403
            self.pending();assert self.finish().url == '/'
            assert self.client.get('/').status_code == 200

    def test_disabled_sso_keeps_local_login_and_hides_endpoints(self):
        with override_settings(ENTRA_ENABLED=False):
            assert b'Sign in with Microsoft' not in self.client.get('/login/').content
            assert self.client.post(START).status_code == 404
            assert self.client.get(RETURN).status_code == 404
            assert self.client.post('/login/',{'username':self.user.username,'password':self.password}).url == '/'

    def test_link_command_idempotent_no_reassignment_or_permissions(self):
        args=dict(user=self.user.username,tenant_id=TENANT,object_id=OID,stdout=io.StringIO())
        call_command('link_entra_user',**args)
        assert EntraIdentity.objects.count() == 1 and not self.user.user_permissions.exists()
        with self.assertRaises(CommandError):
            call_command('link_entra_user',**{**args,'object_id':str(uuid4())})
        with self.assertRaises(CommandError):
            call_command('link_entra_user',**{**args,'tenant_id':str(uuid4())})
        other=get_user_model().objects.create_user('synthetic-conflicting-link')
        with self.assertRaises(CommandError):
            call_command('link_entra_user',**{**args,'user':other.username})


class ConfigurationTests(SimpleTestCase):
    def test_settings_fail_closed(self):
        cfg=dict(enabled=True,local_login=True,tenant=TENANT,client=APP,secret='synthetic',
                 redirect_uri=CALLBACK,local=True,allowed_hosts=['localhost','finance.example.test'])
        validate_entra_config(**cfg)
        for changes in [dict(tenant='common'),dict(client=''),dict(secret=''),dict(local=False),
                        dict(redirect_uri='http://evil.example/auth/microsoft/callback/'),
                        dict(redirect_uri=CALLBACK+'?next=evil'),dict(redirect_uri='http://localhost:8000/'),
                        dict(enabled=False,local_login=False)]:
            with self.subTest(changes=changes),self.assertRaises(ImproperlyConfigured):
                validate_entra_config(**{**cfg,**changes})
        validate_entra_config(**{**cfg,'local':False,'redirect_uri':'https://finance.example.test/auth/microsoft/callback/'})

    def test_local_backup_can_restore_synthetic_records(self):
        import sqlite3
        from contextlib import closing
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from scripts.backup_local_db import backup
        with TemporaryDirectory(dir=settings.DATA_DIR) as directory:
            data=Path(directory)
            with closing(sqlite3.connect(data/'db.sqlite3')) as connection:
                connection.execute('CREATE TABLE sample (value TEXT)')
                connection.execute("INSERT INTO sample VALUES ('synthetic record')")
                connection.commit()
            saved=backup(data)
            with closing(sqlite3.connect(saved)) as source, closing(sqlite3.connect(data/'restored.sqlite3')) as restored:
                source.backup(restored)
                assert restored.execute('SELECT value FROM sample').fetchone()[0]=='synthetic record'
                assert restored.execute('PRAGMA integrity_check').fetchone()[0]=='ok'


class MsalProtocolTests(SimpleTestCase):
    """Use real MSAL with synthetic HTTP responses; no external sign-in/network."""
    def test_real_library_pkce_nonce_state_and_minimal_scopes(self):
        authority=f'https://login.microsoftonline.com/{TENANT}'
        class Http:
            token_claims={}
            posted={}
            def get(self,url,**kwargs):
                response=requests.Response();response.status_code=200
                response._content=json.dumps({'authorization_endpoint':authority+'/oauth2/v2.0/authorize',
                    'token_endpoint':authority+'/oauth2/v2.0/token','issuer':authority+'/v2.0'}).encode()
                return response
            def post(self,url,data=None,**kwargs):
                self.posted=data
                response=requests.Response();response.status_code=200
                response._content=json.dumps({'id_token':jwt.encode(self.token_claims,'synthetic-key-for-test-only-123456789',algorithm='HS256'),
                    'access_token':'synthetic','token_type':'Bearer','expires_in':3600}).encode()
                return response
        http=Http()
        app=msal.ConfidentialClientApplication(APP,client_credential='synthetic',authority=authority,
            http_client=http,instance_discovery=False,exclude_scopes=['offline_access'])
        flow=app.initiate_auth_code_flow(scopes=[],redirect_uri=CALLBACK,response_mode='query')
        query=parse_qs(urlsplit(flow['auth_uri']).query)
        assert query['code_challenge_method']==['S256'] and flow['code_verifier']
        assert set(query['scope'][0].split())=={'openid','profile'}
        http.token_claims=claims(nonce=query['nonce'][0],sub='synthetic-subject',iat=int(time.time()))
        result=app.acquire_token_by_auth_code_flow(flow,{'state':flow['state'],'code':'synthetic'})
        assert result['id_token_claims']['oid']==OID
        assert http.posted['code_verifier']==flow['code_verifier']
        with self.assertRaises(ValueError):
            app.acquire_token_by_auth_code_flow(flow,{'state':'wrong','code':'synthetic'})
        http.token_claims['nonce']='wrong'
        with self.assertRaises(RuntimeError):
            app.acquire_token_by_auth_code_flow(flow,{'state':flow['state'],'code':'synthetic'})
