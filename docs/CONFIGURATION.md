# Configuration, assumptions and limits

`config/reconciliation.json` contains all column mappings and business settings. The app prefers `SVNT_RECON_CONFIG`, then private `config/local.json` if present, then the shipped profile. No live data or credentials belong in the shipped profile. See [the logic guide](MATCHING_LOGIC.md) for the complete calculation walkthrough.

| Setting | Default / meaning |
|---|---|
| Matching base | Outstanding Amount only; original amount is context/validation |
| `currency` | INR assumption; neither export has a currency column. Do not mix currencies |
| `rates` | 0, .001, .02, .10: 0%, 0.1%, 2%, 10%, in that order |
| `tolerance` | Inclusive absolute difference of 1.00 |
| `gst_rate` | .18; assumed GST included in outstanding |
| `invoice_gst_rates` | Exact invoice ID to configured GST rate; zero is valid |
| `test_gst_withheld` | true; test full reconstructed GST being held only for approved central-government customers; always review |
| `gst_tds_rate` | .02 of basic, separately from the ordinary deduction |
| `central_government_customers` | Exact approved canonical names; only these get GST-held or GST-TDS scenarios. Empty in the shipped profile |
| `test_deferred_deductions` | true; one earlier clean 0% receipt in this upload, same reliably identified customer, strictly earlier date; always review |
| `test_mixed_invoice_rates` | true; ordinary combinations may use different configured rates per invoice. Always review. Does not add rates or combine mixed rates with GST-held/GST-TDS/deferred scenarios |
| Rounding | Decimal; half up. Basic rounded per invoice. Uniform deductions on summed basic; mixed deductions rounded per invoice then summed. Current and deferred deductions rounded separately |
| `max_combination` | Five invoices, within one customer |
| `max_evaluations` | 250,000 candidate/rate calculations per credit |
| `max_candidates` | 100; exceeding cap marks search incomplete |
| `max_receipt_seconds` | Two-second combination budget per credit; every credit gets individual-invoice checks first |
| `max_run_seconds` | 60-second shared combination budget; individual-invoice checks, parsing and report generation are outside this timer |
| `max_credits` | 500 credit rows |
| `max_rows`, `max_columns` | 5,000 rows, 40 columns |
| `max_file_bytes` | 10 MiB each; can be reduced. Web/HTTP ceiling also applies |
| `max_uncompressed_bytes` | 100 MiB XLSX uncompressed content |
| `exclude_voucher_patterns` | JV and DB prefixes |
| `invoice_patterns` | Numeric SVIN/SVINFO/SVNT/SVBLR fiscal-year references and inspected SVNT RM series; REC entries are exceptions |
| `bank_profile` | Stable non-sensitive account/profile label; scopes fingerprints |
| `aliases` | Exact canonical source customer → list of approved narration aliases |
| `customer_merge_map` | Exact trimmed source spelling → verified canonical name |

Fictional alias example:

```json
{"aliases":{"SYNTHETIC ALPHA WORKS":["ALPHA SYNTH"]},"customer_merge_map":{"Synthetic Alpha Works":"SYNTHETIC ALPHA WORKS"}}
```

Preserve meaningful branches and locations. Alias keys must exist among canonical source customers. Partial names and normalization collisions do not silently merge identities. Named payers search plausible customer/branch accounts only; unnamed payers may produce unverified amount-only leads. Explicit conflicting invoice/name evidence always requires review. Candidates retain invoice IDs, individual outstanding amounts, tested rate, possible deduction, expected net, difference and arithmetic. Age orders candidates without settling ambiguity.

`bank` and `receivables` profiles configure sheet names, exact column labels, CSV delimiter/encoding/grouping/decimal conventions and date formats. Native Excel dates retain calendar dates and discard hidden time. Bank text dates are dd/mm/yy, using explicit 2000–2099 years. CSV invoice dates allow yyyy-mm-dd or dd/mm/yyyy. Identifiers and leading zeroes remain text.

XLSX formulas/errors in required fields are rejected; xlrd reads XLS stored cell results without calculating formulas, running VBA or fetching links. CSV text is never evaluated. Output strings are explicitly literal, including those starting with `=`. VBA-bearing XLSX files and unsupported extensions are rejected.

