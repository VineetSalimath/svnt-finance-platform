Build a server-hosted internal Receivables and Retention Tracker for SVNT Infotech.

## What we are trying to solve

We currently use a spreadsheet to track receivables and retentions. The receivables team and I need a shared web app that runs on our server, keeps the records in a database, and helps us follow up consistently.

The tool should:
- Show the team what is due, overdue, awaiting follow-up, or missing information.
- Let authorized users add new receivables directly, update existing records, and record follow-up outcomes.
- Run scheduled checks in the background and notify the responsible internal people by email or WhatsApp when action is due.
- Help the receivables team and me monitor whether the assigned person followed up and what the customer said.
- Track retentions separately because their release dates and follow-up conditions may differ from invoice receivables.

The internal notification is the first priority: “This item needs follow-up. Contact the customer and update the tracker.” Customer-facing reminder messages are a separate capability. Do not automatically send payment demands to customers as part of the initial build.

This is a new module. The platform already has a financial reconciliation module. Inspect it and the rest of the repository to understand the environment, but do not assume this tracker belongs inside it or change its behavior. MIS and bank-position reporting are future work and are out of scope.

## Workbook provided

Use the uploaded workbook “Total Receivables & Retention details as on 21-10-2026 (3).xlsx” as a migration reference. It has these sheets:
- `Summary`: customer-level outstanding and retention summaries.
- `Total Receivables`: invoice-level records.
- `Total Retention`: retention-level records.
- `Note`: a small note/exception area.

The receivables sheet contains fields including customer, customer code, company name, invoice number/date, basic value, GST, outstanding amount, amount received/date received, TDS, retention, miscellaneous charges/remarks, LD, salesperson/PM, PO number/date/type, payment terms, due date, days outstanding, customer contact name/email/phone, WCC, status, follow-up date, and remarks.

The retention sheet has different accounting and release-related fields. Keep retention as a distinct record type; do not force it into the receivables fields or assume its due date is the invoice due date.

The workbook is incomplete. Blank cells and placeholders such as “-” mean missing data. Preserve the source workbook. During import, do not silently discard rows, merge customer names, infer missing facts, overwrite tracker edits, or treat the Summary sheet as the transaction-level source of truth. Identify likely duplicates and data-quality issues for review.

## First step: inspect, then clarify

Before coding:
1. Inspect the repository, deployment setup, database, authentication/permissions, existing reconciliation module, and any email or messaging integrations.
2. Inspect the workbook’s actual headers, types, and representative rows.
3. Summarize findings, separating observed facts from assumptions.
4. Ask only questions that block a safe or correct first implementation. For details that do not block progress, recommend a default and state it.
5. Do not edit files, migrate data, or deploy until this inspection and any blocking questions are complete.

Do not assume “runs on a server” means a particular framework, database, hosting provider, or messaging provider. Recommend what fits the existing repository and server after inspection. The app must be accessible only to authorized company users.

## Core requirements

### Shared records and workflow
- Provide one shared database-backed tracker, not browser-only or spreadsheet-only storage.
- Allow authorized users to add, view, edit, assign, and close receivables.
- Allow authorized users to add and update retention records as a separate type.
- Support incomplete records, but visibly flag missing information needed for due-date tracking or follow-up.
- Give every record a stable ID and maintain an activity history for edits, assignments, payment updates, reminders, and follow-up outcomes.
- Support partial payments without losing the original invoice amount or payment history.
- Include customer, invoice/reference, project/company, financial amounts, dates, assigned PM/salesperson, internal owner, customer contact details, status, next follow-up date, and remarks where applicable.
- Let users record: who followed up, when, how they contacted the customer, the outcome/customer response, and the next action/date.
- Provide role-appropriate access for the receivables team and management. Inspect the existing auth model; do not invent a separate insecure login system.

### Due dates and reminders
- Support an explicitly entered due date.
- If payment terms can be reliably interpreted, offer a calculated date from invoice date plus terms for review. Do not silently interpret ambiguous free text.
- If a due date is missing or unreliable, flag it and do not schedule a date-based reminder.
- Configure reminder timing, such as days before due and intervals after overdue. Do not hard-code escalation assumptions.
- Run scheduled background checks on the server, even when nobody has the web app open.
- Send internal reminders to the relevant assigned PM/owner and receivables team by email or WhatsApp, based on the available authorized integrations.
- Each reminder must identify the record and requested action, and link to the tracker if accessible.
- Avoid duplicate or excessive messages. Log each attempted/sent notification and its result.
- Include escalation to management only after recipients and rules are configured.
- If WhatsApp requires an unavailable provider, business account, template approval, or credentials, implement the notification interface and email/in-app path first, then document exactly what setup is needed. Never pretend WhatsApp delivery works without a tested integration.
- Provide an in-app “needs follow-up” queue as a fallback if a notification fails.

### Customer communications
- First release: focus on internal reminders and tracking whether the customer was contacted.
- Optionally generate a customer-facing email draft from a fixed template, populated only with verified record data. Let the user review and copy it, then log the action.
- Do not send automated customer payment reminders.
- Any later direct-send feature must require a human to review and explicitly send each message, and must record recipient, sender, timestamp, and content.

### Dashboard
Show clear totals and drill-down lists for:
- outstanding and overdue receivables
- items due soon
- items awaiting an internal update
- items with no owner, missing due date, or missing customer contact
- outstanding retentions and retentions awaiting release follow-up

Allow filtering by customer, owner, PM/salesperson, type, status, due period, and overdue age. Show when the data was last updated. Make totals traceable to the underlying records.

### Spreadsheet import
- Import receivable and retention details from the provided workbook.
- Preview mappings, validation issues, and likely duplicates before saving.
- Treat blanks and “-” as missing, validate dates and amounts, and preserve original source values for review.
- Do not silently overwrite existing user-edited records on a later import.
- Record the source file/import batch and keep an audit trail.
- Support adding new records manually without requiring another spreadsheet import.

## Build stages

After inspection and any required clarification, implement in these stages:
1. Data model, access controls, and audit history.
2. Shared tracker with manual add/edit, assignment, payments, and follow-up logging.
3. Workbook import preview, validation, duplicate review, and safe commit.
4. Dashboard and “needs follow-up” queue.
5. Server-side scheduled reminders with delivery logging.
6. Email integration, then WhatsApp only if the required authorized integration is available.
7. Optional customer email drafts, tests, and operational documentation.

At each stage, summarize what changed, how you verified it, and anything still blocked. Keep MIS and the existing reconciliation module out of scope. Do not deploy or send real messages unless I explicitly ask.

## First response

Do not code yet. Inspect the repository and workbook, then report:
- what exists in the app and how the reconciliation module works
- what server, database, authentication, and notification capabilities are already present
- the workbook’s actual structure and data-quality issues
- any decisions that block stage one
- your recommended first stage