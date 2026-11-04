# Pending Billing

Originally developed on branch `feature/pending-billing`, based on `52ab102`, in `B:\svnt-pending-billing`. The Git source is `B:\svnt-finance-tracker`; the local platform installation is `B:\svnt-finance-platform`. The two copies matched at initial inspection. The initial development work used an isolated test database; platform integration is a separate, user-requested step.

## Platform integration

Pending Billing is registered alongside Receivables and Bank reconciliation on Finance home. Existing active platform superusers automatically see and can open all three; no new account or password is required. Ordinary module roles keep their explicit permissions. Platform sign-in and existing Receivables/reconciliation workflows are unchanged.

Integrate the tested source through Git, back up the existing platform source/database, apply Pending Billing migrations to the platform's own database, and restart its existing launcher. Never replace the main database with the development database. Real test imports and the synthetic example are not included in a code merge; transfer of test data requires a separate explicit instruction. The `start-pending-billing.ps1` launcher is only for the isolated acceptance environment; the integrated module uses the normal platform launcher and port.

## Current scope: pending supply billing only

The user clarified that this tracker covers **supply billing only**, for both Supply and SITC project lists. This supersedes the earlier assumption that SITC service billing also needed tracking. The dashboard, verification requirements, invoice links, adjustments, review queues and closure now use only supply values. SITC service PO basic remains reference information. No service-invoice history or service verification is required, and supply closure does not assert completion of the entire SITC project.

No stored service values, import provenance or prior history were deleted. Earlier service allocations, if present, remain available in detail/history and still count against the source invoice's total allocation cap, but are excluded from supply totals and period reports. New service links/adjustments are rejected in both forms and business services. The obsolete service-history warning is suppressed in current review screens without rewriting original import issues.

The local test view still has 182 business records and the same supply amounts. Only one supply balance is unknown; there is no longer a service-pending total or 78 service-verification tasks. Existing Receivables and reconciliation behavior is unchanged. This correction needs no database migration or financial-data update.

Supply-only verification: **221 tests and 15 subtests passed**, including 30 Pending Billing tests. The running default dashboard and SITC-filtered page were checked over authenticated HTTP after restarting the single visible local test server. They show 182 and 78 records respectively, with supply amounts only. System and migration-drift checks passed.

## Current local acceptance version

At the user's subsequent request, the local test database at `var/development/db.sqlite3` now contains all 182 detailed workbook rows, retained as unverified records with their source provenance, plus the original synthetic sample. The initial inspection/build notes below describe the earlier read-only stage.

The dashboard now shows imported and provisional amounts without requiring records to be marked verified merely to see their balances:

- Workbook pending supply at import: **INR 324,665,213.92** across 182 source rows. This is a historical snapshot and does not change with later allocations.
- Calculated supply pending, known portion: **INR 328,636,494.92** across 181 rows. All these calculated balances are provisional. Supply row 87, project `0342`, has a blank invoice amount, so calculated pending is unknown; its workbook-reported INR 11,000 remains visible separately.
- Difference on the 181 comparable rows: **INR 3,982,281.00**. This corrects the earlier arithmetic description of the row-104 discrepancy. Missing amounts are excluded from both sides of the comparison rather than treated as zero.
- SITC service PO values are reference only. Service pending is outside the tracker’s scope, following the user’s clarification.

Migration `0003_scope_is_sample` adds an explicit sample marker. Only the existing synthetic scope was marked in the local test database, with an audit entry. It is hidden from default records, totals, breakdowns, action queues and invoice-period amounts. “Include sample records” restores it for testing; it was not deleted. The default count is 182 records, not a count of verified unique projects; six possible duplicate source rows remain flagged and included in provisional/snapshot amounts.

Rows show supply PO, invoiced and calculated pending values with explicit Provisional, Verified or Unknown labels and Indian currency grouping. The table sorts largest calculated pending amounts first. Source statuses such as Completed and Short Closed are displayed with “Closure needs review”; they do not trigger automatic closure. There are 62 rows missing both source and operational status, with 61 source closure labels awaiting review. Billing actions are separate from the expandable Data review queue.

