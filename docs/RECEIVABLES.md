# Receivables and retention tracker

## Scope and architecture

The tracker is a separate Django app under `modules/receivables/`, mounted at `/receivables/`. It shares the existing platform login and user identities. It does not reuse reconciliation's Run table, change matching rules, auto-post accounting entries, or implement MIS/bank-position reporting.

`WorkItem` owns common workflow fields and stable UUID identity. `Receivable` and `Retention` are separate tables using Django multi-table inheritance. Retention has its own voucher, release conditions, release evidence and verified due date. Invoice date does not determine retention release date.

`Movement` stores each payment or signed adjustment separately. `FollowUp` records actor, actual contact time, channel, customer response, next action and next date. `Activity` stores edit before/after values and workflow events. No tracker endpoint edits or deletes financial history, source snapshots or audit events. Database administrators still have direct database privileges: restrict those operationally.

## Isolated setup

Use a new checkout and separate runtime directory. Never point a development checkout at a production database. The existing Windows setup script prepares dependencies, private runtime storage, migrations and an interactive administrator account. No password or default account is shipped.

For an existing isolated environment, with protected `SVNT_SECRET_KEY` and `SVNT_DATA_DIR` already supplied:

```text
python manage.py migrate --noinput
python manage.py check
python manage.py set_tracker_role --user EXISTING_USERNAME --role admin
```

The first migration only creates tracker tables and permissions. It neither imports the source workbook nor grants tracker roles to ordinary users. Existing Django superusers retain Django's all-permission behavior. Other users must be explicitly granted a tracker role.

Run the normal platform server and open `/receivables/` after signing in. Use the existing Microsoft Entra provisioning process for company accounts. Linking an Entra identity alone does not grant tracker access. Verify real Entra sign-in before production and before disabling local login.

## Roles

| Role | Records | Payments / edits / imports | Follow-up | Roles / reminders |
| --- | --- | --- | --- | --- |
| Receivables admin | All | Yes | Yes | Yes |
| Receivables team | All | Yes | Yes | No |
| Assigned PM/salesperson | Only owner/PM assignments | No | Assigned records only | No |
| Management | All | Read only | Read only | No |

An administrator can assign existing platform users from Tracker administration. The equivalent server command accepts `admin`, `team`, `assigned`, `management`, or `none`. It changes only named tracker groups; other groups, direct grants and superuser privileges remain effective. An administrator should check those sources before claiming that access has been revoked. Account creation, disabling and Entra links remain under the existing platform identity process.

Every request checks module permission. List/detail/notification queries enforce record scope. Mutation services separately enforce write permissions. CSRF protects browser writes. Concurrent edits use a record version; a stale save or repeated payment submission fails rather than replacing a newer update.

## Financial handling

Amounts are fixed-precision INR values. Original invoice/retention amount is separate from the opening remaining balance. Unknown original amounts remain blank. A confirmed opening balance requires an as-of date. Dashboard monetary totals include only confirmed balances; unverified records remain visible and counted.

Remaining balance = opening snapshot + signed adjustments - payments recorded after that snapshot. Once any movement exists, the opening balance and its as-of date are locked. Correct errors with an explained adjustment. Overpayments and adjustments that would produce a negative remaining balance are rejected. Effective dates before the opening snapshot are rejected to prevent deducting historical receipts twice. Same-day payments still require the operator to check whether the snapshot already includes them. Closing requires a verified zero balance; users may explicitly reopen a record.

Imported receipt, TDS, retention, LD and miscellaneous values remain in the original source snapshot and are also available as editable historical accounting fields. Completing or correcting those fields creates an audit event but does not change the remaining balance. They are not invented payment events or automatically deducted from reported balances. Some workbook amounts are already net values. Verify each record before confirming its financial baseline. Do not infer original invoice amounts from the workbook's Basic/GST columns, which may be calculated from remaining balances.

