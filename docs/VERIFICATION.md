# Login CSRF correction — 2 November 2026

- Reproduced the reported login failure in a fresh, isolated Chrome profile: the previous global `Referrer-Policy: no-referrer` caused a normal form POST to send `Origin: null`, and Django returned 403 even with a valid CSRF cookie/token.
- Ordinary pages now use `same-origin`; only Microsoft callback responses use `no-referrer`. The same Chrome test then sent the correct origin, passed CSRF and reached a stubbed identity provider. No real Microsoft credentials or browser sessions were used.
- 36 focused authentication, module and web tests plus 15 subtests passed. New regressions cover valid same-origin Microsoft form submission, rejection of null/untrusted origins, callback-only privacy headers, HTTPS local login/logout, and rejection of stale tokens after login rotation.
- The running server was inspected read-only and still serves the previous header until restarted. The user must restart the Microsoft launcher and load a fresh login page. No Entra setting or CSRF exemption is needed for this correction. End-to-end Microsoft authentication remains to be verified after restart.

---

# Microsoft sign-in preparation — 1 November 2026

- Full synthetic suite: 155 tests and 15 subtests passed. The MSAL protocol test uses the real pinned library with synthetic HTTP responses to check state, nonce, PKCE and minimal scopes. It does not authenticate a live Microsoft account.
- Tests cover incorrect tenant/audience/issuer, expired claims, unlinked/inactive users, conflicting identity links, safe errors, local-login disablement, session logout and existing module/report ownership. No automatic user creation or permission grants were added.
- A Windows SQLite handle issue in the new backup helper was fixed. A synthetic database backup was restored into a separate file and its records/integrity checked.
- Dependency consistency, Django system checks, migration drift checks and PowerShell launcher syntax passed. Pytest temporary files were placed under a fresh project-local directory because the execution sandbox's default temporary directory was not writable.
- MSAL emits one advisory about preferring form_post; this implementation deliberately uses query responses with SameSite=Lax cookies for local HTTP compatibility. Deployment guidance requires authentication access logs to omit query strings. No token cache is persisted.
- Tenant/client/user identifiers supplied by the user were saved in private var/entra.local.json, without a credential. The existing vineet account was verified read-only. The live database has not yet received the new migration or identity link; start-microsoft.ps1 makes a backup and performs those steps when the user starts the live test.
- Live Microsoft login/MFA, HTTPS/VPN/proxy behavior, central-server deployment and production backup recovery are still unverified. The local-password path remains available for the test transition.

---

# Output reevaluation — 24 October 2026

- 114 automated tests passed. Additional cases cover legal-name spellings, customer collisions remaining separate, leading M/S and trailing DEBTOR labels, specific partial-name scope, and an explanation for future-only invoices.
- Reproduced the supplied result: 65 credits, 3 Matched, 11 Check match, 51 No match, no truncated searches. The corrected customer search improves relevance without manufacturing additional matches. Count/value controls passed.
- An independent Decimal enumerator tested every ordinary, configured candidate within customer/account/date scope and the five-invoice limit. It does not reuse candidate-construction or pruning code; no candidate-set discrepancies were found. Deferred scenarios are covered separately by synthetic tests.
- Audited explicit rerun completed locally in about four seconds. Source hashes remained unchanged; uploaded working copies were cleaned. The repeat count is now 65 because the supplied run itself has already processed all 65 transactions; this is not evidence of booking.
- Original Voucher Amount is absent from all 438 eligible rows in this combined export. This prevents automatic detection of partly settled balances and is now visible in the UI/workbook. Outstanding remains the matching basis.
- No additional rates, mixed-rate scenarios, date bypasses, customer-account merges, or increased tolerances were enabled. Background jobs, review actions and backup/restore remain separate pending implementation items.

---

# Review screen and rerun verification — 23 October 2026

- 107 automated tests passed. New regressions cover history-independent classification and deferred candidates, equally sized invoices, unknown payers, safety flags, competing claims, visible GST components, summary/workbook agreement, filter/search escaping, config hashes, source cleanup and historical snapshot compatibility.
- Isolated headless Chrome passed sign-in, wrong-file rejection, reload, correct synthetic upload, review, full calculation expansion, download and a 390px mobile overflow check. Desktop/mobile screens were visually checked. No live user password was used.
- Supplied files were rerun through the authenticated local audit pipeline with explicit rerun: 63 unique credits, 1 Matched, 11 Check match, 51 No match, no incomplete searches. All 63 retain separate prior-upload warnings. End-to-end run took about 5.2 seconds; machine timings vary. Count/value controls passed; uploaded copies were deleted; original SHA-256 hashes were unchanged.
- Combined receivables: 438 eligible invoices, 314 in primary-account scope including all 28 SVBLR invoices. Eight JV/DB exclusions, one formula-only total row missing required invoice fields, and five optional PO-date warnings remain. No source data was edited to suppress warnings.
- Synthetic examples regenerated: 24 unique credits, 6 Matched, 10 Check match, 8 No match, no incomplete searches. Legacy counters remain in diagnostic JSON; the primary workbook uses new categories. Example data is fictional.
- Original/resolved config hashes and explicit rerun are recorded consistently; historical snapshots remain unchanged.