Before the update, a SQLite backup was saved under `var/development/backups/`. Verification compared all pre-existing Scope columns and Receivables/webapp tables against that backup: original values were unchanged. Full regression checks passed **217 tests and 15 subtests**; after refining incomplete-row comparisons, the final Pending Billing suite passed **27 tests**. System checks and migration drift checks passed. Authenticated HTTP checks against the running server verified both default and sample-inclusive views and the exact amounts above.

Use `start-pending-billing.ps1` and keep its visible PowerShell window open. The launcher now refuses an already-used port. An obsolete hidden test server was stopped during the update so a single visible test instance serves port 8017. Browser screenshot/layout verification remains unavailable due to the previously recorded browser-tool runtime error; live HTML responses and workflow tests were verified.

## Inspection and module boundary

The app is Django 5.2 with server-rendered templates. `svnt/modules.py` registers modules and their access permissions. `svnt/urls.py` mounts namespaced routes. Shared authentication supports local accounts and Microsoft Entra identity links, server-side sessions, CSRF protection and explicit module access.

SQLite is the default database. PostgreSQL configuration exists in `svnt/settings.py`; its driver and server must be provisioned for that environment. Existing background operations are management commands, not an installed Celery worker or scheduler. Receivables has an internal reminder queue and opt-in SMTP transport. SMTP is disabled by default; no WhatsApp provider is connected. No live transport configuration or credential values were inspected or changed.

Receivables lives in `modules/receivables/`, with a `WorkItem` base and `Receivable` / `Retention` records, movements, follow-ups and its own audit/import/reminder tables. Its balance remains opening remaining balance plus adjustments minus payments. `Receivable.basic_value` is available separately from GST and outstanding balance.

The user's Financial Reconciliation module is named Bank reconciliation in this repository. Its views and routes are in `modules/bank_reconciliation/`, the calculation engine is in `reconciliation/`, and existing run storage remains in `webapp/`. No files in those directories or `modules/receivables/` were changed.

The only shared code changes are:

- Register `PendingBillingConfig` in `svnt/settings.py`.
- Mount `/pending-billing/` in `svnt/urls.py`.
- Register the home-page module entry and its own permission in `svnt/modules.py`.

Pending Billing owns its models, migrations, services, forms, import parser, reminder command, tests and template styles. Styles are scoped to `.pending` and do not modify the shared stylesheet. `receivables_gateway.py` is the narrow, read-only integration with the Receivables models and visibility policy. No signal, existing job, calculation or notification transport is modified.

## Workbook inspection, 3 November 2026

Source: `C:\Users\vinee\Downloads\DEMO 24-27 (1).xlsx`. Inspected cached values and formulas without editing the workbook or importing its records into a database.

| Detail sheet | Rows | Supply PO basic | Recorded supply invoices | Reported pending supply |
|---|---:|---:|---:|---:|
| Supply Project List | 104 | 607,899,693.06 | 353,082,808.78 | 250,834,603.28 |
| SITC 26-27 Project List | 78 | 188,773,899.08 | 114,943,288.44 | 73,830,610.64 |
| Total | 182 | 796,673,592.14 | 468,026,097.22 | 324,665,213.92 |

All amounts above are INR. The heading and formulas support a basic-value basis. SITC also contains service PO basic of INR 28,238,605 and total PO basic of INR 217,012,504.08. It has no service-invoice column, so service pending cannot be determined from this workbook.

Both lists have project reference, year, company, PO date, customer, project name, salesperson, type, status, follow-up person/date, expected closure date, overdue/day-count fields and remarks. Supply spells the year header `Finacial Year`, which is recognized explicitly. SITC has service and supply PO components, supply invoice basic, and `Remarks by Project Managers`. Supply's `Column1` has no reliable semantic label and is retained as source-only data. Neither list has a separate Customer PO Number column or a next-follow-up date. Names are preserved as source text and are not silently matched to application users.