Every business column from both transaction sheets has an editable field, including historical amount received/date, TDS, retention deduction, miscellaneous charges and remarks, LD, contacts, PO details, WCC and workbook status notes. The record's All record fields table highlights blanks and links directly to the relevant edit field. Source serial/row numbers remain immutable import metadata. Days O/s is displayed as automatically calculated invoice age; update the invoice date to correct it. Financial balances with payment history must be corrected through audited payments/adjustments rather than rewriting the opening snapshot.

## Import procedure

1. Upload the original XLSX at Workbook imports. Parsing does not rewrite the workbook or create tracker transactions.
2. Review mappings and batch warnings. Header matching tolerates surrounding spaces but requires the expected transaction sheets and mandatory headings. Unknown columns remain source history. Summary, Note, headings and total rows remain reference rows.
3. Inspect proposed values, original cached values, formulas, exact sheet/row locations and validation issues. Blanks and hyphens are missing, while real numeric zero remains zero. Date-only fields preserve the source timestamp in the raw snapshot. Ambiguous dates are flagged. Malformed amounts and email addresses remain in raw values and are not silently installed as valid typed fields.
4. Decide include/exclude and supply a review explanation. Bulk decisions affect only pending nonduplicate rows. Duplicate candidates require individual decisions; repeated short retention invoice numbers may represent different years/vouchers.
5. Commit only after all transaction rows are reviewed. The operation is atomic. An identical already-committed file cannot be committed again. A changed file still flags existing references for review and creates only new records, never overwriting tracker edits.
6. Verify balances/as-of dates, customer contact, due dates and internal assignments. Source salesperson names do not automatically become authenticated user assignments. Imported status text remains uninterpreted history, not an automatic close instruction.

The database retains batch SHA-256, filename, mappings, each nonempty source row, cached values and formulas, review decisions and import activity. Preserve the original workbook under company document retention controls; it is not uploaded to GitHub. Reports and reconciliation's short-lived file cleanup do not delete tracker records.

## Due dates and follow-up

Users enter and explicitly verify due dates. Only unambiguous terms such as `30 days from invoice date` produce a suggestion; the date is never silently applied. Delivery/installation milestones, PDC terms, split percentages and bare `30 DAYS` need review. Missing or unverified due dates are excluded from due-date reminders. An explicitly scheduled next-follow-up date can still trigger an internal update request.

The overview filters customer, owner, assigned PM, record type, status, verified due period and overdue age. Every metric links to its underlying visible records. It reports confirmed monetary totals separately from records needing balance review. The action queue includes incomplete records even when no date-based notification can be scheduled.

Log what the customer said and the next action/date after contacting them. Customer drafts use a fixed template and require the operator to verify the recipient and displayed balance. Draft creation logs actor, timestamp, recipient and content. Copying/sending happens in the operator's email client; log the actual contact afterward. There is no customer send endpoint.

### Follow-up frequency and date revisions

The record page displays total contacts, contacts in the last 30 days, the last contact time, days since that contact, and the average interval between contacts. These use actual contact timestamps, not the time a user entered a historical note. The contact history also shows entry timestamps and the interval since the previous contact. Histories are paginated and retained.

Every due/release date and next-follow-up date set, change or removal has an append-only DateChange event with previous date, new date, actor, server timestamp, reason and source action. Changing dates through Edit requires an explanation. Logging a real follow-up uses its next-action text as the reason. Change next follow-up date is a separate action available to authorized assigned staff; rescheduling does not fabricate a customer contact or increase contact-frequency metrics. Stale submissions are rejected and roll back both date changes and history.

An upgrade recovers old date revisions only where the old audit/source evidence supports them. Unknown previous dates are labelled unknown. A current date without adequate historical evidence is captured as an upgrade baseline, with its original update time explicitly unknown; baselines do not count as actual date revisions. Original import snapshots and all pre-upgrade activity events are retained.

## Server-side reminder checks

Configure timing and internal recipients in Tracker administration. Policy defaults to disabled. Team and escalation recipient selection requires all-record visibility; the scheduler and sender recheck recipient access. Escalation requires both explicit recipients and an enabled rule. No customer contact address is used as an internal recipient.

