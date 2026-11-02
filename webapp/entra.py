"""Single-tenant, server-side authorization-code sign-in using Microsoft MSAL."""
import secrets
import time
from functools import wraps
from urllib.parse import urlsplit
from uuid import UUID
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.http import HttpResponseNotFound
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_variables
from django.views.decorators.http import require_GET, require_POST
from .models import EntraIdentity

FLOW_KEY = 'entra_login_flow'
FLOW_MAX_AGE = 600


def callback_referrer_policy(view):
    """Keep authorization-code URLs out of referrers without breaking forms."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        response = view(*args, **kwargs)
        response['Referrer-Policy'] = 'no-referrer'
        return response
    return wrapped


def microsoft_client():
    import msal
    return msal.ConfidentialClientApplication(
        settings.ENTRA_CLIENT_ID, client_credential=settings.ENTRA_CLIENT_SECRET,
        authority=f'https://login.microsoftonline.com/{settings.ENTRA_TENANT_ID}',
        timeout=10, exclude_scopes=['offline_access'], enable_pii_log=False,
    )


def sign_in_failure(request, message):
    messages.error(request, message)
    return redirect('login')


@never_cache
@require_POST
@sensitive_variables()
def start(request):
    if not settings.ENTRA_ENABLED:
        return HttpResponseNotFound()
    if request.user.is_authenticated:
        return redirect('home')
    callback = urlsplit(settings.ENTRA_REDIRECT_URI)
    origin = f'{callback.scheme}://{callback.netloc}'
    # localhost and 127.0.0.1 have different cookies. Use one origin throughout.
    if request.build_absolute_uri('/').rstrip('/') != origin:
        return redirect(origin + '/login/')
    request.session.pop(FLOW_KEY, None)
    try:
        flow = microsoft_client().initiate_auth_code_flow(
            scopes=[], redirect_uri=settings.ENTRA_REDIRECT_URI,
            response_mode='query', prompt='select_account',
        )
        auth_url = urlsplit(flow['auth_uri'])
        if auth_url.scheme != 'https' or auth_url.hostname != 'login.microsoftonline.com':
            raise ValueError('Unexpected authority')
        request.session.cycle_key()
        request.session[FLOW_KEY] = {'flow': flow, 'started': time.time()}
        return redirect(flow['auth_uri'])
    except Exception:
        return sign_in_failure(request, 'Microsoft sign-in is temporarily unavailable. Try again or contact your administrator.')


@never_cache
@require_GET
@callback_referrer_policy
@sensitive_variables()
def callback(request):
    if not settings.ENTRA_ENABLED:
        return HttpResponseNotFound()
    pending = request.session.pop(FLOW_KEY, None)
    if request.user.is_authenticated:
        return redirect('home')
    if not pending or not 0 <= time.time() - pending.get('started', 0) <= FLOW_MAX_AGE:
        return sign_in_failure(request, 'This sign-in attempt expired. Please start Microsoft sign-in again.')
    # MSAL also validates state/nonce/PKCE. Reject ambiguous responses before I/O.
    state, expected = request.GET.get('state', ''), pending['flow'].get('state', '')
    if (any(len(values) != 1 for _, values in request.GET.lists()) or not state or not expected
            or not secrets.compare_digest(state.encode('utf-8'), expected.encode('utf-8'))):
        return sign_in_failure(request, 'This sign-in attempt could not be verified. Please start again.')
    if request.GET.get('error'):
        return sign_in_failure(request, 'Microsoft sign-in was not completed. Try again, or ask your administrator to check your app assignment.')
    if not request.GET.get('code'):
        return sign_in_failure(request, 'Microsoft sign-in did not return a valid response. Please start again.')
    try:
        result = microsoft_client().acquire_token_by_auth_code_flow(pending['flow'], request.GET.dict())
        claims = result.get('id_token_claims', {}) if not result.get('error') else {}
        tenant, oid = UUID(claims.get('tid', '')), UUID(claims.get('oid', ''))
        if (str(tenant) != settings.ENTRA_TENANT_ID
                or claims.get('aud') != settings.ENTRA_CLIENT_ID
                or claims.get('iss') != f'https://login.microsoftonline.com/{settings.ENTRA_TENANT_ID}/v2.0'
                or float(claims.get('exp', 0)) <= time.time()
                or float(claims.get('nbf', 0)) > time.time() + 60):
            raise ValueError('Invalid identity claims')
    except Exception:
        return sign_in_failure(request, 'Microsoft sign-in could not be verified. Try again or contact your administrator.')
    identity = EntraIdentity.objects.select_related('user').filter(tenant_id=tenant, object_id=oid).first()
    if not identity or not identity.user.is_active:
        return sign_in_failure(request, 'Your Microsoft account is not enabled for SVNT Finance. Ask your administrator to link your account.')
    # No tokens, email claims or token cache are persisted. Existing permissions
    # and report ownership come solely from the explicitly linked local account.
    login(request, identity.user, backend='webapp.auth_backends.EntraBackend')
    return redirect('home')