Remaining limits: no ERP booking ledger, Microsoft SSO configuration, central-server deployment or new production concurrency/load test. Amount fits do not establish actual deduction certificates or invoice allocation. Configured tax-basis, search and retention limits continue to apply.

---

# Verification — 23 October 2026, account routing (v1.3)

Follow-up: same-customer SVINFO/SVBLR invoice combinations are now explicitly enabled on the private shared-account profile, always requiring review. Cross-account mixing and cross-entity deferred deductions remain blocked. Both entity labels are retained in web/workbook candidate details. All 89 tests pass, including an exact mixed-entity 2% scenario, mandatory review, account isolation and prohibition of cross-customer combinations. A private diagnostic using the 17 pasted BLR sales invoices completed the three targeted searches without truncation; none fit within tolerance. Eleven of the screen's stated 28 entries remain unavailable, so this is not full BLR acceptance.

- 87 tests passed, including account-header routing, mismatch/missing/unknown rejection, separate fingerprint profiles, combined-table header remapping, SVNT/SVBLR references, REC quarantine, duplicate IDs, cross-entity combination/deferred exclusion, named-payer scope, beneficiary removal and customer-group search hints.
- Headless Chrome with a temporary synthetic account/database passed invalid-file rejection, reload/recovery, explicit account selection, reconciliation review, expandable arithmetic and workbook download. Desktop/mobile screenshots were inspected; mobile has no horizontal overflow. No live user/database was used.
- Synthetic workbook regenerated: 24 unique credits, 6 clear, 12 review and 6 unmatched. Matched - Review contains fitting candidates only; all no-fit receipts appear in Unmatched, with review status retained. Summary and unmatched views rendered and inspected.
- Read-only local checks: 1471 produced 63 credit outcomes in about 1.8 seconds without truncation; Network 1481 produced 28 outcomes in about 35.5 seconds, with 17 searches marked incomplete under the configured budgets. These timings are observations, not guarantees. No real-data report was written by these checks.
- The Network export supplied 144 eligible invoices and two excluded JV/DB entries, fewer than the pasted ERP entry count. The complete SVBLR export remains unavailable; routing and format support use synthetic verification, not full real SVBLR acceptance.
- Account/customer configuration stays in the private profile. Source workbooks were not edited. Old reports remain historical snapshots and require a new upload to use the revised logic. Django application checks passed.

## Previous verification — 22 October 2026, search corrections (v1.2)

- 70 tests passed. New regressions cover ambiguous/generic parent names hiding division invoices, later receipts retaining single-invoice candidates after an earlier time/evaluation cutoff, separate account combinations, deferred combination pruning and duplicate-amount ambiguity.
- A deterministic randomized comparison checked the optimized search against exhaustive enumeration across 36 synthetic cases, including mixed GST rates, paise rounding and approved GST-holding scenarios. Fitting candidates and the three closest differences agreed.
- Full GST withholding and separate GST TDS are now both restricted to the approved customer list. Tests verify unapproved customers receive neither scenario.
- Single-invoice checks run for every credit before combinations. Reports identify the specific exhausted limit; per-credit combination time defaults to two seconds and the shared combination budget remains 60 seconds.
- Read-only checks on current sample files: seven credits matched in approximately 0.14 seconds, and the original 55-credit statement matched in approximately 3.72 seconds, with no incomplete searches in either check. Timing is matching only, not file parsing/report generation. Source hashes unchanged; no real-data workbook written by the checks. The user-identified division invoice is now included. Another open invoice of the same division has an identical amount, so the receipt correctly remains review-required.
- The isolated Chrome test passed the exact sequence of same workbook in both fields, input rejection, reload, correct upload, reconciliation review and download. The live database and user account were not used. Django system checks passed.
- Synthetic demo now has 25 raw credit rows, 24 unique credits, one duplicate, six clear proposals, 12 review-required and six unmatched. The unapproved-customer GST-holding case is deliberately unmatched. Count and value controls remain OK.

