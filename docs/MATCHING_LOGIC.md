# How receipt reconciliation works

This guide describes the implemented rules in version 1.3. Every example below is fictional. The tool proposes explanations for a payment; Rehman Sir still reviews the remittance and accounts for it.

## The calculation, step by step

Start with **Outstanding Amount**, not Voucher Amount. An outstanding balance of 11,800 with configured GST of 18% is reconstructed as:

```
Basic = 11,800 / 1.18 = 10,000
GST component = 11,800 - 10,000 = 1,800
Possible deduction at 2% = 10,000 * .02 = 200
Expected receipt = 11,800 - 200 = 11,600
Difference = bank receipt - expected receipt
```

`rates` holds deduction percentages: `["0", "0.001", "0.02", "0.10"]`, meaning 0%, 0.1%, 2% and 10%. At 0.1%, a basic value of 10,000 gives a possible deduction of 10. Do not replace these with net-payment multipliers such as `.98305`. The function itself removes GST from the deduction basis. A zero rate means no deduction was observed in that payment; it does not prove that a deduction is exempt, waived or due later.

The export does not contain a separate basic/GST split. The default 18% is an explicit assumption supplied for this workflow. Use `invoice_gst_rates` to override the rate for a particular invoice, including zero. If the real invoice has mixed tax rates or non-taxable charges within it, obtain its actual breakup before accepting the reconstruction. The current parser does not import invoice tax lines.

For a partly settled invoice, the same calculation uses its remaining outstanding balance. A deduction candidate is held for review because the remaining basic/GST proportions may differ from those of the original invoice. The original Voucher Amount is never substituted for outstanding.

## Multiple invoices stay supported

For a reliably identified customer, the matcher tests each eligible invoice, every pair, every triple, and so on up to `max_combination` (default five). It never combines invoices from different customers or bank accounts. A resolved account profile can explicitly permit mixed invoice entities; such proposals always require review.

For example, two outstanding balances of 7,080 and 4,720 have basics of 6,000 and 4,000. Their combined outstanding is 11,800 and combined basic is 10,000. A possible 2% deduction is 200, giving an expected payment of 11,600. Both invoice numbers and individual balances are displayed.

Basic is reconstructed **per invoice**, using its configured GST rate, and rounded to two decimals. For uniform-rate scenarios, these basics are added and the deduction is rounded on that sum. For mixed-rate scenarios, each invoice deduction is rounded separately and then added. This also supports a combination whose invoices have different configured GST rates. All calculations use Decimal with ROUND_HALF_UP. The default inclusive tolerance is 1.00; the engine never enlarges it to make a payment fit.

## GST withheld and GST TDS are separate components

There are distinct scenarios:

| Scenario | Calculation using gross 11,800 and basic 10,000 |
|---|---|
| Ordinary possible 2% deduction | 11,800 - 200 = 11,600 |
| Full GST held plus possible 2% deduction | 11,800 - 1,800 - 200 = 9,800 |
| Central-government GST TDS plus possible 2% deduction, GST otherwise paid | 11,800 - 200 - 200 = 11,400 |
| Full GST held plus both possible deductions | 11,800 - 1,800 - 200 - 200 = 9,600 |

The separate **possible GST TDS** is `basic * gst_tds_rate` (default 2%), as specified by SVNT. It is not 2% of the GST component. This is a configurable reconciliation hypothesis, not a determination of tax liability.

Only exact canonical customers in `central_government_customers` receive GST TDS scenarios. The engine does not infer central-government status from words in a name, from a similar amount, or from a bank being government-owned. Use approved aliases to connect the bank's name to the ERP customer. Every GST TDS candidate remains **Check match**, even with an exact amount fit.

`test_gst_withheld` enables the separate full-GST-holding hypothesis **only for customers in `central_government_customers`**. Unlisted customers receive neither full-GST-held nor GST-TDS scenarios. All GST-held candidates require remittance evidence. The output distinguishes the full GST amount held from the separate GST TDS amount.

## A deduction collected with a later payment

Suppose an earlier receipt paid an invoice of 11,800 in full. Its reconstructed basic was 10,000. A later invoice has outstanding 23,600 and basic 20,000. A later receipt of 23,000 can be explained as:

