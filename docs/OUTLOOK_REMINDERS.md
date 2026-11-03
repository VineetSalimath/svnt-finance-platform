# Outlook reminders for Pending Billing

Pending Billing can send one internal email summary per owner per day using Microsoft Graph. It sends only to active platform users with Pending Billing access and email addresses in the configured company domains. Customer contact fields are never used. Email sending and scheduled summaries are off by default; the transport defaults to test mode. The Outlook desktop app does not need to be open.

## What is available locally

Open Pending Billing > Reminder settings as a module administrator:

- View the sender and connection readiness without exposing credentials.
- Preview owner summaries without writing notifications or sending mail.
- Set upcoming-day, repeat-day and stale-follow-up rules, weekdays, and earliest send time in Asia/Kolkata.
- Send an explicitly confirmed, data-free test to a selected internal user once the Microsoft connection is configured.
- Inspect submitted message content and delivery outcomes.

An owner must be assigned in the platform; salesperson text in Excel is not an email recipient mapping. Missing owners are listed as a count for correction. Owner addresses must be on their platform user accounts. Provisional amounts are labelled unverified. Closed and sample records are excluded. Before sending, the application rechecks recipient access, email address, ownership and due dates and regenerates the summary from current values. Shared summaries never mix recipients' assigned records.

## Microsoft 365 administrator checklist

Platform admin rights do not grant Microsoft 365/Exchange administrator rights. Start with https://admin.microsoft.com/ using a work account; being able to sign in alone does not prove permission to configure applications or Exchange. An Exchange/Entra administrator must perform the authorization steps below.

1. Confirm the requested sender is an Exchange Online mailbox and approve the internal reminder use.
2. Create a dedicated, single-tenant application registration for SVNT Finance reminder mail. Keep its credentials separate from the existing sign-in application's credentials.
3. Authorize app-only sending restricted to the approved mailbox. Prefer Exchange Online **RBAC for Applications**, assigning the **Application Mail.Send** role with a resource scope containing only that mailbox, and test authorization. Do not add a parallel tenant-wide Mail.Send grant: Entra grants and scoped Exchange RBAC grants are additive. The application does not need mailbox read access.
4. Provide the tenant ID and application/client ID. Create an application credential and enter its secret VALUE in the protected server/service environment. Never put secrets in this document, Git, chat, a screenshot or the nonsecret JSON profile. The initial transport supports a client secret; monitor its expiry and rotate it through the protected environment.
5. Start in test mode and send a data-free test only to the staff member explicitly selected in the UI. Confirm actual receipt or check Microsoft message trace. Acceptance by Graph is not delivery confirmation.
6. After the test and rules are accepted, switch the server to live mode, enable summaries in Reminder settings and configure the approved server scheduler. No schedule is installed automatically.

References: [Graph sendMail](https://learn.microsoft.com/en-us/graph/api/user-sendmail?view=graph-rest-1.0), [Exchange application RBAC](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac), [MSAL client credentials](https://learn.microsoft.com/en-us/entra/msal/python/advanced/client-credentials).

## Server configuration

Optional nonsecret file: `SVNT_DATA_DIR/pending-mail.local.json`. It can hold `sender`, `tenant_id`, `client_id`, `internal_domains` (comma-separated) and `base_url`. Corresponding environment variables override profile fields. The secret, sending switch and mode are read only from the process environment. Existing Microsoft sign-in credentials are never reused.

| Variable | Meaning |
|---|---|
| `SVNT_PENDING_MAIL_SENDER` | Approved sender mailbox |
| `SVNT_PENDING_MAIL_TENANT_ID` | Single-tenant directory UUID |
| `SVNT_PENDING_MAIL_CLIENT_ID` | Dedicated mail application UUID |
| `SVNT_PENDING_MAIL_CLIENT_SECRET` | Secret value from protected service configuration |
| `SVNT_PENDING_MAIL_INTERNAL_DOMAINS` | Comma-separated allowed company email domains; defaults to the sender's domain |
| `SVNT_PENDING_MAIL_BASE_URL` | Staff-accessible HTTPS address; unsafe/missing/localhost URLs are omitted from messages |
| `SVNT_PENDING_MAIL_ENABLED` | Set to `1` only after authorization to permit transport calls |
| `SVNT_PENDING_MAIL_MODE` | `test` (default) allows only explicit UI tests; `live` additionally allows scheduled summaries |

Restart the server after changing its environment. Set the same protected environment for the scheduler's process. The local main platform uses port 8000; the separate port 8017 acceptance site and its data are not configured by this change. A localhost link is unusable on staff members' computers, so it is not included in emails.

## Scheduling and operations

Use the main installation's Python environment and data directory. A plain invocation queues records only; `--preview` is read-only. Only `--deliver`, enabled rules, server authorization/live mode and the configured sending window together permit scheduled email submission.

```powershell
python manage.py pending_billing_reminders --preview
python manage.py pending_billing_reminders
python manage.py pending_billing_reminders --deliver
```

Schedule the last command once per working day at or after the saved send time (initial UI default 09:30 Asia/Kolkata), under the approved service account. The machine and server-side data must be available. Scheduling is an administrator deployment task, not a Codex chat automation. New records added after a daily summary may need attention in-app until a subsequent eligible reminder; the one-summary-per-owner/day rule is deliberate.

Queueing honors the per-record repeat interval. Owner summaries are unique by owner and calendar day. Multiple runs cannot resend a claimed attempt. Pending summaries are revalidated before submission. Stale dates, removed access, reassigned records, changed recipient addresses and disabled rules suppress or defer delivery. Test submissions have a unique form request key to prevent repeated POSTs from sending duplicates.

Statuses: `pending`, `sending`, `accepted`, `blocked`, `failed`, `uncertain`, `suppressed`. HTTP 202 means accepted for processing, not inbox delivery. There is no invented delivered/read status. Microsoft request references and exact submitted text are retained for investigation. Timeout, process interruption or server errors may leave an uncertain outcome; do not automatically retry. Check Sent Items/message trace before any manually authorized resend. No retry button, external escalation recipients, automatic customer emails or WhatsApp delivery is included.
