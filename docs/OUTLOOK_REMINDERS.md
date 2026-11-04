# Outlook reminders for Pending Billing

## Separate senders for each module

The local SVNT sender mapping is **Pending Billing: billing@svntech.com** and **Receivables and retention: rehman@svntech.com**. Both receivable and retention records use the receivables module connection. Changing one module's sender, secret, mode or enabled switch does not change the other. There is no fallback to another module's mailbox or secret.

Every billing email sent by this platform, including test emails, copies **amcsupport@svntech.com** and **vineet@svntech.com**. Configure these addresses as `required_cc` in `var/pending-mail.local.json` (JSON array), or `SVNT_PENDING_MAIL_REQUIRED_CC` (comma-separated). They are validated against the allowed internal domains; an invalid CC configuration blocks sending. Duplicate addresses and any address already in To are omitted from CC. The settings page displays the required copies, and each new delivery attempt records its CC list. Historical attempts retain an unknown CC value rather than being relabelled. Rehman's receivables connection has no such CC rule. This application setting does not affect emails sent manually from Outlook or other applications.

- Pending Billing uses `var/pending-mail.local.json`, environment prefix `SVNT_PENDING_MAIL_`, and `var/credentials/pending-mail-secret.dpapi.json`.
- Receivables and retention use `var/receivables-mail.local.json`, environment prefix `SVNT_RECEIVABLES_MAIL_`, and `var/credentials/receivables-mail-secret.dpapi.json`. The JSON keys and suffixes are the same as the configuration table below.
- `start-microsoft.ps1` loads each saved credential independently. The settings page for each module displays its own sender and readiness.