## Historical verification — basic-value deduction update (v1.1)

- 62 automated tests passed after correcting the first nonzero rate to 0.1%. Coverage checks 0.1/2/10% on reconstructed basic, per-invoice GST overrides, mixed-rate combinations, GST held, central-government-only GST TDS (with and without holding full GST), deferred deductions, earlier-date/customer restrictions, no repeated invoice allocation, partly settled basis warnings, unexplained shortfalls, tolerance and invalid rate multipliers. Export assertions confirm 0.001 is stored numerically and displayed as 0.1%, with a deduction of 10 on a basic of 10,000.
- The existing upload/authentication, owner isolation, CSRF, retention, download and duplicate-history tests also passed. Django application checks reported no issues. The web UI reuses the same tested calculation text; a new live-browser sign-in was not performed for this update.
- Synthetic inputs and output regenerated: 25 raw credit rows, 24 unique credits, one duplicate, six clear proposals, 13 review-required and five unmatched. Two JV/DB rows excluded. Count and value controls OK.
- Updated workbook calculations, component columns, unmatched rows, exceptions and summary rendered and visually checked. Numeric columns remain typed; imported text remains literal. The report's row heights expand to fit the longer arithmetic.
- Current real sample read-only smoke test used the private local profile: five credits, 280 eligible invoices, zero clear proposals, three review-required and two unmatched, about five seconds. Two broad searches reached the evaluation cap and were correctly flagged incomplete. The user-highlighted basic-deduction and central-government GST-TDS amount candidates were found within the configured tolerance. Both source SHA-256 hashes were unchanged. No real-data report was written by this check.
- Private customer approvals/aliases remain in excluded `config/local.json`. Tests pin the shipped synthetic-safe profile. Production debug is always off; local debug requires explicit opt-in.

Limits: deferred deductions use one earlier receipt within the same upload, not a cross-run ledger; actual invoice tax lines are not imported; the default 18% and proportions of partly settled balances need review. Existing reports are not rewritten. Server deployment and a new browser acceptance run remain for SVNT.

## Historical verification — 21 October 2026 (before this rule change)

- 37 automated tests passed, including all 18 independent synthetic scenarios: exact/deducted/combined payments, missing/ambiguous customers, close amounts, partial/split receipts, duplicate records, competing invoice claims, outstanding versus original value, excluded JV/DB entries, PO nonidentity and invoice dates.
- Parsing/export tests cover XLSX/CSV, bad signatures/headers, invalid required values, duplicate invoice quarantine, formula rejection, literal output strings, decimal rounding, count/value controls and source immutability.
- Web tests cover authenticated upload, summary/download, user isolation, CSRF, login throttling, cleanup on failure, explicit retention, expiry, repeated uploads and overlap flags.
- Headless Chrome against the real local WSGI server passed: sign-in, synthetic upload, review calculations, workbook download, mobile layout and unauthenticated download protection. Desktop/mobile screenshots were visually inspected.
- All four output sheets and both synthetic input layouts were rendered and visually inspected. The output has typed numbers/dates, literal reference/text cells, and no formulas or external links.
- Django application checks passed. Production checks used a temporary generated secret and synthetic deployment settings: no errors; the only warning was HSTS preload intentionally disabled for an internal hostname. No server was deployed.
- Real sample read-only validation after synthetic tests: 375 bank transactions / 55 credits / 320 debits; 280 eligible invoices after six JV/DB exclusions. Matching took about 13.4 seconds: 0 clear, 4 review-required, 51 unmatched, no incomplete searches. Both source SHA-256 hashes unchanged. No real-data output workbook generated.

Synthetic demo first-run controls: 21 raw credits, 20 unique credits, 1 duplicate row; 7 clear proposals, 9 review-required, 4 unmatched; 2 excluded vouchers. Raw total 168,800.00, unique total 156,800.00. These are invented payments.

Not verified: central-server deployment, VPN/firewall/TLS integration, PostgreSQL, SSO, large/concurrent workloads or accounting acceptance by Rehman Sir. Current outstanding exports may omit invoices already paid earlier in the statement period; missing remittance/aliases also limit matching. A low match count does not justify forcing proposals. The five-invoice scope and two-receipt split diagnostics are intentional v1 limits. Cleanup while idle is not scheduled; expiry is enforced on access.


## 24 October 2026: HZL scope and compact options

