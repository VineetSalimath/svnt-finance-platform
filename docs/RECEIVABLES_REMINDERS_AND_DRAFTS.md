# Receivables and retention reminders and customer drafts

The template was informed by Rehman's payment and retention reminders visible in Vineet's Outlook on 3–4 November 2026. Common elements were a short request, a customer-specific statement table and Rehman's signature. The implementation uses neutral wording instead of copying case-specific claims about missing responses, prior correspondence, attachments or deductions. It never uses internal remarks in customer mail. Customer-specific email contents and addresses are not seeded from that mailbox research.

## Internal schedule

- Friday summary, due-date reminders, overdue follow-ups on days 5, 10, 15 etc. Separate digests by purpose. A Friday can produce a summary and a distinct due/overdue digest.
- Daily check at 09:30 IST. Internal reminders use verified payment/release due dates and internal next-follow-up dates. If both are overdue, the earliest overdue trigger anchors the 5-day cadence, matching Pending Billing.
- Recipients are current owners/salespeople and approved policy team members with access. Optional escalation requires explicit manager configuration. Follow-ups CC only the project owner, deduplicating To/CC; different owners get separate follow-up digests to avoid sharing their records. Summaries are grouped by recipient and include only accessible records.
- The policy, Windows task and global mail gate remain disabled/paused. `configure_receivables_reminders` only configures a disabled policy. `setup-receivables-schedule.ps1` only installs a DISABLED task. Neither sends or queues mail. The runner can later use `-Deliver -PrepareDrafts`; the latter only prepares local customer drafts.
- Notifications preserve purpose, triggering dates, actual CC and a shared digest delivery UUID. Atomic claims and per-purpose/recipient/day checks prevent repeat attempts, including late records added after a digest. Interrupted, failed and uncertain attempts are not automatically resent. Legacy notifications are suppressed rather than treated as current reminders.

## Customer workflow

1. A tracker manager verifies a customer recipient profile: exact company, customer and optional code, external To addresses, evidence and reviewer. Importing an email address does not authorize customer outreach. Ambiguous profiles and mismatched invoice contacts block preparation.
2. Prepare eligible local drafts. Require an open invoice, positive verified current outstanding, dated opening snapshot, invoice date/reference, PO, verified due date and an active owner with an SVNTech email. Retention additionally requires voucher and release conditions/evidence. No payment is inferred from a sheet. Amounts use opening + audited adjustments − payments.
3. Group by company/customer profile, record type and owner. Only items due today or at a 5-day overdue point enter the table. Friday summaries remain internal. Customer due dates never use the internal follow-up date as a payment deadline.
4. Review To/CC, current balances, invoice/PO details, dates and recent customer replies locally. Customer mail CCs only the project owner. Sampath and Vineet are not automatically copied on receivables or retention; Pending Billing keeps its separate CC rules. No past email's CC list is copied automatically. Every message is a new standalone draft; thread replies/attachments remain Rehman's manual decision.
5. Save the reviewed draft to `rehman@svntech.com` Drafts. The code only calls `POST /users/{sender}/mailFolders/drafts/messages`. There is no customer Send endpoint. Rehman reviews and sends in Outlook. No Outlook draft was created during deployment.
6. Mark the local entry resolved only after checking Outlook. An unresolved draft prevents another draft for that group. A resolved entry cannot be recreated for the same day's cycle. The application does not claim independent proof that Outlook sent it.

Each draft stores the exact source IDs/versions, balance and movement snapshot, recipient profile version, generated HTML, To/CC, review evidence and provider ID. A changed ledger/profile/date/owner invalidates local approval. Refresh only replaces local drafts and clears review; it never overwrites Rehman's Outlook edits. Saved drafts can become stale after changes, and the UI warns about that. Outlook itself cannot be prevented from manually sending an old copy: final ledger and thread checks remain necessary.

Days since invoice = statement date − invoice date. Days overdue = max(0, statement date − verified due/release date). Labels deliberately distinguish those meanings; recent source emails used Days O/s for invoice age. Outstanding is labelled outstanding, not original invoice value. Customer text and table cells are HTML escaped. No internal notes, release evidence, source workbook blobs or platform-only links appear in the customer body.

## Microsoft setup, when ready

Draft creation requires **Mail.ReadWrite**, which the existing Mail.Send authorization does not grant. Microsoft documents this separately: https://learn.microsoft.com/en-us/graph/api/user-post-messages?view=graph-rest-1.0

The prepared `scripts/authorize-receivables-drafts.ps1` uses the existing receivables application and creates/verifies an Exchange `Application Mail.ReadWrite` assignment scoped to Rehman's mailbox only. It does not enable delivery, change the global pause, or create a draft. Run it interactively as an Exchange administrator when approved. Do not add tenant-wide Mail.ReadWrite in Entra; Entra and Exchange grants are additive, so existing tenant-wide permissions need separate review. See https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac

Mail.ReadWrite grants message read/write access to the scoped mailbox, not just Drafts. For stricter separation, a dedicated draft-only Entra application with no Mail.Send grant can be used in a later credential-isolation phase; current application code already separates customer draft creation from its internal-only send transport.

Once permissions and data are ready and the user explicitly authorizes testing: verify the existing receivables sender/credential, remove the global pause only under that explicit authorization, and create the private runtime marker `var/receivables-drafts-enabled` to allow reviewed draft saves. Internal delivery has its own policy/environment/task gates and must remain disabled during draft-only tests. The marker is deliberately absent now. Do not put secrets in source, chat or command arguments.

## Validation and limitations

Migration 0005 adds customer profile/draft tables and notification metadata, and changes notification uniqueness to include purpose. Existing data is retained. No customer records, recipients or real drafts are seeded. Tests use fake transports only. Existing financial data and mail logs are checked before/after migration on a copy and the deployed database.

Automatic mailbox reconciliation, automatic thread selection, automatic attachment selection and prevention of a human sending stale Outlook drafts are not implemented. Local review and explicit resolution are intentional controls for this first rollout. No Microsoft mailbox permission was changed by deployment.
