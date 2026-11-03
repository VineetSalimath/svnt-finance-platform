# SVNT Finance platform

This repository contains three modules: **Receivables and retention**, **Bank reconciliation**, and **Pending billing**. They share the platform's Django accounts and Microsoft Entra sign-in, with separate module permissions and data models. Active platform superusers see all three modules on Finance home; ordinary users see only explicitly assigned modules.

Pending Billing tracks supply billing for both Supply and SITC projects. It has reviewed workbook imports, provisional and verified balances, explicit Receivables invoice allocations, follow-ups and an internal reminder queue. Service PO amounts are reference only. See the [Pending Billing guide](docs/PENDING_BILLING.md).

The tracker supports shared records, role-based access, manual entry and edits, assignments, partial payments and adjustments, customer follow-up history, reviewed workbook imports, traceable dashboard totals, an internal action queue, and server-side reminder checks. Imported financial balances and dates require verification. Customer email drafts can be reviewed and copied; the application never automatically sends customer payment demands.

- [Tracker setup, roles and operating guide](docs/RECEIVABLES.md)
- [Inspection findings and migration decisions](docs/TRACKER_INSPECTION.md)
- [Tracker verification and deployment limits](docs/TRACKER_VERIFICATION.md)
- [Original tracker requirements](docs/TRACKER_REQUIREMENTS.md)

This is source code, not a deployed service. Email delivery is disabled until explicitly configured. WhatsApp has no connected provider. Runtime data, real workbooks, credentials and private configuration are excluded from Git.

Sign in to **Finance home**, then choose **Bank reconciliation**. The upload, review and workbook workflow lives at `/reconciliation/`. Existing `/runs/...` links and run history still work. Only assigned modules appear on the home page.

See [Modules and access](docs/MODULES.md) for the code structure, explicit reviewer permissions and the steps for adding the next module. New modules should be developed in a separate testing environment while a tested release serves production.

## Bank reconciliation

An internal web application for reviewing bank receipts against Grow Smart outstanding balances. All processing is local to the app server. No banking connection, email, external AI processing, daily scheduler or ERP write.

## Start on this laptop

For Microsoft Entra sign-in, follow [Microsoft sign-in setup](docs/MICROSOFT_SIGN_IN.md) and use `start-microsoft.ps1`. It prompts privately for the client secret once, remembers it encrypted for the current Windows account, backs up the local database and preserves existing account/report ownership. Use `-RefreshSecret` when rotating the credential. The ordinary `start.ps1` workflow below remains available for local-password testing. Microsoft sign-in must pass a live test before hosting or disabling local login.

The environment and database are already prepared. Open PowerShell:

```powershell
cd B:\svnt-finance-platform
.\.venv\Scripts\python.exe manage.py createsuperuser
.\start.ps1
```

Create your login once. Choose a username and password of at least 12 characters; the password will not display while you type. Email is optional and no emails are sent. No default password is shipped.

Open **http://127.0.0.1:8000** and sign in. Keep PowerShell open while using the app. Press Ctrl+C to stop. On subsequent visits, run only `start.ps1`.

If PowerShell blocks the reviewed startup script, run `powershell -ExecutionPolicy Bypass -File .\start.ps1` for that process, or start directly:

```powershell
.\.venv\Scripts\python.exe manage.py migrate --noinput
.\.venv\Scripts\python.exe manage.py cleanup_runs
.\.venv\Scripts\waitress-serve.exe --listen=127.0.0.1:8000 --threads=4 --max-request-body-size=23068672 svnt.wsgi:application
```

## Test it first

Sign in, then open **Bank reconciliation** from Finance home.

1. Choose `examples/synthetic_bank.xlsx` as the bank statement.
2. Choose `examples/synthetic_receivables.xlsx` as the receivables export.
3. Click **Upload and reconcile**. Processing starts on upload.
4. On the first run expect **25 unique credits, 6 Matched, 11 Check match, and 8 No match**. The raw file has 26 credit rows including one duplicate. Two JV/DB vouchers are excluded. Count and value controls should both say OK.
5. Read the candidate calculations and download the workbook. Compare with `examples/synthetic_reconciliation.xlsx`.

