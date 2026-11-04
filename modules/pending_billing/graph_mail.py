"""Mailbox-scoped Graph requests. No read or write calls while mail is paused."""
import os
from urllib.parse import quote, urlsplit, unquote
import msal
import requests
from django.conf import settings
from django.core.exceptions import ValidationError
from svnt.outlook_mail import mail_paused
from .outlook import configuration, internal_address


def sync_enabled():
    return not mail_paused() and (settings.DATA_DIR/'pending-reply-sync-enabled').exists()


class GraphMailbox:
    def __init__(self, reading=False):
        self.config = configuration()
        self.mailbox = self.config['sender']
        self.reading = reading
        self.root = 'https://graph.microsoft.com/v1.0/users/'+quote(self.mailbox,safe='')
        self.token = None

    def guard(self):
        if mail_paused(): raise ValidationError('All mail and reply synchronization are paused.')
        if self.reading:
            if not sync_enabled(): raise ValidationError('Reply synchronization is disabled.')
            if self.mailbox != 'billing@svntech.com': raise ValidationError('Reply sync is restricted to billing@svntech.com.')
        elif not self.config['ready'] or self.config['mode']!='live':
            raise ValidationError('Live billing sending is disabled.')

    def request(self, method, url, **kwargs):
        self.guard()
        parsed=urlsplit(url)
        if parsed.scheme!='https' or parsed.netloc!='graph.microsoft.com' or not unquote(parsed.path).startswith(unquote(urlsplit(self.root).path)+'/'):
            raise ValidationError('Unexpected Graph continuation URL.')
        if self.reading and method!='GET': raise ValidationError('Reply synchronization is read-only.')
        if self.token is None:
            app=msal.ConfidentialClientApplication(self.config['client_id'],
                authority='https://login.microsoftonline.com/'+self.config['tenant_id'],
                client_credential=os.environ.get('SVNT_PENDING_MAIL_CLIENT_SECRET',''),timeout=10,enable_pii_log=False)
            self.token=app.acquire_token_for_client(scopes=['https://graph.microsoft.com/.default']).get('access_token')
            if not self.token: raise ValidationError('Microsoft did not authorize the billing application.')
        self.guard()
        return requests.request(method,url,headers={'Authorization':'Bearer '+self.token,
            'Prefer':'IdType="ImmutableId", outlook.body-content-type="text"'},timeout=(10,25),allow_redirects=False,**kwargs)

    def get(self,url):
        r=self.request('GET',url)
        if r.status_code==410: raise ValidationError('Graph sync cursor expired; reset this folder cursor and rescan. Recorded replies are deduplicated.')
        if r.status_code!=200: raise ValidationError(f'Billing mailbox read failed (HTTP {r.status_code}); cursor retained for retry.')
        return r.json()

    def message(self,message_id):
        return self.get(self.root+'/messages/'+quote(message_id,safe='')+'?$select=id,internetMessageId,conversationId,internetMessageHeaders,subject,from,sender,toRecipients,ccRecipients,receivedDateTime,sentDateTime,isDraft,uniqueBody,webLink')


def send_project(email):
    from .assigned_mail import routing
    client=GraphMailbox()
    route=routing(email.scope)
    if (route['issues'] or route['snapshot']!=email.routing_snapshot or route['to']!=email.to_addresses
            or route['cc']!=email.cc_addresses or email.sender!=client.mailbox):
        return 'blocked','Recipient configuration changed. No message submitted.',''
    if not all(internal_address(a,client.config) for a in email.to_addresses+email.cc_addresses):
        return 'blocked','Only approved internal addresses are supported.',''
    payload={'message':{'subject':email.subject,'body':{'contentType':'Text','content':email.body},
        'toRecipients':[{'emailAddress':{'address':a}} for a in email.to_addresses],
        'ccRecipients':[{'emailAddress':{'address':a}} for a in email.cc_addresses],
        'internetMessageHeaders':[{'name':'x-svnt-delivery-id','value':str(email.pk)}]},'saveToSentItems':True}
    try:
        response=client.request('POST',client.root+'/sendMail',json=payload)
    except ValidationError as exc:return 'blocked','; '.join(exc.messages),''
    except requests.RequestException:return 'uncertain','Submission outcome uncertain. Check Sent Items before resending.',''
    provider=response.headers.get('request-id','')[:100]
    if response.status_code==202:return 'accepted','Microsoft accepted the project reminder; inbox delivery is not confirmed.',provider
    if response.status_code>=500:return 'uncertain','Microsoft server error; check Sent Items before resending.',provider
    return 'failed',f'Microsoft rejected the project reminder (HTTP {response.status_code}).',provider
