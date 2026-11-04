"""Microsoft Graph draft-only endpoint. No send endpoint or automatic retry."""
import os
from urllib.parse import quote, urlsplit
from django.conf import settings
from svnt.outlook_mail import configuration, mail_paused, MODULES, msal, requests


def draft_connection():
    config=configuration('receivables')
    # Sending and draft saving are distinct gates. The global pause overrides both.
    issues=[issue for issue in config['issues'] if not issue.startswith('All Finance email sending')]
    enabled=(settings.DATA_DIR/'receivables-drafts-enabled').exists()
    if config['sender']!='rehman@svntech.com':issues.append('Customer drafts must be stored in rehman@svntech.com.')
    if mail_paused():issues.append('All Finance mail, including Outlook draft saving, is paused. Local previews remain available.')
    if not enabled:issues.append('Outlook draft saving is disabled. Authorize mailbox-scoped Mail.ReadWrite before activation.')
    return {**config,'ready':enabled and not issues,'issues':issues}


class DraftTransport:
    def create(self,draft):
        config=draft_connection()
        if not config['ready'] or draft.sender!=config['sender']:
            return 'blocked','Outlook draft saving is paused or not configured.','',''
        from .customer_mail import addresses
        try:
            to=addresses(draft.to_addresses,external=True)
            cc=addresses(draft.cc_addresses) if draft.cc_addresses else []
            owner=draft.owner
            expected=sorted({owner.email.strip().lower()}-set(to)) if owner and owner.is_active and owner.email else None
            if expected is None or cc!=expected or any(a.rsplit('@',1)[-1]!='svntech.com' for a in cc):
                return 'blocked','Receivables CC must contain only the current project owner.','',''
            client=msal.ConfidentialClientApplication(config['client_id'],authority='https://login.microsoftonline.com/'+config['tenant_id'],
                client_credential=os.environ[MODULES['receivables'][0]+'CLIENT_SECRET'],timeout=10,enable_pii_log=False)
            token=client.acquire_token_for_client(scopes=['https://graph.microsoft.com/.default'])
            if not token.get('access_token'):return 'blocked','Microsoft did not authorize draft creation.','',''
        except Exception:return 'blocked','Check Microsoft credentials and verified recipients.','',''
        if mail_paused():return 'blocked','All Finance mail is paused.','',''
        payload={'subject':draft.subject,'body':{'contentType':'HTML','content':draft.body_html},
            'toRecipients':[{'emailAddress':{'address':a}} for a in to],
            'ccRecipients':[{'emailAddress':{'address':a}} for a in cc],
            'internetMessageHeaders':[{'name':'x-svnt-draft-id','value':str(draft.pk)}]}
        try:
            response=requests.post('https://graph.microsoft.com/v1.0/users/'+quote(draft.sender,safe='')+'/mailFolders/drafts/messages',
                headers={'Authorization':'Bearer '+token['access_token'],'client-request-id':str(draft.pk),'Prefer':'IdType="ImmutableId"'},
                json=payload,timeout=(10,20),allow_redirects=False)
        except requests.RequestException:return 'uncertain','Connection interrupted. Check Rehman’s Drafts; do not retry automatically.','',''
        if response.status_code==201:
            try:
                value=response.json()
                if not value.get('id') or value.get('isDraft') is not True:raise ValueError()
                url=value.get('webLink','');parsed=urlsplit(url)
                if parsed.scheme!='https' or parsed.hostname not in {'outlook.office365.com','outlook.office.com'}:url=''
                return 'saved','Saved in Rehman’s Outlook Drafts for human review; not sent.',value['id'],url
            except (ValueError,TypeError):return 'uncertain','Microsoft accepted the request but the draft identity was not confirmed. Check Outlook.','',''
        if response.status_code>=500:return 'uncertain','Microsoft returned a server error. Check Outlook before resolving.','',''
        return 'failed',f'Microsoft rejected draft creation (HTTP {response.status_code}). Check mailbox-scoped Mail.ReadWrite.','',''