Repeated uploads are intentionally flagged. To repeat the same test, select explicit rerun. Previously seen receipts display a separate history warning. Match categories and calculations stay the same when inputs and rules are unchanged and the search completes. Do not erase live audit history to repeat a test.

All example inputs/output are fictional. The 22 scenario specifications are also tested independently, with further tests for central-government GST TDS and mixed GST rates. After acceptance, upload the actual `.xls` bank statement and `.xlsx` Grow Smart export in the corresponding fields. Original files remain unchanged.

## Matching behavior

- Uses **Outstanding Amount**, including remaining balances on partly settled invoices. Original Voucher Amount is context only.
- Reconstructs basic as **outstanding / (1 + configured GST rate)**, default 18%. Tests 0%, 0.1%, 2% and 10% on that basic, for single invoices and same-customer combinations. `rates` contains percentages, never net-payment multipliers.
- For explicitly listed central-government customers only, separately tests full GST held and possible GST TDS at 2% of basic. Shows the two amounts separately and requires review.
- Tests a possible deduction carried from an earlier clean 0% receipt in the same upload. Shows the earlier bank reference and invoices as context, without allocating those invoices again. Both receipts require review.
- Leaves unexplained rent/other adjustments as exceptions. Does not insert a balancing deduction. Partly settled balances with assumed GST proportions require review when deductions are proposed.
- Uses full Voucher No as invoice identity; never PO Number. JV/DB vouchers are excluded with exceptions.
- Full unambiguous names, approved aliases and exact invoice references can establish identity. Partial names and amount-only candidates remain review-required.
- Named payments search only plausible customer accounts and branches. A generic parent name includes relevant divisions without searching unrelated companies. Unnamed payments can show unverified amount-only leads. No customer accounts are merged automatically.
- Checks individual invoices for every credit before combinations. Cached tax calculations and safe amount bounds reduce combination work. Separate per-credit and shared combination budgets prevent one difficult search from starving later single-invoice checks. Limit warnings state what was exhausted and preserve candidates already found.
- Shows every plausible candidate within the configured limits, its arithmetic and evidence. Multiple plausible options, competing invoice claims and duplicate conflicts remain unallocated.
- Matched means unique within the configured search scope with reliable identity and no unresolved match checks; confirm remittance before accounting. No accounting is performed automatically.

Read **[How receipt reconciliation works](docs/MATCHING_LOGIC.md)** for the formulas, examples, function-by-function code walkthrough, ranking, conflict checks and limits. The arithmetic explanation is generated once and reused in the web review and workbook. Approved aliases, remittance evidence and snapshot timing matter; do not widen tolerance merely to increase matches.

## Files and configuration

| Location | Purpose |
|---|---|
| `reconciliation/` | File readers, candidate calculation, validation, conflict checks and XLSX writer |
| `webapp/`, `svnt/` | Accounts, uploads, audit, run history and protected downloads |
| `templates/`, `static/` | Local web screens; no CDN or analytics |
| `config/reconciliation.json` | Input mappings, dates, rates, tolerance, customer aliases and limits |
| `examples/` | Synthetic inputs, sample output and expected summary |
| `tests/` | Business, parsing, auth, cleanup and isolation tests |
| `var/` | Private runtime data/signing secret; excluded from source control |
| `docs/CONFIGURATION.md` | Assumptions, environment settings and limitations |
| `docs/VERIFICATION.md` | Verification record |
| `deploy/` | Central-server guidance; not deployed automatically |

The app uses `SVNT_RECON_CONFIG` when set; otherwise it uses private `config/local.json` if present, then the shipped profile. Copy the complete rule profile to `config/local.json` for private aliases and the explicit `central_government_customers` list. A private profile is already prepared on this laptop. It is excluded from the portable source package and must be transferred separately and securely for server deployment. Never commit real payment data, customer mappings, generated reports, passwords or the `var` directory.

After a code update, wait for any active upload to finish, press Ctrl+C in the server terminal, and restart with the direct Waitress command above. Refresh the browser and upload again. Existing output files remain historical snapshots; use explicit rerun when prompted. Repeat-credit warnings are preserved.