Run this as the same restricted service identity and with the same protected environment/database settings as the web process:

```text
python manage.py tracker_reminders
```

This command runs independently of a browser, creates in-app notifications, and queues email only when the policy enables email. It sends no email without `--deliver`. Schedule it using the server's supported service scheduler. Templates for Linux and Windows are provided in `deploy/`; they are not installed automatically. Confirm server OS, hosting and concurrency before activating them.

For approved email delivery, enable the policy, configure the variables below, and explicitly schedule:

```text
python manage.py tracker_reminders --deliver
```

One notification per record/recipient/channel/day is enforced by a database constraint. The configured overdue and follow-up intervals determine which dates are eligible. A delivery attempt claims a pending message once; another worker cannot send the same row. Access changes, closed records, changed due conditions and stale dates suppress delivery. In-app notifications and the action queue remain available if email is blocked or fails.

`sent` means the SMTP server accepted the message, not proof of inbox delivery. A timeout may occur after SMTP acceptance. Such attempts are marked `uncertain` and are never automatically retried. A process interrupted after claiming a message may leave `sending`; investigate provider logs and audit history before arranging a manual resend. This design favors avoiding duplicate financial reminders over automatic retry. The next independently scheduled interval is a new notification.

## Email configuration

Use an authorized company SMTP relay/account. Supply these through the protected service environment, never Git or chat:

| Variable | Purpose |
| --- | --- |
| `SVNT_TRACKER_EMAIL_ENABLED` | `1` to allow the SMTP transport; absent/`0` blocks it |
| `SVNT_TRACKER_SMTP_HOST` | Authorized relay hostname |
| `SVNT_TRACKER_SMTP_PORT` | Port, default 587 |
| `SVNT_TRACKER_SMTP_TLS` | STARTTLS, default `1` |
| `SVNT_TRACKER_SMTP_SSL` | Implicit TLS, default `0`; select exactly one encrypted mode |
| `SVNT_TRACKER_SMTP_USER` | Relay username if required |
| `SVNT_TRACKER_SMTP_PASSWORD` | Relay credential if required |
| `SVNT_TRACKER_EMAIL_FROM` | Approved sender address |
| `SVNT_TRACKER_BASE_URL` | Approved HTTPS platform base URL for record links |

Internal recipients come from active authorized platform users and their email fields. Microsoft login scopes do not authorize sending email. The tracker SMTP transport is separate from the reconciliation module's dummy email backend. Real SMTP delivery and authorization must be tested with an explicitly approved internal test recipient before enabling scheduled delivery.

## WhatsApp setup still required

`WhatsAppTransport` intentionally returns `blocked`; no provider delivery is claimed. Before implementation/activation, select an authorized WhatsApp Business provider, provide the business account/sender number, obtain internal recipient phone numbers and required consent, obtain approval for the internal follow-up template, configure credentials in the server secret store, and agree on webhook authentication and delivery-status handling. Implement and test that adapter using the same durable notification record, recipient access checks and idempotency controls. Do not map customer phone fields to internal recipients.

## Operations and production boundaries

Use the current SQLite setup for isolated acceptance testing. PostgreSQL is a supported platform configuration option but requires its pinned driver and migration/concurrency tests before production adoption. Do not switch the existing reconciliation database implicitly. Choose production database and worker scheduling with the server owner after confirming concurrency, OS, backup and service requirements.

Back up the database and signing secret using company-approved controls. The existing SQLite backup helper is available for local use; PostgreSQL requires a separately tested backup/restore procedure. Include tracker audit/import history in backup retention. The source package deliberately excludes runtime databases, uploaded files, secrets and private account mappings.

Before deployment: verify HTTPS and office/VPN access, real Entra sign-in and each role, protected runtime directories, database backup/restore, scheduler recovery, approved internal email delivery, time zone (Asia/Kolkata), and an agreed source balance review. No live server deployment, SMTP delivery or WhatsApp delivery was performed during this implementation.