Data-quality findings:

- `New Consolidated!A4` shows 182 rows, not a proven count of unique projects. Three project references each repeat twice: Supply rows 42/48 and SITC rows 25/36 and 26/37.
- `New Consolidated!K4` is INR 324,665,213.92, consistent with the two detail balance columns. It is a snapshot, not the new application's live total.
- Supply row 104 has PO 31,394,084, invoiced 22,123,784 and a hardcoded pending amount 5,288,019. PO minus invoices is 9,270,300, a difference of INR 3,982,281. Preserve and review the discrepancy; do not invent an adjustment.
- The SITC detail balance formulas are supply PO minus supply invoices. The New Consolidated summary's recorded-SITC-invoices figure, 73,830,610.64, repeats the pending figure instead of the detailed invoice total 114,943,288.44. Summary sheets cannot be used as source records.
- “Completed” and “Short Closed” occur alongside balances. Neither source label authorizes an automatic write-off or closure.

The production parser read the source workbook as 182 detail rows, flagged all six repeated-reference rows and the row-104 balance discrepancy, and ignored the other seven sheets. No real records were committed. A separate Receivables workbook was not supplied or inspected; integration was verified against the existing Receivables code and synthetic records.

## Data model and financial behavior

A `Scope` has an immutable UUID. Project No is a nonunique internal reference. Each scope holds one Customer PO Number; multiple scopes can share that number, and a project can have multiple scopes for multiple POs. Each scope calculates supply billing only. SITC service PO basic is retained as reference information. Create a separate scope for a different PO rather than overloading an identifier.

For supply billing:

`pending = PO basic + signed approved adjustments − opening billed basic − new invoice allocations`

Opening billed basic is an explicit historical snapshot, with a verified as-of date. Unknown opening billing remains null, not zero. Imported balances remain unverified and excluded from totals until a user checks the component values and date and supplies verification evidence. Missing or unverified supply balances are counted prominently. Service fields do not create verification issues. The screen also shows the unverified computed balance for review.

Historical invoice links dated on/before the opening date must explicitly replace opening billed value. They reduce the amount of opening billing still awaiting invoice links, without reducing pending again. Invoices dated after the opening date count as new billing. Replacement allocations cannot exceed the remaining opening amount. A full Receivables invoice's basic value caps its active allocations across all scopes, including any preserved historical service allocations. GST, payments, retention deductions and outstanding balances are never subtracted here.

`InvoiceLink` stores a protected relationship to the existing Receivable plus its number, date, basic value and cross-references. A unique normalized company + full invoice number hash also prevents counting a duplicate Receivables row as a second invoice. `Allocation` apportions supply invoice basic to a scope. One active allocation is permitted per invoice/scope/supply, and an invoice may be split across scopes within its basic-value cap. Service and GST must be excluded from new supply allocation amounts. A selected invoice must have exact normalized customer, company and customer PO references. Candidate suggestions use exact normalized customer + PO, without automatic linking.

Reversal retains the allocation and an actor/reason audit entry. Correct a split by reversing and re-linking. Receivables source changes are flagged, and subsequent allocations against a changed snapshot are refused. Existing billing-event snapshots are never silently rewritten. If the source invoice itself was incorrect, an administrator must resolve the source and historical billing evidence before further linking; there is intentionally no automatic resynchronization or broad Receivables edit path.

Opening financial values and scope identities are locked once invoice/adjustment history exists. Signed adjustments provide audited PO revisions and short closures. A negative adjustment cannot produce negative pending. Closure requires a verified zero supply balance; closing does not discard records and does not declare SITC service work complete. Reopen through Edit when further work is needed.

Follow-ups preserve actor, date, outcome, blocker, next action and next date. Backdated logs remain in history without replacing a newer follow-up's current schedule. All tracker edits, assignment/date changes, links/reversals, adjustments, imports, roles and reminder configuration changes are audited. Optimistic scope versions reject stale edits. Invoice allocation claims serialize writes; database constraints protect duplicate links and committed-workbook hashes.

