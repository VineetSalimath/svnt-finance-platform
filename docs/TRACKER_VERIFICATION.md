# Tracker verification

Verified locally on 2 November 2026, using an isolated source copy and synthetic test databases.

## Results

- Full platform suite before the final tracker edge-case additions: **175 passed**, plus **15 subtests passed**. This includes the existing reconciliation, authentication, Microsoft protocol, module isolation, parsing and accounting checks.
- Final tracker suite: **23 passed**. Added coverage includes a duplicate appearing after import preview, dashboard totals matching age-filtered records, obsolete notification suppression, configured escalation timing and payments predating the opening snapshot.
- Django system check: no issues.
- Migration drift check: no changes detected.
- The actual workbook was parsed in memory without database writes: **884 receivable rows**, **278 retention rows**, **108 preserved reference rows** and **6 duplicate-candidate retention rows**. Source values and formula text are retained by the preview parser.
- The original workbook SHA-256 was unchanged after inspection and parser verification.
- Source hashes confirm that all files in `reconciliation/`, `modules/bank_reconciliation/`, and `webapp/` are unchanged from the supplied platform. The shared changes register/mount the new module and add it to installed apps.

## Behavior covered

Role denial, assignment-based visibility, management read-only access, CSRF, POST-only mutations, missing-data manual entry, stale edits, partial payment history, overpayment rejection, opening-balance locking, immutable workflow history through the UI, follow-up actor/time/response, independent retention due dates, conservative payment-term suggestions, import preview isolation, raw source preservation, duplicate review, atomic/repeated import protection, financial snapshot handling, internal-only recipients, message idempotency, disabled delivery, uncertain-send handling, and customer drafts that send nothing.

## Limits

Browser automation could not initialize in this environment, so visual/browser interaction QA was not performed. Django client tests render the principal tracker pages and exercise their HTTP workflows. Run a real browser acceptance review before production use, including narrow-screen layouts and long import histories.

Live Entra authentication, production server configuration, PostgreSQL concurrency, real SMTP acceptance/inbox delivery, WhatsApp, scheduler installation/recovery, and a production backup/restore drill are not verified. No real financial workbook was committed into a tracker database. No email or WhatsApp message was sent. No deployment was performed.

The full suite emitted one existing MSAL warning recommending `form_post`. The existing authentication flow is unchanged; its query callback and logging restrictions are documented in `MICROSOFT_SIGN_IN.md`.

The GitHub synthetic test workflow uses commit-pinned official actions, following [GitHub's Python CI guidance](https://docs.github.com/en/actions/tutorials/build-and-test-code/python). It does not deploy the application or access company secrets.

## Main-platform integration and follow-up history update

The workbook parser maps all 28 receivable business columns and all 17 retention business columns to editable form fields. Only source serial numbers and the calculated invoice-age column remain source/derived metadata. A read-only parse of the supplied workbook still preserves 884 receivable rows, 278 retention rows and 108 reference rows.

Additional synthetic tests cover editable historical accounting fields without balance changes, date-change reasons and before/after history, date removal, stale and unchanged rescheduling, assigned-user access, actual contact frequency independent of rescheduling, recovery of old history with explicit unknown values, source-field restoration on upgrade, and visibility of both authorized platform modules.

After these changes, the complete local suite passed **191 tests and 15 subtests**. Django system checks and migration drift checks also passed. The existing MSAL warning remains unchanged.

The Windows launcher now supports DPAPI-encrypted credential caching and `-RefreshSecret`. Synthetic Windows checks passed for encrypt/decrypt roundtrip, application scoping, credential replacement, restricted directory ACLs, corruption handling and absence of plaintext storage. No actual client secret was read or saved by these tests. The new cache takes effect after the user enters the real credential privately on their next launch.
