# Assigned billing reminders and replies

Implemented 4 November 2026. Installation does not authorize activation. All current sending remains paused, the reply-sync marker is absent, and the Windows reply-sync task is installed disabled.

## Reminder delivery

Friday summaries remain owner digests. Assigned due-date and five-calendar-day overdue reminders use one project per email thread. Every assigned person/team is in To; the owner, Vineet and Sampath are included, with duplicate addresses removed. A project/purpose/date dedupe key prevents repeated submissions. Assignment identity, addresses, owner, sender and trigger dates are captured when queued and checked again at submission. Revoked permissions, changed assignments, rescheduled dates, closed/sample scopes and Accounts review holds suppress stale emails. Uncertain/sending attempts are never automatically resubmitted. Graph acceptance is not proof of inbox delivery.

The subject includes an opaque delivery reference, and the message includes x-svnt-delivery-id. Sent Items is read to record the actual Internet message ID and conversation ID because Graph sendMail returns no message body. The reference alone does not authorize updating a project.

## Automatic reply capture

Read-only Graph delta sync tracks Sent Items first, then Inbox. It uses immutable provider IDs, persistent per-folder cursors, bounded pages and idempotent reply records. Failed pages retain the preceding cursor. No synchronization occurs while `var/mail-paused` exists or `var/pending-reply-sync-enabled` is absent. The scheduled wrapper checks these gates before loading a credential. No Graph test is performed during installation.

An automatic update requires a reference to a known sent email (or an already linked reply), the matching conversation, one project, and a sender among its current To/CC recipients. Subject-only matches and uncertain or changed recipients go to **Reply review** for an administrator. Automatic replies, bounces, drafts and duplicates do not advance follow-up dates. Only unquoted text is used; escaped text and an Outlook source link are displayed. No email instructions execute application actions.

Matched replies are dated history events with sender, original text, source and received timestamp. The displayed date uses Asia/Kolkata. Only a newer reply advances the current last-follow-up date/note; later manual follow-up logs are preserved. A reply date is evidence of an email response, not an assertion about when a meeting happened. Existing remarks are retained separately.

Standalone **done**, **billing done**, **invoice raised**, **billing completed** and **invoicing completed** reports request **Accounts review**. Negated, partial, future, hypothetical and question forms are treated as ordinary progress updates. Classification is conservative and may need human review; it never reduces balances or closes a project. During Accounts review, manager due/overdue chasers stop. The project remains in Friday summaries, pending totals and the Accounts review queue. Accounts links/reconciles invoices using the existing guarded workflow, records its review outcome, and closes only at verified zero balance. Clearing a review hold on an open record resumes its normal reminder eligibility; dates are not fabricated.

Inbox rules that move replies to other folders must be accounted for before activation; this release monitors Inbox and Sent Items only. Mailbox sync requires the computer on and the configured Windows user signed in. A newly received reply can wait until the next check. Graph cursor expiry currently produces an actionable error; reset that folder cursor and rescan, retaining reply deduplication. Live tenant behavior must be validated in a controlled test after explicit activation authorization.

## Already verified workbook data

### Manual ERP invoice report

The **Invoice raised** action accepts ERP invoice number, invoice date and the project's supply basic amount excluding GST. Current follow-up users with project access can submit; closed/sample scopes, nonpositive amounts, future dates, duplicate invoice numbers within a scope and stale submissions are rejected. Each report retains its author, timestamp and Accounts review outcome.

Reporting places the project on the existing Accounts review hold. Queued and future manager reminders are suppressed while the hold is present; Friday summaries and pending totals retain the project. Reports do not alter opening values, verification, invoice allocations, ownership, follow-up dates or closure status. Accounts reviews the supplied details, links verified Receivables invoices or records rejection, then clears the hold. Open records with remaining supply balance resume their normal reminders when mail is enabled. Partial billing never closes the project; final closure still requires a verified zero balance.

**Confirm workbook balances** accepts a single snapshot date, record selection and verification statement. It records that confirmation once for eligible imported records without changing amounts. Unchanged reimports preserve verification and the original snapshot date. Changed financial values require a new snapshot confirmation; records with financial history continue through audited invoice/adjustment controls. Source anomalies cannot be batch-certified. This is not a requirement for managers to verify Finance data repeatedly.

Vineet confirmed the current imported workbook totals as of **4 November 2026**, excluding Sridhar. Apply that confirmation only to the eligible non-Sridhar imported records; retain source/audit evidence and leave excluded workbook rows untouched.

## Grant read access to billing only

From Windows PowerShell, signed in with the Exchange administrator account:

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "B:\svnt-finance-platform\scripts\authorize-billing-replies.ps1"
```

The script reads the already configured app ID from `var/pending-mail.local.json`, finds the existing Exchange service principal, and reuses **SVNT Finance Billing Mailbox** only after verifying its literal filter and recipients contain exactly billing@svntech.com. It adds **Application Mail.Read** and checks `Test-ServicePrincipalAuthorization`. Expected: `Application Mail.Read / SVNT Finance Billing Mailbox / True`.

Do not add tenant-wide Graph Mail.Read or Mail.ReadWrite in Entra for this workflow. Entra grants and Exchange RBAC grants are additive. This script does not revoke or change other app grants, Rehman's scope, credentials, schedules or pause files. Exchange authorization can take time to propagate to Graph; successful PowerShell scope validation is not a live mailbox-read test.

## Operations while paused

Safe local previews: dashboard, record recipient previews, reminder-settings date preview, Reply review and Finance snapshot review. `scripts/run-pending-replies.ps1` exits before any mailbox access while paused. `setup-pending-reply-sync.ps1` creates/replaces the five-minute Windows task in the **Disabled** state only. It creates no enable marker and never removes the global pause.

Activation remains a separate, explicitly authorized step after read permission is verified and one controlled real reminder/reply round trip is reviewed. Historical unsent queued reminders are date/recipient checked; do not manually reset uncertain or interrupted sends.

References:
- https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac
- https://learn.microsoft.com/en-us/graph/api/user-sendmail?view=graph-rest-1.0
- https://learn.microsoft.com/en-us/graph/delta-query-messages
