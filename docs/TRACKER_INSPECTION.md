# Inspection and accepted decisions

Inspection date: 2 November 2026.

The user confirmed the existing local SVNT Finance codebase as authoritative and approved a separate tracker module. Receivables administrators have full tracker control; the team manages all records, assigned people view/log follow-ups on their assignments, and management views all records. The user requested a new GitHub repository. The repository is intended to be private and to contain source/documentation/synthetic fixtures, not real financial data or credentials.

## Observed platform

The existing application uses Django, Waitress, SQLite, explicit Django module permissions and optional Microsoft Entra identity linking. Reconciliation processes bank and receivables uploads synchronously and keeps runs scoped to their owner. The inspected email backend was a dummy backend, and no reminder scheduler or WhatsApp provider existed. Production server details and real sign-in were not verified.

## Observed workbook

- Receivables: 884 detail rows, 30 columns; one trailing space in the sheet name.
- Retentions: 278 detail rows, 18 columns; two trailing spaces in the sheet name.
- Summary uses pivot caches. Its dates differ from the filename, and its receivables total differs from the detail total. Do not use it as transaction truth.
- Note contains an invoice already present in receivables; preserve as an exception/reference row.
- 812 receivable due dates are missing; 15 additional due-date cells contain text, including durations and written dates. 798 records have neither email nor phone, and 853 lack a follow-up date.
- All 278 retention due dates, statuses, follow-up dates and remarks are blank. 23 retention invoice references are missing, and 11 receipt dates contain numeric zero.
- No repeated full receivable invoice references were found. Three retention invoice-key pairs require review; different vouchers or years may explain them.
- Receivable amounts can already be net of receipts. Basic/GST formulas often derive from the remaining balance. Some retention amounts are also net calculations. Never deduct historical receipts again or infer original invoice amounts.

No real customer rows, workbook, local database, identity credentials, or generated financial reports are included in this repository. Exact source values remain available during an authorized import preview within the protected application database.

## Defaults adopted

Imported balances are unconfirmed snapshots with an unverified as-of date. Valid imported due dates also require explicit verification. Incomplete records remain visible. Source salesperson names do not auto-link users. Ambiguous terms do not calculate due dates. Summary, Note and total/header rows remain auditable references. Source financial data never overwrites a user-edited record.

Notifications are internal, disabled by default, and configured independently from customer drafts. Escalation is disabled until rules and recipients are chosen. Server deployment, real message sending, MIS and changes to reconciliation behavior are out of scope for this implementation.