```
Current possible deduction = 20,000 * 2% = 400
Earlier possible deferred deduction = 10,000 * 2% = 200
Expected current receipt = 23,600 - 400 - 200 = 23,000
```

With `test_deferred_deductions` enabled, the app tests this hypothesis only when:

1. Both receipts are in the current upload and identify the same customer reliably.
2. The earlier receipt has a strictly earlier calendar date, and initially had one clean, unique 0% gross-payment proposal.
3. The current invoice or combination does not include an invoice from that earlier proposal.
4. The same tested percentage is applied separately to the current and earlier basics.

The earlier invoice is shown as context, not allocated again. Both receipts become **Check match**. If more than one later receipt might use the same deferred deduction, that conflict is explicit and none is consumed. A later conflicting claim on the earlier invoice also remains subject to the global review checks.

This first implementation tests one earlier receipt at a time. Its proposal may itself contain several invoices. It does not maintain a confirmed carry ledger across uploads, infer ordering within the same day, combine several earlier receipts into one carry, or combine deferred deductions with GST-held/GST-TDS scenarios. These require remittance history and a confirmed allocation workflow. A payment from before the uploaded date range cannot establish a carry; include a suitable statement period and receivables or review it manually. A latest open export may already omit the earlier invoice.

## Rent and other unexplained adjustments

The matcher never invents a rent deduction to force equality. If no scenario fits, it reserves two distinct single-invoice leads and one combination, with the best tested scenario per choice and the signed remaining difference. The second single lead is collapsed on screen. This display reservation is independent of the internal closest-three list used for search bounds. Only a reliable customer with a shortfall on the nearest option creates an `unexplained_shortfall` exception. Unrelated or unnamed amount-only leads cannot establish deductions. Rent, retention, fees and partial payment are possible explanations to investigate; the output does not confirm one without remittance evidence. A candidate outside tolerance remains unallocated.

## How the code runs

| File / function | Responsibility |
|---|---|
| `webapp/views.py: home` | Authenticate, validate two uploads, prevent overlapping active runs, check repeated files, record the audit entry, call the service, and delete temporary inputs according to retention settings |
| `reconciliation/config.py: load_config` | Validate mappings, rates and bounded search settings. Reject accidental net-payment multipliers |
| `reconciliation/readers.py: read_bank` | Parse XLS/XLSX/CSV, preserve references, validate dates/amounts and identify duplicate-reference issues. Credits alone enter matching |
| `reconciliation/readers.py: read_receivables` | Use Voucher No as invoice ID. Exclude JV/DB, invalid/nonpositive balances and duplicate invoice IDs; never use PO as an invoice ID |
| `reconciliation/matcher.py: identification` | Match full customer names, approved aliases or exact invoice references. Partial/conflicting evidence is uncertain |
| `basic_components` | Reconstruct each invoice's basic and GST, then sum them |
| `candidate` | Calculate one rate/scenario and retain every component and its difference |
| `candidates_for` | Generate ordinary, GST-held, approved central-government GST-TDS and eligible deferred scenarios |
| `reconcile` | Search same-customer combinations, classify outcomes, flag invoice/carry conflicts and possible split receipts, reconcile counts/totals |
| `reconciliation/types.py: Candidate.calculation` | Produce the arithmetic explanation used by both the web screen and workbook |
| `reconciliation/reporting.py: export_workbook` | Write the four review sheets, including basic, GST, deductions, earlier-receipt context and review notes |
| `reconciliation/service.py: run_reconciliation` | Coordinate parsing, matching, count/value controls and output; no ERP write |

When customer evidence is missing **or ambiguous**, the engine searches customer accounts separately to suggest amount candidates, but it cannot declare a clear proposal. Partial names are search hints, not an exclusive filter. For example, a generic parent-company narration must not exclude invoices filed under a division's name. Accounts are never automatically merged and a combination never crosses customer boundaries. The workbook distinguishes the customer indicated by bank text from the candidate invoice's actual customer. An invoice dated after the bank credit is excluded from ordinary candidates and may be flagged as an advance.

