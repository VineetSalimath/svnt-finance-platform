# Staff identity and follow-up assignments

The first architecture implementation adds verified staff contacts, approved source-name aliases and independent Pending Billing follow-up assignments. Existing UUIDs, imported source cells and financial values are retained.

## Identity and access

StaffContact stores the Outlook directory object ID, confirmed email and evidence. The delivery address remains on the Django user record. StaffAlias maps an explicitly reviewed normalized workbook name to either a user or an InternalTeam. Unique and check constraints reject duplicate aliases and mixed targets.

Contacts created through `import_staff_contacts` have unusable passwords, are not administrators and receive only Pending Billing access/follow-up permissions. They are not automatically linked to Entra sign-in. Directory evidence alone does not establish sign-in authorization; use the existing explicit Entra linking workflow when onboarding staff.

InternalTeam stores an approved mailbox and explicit membership. Teams are not shared user accounts. Team members need Pending Billing permission before assignment membership makes records visible. Removing membership or deactivating a team removes assignment-derived access.

## Ownership and assignment

Scope.owner is the accountable project owner. FollowUpAssignment references a scope and has zero or more FollowUpRecipient rows. Each recipient links to exactly one person or team, enforced by a SQL check; unique constraints prevent duplicate people/teams within an assignment. Zero recipients means unresolved. Multiple people and teams may share the same follow-up. The assignment has its own UUID; changes use the scope version for concurrency checks and write before/after audit entries. Reassignment does not change ownership, balances or dates.

On new record creation, approved salesperson aliases fill missing owner/salesperson fields. Approved follow-up aliases establish the initial assignment. If the source follow-up field is empty, the initial assignment defaults to the owner. Lists separated by ampersand, “and”, comma, semicolon or plus resolve to all named recipients, for example “Vikesh & Soumendra”. Exact approved aliases are resolved first. Repeated names are deduplicated. If any name is unknown, inactive or ambiguous, hold the entire assignment for review rather than silently dropping someone or falling back to the owner. Re-importing existing records preserves current owners and assignments.

Original salesperson/follow-up text is read-only in the scope form and remains in import history. Administrators can view confirmed contacts and unmapped names at `/pending-billing/staff/` and change assignments from each record.

## Email status

All local sending remains paused. The new recipient preview is read-only: To contains every selected person/team; CC is the project owner, Vineet and Sampath, deduplicated against all To recipients and against each other. Unresolved owners, unavailable users or unverified team mailboxes produce visible issues. All assigned staff and authorized members of any assigned team can access the record; removed assignees lose assignment-derived access.

Migration 0009 copies every existing single person/team assignment into the new recipient table before removing the old fields. It preserves assignment UUIDs and history. A downgrade refuses to silently discard additional recipients; restore the backup if a rollback is required after joint assignments have been created.

The assignment-aware sender now uses one project per reminder thread with all assignees and required CCs. The legacy owner-only sender still excludes assigned follow-ups, so old queued notices cannot fall back to the owner. Weekly summaries remain separate. Reply tracking logs dated updates and routes reported completion to Accounts review. All sending and reply sync remain paused pending explicit activation. See `BILLING_REPLY_WORKFLOW.md` for checks and mailbox-scoped read setup. No test or scheduled email is authorized by contact import.

## Subsequent architecture phases

Receivables upload/paste updates, shared company/customer/project/PO masters, persistent reconciliation detail, cross-module reporting views, and measured SQL tuning remain separate work. This first phase creates no financial migrations or PostgreSQL cutover and does not commit staged receivables imports.