Create and authorize the billing mailbox before enabling its schedule. The existing Exchange RBAC scope for Rehman must remain in place for receivables. The same dedicated mail app can be granted a second, narrowly scoped `Application Mail.Send` assignment for the billing mailbox, or a separate mail app can be used by changing only the pending billing profile. Keep both separate from the platform sign-in app. Follow [Microsoft's application RBAC instructions](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac); do not replace Rehman's scope or grant tenant-wide mail access.

To store the receivables mail credential locally, run `powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "B:\svnt-finance-platform\setup-receivables-mail.ps1"`. This does not enable its reminder policy, change its cadence, install a task or send email. Its existing server job can use `scripts/run-receivables-mail.ps1 -Deliver`. Without `-Deliver`, that job only queues notices. Pending billing's Friday/due-date/five-day schedule continues to belong to pending billing only.

When a receivables Outlook profile or any `SVNT_RECEIVABLES_MAIL_` variable is present, that module uses Outlook and never falls back to legacy SMTP. While Outlook is disabled, disconnected or in test mode, queued notices stay pending. Successful Microsoft acceptance is recorded as `accepted`, with the sender and provider reference in the audit log; this does not confirm inbox delivery. Installations without a receivables Outlook configuration retain their existing SMTP configuration.

Pending Billing sends three separate types of internal email using Microsoft Graph: a Friday summary of all open assigned records, reminders on their billing/follow-up due dates, and overdue follow-ups every five calendar days. Each owner receives at most one email of each type per day, containing only their eligible records. A Friday summary does not suppress other alerts. Only active platform users with Pending Billing access and company email addresses receive messages; customer contact fields are never used. Email sending is off by default and the transport defaults to test mode. The Outlook desktop app does not need to be open.

## What is available locally

Open Pending Billing > Reminder settings as a module administrator:

- View the sender and connection readiness without exposing credentials.
- Preview separate owner emails for any selected date without writing notifications or sending mail.
- Set the weekly summary day, overdue interval and earliest send time in Asia/Kolkata. Due-date reminders always trigger on the date itself, including weekends.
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
6. After the test and rules are accepted, switch the scheduler to live mode and enable email rules. The local Windows setup below installs the approved schedule; saving rules in the web UI alone does not install it.

References: [Graph sendMail](https://learn.microsoft.com/en-us/graph/api/user-sendmail?view=graph-rest-1.0), [Exchange application RBAC](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac), [MSAL client credentials](https://learn.microsoft.com/en-us/entra/msal/python/advanced/client-credentials).

## Server configuration

Optional nonsecret file: `SVNT_DATA_DIR/pending-mail.local.json`. It can hold `sender`, `tenant_id`, `client_id`, `internal_domains` (comma-separated) and `base_url`. Corresponding environment variables override profile fields. The Python transport reads the secret, sending switch and mode only from its process environment. The Windows launcher/job can load a separately encrypted mail credential into that environment. Existing Microsoft sign-in credentials are never reused.

| Variable | Meaning |
|---|---|
| `SVNT_PENDING_MAIL_SENDER` | Approved sender mailbox |
| `SVNT_PENDING_MAIL_TENANT_ID` | Single-tenant directory UUID |
| `SVNT_PENDING_MAIL_CLIENT_ID` | Dedicated mail application UUID |
| `SVNT_PENDING_MAIL_CLIENT_SECRET` | Secret value from protected service configuration |
| `SVNT_PENDING_MAIL_INTERNAL_DOMAINS` | Comma-separated allowed company email domains; defaults to the sender's domain |
| `SVNT_PENDING_MAIL_BASE_URL` | Staff-accessible HTTPS address; unsafe/missing/localhost URLs are omitted from messages |
| `SVNT_PENDING_MAIL_ENABLED` | Set to `1` only after authorization to permit transport calls |
| `SVNT_PENDING_MAIL_MODE` | `test` (default) allows only explicit UI tests; `live` additionally allows scheduled emails |

Restart the server after changing its environment. Set the same protected environment for the scheduler's process. The local main platform uses port 8000; the separate port 8017 acceptance site and its data are not configured by this change. A localhost link is unusable on staff members' computers, so it is not included in emails.

## Scheduling and operations

An existing `SVNT_DATA_DIR/mail-paused` file blocks all Finance Outlook sending, including UI tests, and receivables SMTP delivery. This pause survives server restarts, credential setup and changes to reminder policies. While paused, disable email tasks and each module's email policy as well. Remove the pause file and re-enable only the requested policies/tasks after the user explicitly authorizes resumed testing or delivery; availability of updated data alone is not authorization. Sender configuration, credentials, CC recipients and delivery history are preserved.

Use the main installation's Python environment and data directory. A plain invocation queues records only; `--preview` is read-only. Only `--deliver`, enabled rules, server authorization/live mode and the configured sending window together permit scheduled email submission.

```powershell
python manage.py pending_billing_reminders --preview
python manage.py pending_billing_reminders --preview --date 2026-11-06
python manage.py pending_billing_reminders
python manage.py pending_billing_reminders --deliver
```

Run the job every calendar day at or after 09:30 Asia/Kolkata. It selects which types apply that day. For each record, overdue follow-ups occur on days 5, 10, 15, etc. after its earliest overdue billing/follow-up date. Changing either date invalidates queued alerts and recalculates future eligibility. Closing a record stops all three types. Records with no dates can appear in the weekly summary but do not generate date alerts. The old upcoming/stale/repeat/weekday-only fields are retained for history and no longer control scheduling.

For the local Windows installation, run from your usual Windows account:

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "B:\svnt-finance-platform\setup-pending-mail.ps1"
```

This prompts for the reminder app secret VALUE with hidden input, stores it using Windows DPAPI under `var/credentials/pending-mail-secret.dpapi.json`, restricts the credential directory to your Windows account and SYSTEM, enables the approved Friday/5-day rules, and registers **SVNT Finance Pending Billing**. The daily task starts tomorrow at 09:30, runs hidden under the same signed-in Windows user and never sends during setup. It requires Windows timezone **India Standard Time**, the computer on and that user signed in. It does not require the web server or browser to be open. `-PrepareOnly` registers the task disabled without requesting a secret or changing the database rules. Do not run the setup script from the separate acceptance-test installation.

The task uses `scripts/run-pending-mail.ps1`, which loads only the mail application's encrypted credential and records execution counts in `var/pending-mail-job.log`. Run it with `-Preview` for a read-only current-day check. `start-microsoft.ps1` also loads this saved mail credential on the next server start so the settings page reflects the connection. Rotate an expired secret by running setup again. No secret belongs in Git, JSON profiles, chat, command arguments or logs.

Windows can start a missed job later the same day. The application uses the current date; it does not send catch-up emails for earlier dates when the computer was off. A missed overdue checkpoint waits until the next eligible five-day checkpoint, and a missed weekly summary waits until the next summary day. Use an always-on service host if those gaps are unacceptable. Changing the UI send time also requires moving the Windows task time to match; an earlier task will not deliver before the policy time. Disable the Windows task or uncheck email delivery in Reminder settings to pause sending.

Emails are unique by owner, calendar day and type. Repeated runs cannot resend a claimed attempt. New records or due-date changes after that owner's email was sent are visible in the app but cannot cause a second email of the same type that day. Pending emails are revalidated before submission. Stale dates, removed access, reassigned records, changed recipient addresses and disabled rules suppress or defer delivery. Legacy pending combined summaries are suppressed during migration; accepted mail history is retained. Test submissions have a unique form request key to prevent repeated POSTs from sending duplicates.

Statuses: `pending`, `sending`, `accepted`, `blocked`, `failed`, `uncertain`, `suppressed`. HTTP 202 means accepted for processing, not inbox delivery. There is no invented delivered/read status. Microsoft request references and exact submitted text are retained for investigation. Timeout, process interruption or server errors may leave an uncertain outcome; do not automatically retry. Check Sent Items/message trace before any manually authorized resend. No retry button, external escalation recipients, automatic customer emails or WhatsApp delivery is included.