Candidates are sorted by exact invoice-reference evidence, absolute difference, configured rate order, scenario/review properties, then invoice age and stable identifiers. Customer reliability governs search scope and classification. Sorting is for display: multiple fitting candidates remain ambiguous even if one sorts first. All invoices searched have positive open balances.

## Statuses and safety checks

- **Matched:** reliable customer, one fitting ordinary candidate, complete bounded search and no unresolved duplicate/conflict or deduction-basis warning. Verify remittance before accounting.
- **Check match:** an amount fits, but identity, invoice choice, GST holding/TDS, deferred deductions, partly settled basis, duplicate rows, competing claims or search truncation needs confirmation.
- **No match:** no fitting candidate in the completed configured search. Closest candidates are explanations, not allocations. Partial/split suggestions stay here with a plain-language check.
- **Search incomplete:** no fit found and a search limit reached; not a completed no-match result.

Previous-upload history is separate. Seen before does not prove booking; check accounting records before posting again. It never suppresses mathematical candidates. Within-statement duplicate rows and global conflicts still prevent Matched status.

`matcher.reconcile` attaches structured `review_codes` and `previously_seen`. `review.review_details` creates the label and short check list; `review_summary` counts each unique credit once. The web payload and XLSX writer use the same functions. `candidate_details` shows every monetary component, with full arithmetic on demand. Legacy internal status/counts remain for compatibility and audit diagnostics, not the new display categories. Saved reports without `review_schema = 2` use the original template and are not rewritten.

The search runs in two passes:

1. Check individual invoices for **every credit first**, using cached per-invoice basic/GST calculations. Each credit has its own `max_evaluations` and `max_candidates` caps. A difficult earlier credit cannot consume a later credit's single-invoice pass.
2. Try deferred scenarios and combinations of two through `max_combination` invoices. Customer accounts take turns at each combination size. Skip only branches whose safe amount bounds cannot match the receipt or improve the internal closest-three list or the separately reserved combination lead. Bounds include rounding margins and possible deferred deductions; they never stop merely because one match was found.

`max_receipt_seconds` limits the combination work for one credit (default two seconds). `max_run_seconds` limits the shared combination phase (default 60 seconds). Individual-invoice checks, parsing and report creation are outside that timer and are bounded by input/evaluation limits. More enabled scenarios use more of the same evaluation budget. Warnings identify whether the individual-invoice pass, per-credit evaluation cap, candidate display cap, per-credit combination time or shared combination time was exhausted. Already-found candidates remain visible, and an incomplete search can never claim a unique clear match. The combination-size bound defines the search scope; it does not assert that larger combinations are impossible.

Run Summary records elapsed matching seconds, single-invoice scenarios checked, total scenarios checked and the number of incomplete credit searches. Normal runtime depends on invoice counts and customer ambiguity. Two different open invoices with identical amounts still require review, even if their deduction calculations fit exactly; invoice age only orders their display.

Global conflict checks inspect every fitting candidate. If the same invoice appears on more than one credit, both credits require review. Duplicate bank rows are represented once and flagged. Previous processing fingerprints flag repeat/overlapping statements; they are not evidence that a proposal was booked. Basic run counts count each unique credit once even when its workbook has several candidate rows.

## Configuration and retesting

The web app uses `SVNT_RECON_CONFIG` if set; otherwise `config/local.json` when present, then `config/reconciliation.json`. The local profile is private and excluded from source packages. Keep its version/rules in sync when copying profiles. Tests and the synthetic generator deliberately use the shipped profile, independent of the private one.

Example private settings using fictional names:

```json
{
  "rates": ["0", "0.001", "0.02", "0.10"],
  "gst_rate": "0.18",
  "invoice_gst_rates": {"SVIN/26-27/9999": "0.05"},
  "test_gst_withheld": true,
  "gst_tds_rate": "0.02",
  "central_government_customers": ["SYNTHETIC CENTRAL AGENCY"],
  "aliases": {"SYNTHETIC CENTRAL AGENCY": ["SYNTHETIC AGENCY PAYMENT"]},
  "test_deferred_deductions": true
}
```

These are selected keys to edit in a complete profile, not a standalone config file. Use the exact merged customer names from Grow Smart. Do not add uncertain customers to the approved list.

