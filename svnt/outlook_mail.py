"""Microsoft Graph transport. Sign-in credentials are never reused for mail."""
import json
import os
from urllib.parse import quote, urlsplit
from uuid import UUID
import msal
import requests
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import validate_email


MODULES = {'pending': ('SVNT_PENDING_MAIL_', 'pending-mail.local.json'),
           'receivables': ('SVNT_RECEIVABLES_MAIL_', 'receivables-mail.local.json')}


def mail_paused():
    return (settings.DATA_DIR / 'mail-paused').exists()


def configuration(module):
    prefix, filename = MODULES[module]
    profile = {}
    issues = []
    path = settings.DATA_DIR / filename
    if path.exists():
        try:
            profile = json.loads(path.read_text(encoding='utf-8-sig'))
            if not isinstance(profile, dict): raise ValueError()
        except (OSError, ValueError):
            issues.append('The local mail profile could not be read.')
            profile = {}
    def value(key):
        return str(os.environ.get(prefix+key.upper(), profile.get(key, ''))).strip()
    sender = value('sender').lower()
    try: validate_email(sender)
    except ValidationError: issues.append('A valid sender mailbox is required.')
    tenant, client = value('tenant_id'), value('client_id')
    for name, item in [('tenant', tenant), ('application', client)]:
        try: UUID(item)
        except (ValueError, AttributeError): issues.append('Microsoft '+name+' ID is not configured.')
    if not os.environ.get(prefix+'CLIENT_SECRET'):
        issues.append('The mail application credential is not configured.')
    domains = value('internal_domains') or (sender.rsplit('@', 1)[-1] if '@' in sender else '')
    domains = {part.strip().lower() for part in domains.split(',') if part.strip()}
    cc_value = os.environ.get(prefix+'REQUIRED_CC', profile.get('required_cc', []))
    # Receivables uses only per-record owner CC; old fixed-CC settings must not
    # reintroduce billing oversight recipients after the policy correction.
    if module == 'receivables': cc_value = []
    if isinstance(cc_value, str): cc_value = cc_value.split(',') if cc_value.strip() else []
    required_cc = []
    if not isinstance(cc_value, list):
        issues.append('Required CC must be a list of internal email addresses.')
    else:
        for address in cc_value:
            if not isinstance(address, str):
                issues.append('A required CC address is invalid.')
                continue
            address = address.strip().lower()
            try: validate_email(address)
            except ValidationError:
                issues.append('A required CC address is invalid.')
                continue
            if address.rsplit('@', 1)[-1] not in domains:
                issues.append('Required CC addresses must belong to an allowed company domain.')
            if address not in required_cc: required_cc.append(address)
    enabled = os.environ.get(prefix+'ENABLED') == '1'
    if mail_paused():
        enabled = False
        issues.append('All Finance email sending is paused, including tests. Resume only after explicit authorization.')
    mode = os.environ.get(prefix+'MODE', 'test')
    if mode not in {'test', 'live'}:
        issues.append('Mail mode must be test or live.')
    base = value('base_url').rstrip('/')
    try: url = urlsplit(base)
    except ValueError: url = urlsplit('')
    if not (url.scheme == 'https' and url.netloc and not url.username and not url.password
            and not url.query and not url.fragment and url.hostname not in {'localhost', '127.0.0.1', '::1'}):
        base = ''
    return dict(sender=sender, tenant_id=tenant, client_id=client, domains=domains,
                enabled=enabled, mode=mode, ready=enabled and not issues, issues=issues, base_url=base,
                required_cc=required_cc)


def internal_address(address, config):
    try: validate_email(address)
    except ValidationError: return False
    return address.rsplit('@', 1)[-1].lower() in config['domains']


def effective_cc(recipient, config):
    return [address for address in config['required_cc'] if address != recipient.strip().lower()]


class OutlookTransport:
    def __init__(self, module):
        self.module = module
        self.prefix = MODULES[module][0]

    def send(self, sender, recipient, subject, body, *, request_id, test=False, cc=None, extra_cc=None):
        config = configuration(self.module)
        if not config['ready']:
            return 'blocked', 'Outlook sending is disabled or the Microsoft mail connection is incomplete.', ''
        if sender.lower() != config['sender'] or not internal_address(recipient, config):
            return 'blocked', 'Sender or recipient is outside the configured internal mail scope.', ''
        if not test and config['mode'] != 'live':
            return 'blocked', 'Outlook is in test mode. Scheduled email delivery is disabled.', ''
        recipients_cc = effective_cc(recipient, config)
        for address in extra_cc or []:
            address = address.strip().lower()
            if not internal_address(address, config):
                return 'blocked', 'Additional CC must be an approved internal email address.', ''
            if address != recipient.strip().lower() and address not in recipients_cc:
                recipients_cc.append(address)
        if cc is not None and cc != recipients_cc:
            return 'blocked', 'Required CC configuration changed. No email submitted.', ''
        try:
            client = msal.ConfidentialClientApplication(config['client_id'],
                authority='https://login.microsoftonline.com/'+config['tenant_id'],
                client_credential=os.environ[self.prefix+'CLIENT_SECRET'], timeout=10, enable_pii_log=False)
            token = client.acquire_token_for_client(scopes=['https://graph.microsoft.com/.default'])
            if not token.get('access_token'):
                return 'blocked', 'Microsoft did not authorize the mail application. Check its credential and mailbox permissions.', ''
        except Exception:
            return 'blocked', 'Microsoft authentication failed before a message was submitted.', ''
        payload = {'message': {'subject': subject, 'body': {'contentType': 'Text', 'content': body},
                              'toRecipients': [{'emailAddress': {'address': recipient}}]}, 'saveToSentItems': True}
        if recipients_cc:
            payload['message']['ccRecipients'] = [{'emailAddress': {'address': address}} for address in recipients_cc]
        if mail_paused():
            return 'blocked', 'All Finance email sending is paused.', ''
        try:
            response = requests.post('https://graph.microsoft.com/v1.0/users/'+quote(sender, safe='')+'/sendMail',
                headers={'Authorization': 'Bearer '+token['access_token'], 'client-request-id': str(request_id),
                         'return-client-request-id': 'true'}, json=payload, timeout=(10, 20), allow_redirects=False)
        except requests.RequestException:
            return 'uncertain', 'Submission outcome is uncertain. Check Sent Items or message trace before any resend.', ''
        provider_id = response.headers.get('request-id', '')[:100]
        if response.status_code == 202:
            return 'accepted', 'Microsoft accepted the email; inbox delivery is not yet confirmed.', provider_id
        if response.status_code >= 500:
            return 'uncertain', 'Microsoft returned a server error. Check Sent Items or message trace before any resend.', provider_id
        return 'failed', f'Microsoft rejected the email (HTTP {response.status_code}). Check the mail connection and mailbox permissions.', provider_id
