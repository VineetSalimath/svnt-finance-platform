import os
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get('SVNT_DATA_DIR', BASE_DIR / 'var')).resolve()
LOCAL = os.environ.get('SVNT_ENV', 'local') == 'local'
secret_file = DATA_DIR / 'secret.key'
SECRET_KEY = os.environ.get('SVNT_SECRET_KEY', '')
if not SECRET_KEY and LOCAL and secret_file.exists():
    SECRET_KEY = secret_file.read_text().strip()
if not SECRET_KEY:
    raise ImproperlyConfigured('Set SVNT_SECRET_KEY or run the local setup script first.')

DEBUG = LOCAL and os.environ.get('SVNT_DEBUG', '0') == '1'

# Safely parse hosts without creating empty string elements
hosts_env = os.environ.get('SVNT_ALLOWED_HOSTS')
if hosts_env:
    ALLOWED_HOSTS = [host.strip() for host in hosts_env.split(',') if host.strip()]
elif LOCAL:
    ALLOWED_HOSTS = ['127.0.0.1', 'localhost']
else:
    ALLOWED_HOSTS = []

# Enforce strict production hosting rules
if not LOCAL and not ALLOWED_HOSTS:
    raise ImproperlyConfigured('Production requires explicit SVNT_ALLOWED_HOSTS.')

INSTALLED_APPS = [
    'django.contrib.auth', 
    'django.contrib.contenttypes', 
    'django.contrib.sessions', 
    'django.contrib.messages', 
    'webapp',
    'modules.receivables.apps.ReceivablesConfig',
    'modules.pending_billing.apps.PendingBillingConfig',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware', 
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware', 
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware', 
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware'
]

ROOT_URLCONF = 'svnt.urls'
TEMPLATES = [{'BACKEND': 'django.template.backends.django.DjangoTemplates', 'DIRS': [BASE_DIR / 'templates'],
              'APP_DIRS': True, 'OPTIONS': {'context_processors': ['django.template.context_processors.request',
               'django.contrib.auth.context_processors.auth', 'django.contrib.messages.context_processors.messages']}}]
WSGI_APPLICATION = 'svnt.wsgi.application'
DATABASES = {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': DATA_DIR / 'db.sqlite3', 'OPTIONS': {'timeout': 30}}}
if os.environ.get('SVNT_DB_ENGINE') == 'postgresql':
    DATABASES['default'] = {'ENGINE': 'django.db.backends.postgresql', 'NAME': os.environ['SVNT_DB_NAME'],
        'USER': os.environ['SVNT_DB_USER'], 'PASSWORD': os.environ['SVNT_DB_PASSWORD'],
        'HOST': os.environ.get('SVNT_DB_HOST', '127.0.0.1'), 'PORT': os.environ.get('SVNT_DB_PORT', '5432')}
AUTH_PASSWORD_VALIDATORS = [{'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 12}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'}]
LANGUAGE_CODE = 'en-in'
TIME_ZONE = 'Asia/Kolkata'
USE_TZ = True
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/'
ENTRA_ENABLED = os.environ.get('SVNT_ENTRA_ENABLED', '0') == '1'
LOCAL_LOGIN_ENABLED = os.environ.get('SVNT_LOCAL_LOGIN_ENABLED', '1') == '1'
ENTRA_TENANT_ID = os.environ.get('SVNT_ENTRA_TENANT_ID', '').strip().lower()
ENTRA_CLIENT_ID = os.environ.get('SVNT_ENTRA_CLIENT_ID', '').strip().lower()
ENTRA_CLIENT_SECRET = os.environ.get('SVNT_ENTRA_CLIENT_SECRET', '')
ENTRA_REDIRECT_URI = os.environ.get('SVNT_ENTRA_REDIRECT_URI', '').strip()
from .entra_config import validate_entra_config
validate_entra_config(enabled=ENTRA_ENABLED, local_login=LOCAL_LOGIN_ENABLED,
    tenant=ENTRA_TENANT_ID, client=ENTRA_CLIENT_ID, secret=ENTRA_CLIENT_SECRET,
    redirect_uri=ENTRA_REDIRECT_URI, local=LOCAL, allowed_hosts=ALLOWED_HOSTS)
AUTHENTICATION_BACKENDS = ['webapp.auth_backends.LocalBackend', 'webapp.auth_backends.EntraBackend']
# Temporary OAuth state includes a PKCE verifier; keep it server-side.
SESSION_ENGINE = 'django.contrib.sessions.backends.db'
SESSION_COOKIE_AGE = 3600
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_SECURE = not LOCAL
CSRF_COOKIE_SECURE = not LOCAL
CSRF_TRUSTED_ORIGINS = [v for v in os.environ.get('SVNT_CSRF_ORIGINS', '').split(',') if v]
SECURE_SSL_REDIRECT = not LOCAL
SECURE_HSTS_SECONDS = 31536000 if not LOCAL else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = not LOCAL
SECURE_HSTS_PRELOAD = False
SECURE_CONTENT_TYPE_NOSNIFF = True
# Same-origin forms need their origin/referer for Django CSRF checks. Suppress
# cross-site referrers globally; only the OAuth callback suppresses all referrers.
SECURE_REFERRER_POLICY = 'same-origin'
X_FRAME_OPTIONS = 'DENY'
if os.environ.get('SVNT_TRUST_PROXY', '0') == '1':
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
private_config = BASE_DIR / 'config' / 'local.json'
RECON_CONFIG = Path(os.environ.get('SVNT_RECON_CONFIG', private_config if private_config.exists() else BASE_DIR / 'config' / 'reconciliation.json'))
INPUT_DIR = Path(os.environ.get('SVNT_INPUT_DIR', DATA_DIR / 'uploads')).resolve()
OUTPUT_DIR = Path(os.environ.get('SVNT_OUTPUT_DIR', DATA_DIR / 'reports')).resolve()
SOURCE_RETENTION_HOURS = int(os.environ.get('SVNT_SOURCE_RETENTION_HOURS', '0'))
OUTPUT_RETENTION_HOURS = int(os.environ.get('SVNT_OUTPUT_RETENTION_HOURS', '24'))
AUDIT_RETENTION_DAYS = int(os.environ.get('SVNT_AUDIT_RETENTION_DAYS', '365'))
if SOURCE_RETENTION_HOURS < 0 or OUTPUT_RETENTION_HOURS < 1 or AUDIT_RETENTION_DAYS < 1:
    raise ImproperlyConfigured('Invalid retention configuration.')
DATA_UPLOAD_MAX_MEMORY_SIZE = 22 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 0
FILE_UPLOAD_TEMP_DIR = DATA_DIR / 'tmp'
DATA_UPLOAD_MAX_NUMBER_FILES = 2
EMAIL_BACKEND = 'django.core.mail.backends.dummy.EmailBackend'
# Do not emit request bodies, parser tracebacks or email diagnostics containing data.
LOGGING = {'version': 1, 'disable_existing_loggers': False, 'handlers': {'null': {'class': 'logging.NullHandler'}},
           'loggers': {'django.request': {'handlers': ['null'], 'propagate': False},
                       'django.security': {'handlers': ['null'], 'propagate': False}}}
# Never log identity-library responses, authorization codes or tokens.
LOGGING['loggers'].update({name: {'handlers': ['null'], 'propagate': False}
    for name in ('msal', 'urllib3', 'requests')})
