import os
import secrets
import tempfile
from pathlib import Path

TEST_PARENT = Path(__file__).resolve().parent.parent / 'var'
TEST_PARENT.mkdir(exist_ok=True)
TEST_STORAGE = Path(tempfile.mkdtemp(prefix='svnt-tests-', dir=TEST_PARENT))
os.environ['SVNT_DATA_DIR'] = str(TEST_STORAGE)
os.environ['SVNT_SECRET_KEY'] = secrets.token_urlsafe(48)
os.environ['DJANGO_SETTINGS_MODULE'] = 'svnt.settings'
os.environ['SVNT_ALLOWED_HOSTS'] = 'testserver,localhost,127.0.0.1'
os.environ['SVNT_ENV'] = 'local'
# Developer SSO configuration must never leak into synthetic test runs.
os.environ['SVNT_ENTRA_ENABLED'] = '0'
os.environ['SVNT_LOCAL_LOGIN_ENABLED'] = '1'
os.environ['SVNT_RECON_CONFIG'] = str(Path(__file__).resolve().parent.parent / 'config' / 'reconciliation.json')
for folder in ('uploads', 'reports', 'tmp'):
    (TEST_STORAGE / folder).mkdir()

import django
django.setup()
import pytest
from django.core.management import call_command
from django.db import connections


@pytest.fixture(scope='session', autouse=True)
def database():
    call_command('migrate', verbosity=0)
    yield
    connections.close_all()
    import shutil
    # Only the concrete temporary directory created above, checked within OS temp.
    if TEST_STORAGE.resolve().parent == TEST_PARENT.resolve() and TEST_STORAGE.name.startswith('svnt-tests-'):
        shutil.rmtree(TEST_STORAGE)