## Fresh machine setup

Install a supported Python 3.12+ patch release. Copy source without `.venv`, `var` or caches. Run `setup.ps1` once, then `start.ps1`. Setup creates the virtual environment, installs pinned dependencies, generates a signing secret, protects runtime storage, migrates the database and prompts for your administrator login. There is no default account.

Create ordinary reviewers with `python manage.py create_reviewer` in the virtual environment. Reset passwords using `python manage.py changepassword USERNAME`; no password is passed as an argument. The web app has no public registration or emailed reset. Users can see only their own runs. Sessions last one hour or until browser close; repeated login failures are throttled.

## Retention and operations

Source uploads are deleted on success/failure by default. Reports and temporary review JSON expire after 24 hours. Basic audit records and private transaction fingerprints default to 365 days. Expired reports are inaccessible immediately; physical cleanup occurs on startup, the next home/upload visit, or `manage.py cleanup_runs`. No timed reconciliation or background scheduler is configured. Exact wall-clock cleanup while idle requires an explicitly arranged server operation.

Abandoned runs are marked failed after ten minutes when cleanup runs. Temporary upload files older than one hour are also cleaned. Protect runtime storage and back up the database/signing secret together. Secret rotation invalidates sessions and, without a migration, loses overlap detection against earlier transaction fingerprints.

Existing local input files can use the same audit/repeat-upload flow without a watcher:

```powershell
.\.venv\Scripts\python.exe manage.py reconcile_files --bank "C:\path\bank.xls" --receivables "C:\path\receivables.xlsx" --user rehman
```

Add `--rerun` for an intentional repeat. Local command access is administrative access; restrict the server account. The command returns a review URL. Source originals are never edited.