## Roles and permissions

New permissions are not granted to existing users automatically. Existing Django superusers retain normal superuser behavior.

| Role | Access |
|---|---|
| assigned | View scopes assigned as owner or salesperson; log follow-ups |
| management | View all scopes and dashboards; no editing |
| team | View/manage all scopes, invoice allocations and imports; log follow-ups |
| admin | Team capabilities plus reminder configuration |

An administrator can assign an existing platform user on the trusted server:

```powershell
python manage.py set_pending_billing_role --user USERNAME --role team
```

Use `--role none` to remove these role groups. Other groups, direct permissions and superuser status still apply. This command does not grant Receivables or reconciliation access. Selecting an invoice requires visibility under both the Pending Billing and existing Receivables policies. Creating a Receivables record opens its existing supported screen; users then return to Pending Billing to make an explicit link.

## Import operations

1. Open Workbook imports and upload an XLSX of up to 10 MB. The parser caps expanded ZIP size, file count and detail dimensions.
2. Review recognized sheets and column mappings. Only the two named detail sheets become records. Summary/total/repeated-header rows are excluded. Both `Customer PO Number` and `PO Number` map to the customer PO reference; a sheet containing both is rejected as ambiguous. Confirmation notes such as `Mail confimation`, `Mail confirmation`, `Verbal confirmation` or `Customer confirmation` in the PO field require individual review and are not bulk-approved.
3. Inspect source cells, cached values, formulas, proposed values and issues. Blanks, `-`, `Not Updated`, `N/A` and `NA` are missing. Ambiguous date strings and invalid amounts are flagged and kept in raw source data. No formula is executed by the importer.
4. Use **Approve all valid rows** to approve pending rows across every page that have complete identifying/basic-value fields, no parser/balance/duplicate issues and a safe create/update plan. Owner assignment and opening verification are post-import tasks, not reasons to review every otherwise valid row. Explicit exclusions are preserved.
5. The default **Only rows needing review** view shows pending exceptions. Inspect proposed before/after changes, approve or exclude each remaining row with a reason. Ambiguous matches and conflicts with invoice/adjustment history cannot be approved: exclude them, correct the workbook or existing record, then upload a revised file.
6. **Apply approved creates and updates** commits the entire reviewed batch atomically and opens the dashboard. Included unmatched rows create records; uniquely matched rows update in place. Financial changes invalidate supply verification and the opening as-of date; new and changed amounts appear as provisional. An identical committed workbook cannot be committed again, including under a new filename.
7. Assign application users and next-follow-up dates, reconcile discrepancies, and verify opening values and as-of dates. Workbook status does not authorize a write-off or closure.

Matching uses normalized project type, company, customer, Project No and Customer PO Number. A missing PO can be filled when the project has exactly one candidate. Exact PO matches disambiguate multiple existing scopes. A changed nonblank PO, ambiguous match, or changed company/customer on an existing project is held for correction rather than guessed. Create a genuinely distinct scope explicitly when an existing project has a new PO. Two included rows may not update the same record or create the same identity. Row order and filename are never identifiers; omitted workbook rows do not delete records. Blank cells never erase existing values.

Updates preserve UUIDs, owner/salesperson assignments, platform status, follow-up logs, blocker and next-action scheduling. Workbook remarks and dates update only if they still match the previous imported values; subsequent local edits are preserved. Opening/PO financial changes are blocked after invoice or adjustment history exists, and closed records must be reopened before financial changes. Review all proposed changes before applying.

Each import row retains raw cells, formulas, decisions and before/after audit evidence. A scope can have multiple source snapshots; its dashboard uses the latest applied snapshot. Optimistic version checks and a serialized import commit reject stale previews and conflicting imports. Use **Refresh validation and clear decisions** to rebuild matching after tracker changes; approval must then be repeated. Older saved previews also need this refresh once.

