# Receivables upload and paste updates

Both Excel uploads and tab-separated cells copied from Excel use the same parser, matching, review and commit services. Either `Total Receivables` or `Total Retention` may be uploaded alone. Paste requires a chosen record type and header row. No import queues or sends email.

## Identity and review

- The existing WorkItem UUID is the permanent primary key; updates never replace it. Optional `Record ID` targets an existing record of the correct type. Unknown, malformed or cross-module IDs cannot create records.
- Without Record ID, match by record type, normalized company and invoice/reference. Retention additionally uses the voucher when supplied. Multiple matches, company-less legacy candidates and conflicting identity fields are held for review. Reused invoice numbers across financial years require explicit identity review; the importer does not guess a new fiscal-year key.
- New rows require company, customer, reference and opening balance; new retention rows also require voucher number. ERP immutable document IDs are not yet available and must not be inferred from row numbers.
- Preview distinguishes create, update and unchanged, showing current/incoming fields. Approve valid rows together; invalid values, unknown columns and duplicate candidates stay pending. Individual approval applies only successfully parsed fields. Blocked identity/accounting plans cannot be overridden in import review.
- Exclude unresolved rows with a reason, then apply the reviewed rows. Correct exclusions later in a new upload or paste. Missing records are never deleted or closed. Blank/omitted cells preserve fields; zero is a value. Clear fields intentionally on the record form.
- Exact committed input hashes are rejected. Changed or reordered input is matched again. At most one included row can target a given record/business key per batch.

## Accounting and history

- Opening balance remains provisional until verified. Historical received amounts are descriptive and never generate payment movements or reduce the opening amount again.
- A changed opening balance or snapshot date is blocked once platform payments/adjustments exist. Reconcile the reported balance with an audited adjustment after reviewing those movements.
- Replacing an already dated balance requires a snapshot date. Older snapshots are blocked. Financial updates reset balance verification; changed due dates reset due-date verification. Closed financial records and Pending Billing invoice identity/basic-value links require separate review.
- Source remarks and follow-up dates cannot overwrite later platform edits. Owner, salesperson account, status and assignments are not changed by source text fields.
- ImportRow now has a many-to-one protected FK to WorkItem. Every original source row, formula, decision, before/after plan and target version is preserved. Record detail lists all import source snapshots. Date changes use the existing DateChange audit history.
- `Record Version` optionally detects a stale exported sheet. Every preview also captures target version and fields; if matching or values change before commit, refresh validation and review again. Commit is atomic. A seeded ImportLock serializes import commits across batches, and existing record updates use optimistic version claims. This does not impose a database uniqueness constraint on manually entered invoice numbers.

## Examples

For new receivables, use `Company Name`, `Customer`, `Invoice No.`, `Outstanding Amount`, plus any existing mapped columns. For partial updates, use `Record ID`, optional `Record Version`, and only changed columns such as `Mail ID` or `Due date`. Dates should use YYYY-MM-DD. Unknown new columns remain raw source history and need mapping review before they become reportable fields.

Migration 0004 preserves existing staged batches and source rows. Older previews require Refresh validation before approval. It adds input type, optional snapshot date, JSON review plans, a shared import lock and a nonunique WorkItem source FK. It does not import staged data or change financial records. Broader ERP source identities, shared masters, report views and SQL query tuning remain separate architecture work.

All email remains paused through the existing global mail gate, disabled scheduler and disabled policy flags. This feature does not change those controls.