## Automated checks

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q --basetemp B:\svnt-finance-platform\var\pytest-work
```

Tests use separate databases and synthetic fixtures. They do not read actual bank files or modify the app database. Regenerate synthetic examples using `.\.venv\Scripts\python.exe scripts/generate_synthetic.py`.

If processing fails, use the safe failure category in run history and test the synthetic inputs. If headers/sheets differ, update a profile copy instead of modifying the source workbook. Unmatched receipts require evidence, not forced matches. For expired downloads, reprocess fresh exports and explicitly allow a rerun if needed.

Bank exports may contain rows of asterisks below their headings or between transactions. The reader skips these decorative rows and stops at `STATEMENT SUMMARY`. A row containing an amount and an invalid date still appears as an exception. If an older running server reports “No valid transactions” for this layout, restart it to load the updated reader and upload the unchanged file again.

This is ready for local acceptance testing. Central-server deployment requires SVNT's server OS, internal hostname/TLS arrangement, service identity and approved network access.

## Multiple bank accounts and combined receivables

Upload **one bank statement per run**, with a single receivables sheet containing the relevant exports. The private profile on this laptop routes account ending **1471** to **SVINFO (SVIN/SVINFO prefixes) and SVBLR**, and account ending **1481** to **SV Network (SVNT prefix)**. The app reads the labelled account number in the statement header. For CSV or an export without this header, explicitly select the account. A conflicting selection or unknown account stops the run. Account numbers in narration and filenames are not routing evidence.

Keep the sheet name `Accounts Receivable Report`. Required columns are Customer, Voucher No, Voucher Date and Outstanding Amount; retain Voucher Amount and PO columns for context. Both the original compact export and the 37-column Network export are supported. Append records under a common header, or append complete tables with repeated headers: each repeated header is remapped by name. Do not paste tables side by side. Separate tabs are not combined automatically. Preserve exact invoice references and outstanding balances; do not replace Voucher No with a PO.

Sales-invoice patterns now accept numeric SVNT/SVBLR references and the inspected SVNT `RM` series. `REC-...` references remain exceptions pending voucher/deduction-basis confirmation; JV/DB remain excluded. Duplicate full invoice references are quarantined. A duplicate REC reference is not silently summed. Invoices for another bank account are excluded and counted. Combinations stay within one customer and bank account. By SVNT approval, account 1471 can combine SVINFO and SVBLR invoices; every mixed-entity proposal requires review and lists both entities. Account 1481 remains separate. Deferred deductions still stay within one invoice entity.

The account label and scope appear in the output, and repeat-payment fingerprints are separated by bank profile. The existing primary profile identity is preserved so older 1471 run warnings still work. Transfer private `config/local.json` securely when deploying; it contains the account mapping. The portable profile omits real account/customer mappings and refuses new-entity reconciliation until account routing is configured.

## Why a close amount may be misleading

Earlier versions searched all customers when the payer name was only partial. This could display an unrelated company's invoices under “Closest candidates.” Those were not allocated, but the suggestions were misleading. Version 1.3 limits named payments to the indicated customer family. A clearly named NEFT/RTGS payer absent from the export does not fall back to unrelated amount matches.

For a cheque without a payer name, amount-only leads are still possible. **A close amount does not identify the customer.** Several different invoices can produce the same total, and partly settled balances can have uncertain basic/GST proportions. Obtain the payer and invoice allocation before accepting such a lead. Do not widen tolerance or infer rent simply to force a match. A payer alias or branch relationship not recognized in the export needs an explicit verified configuration update; the engine cannot infer every corporate relationship.

The screen distinguishes Matched, Check match, No match and Search incomplete. Seen before is a separate warning, not a match category; it never proves the payment was booked. The workbook's Matched – Review sheet contains amount-fitting candidates; Unmatched contains receipts with no amount fit, including receipts carrying review flags. Nearest options outside tolerance remain unallocated. The web screen shows a short calculation with full arithmetic expandable.

An export is only a snapshot. Missing branches, already-cleared invoices, additional invoices, advances and payments across entities may explain a receipt that does not fit. Upload the full combined export before concluding that an invoice is missing. The supplied 23 October combined workbook has now been checked: eligible invoices include 286 SVINFO, 28 SVBLR and 124 Network rows. Account 1471 searches 314 SVINFO/SVBLR invoices; Network remains scoped to 1481. One unlabelled formula-only total row was excluded as a missing-fields exception; five optional PO dates were flagged. Source workbooks were not changed.


## Reading the simplified review screen

| Result | Meaning | What to do |
|---|---|---|
| Matched | One option fits the identified customer and configured amount rules; no unresolved match checks | Verify remittance and account for the receipt in ERP |
| Check match | An amount fits, but customer, invoice choice, deduction basis or allocation needs confirmation | Read the short check list; obtain the missing evidence |
| No match | No fit in the completed configured search | Request invoice/deduction details or a complete export |
| Search incomplete | No fit yet and a search limit was reached | Obtain allocation or ask the administrator to review limits |

A limited search that already found an option appears under Check match with a search warning. Search incomplete is reserved for receipts with no option yet. All four counts add up to unique receipts. The default view shows Matched and Check match; use Show or click summary cards to see the rest. Search by customer, invoice, amount or reference. The workbook includes all receipts, independent of screen filters.

**Seen before** means an earlier upload contained this transaction. It is shown separately for each affected receipt, even a Matched receipt. This tool does not know whether anyone posted the earlier proposal in ERP. Check accounting records before posting again. Duplicate rows within a statement and competing invoice claims still need checking; no invoice is silently allocated.

Calculation cards show outstanding, each nonzero deduction, GST held, GST TDS, any carried deduction, expected receipt and difference. Full arithmetic, narration, customer evidence and technical notes remain expandable. Two equally fitting invoices cannot be distinguished by amount alone. Unmatched leads stay collapsed and explicitly unallocated.

The workbook uses the same labels and summary counts. Older saved runs keep their original presentation and calculations; explicitly rerun to see the new view. No audit history is erased. A rerun bug that suppressed carried-deduction scenarios merely because an earlier receipt had been seen is corrected: history no longer changes mathematical candidates.

Microsoft SSO and hosting were not enabled by this cleanup. SVNT's IT administrator must register/configure the Microsoft application before staff sign-in can be connected.


## 24 October output reevaluation

Customer matching now treats PVT/PRIVATE and LTD/LIMITED as spelling equivalents, ignores a leading M/S label and a trailing -DEBTOR account label, and retains separate source customer accounts. Equal normalized names still cannot be combined without an approved merge. Partial names prefer the greatest meaningful word overlap, avoiding a sibling company when the narration contains more specific words; these remain unconfirmed identities. Full parent names still search plausible branches.

No-match explanations distinguish a named payer not identified in the export from a customer whose available invoices are all later than the receipt. Later-invoice exceptions include the invoice number, date and expected amount. Broken separator text was corrected. The summary also reports invoices without original Voucher Amount: outstanding remains the matching balance, but partial-settlement detection cannot be performed when original amounts are absent.

The 24 October files were checked independently by enumerating ordinary scenarios within the configured maximum of five invoices. No missed fitting scenario was found. This does not validate unconfigured rates, different rates on individual invoices in one combination, combinations larger than five, historical balances, or actual remittance allocations. That check used one rate across each invoice combination; the 27 October update below adds different rates per invoice. An amount-fitting hypothetical deduction is not evidence to enable that rate. Approved rates remain 0%, 0.1%, 2% and 10%.

The statement's filename is not its date range, and a current outstanding export cannot reconstruct invoices already cleared before the export. Narration changes between bank downloads can also change the exact transaction fingerprint. Prior-processing history is not an accounting ledger.

Pre-hosting work requested and still to implement: a persistent background worker with progress/recovery, input confirmation preview, audited proposal selection and reviewer notes, explicit accounting confirmations, and tested backup/restore commands with safe diagnostics. This output reevaluation does not implement or certify those features.


## HZL receipts: three-invoice limit

HZL site accounts now test one, two or three invoices per receipt, using exact customer-specific limits in the private profile. Four- and five-invoice explanations are excluded for these accounts. Other customers retain their configured limit. Generic HINDUSTAN ZINC LTD narration searches its site accounts separately, without including the separately named Alloy company solely because it shares words.

Repeated options with the same customer and arithmetic appear as one compact amount summary. Expand it to see every invoice choice and full calculation; no option is silently selected. Only the first three amount summaries are expanded in the main view, with further summaries available below. All candidates remain in the workbook.

The latest 1481 statement was rerun against the supplied combined receivables: 31 credits, 11 with amount-fitting options and 20 without a fit. None can be presented as an unambiguous match with the available evidence. One receipt has 100 fitting candidates and reaches the candidate cap; it remains Check match with an incomplete-search warning. Increasing limits cannot establish which invoice was actually paid. HZL's unspecified extra deductions still require remittance advice. No 1% rate was enabled.

The previously mentioned SVNT/26-27/167 is absent from the supplied combined export, so it cannot be tested from that file. The alternative two-invoice calculation is only a mathematical possibility, not a confirmed allocation. Source workbooks remain unchanged.


## 27 October: different deduction rates and separate invoice leads

The matcher now tests different configured rates on individual invoices in ordinary payment combinations. For example, fictional invoices of 27,969 and 1,298 have reconstructed basics of 23,702.54 and 1,100. Testing 10% on the first and 0.1% on the second gives deductions of 2,370.25 and 1.10, and an expected receipt of 26,895.65. A receipt of 26,895.60 differs by -0.05, within the configured 1.00 tolerance. Each invoice's basic, rate and deduction is displayed. All mixed-rate fits require review. No 1% rate was introduced.

For receipts with no fit, the screen reserves the closest single-invoice lead and the closest combination. A second distinct single invoice is available behind an expand button. Each invoice choice shows its best tested rate scenario. A negative difference is explicitly described as an additional unexplained shortfall; this does not create a rent, fee or other balancing deduction. The workbook includes both single leads and the combination. Fitting candidates are all retained, subject to the existing candidate cap, with ambiguity and competing invoice claims still flagged.

The setting `test_mixed_invoice_rates` defaults to true. HZL's three-invoice cap and customer/account restrictions still apply. Mixed rates are currently tested for ordinary deductions only; GST-held, additional GST TDS and carried deductions retain their uniform-rate scenarios. Search time/evaluation limits continue to apply and incomplete searches are labelled. Old saved runs are unchanged; explicitly rerun after restarting the server.