## Dashboard and reminders

The dashboard shows calculated, provisional and verified pending supply basic, record count, unknown/unverified supply balance count, missing-data and date queues, and breakdowns by project type, financial year, effective salesperson, status, customer and blocker. Every breakdown links to its filtered scopes. Internal-owner and project/customer/PO search filters are available. “Needs update” includes missing details, stale follow-ups and due follow-ups. Totals are calculated from scopes and active allocations, never from imported summary sheets.

Invoice-period totals use invoice dates, with active allocations listed for traceability. They include historical links replacing opening amounts, so they are not a period movement in pending balance. Each screen labels INR basic basis, refresh time and last record update.

Reminder rules remain disabled by default. Once enabled, three separate email types cover a Friday summary of all open assigned records, reminders on billing/follow-up due dates, and overdue follow-ups every five calendar days from the earliest overdue date. Each owner receives at most one email of each type per day. Sample and closed records are excluded. The owner needs active module access and a company email address. The Outlook integration supplies date-based read-only previews, a data-free explicitly requested test, and an auditable outbox. See [Outlook reminder setup](OUTLOOK_REMINDERS.md) for the local Windows schedule and encrypted credential setup.

Outlook sending requires a separately authorized Microsoft application, an approved sender mailbox, protected credentials and explicit test/live mode. Microsoft sign-in alone does not grant mail access. The command defaults to queue-only; `--preview` writes nothing and `--deliver` additionally requires enabled rules and live server configuration. No job is installed or real email sent during implementation. See [Outlook setup and operations](OUTLOOK_REMINDERS.md) for the Microsoft administrator checklist, environment variables, scheduling and acceptance/uncertain-outcome handling. The existing Receivables transport and reconciliation workflows are unchanged.

## Local verification and later installation

Development and tests use their own data directories. The existing platform database was not migrated. The source workbook remains unchanged. A temporary synthetic preview used `var/development`; its disposable local test account is not a production credential and the preview server was stopped after checks.

From the new checkout, use a fresh, private staging data directory and the existing project's normal secret/setup process. Never point a development checkout at the live data directory. Install the pinned project dependencies, create its `tmp`, `uploads` and `reports` subdirectories, then run:

```powershell
python manage.py migrate --noinput
python manage.py check
python manage.py set_pending_billing_role --user USERNAME --role admin
```

No new third-party dependency is required. Migrations create only Pending Billing tables and foreign keys to existing identity/invoice records. Future release installation must use the platform's existing tested release, backup and rollback process; deployment is outside this change. Do not reverse schema migrations once real module data exists without an explicit retention/export plan.

## Initial implementation stages and verification (before the supply-only clarification)

### Follow-up usability correction — 4 November 2026

Imported Remarks count as follow-up context when no later logged outcome exists. The original remarks, dates, import issues and audit history are preserved; this display fallback does not invent a discussion or copy old notes into a new event. Missing dates and missing notes are identified separately, and placeholder text does not count as a note. PM remarks are optional.

A separate next-follow-up date is optional when an expected billing date exists: the scheduler already uses that billing date for due/overdue checks. The dashboard labels that behavior without populating a date field. The missing-date queue now identifies active scopes with neither date. Generic import setup notes and resolved missing-field notes no longer appear as current problems. Known provisional balances retain their verification badge and a separate Finance review explanation; invoice linking and closure still require financial verification. No balance is automatically certified by this change.

### Reply capture design — implemented; activation paused

Assigned delivery and reply capture are now implemented. See `BILLING_REPLY_WORKFLOW.md` for the current operator guide, tested classification rules, Accounts review queue, read-access setup and disabled synchronization task. The following describes the design; mailbox access and sending remain paused.

Use project-specific reminder threads for due/overdue actions, separate from the Friday summary. Store the outbound scope UUID, recipients, Internet message ID and conversation ID. Match incoming replies against the saved thread, confirmed sender and unique scope; a subject/project reference alone is not sufficient. A summary reply covering multiple records needs explicit project references or human review, never an update to every listed project.