Search completeness is within the configured combination size. Computational truncation yields Check match when an option exists, otherwise Search incomplete; it never yields Matched or No match. Nonpositive balances, invalid rows, duplicate invoice IDs and unapproved types are quarantined. Invoice dates after payment cannot be clear matches. The partial diagnostic is conservative; split diagnostics check pairs only. Three-way splits, cross-customer netting, advances allocation, actual invoice tax-line imports, cross-upload deduction ledgers, combined deferred/GST scenarios, exchange rates and automatic booking are outside v1.3. Partly settled balances are still used, but deduction candidates require review of assumed basic/GST proportions.

## Environment settings

| Variable | Default |
|---|---|
| `SVNT_ENV` | local; set production on the server |
| `SVNT_DATA_DIR` | project/var |
| `SVNT_INPUT_DIR`, `SVNT_OUTPUT_DIR` | data/uploads, data/reports |
| `SVNT_RECON_CONFIG` | config/local.json if present, otherwise config/reconciliation.json |
| `SVNT_DEBUG` | 0; local-only diagnostic opt-in, always disabled in production |
| `SVNT_SECRET_KEY` | required in production; local setup generates var/secret.key |
| `SVNT_ALLOWED_HOSTS` | localhost,127.0.0.1 locally; explicit production hosts required |
| `SVNT_CSRF_ORIGINS` | comma-separated approved HTTPS origins |
| `SVNT_TRUST_PROXY` | 0; use 1 only behind a trusted proxy overwriting protocol headers |
| `SVNT_SOURCE_RETENTION_HOURS` | 0: remove source copies after processing |
| `SVNT_OUTPUT_RETENTION_HOURS` | 24 |
| `SVNT_AUDIT_RETENTION_DAYS` | 365, including overlap-history lifetime |
| `SVNT_DB_ENGINE` | SQLite; postgresql optional |
| `SVNT_DB_NAME/USER/PASSWORD/HOST/PORT` | secure settings only if PostgreSQL selected |

SQLite on local disk is the tested, low-concurrency path. Do not put its database on an SMB share. PostgreSQL needs a separately installed/pinned compatible psycopg driver and acceptance tests; it is not verified here.

Audit stores user, times, sanitized filenames, status/failure category, hashes and keyed transaction fingerprints. Financial rows/amounts exist in protected expiring report files, not audit records. Account-like numbers in filenames are redacted. A prior fingerprint means processed before, not booked in ERP.

## Account routing

`customer_max_combination` maps exact receivables customer names to a maximum invoice count per payment. For example, `{"SYNTHETIC MINING LIMITED - NORTH": 3}` restricts that account to singles, pairs and triples. Values must be integers from 1 through `max_combination`; unlisted accounts retain the global limit. The private profile caps the nine HZL site accounts at three, as confirmed by SVNT. The separately named Alloy company is not included. Each run records the configured limits in its workbook summary. This does not authorize arbitrary deductions or combine different customer accounts.

`bank_accounts` maps each four-digit suffix to `label`, a stable unique `bank_profile`, and `invoice_entities` (SVINFO, SVNT or SVBLR). SVIN and SVINFO prefixes belong to SVINFO. The private profile provides real mappings; the shipped profile is empty for synthetic tests. Configure routing before processing SVNT/SVBLR exports. Do not change a bank_profile identifier after live runs without migrating repeat-payment fingerprints.

`beneficiary_names` lists the recipient spellings to remove from NEFT/RTGS payer text. This is separate from customer aliases. The selected bank account must agree with the labelled statement header. For CSV without a header, select the account explicitly. One bank account is processed per run. Set allow_mixed_entity_combinations=true on an individual bank-account profile only after business approval. It permits same-customer combinations across that account's allowed invoice entities and always requires review. The private 1471 profile enables this for SVINFO/SVBLR. Cross-account combinations and cross-entity deferred deductions remain excluded.

`customer_search_groups` maps a bank narration phrase to exact possible customer accounts, without merging them or making identity reliable. The private profile includes the pasted Bangalore hotel names as search hints for ITC HOTELS LIMITED. Only names present in the uploaded export are searched. An amount fit still requires branch confirmation.