- Full automated suite: 123 tests passed. Customer-specific caps, preservation of triples, exclusion of four-invoice matches, unaffected other customers, legal-company distinction, grouping and invalid settings are covered with fictional data.
- Authenticated local rerun of the latest 1481 statement and combined receivables completed in 21.67 seconds including parsing and report generation (matching 16.25 seconds). Source hashes were unchanged; temporary uploaded copies were removed.
- 31 unique credits total 6,065,688.94. The account routes to 124 Network invoices. Display: zero Matched, 11 Check match, 20 No match. Count and value controls passed.
- One candidate search reached its cap, compared with 19 incomplete searches in the earlier uncapped local check. It already found options, so it is included in Check match rather than the no-option Search incomplete count. All HZL candidates and closest leads were checked to contain at most three invoices.
- The 64,109.00 receipt still has 100 fitting choices and a candidate-limit warning. The cap is not raised to make this look certain. Generic payer names, repeated invoice amounts, competing receipt claims and missing deduction advice remain unresolved.
- New reports preserve every option and full calculation while grouping repeated arithmetic on screen. Historical reports remain unchanged. The five pre-hosting workflow upgrades remain pending.


## 27 October 2026: per-invoice rates and separate single leads

- Full suite: 132 tests passed after adding a fictional mixed-rate scenario to the downloadable demo. Independent enumeration verifies mixed assignments and rounding, customer/entity/date restrictions, the HZL cap, allocation conflicts, optional disabling and preservation of distinct rate assignments. No 1% rate was added.
- Demo now has 26 raw credit rows, 25 unique credits, six Matched, 11 Check match and eight No match. One duplicate and two excluded JV/DB vouchers remain; controls pass.
- Authenticated reruns of both 27 October statements against the 23 October combined export completed in 5.73 seconds for 1471 and 21.36 seconds for 1481. Both source hashes remained unchanged and uploaded copies were removed. Count and value controls passed.
- The reported mixed-rate receipt now finds the indicated two-invoice combination with a -0.46 difference. It remains Check match because of per-invoice rate confirmation, partial customer evidence and competing invoice claims elsewhere in the statement.
- The reported HZL receipt retains invoice 080 as its first single lead with an explicit 600.00 unexplained shortfall. It remains No match under the configured tolerance. The best combination is shown separately; a second single lead is expandable. This is an explanation requiring evidence, not an automatic balancing adjustment.
- 1471: 70 receipts, three Matched, 18 Check match, 49 No match. One search reached a limit after finding candidates. 1481: 34 receipts, zero Matched, 14 Check match, 20 No match; two searches reached limits after finding candidates. All three remain flagged within Check match, not silently treated as complete.
- Isolated Chrome acceptance passed sign-in, wrong-file rejection, reload, correct upload, per-invoice rate labels/full calculation, separate leads, workbook download and 390-pixel mobile overflow checks. Desktop and mobile images were visually inspected. These browser checks used synthetic files and an isolated database.
- Workbook checks verify the Mixed rate label, typed net/difference, per-invoice calculation, review status and the reserved single/combination rows. Historical reports remain unchanged. Pre-hosting workflow and SSO work remain pending.


## 28 October 2026: platform home and module structure

- 142 tests passed. Added coverage for the post-login module chooser, explicit permission grants/revocation, new users with no modules, anonymous redirects, direct URL/upload denial, own-user activity, owner isolation, existing superuser access, reviewer creation and the local reconciliation command's permission check.
- Canonical routes live under /reconciliation/. Existing /runs/ review and download links still use the same protected views; stale uploads posted to / are routed through the module guard. Tests retain old report snapshots and filters.
- The nine reconciliation engine source files were byte-compared with the pre-change source archive and are unchanged. No matching rule, source workbook or saved result was modified by this structural work.
- The local SQLite database was backed up before migration; the backup integrity check passed. Migration 0003 only defines the new module permission. Hash comparison confirmed all 34 existing runs, transaction-history records and user rows were unchanged. The existing local account already has superuser access, so no new user grants were applied.
- Django system checks passed and makemigrations --check found no missing migrations.
- Isolated Chrome checks passed platform home, module entry, incorrect upload recovery, normal reconciliation, mixed-rate display, download, legacy run URLs, return to Finance home, recent activity and mobile overflow checks. Desktop/mobile screenshots were visually inspected; test files and accounts were synthetic.
- The source package includes the module catalogue, namespaced views/templates, permission migration, access command, tests and module guide. Private configuration, backups, runtime files and live data remain excluded.
- This is one Django application; separate staging and production environments are still required to develop safely while a hosted release is in use. SSO and the previously listed pre-hosting workflow upgrades remain pending.