For a matched human reply, append its text, sender, source link and received timestamp to the follow-up history, and advance last-follow-up only when the event is newer. Display the date in Asia/Kolkata and identify it as an email response, not a claimed meeting date. Persist the mailbox/message identity for idempotence, exclude bounces and automatic replies, preserve an audit/review path, and escape/sanitize displayed mail. Uncertain sender/scope matches go to a review inbox without changing the scope. Email content is data, never an instruction to execute platform actions.

Do not infer invoice values, closure, assignment or a new promised date from arbitrary reply text. An optional explicit date can be offered as a suggested update for review. Keep the original billing due date: a reply does not make an overdue project current. Track acknowledgement separately from financial completion; avoid repeated no-response chasers after a reply without hiding overdue billing.

For the current local install, recommend periodic read-only Graph delta synchronization while the computer is on, with persisted cursors and catch-up after downtime. Monitor configured folders explicitly, because delta tracking is per-folder. A hosted deployment could use renewable webhooks plus delta recovery. This needs mailbox-scoped read permission for billing@svntech.com; Rehman's Mail.ReadWrite grant does not cover billing. Do not change permissions, enable sync, create schedules or resume mail as part of this proposal. Complete assignment-aware outgoing delivery first so reply correlation has a reliable origin.

References: https://learn.microsoft.com/en-us/graph/delta-query-messages and https://learn.microsoft.com/en-us/graph/api/resources/message?view=graph-rest-1.0

1. Inspected the two local source copies, module boundaries, Receivables model/services, reconciliation entry points, database/auth/job infrastructure and the attached workbook. Reported the plan before coding; no blocking implementation question remained.
2. Added the isolated app, UUID scopes, component values, invoice allocations, adjustment/follow-up/audit/import/reminder models, migrations and explicit roles. Django system checks pass, and fresh migrations succeeded in an isolated synthetic database.
3. Added search/list/detail, manual creation/editing, assignment, closure, follow-up logging, history and optimistic edit conflicts. Incomplete records remain possible with visible issues.
4. Added the read-only Receivables gateway, exact candidate suggestions, explicit confirmation, partial/multiple/split allocations, opening-value replacement, reversals and source-change warnings. Tests prove the Receivables records, movements and audit entries are unchanged by linking.
5. Added preview, row validation, duplicate review, atomic commit, provenance and repeat-import protection. Real workbook parsing was read-only and recognized 104 Supply + 78 SITC rows; no source records were committed.
6. Added component totals, invoice-period allocation detail, all required breakdowns and missing/stale/date queues. Tests check filters, unknown exclusions and period traceability.
7. Added module-specific configurable reminders, a queue-only command, deduplication and internal recipient access checks. Tests assert no mail transport is invoked. No real reminder was queued or sent.
8. Added module and integration tests plus this operational guide. See the final verification record below.

Final verification on 3 November 2026: **211 tests passed, plus 15 subtests**, including 20 Pending Billing tests and all pre-existing Receivables/reconciliation tests. The full suite completed in 46.99 seconds. Its one warning is the existing MSAL test's recommendation for `response_mode='form_post'`; no authentication behavior was changed. `manage.py check`, `makemigrations --check --dry-run` and `git diff --check` passed. A final path-scoped Git diff confirmed no changes to Receivables, Bank reconciliation, the reconciliation engine or webapp. The original tracker checkout remained clean. The synthetic preview listener was stopped and its disposable account disabled.

Visual QA could not be completed: the in-app browser failed with `failed to prepare MXC sandbox: permission path cannot be represented losslessly`, and the Computer Use fallback also exited during initialization. Django rendering, POST workflows and authorization are checked by automated tests, but a human browser/layout acceptance pass remains necessary before release. PostgreSQL concurrency and a live Microsoft sign-in/provider environment were not exercised.