Restart the server after code changes. Upload the synthetic files first, inspect calculations, then rerun real inputs. Existing reports are historical snapshots and are not rewritten. Reprocessed credits retain a separate Seen before warning even when arithmetic fits. Do not erase audit history to obtain matches. Original and account-resolved configuration digests are recorded separately; explicit rerun is consistent in the workbook and web summary.

## Account and customer scope

`read_bank` extracts only the final four digits of the labelled account field before the transaction headings. `accounts.scope_account` checks the explicit selection, chooses the stable fingerprint profile and filters invoice entities. Matching and stored repeat fingerprints use the same resolved bank profile.

`identification` uses customer names, approved aliases and exact invoice references, never PO numbers. Configured beneficiary names are removed from NEFT/RTGS payer text to avoid treating the recipient as the payer. Generic parent names expand to branches using normalized name prefixes; this is search evidence, not a verified merge. Partial-name accounts remain review-required. Named payers search only plausible accounts. Unknown cheque payers can receive amount-only leads. The algorithm cannot establish every corporate relationship or identify a cheque payer from amounts alone.

Combined receivables tables are remapped at repeated headers. Rows retain their original sheet row numbers. Duplicate full invoice IDs are excluded. REC entries are exceptions, not assumed tax-inclusive invoices. The account scope and excluded/adjustment counts appear in Run Summary. Same-customer SVINFO/SVBLR combinations are enabled for the approved shared bank account. They are proposals for manual review, not automatic netting or posting. Deferred deductions across entities remain excluded.

The web review distinguishes match results from upload history. Matched - Review contains fitting candidates; Unmatched contains every receipt without a fit, even if repeat or uncertainty flags require review. Nearby options outside tolerance are not matches.
# Customer-specific combination limits and repeated options

The global maximum is five invoices, with an optional lower `customer_max_combination` limit for each exact customer name. SVNT confirmed a maximum of three for HZL site accounts. The cap applies during candidate generation, including closest leads; singles are still checked first. It is a business search boundary, not proof that a fitting combination was paid.

When a generic legal company name appears in narration and the export contains its site accounts, search those accounts separately. A different legal company that merely shares words in the name is excluded when the company-name evidence distinguishes it. Site identity remains unconfirmed.

The review screen groups options only when customer, entities, amounts, deduction scenario and review caveats agree. Every invoice selection and its calculation remains expandable; the workbook retains the individual candidates. Grouping neither selects an invoice nor removes competing allocations. Unexplained shortfalls remain unexplained: rent or other deductions must come from remittance evidence.



## Different possible rates per invoice

`test_mixed_invoice_rates` enables testing assignments of the configured `rates` to each invoice in an ordinary combination. Repeated equal-rate assignments are skipped because the existing uniform scenario already covers them. Uniform scenarios keep aggregate rounding; mixed scenarios round each invoice deduction to paise before summing. `Candidate.invoice_deductions` retains invoice ID, basic, rate and deduction. `Candidate.rate` is `None` for mixed scenarios; the workbook labels the rate cell Mixed and shows every rate in the calculation.

Pairs are searched before triples and larger combinations. Within each combination, ordinary uniform/GST/deferred scenarios precede ordinary mixed-rate assignments. A depth-first rate search uses remaining minimum/maximum deductions to skip only assignments outside the current safe amount bounds. It checks the same time/evaluation limits as the combination search. Every receipt still gets its single-invoice pass first. Tests compare pruned mixed assignments with an independent exhaustive calculation, including per-invoice rounding.

Mixed-rate candidates always carry `mixed_invoice_rates` review evidence. The rate assignment is not inferred tax classification. GST withholding, additional GST TDS and deferred deductions are not combined with mixed rates in this version. Customer, entity, date, invoice-count and duplicate-allocation checks still apply. Different rate assignments on equal-sized invoices remain distinct options.

`single_leads` preserves the two closest distinct individual invoices. `combination_leads` preserves the closest invoice combination. Each keeps its best tested scenario; they are displayed only when no fitting candidate exists. These leads cannot allocate invoices or widen tolerance. If a search limit is reached, they are the best found so far. The second single is expandable, and all three appear in the Unmatched workbook sheet.
