"""Deterministic candidate search; never posts or silently allocates uncertainty."""
import hashlib
import hmac
import itertools
import json
import re
import time
from collections import defaultdict
from dataclasses import replace
from decimal import Decimal, ROUND_HALF_UP

from .readers import norm
from .types import Candidate, Outcome, issue

CENT = Decimal('.01')


def combination_limit(customer, cfg):
    return min(cfg['max_combination'], cfg.get('customer_max_combination', {}).get(customer, cfg['max_combination']))


def entity_scope(entity, cfg):
    for group in cfg.get('mixed_entity_groups', []):
        if entity in group:
            return tuple(sorted(group))
    return (entity,)


def identity(receipt, profile):
    return json.dumps([profile, receipt.date.isoformat(), receipt.reference.strip().upper(),
                       str(receipt.credit), str(receipt.debit), norm(receipt.description)], separators=(',', ':'))


def fingerprint(receipt, profile, secret):
    return hmac.new(secret.encode(), identity(receipt, profile).encode(), hashlib.sha256).hexdigest()


def customer_text(value):
    """Compare common legal spellings without merging ERP customer accounts."""
    value = re.sub(r'^\s*M\s*[/\. ]\s*S[.\s]+', '', str(value), flags=re.I)
    value = re.sub(r'\s*-\s*DEBTOR\s*$', '', value, flags=re.I)
    aliases = {'PVT': 'PRIVATE', 'LTD': 'LIMITED'}
    return ' '.join(aliases.get(token, token) for token in norm(value).split())


def identification(receipt, invoices, cfg):
    names = {i.customer for i in invoices}
    raw_description = receipt.description
    # NEFT/RTGS exports put the payer between the IFSC and our beneficiary.
    # Removing our beneficiary avoids identifying SVNT itself as the customer.
    payer = re.search(r'(?:NEFT|RTGS)\s+CR-\w{11}-(.+)', raw_description, re.I)
    search_text = payer[1] if payer else raw_description
    for beneficiary in cfg.get('beneficiary_names', []):
        pattern = r'\s*[-]\s*' + r'[\W_]*'.join(re.escape(t) for t in norm(beneficiary).split()) + r'(?!\w)'
        search_text = re.split(pattern, search_text, maxsplit=1, flags=re.I)[0]
    description = ' ' + customer_text(search_text) + ' '
    hints = {name for phrase, members in cfg.get('customer_search_groups', {}).items()
             if ' ' + customer_text(phrase) + ' ' in description for name in members if name in names}
    direct = {name for name in names if customer_text(name) and ' ' + customer_text(name) + ' ' in description}
    for canonical, aliases in cfg['aliases'].items():
        if canonical in names and any(customer_text(a) and ' ' + customer_text(a) + ' ' in description for a in aliases):
            direct.add(canonical)
    refs = {i.id for i in invoices if re.search(r'(?<![\w/\-])' + re.escape(i.id) + r'(?![\w/\-])', receipt.description, re.I)}
    ref_names = {i.customer for i in invoices if i.id in refs}
    combined = direct | ref_names
    legal = {'THE', 'AND', 'LTD', 'LIMITED', 'PVT', 'PRIVATE', 'DEBTOR'}
    def core(name):
        return [v for v in customer_text(name).split() if v not in legal]
    # Expand a generic parent to its branches without adding unrelated firms.
    family = combined | hints
    for parent in combined:
        parent_core = core(parent)
        if parent_core and not refs:
            family.update(n for n in names if core(n)[:len(parent_core)] == parent_core)
    collisions = defaultdict(set)
    for name in names:
        collisions[customer_text(name)].add(name)
    reliable = len(combined) == 1
    generic_parent = False
    if reliable:
        only = next(iter(combined))
        if len(collisions[customer_text(only)]) > 1:
            reliable = False
        if not refs and len(family) > 1:
            generic_parent = True
            reliable = False
    if reliable:
        evidence = 'Exact invoice reference' if refs else 'Full customer name or approved alias'
        return combined, True, evidence, refs
    if combined:
        return family, False, ('Generic customer name may refer to a branch' if generic_parent else
                                 'Ambiguous or conflicting customer/reference evidence'), refs
    stop = {'THE', 'AND', 'LTD', 'LIMITED', 'PVT', 'PRIVATE', 'INDIA', 'NEFT', 'RTGS', 'PAYMENT'}
    tokens = set(customer_text(search_text).split()) - stop
    # A complete legal company name can identify a family whose ERP entries
    # all carry site suffixes. Do not widen it to another legal company merely
    # because the first two words are shared (e.g. a separately named Alloy firm).
    legal_family = set()
    for name in names:
        company = customer_text(name).split()
        positions = [j for j, word in enumerate(company) if word in ('PRIVATE', 'LIMITED')]
        if positions:
            base = ' '.join(company[:min(positions)])
            if base and any(' ' + base + ' ' + suffix + ' ' in description for suffix in ('LIMITED', 'PRIVATE LIMITED')):
                legal_family.add(name)
    scores = {name: len(set(parts) & tokens) for name in names
              if (parts := [t for t in customer_text(name).split() if t not in stop]) and parts[0] in tokens}
    best = max(scores.values(), default=0)
    weak = {name for name, score in scores.items() if score >= 2 and score == best}
    if legal_family:
        weak = legal_family
    weak |= hints
    return weak, False, ('Partial customer text' if weak else
                         'Named payer not found in receivables' if payer else 'No reliable customer identification'), refs


def basic_components(invoices, cfg):
    """Reconstruct each open balance separately, allowing mixed GST rates."""
    base = sum((i.outstanding for i in invoices), Decimal('0'))
    parts = [(i, Decimal(cfg.get('invoice_gst_rates', {}).get(i.id, cfg.get('gst_rate', '.18')))) for i in invoices]
    basics = [(i, rate, (i.outstanding / (1 + rate)).quantize(CENT, rounding=ROUND_HALF_UP)) for i, rate in parts]
    basic = sum((b for _, _, b in basics), Decimal('0'))
    breakdown = '; '.join(f'{i.id}: {i.outstanding:.2f} / {1+r} = {b:.2f} '
                         f'(configured GST {r*100:g}%)' for i, r, b in basics)
    return base, basic, base - basic, breakdown


def candidate(invoices, credit, rate, evidence, refs, cfg=None, *, components=None,
              hold_gst=False, additional_rate=Decimal('0'), prior=None):
    cfg = cfg or {}
    base, basic, gst, breakdown = components or basic_components(invoices, cfg)
    deduction = (basic * rate).quantize(CENT, rounding=ROUND_HALF_UP)
    held = gst if hold_gst else Decimal('0')
    additional = (basic * additional_rate).quantize(CENT, rounding=ROUND_HALF_UP)
    prior_receipt, prior_candidate = prior if prior else (None, None)
    prior_basic = prior_candidate.basic if prior else Decimal('0')
    deferred = (prior_basic * rate).quantize(CENT, rounding=ROUND_HALF_UP)
    net = base - deduction - held - additional - deferred
    notes = []
    if len({i.entity for i in invoices}) > 1:
        entities = ' + '.join(sorted({i.entity for i in invoices}))
        notes.append(f'Invoices span {entities} in the same bank account. Confirm that this payment covers these entities; no automatic allocation.')
    if hold_gst:
        notes.append('GST withholding is a hypothesis; verify customer remittance. Government status is not inferred.')
    if additional_rate:
        notes.append('Possible GST TDS on basic: approved central-government customer rule; verify deduction certificate.')
    if prior:
        notes.append('Earlier 0% proposal does not prove a deduction is owed; verify both remittances.')
    if (rate or hold_gst or additional_rate) and any(i.original is not None and i.outstanding < i.original for i in invoices):
        notes.append('Partly settled balance: reconstructed basic assumes remaining GST is proportional; verify allocation.')
    return Candidate(invoices, rate, base, deduction, net, credit - net, evidence,
                     bool(refs) and refs <= {i.id for i in invoices}, basic=basic, gst=gst,
                     gst_withheld=held, additional_rate=additional_rate, additional_withheld=additional,
                     deferred_basic=prior_basic, deferred_deduction=deferred,
                     prior_reference=prior_receipt.reference if prior else '',
                     prior_row=prior_receipt.row if prior else None,
                     prior_invoices='; '.join(i.id for i in prior_candidate.invoices) if prior else '',
                     basic_breakdown=breakdown, review_notes=' '.join(notes))


def mixed_rate_candidates(invoices, credit, rates, evidence, refs, cfg, components,
                          component_cache=None, bounds=None, stop=None):
    """Enumerate per-invoice rates with exact, safe deduction bounds.

    Ordinary deductions only; GST holding and deferred scenarios keep their
    existing uniform-rate rules. Mixed rates always require remittance review.
    """
    if len(invoices) < 2 or not cfg.get('test_mixed_invoice_rates', True):
        return
    basics = [(component_cache[i.id] if component_cache is not None else basic_components((i,), cfg))[1]
              for i in invoices]
    choices = [[(r, (basic*r).quantize(CENT, rounding=ROUND_HALF_UP)) for r in rates] for basic in basics]
    suffix_min, suffix_max = [Decimal('0')] * (len(invoices)+1), [Decimal('0')] * (len(invoices)+1)
    for index in range(len(invoices)-1, -1, -1):
        suffix_min[index] = suffix_min[index+1] + min(d for _, d in choices[index])
        suffix_max[index] = suffix_max[index+1] + max(d for _, d in choices[index])
    base = components[0]

    def walk(index, selected, deducted):
        if stop is not None and stop():
            return
        if bounds is not None:
            low, high = bounds()
            if base - deducted - suffix_max[index] > high or base - deducted - suffix_min[index] < low:
                return
        if index == len(invoices):
            if len({r for r, _ in selected}) < 2:
                return  # Uniform scenarios were tested with aggregate rounding.
            c = candidate(invoices, credit, Decimal('0'), evidence, refs, cfg, components=components)
            notes = [c.review_notes, 'Different possible deduction rates per invoice; confirm each rate against remittance.']
            if any(i.original is not None and i.outstanding < i.original for i in invoices):
                notes.append('Partly settled balance: reconstructed basic assumes remaining GST is proportional; verify allocation.')
            yield replace(c, rate=None, deduction=deducted, net=base-deducted,
                          difference=credit-(base-deducted), review_notes=' '.join(n for n in notes if n),
                          invoice_deductions=tuple((i.id, basic, r, d) for i, basic, (r, d) in zip(invoices, basics, selected)))
            return
        for choice in choices[index]:
            yield from walk(index+1, selected+[choice], deducted+choice[1])

    yield from walk(0, [], Decimal('0'))


def candidates_for(invoices, credit, rates, evidence, refs, cfg, priors=(), component_cache=None,
                   mixed_bounds=None, stop=None):
    if len(invoices) > combination_limit(invoices[0].customer, cfg):
        return
    if len({entity_scope(i.entity, cfg) for i in invoices}) != 1:
        return
    if component_cache is None:
        components = basic_components(invoices, cfg)
    else:
        pieces = [component_cache[i.id] for i in invoices]
        components = (sum((p[0] for p in pieces), Decimal('0')),
                      sum((p[1] for p in pieces), Decimal('0')),
                      sum((p[2] for p in pieces), Decimal('0')), '; '.join(p[3] for p in pieces))
    for rate in rates:
        yield candidate(invoices, credit, rate, evidence, refs, cfg, components=components)
        # GST TDS is restricted to an explicit customer list. It can coexist
        # with GST being paid or held, and is never itself a clear allocation.
        extra = Decimal(cfg.get('gst_tds_rate', '.02'))
        approved = invoices[0].customer in cfg.get('central_government_customers', [])
        if approved and extra > 0:
            yield candidate(invoices, credit, rate, evidence, refs, cfg, components=components, additional_rate=extra)
        if approved and cfg.get('test_gst_withheld', True) and components[2] > 0:
            for extra in ([Decimal('0'), extra] if approved and extra > 0 else [Decimal('0')]):
                yield candidate(invoices, credit, rate, evidence, refs, cfg, components=components,
                                hold_gst=True, additional_rate=extra)
        if rate:
            identifiers = {i.id for i in invoices}
            for prior in priors:
                if (len({i.entity for i in invoices}) == 1 and
                        invoices[0].entity == prior[1].invoices[0].entity and
                        not identifiers.intersection(i.id for i in prior[1].invoices)):
                    yield candidate(invoices, credit, rate, evidence, refs, cfg, components=components, prior=prior)
    yield from mixed_rate_candidates(invoices, credit, rates, evidence, refs, cfg, components,
                                     component_cache, mixed_bounds, stop)


def ranking(c, rates):
    return (not c.reference_hit, abs(c.difference), rates.index(c.rate) if c.rate is not None else len(rates), bool(c.review_notes),
            c.scenario, c.additional_rate, c.prior_reference,
            min(i.date for i in c.invoices), tuple(i.id for i in c.invoices), c.invoice_deductions)


def lead_order(c):
    return (abs(c.difference), tuple(i.id for i in c.invoices), c.rate if c.rate is not None else Decimal('1'),
            c.scenario, c.invoice_deductions)


def keep_candidate(c, matches, closest, cfg, tolerance, single_leads=None, combination_leads=None):
    """Retain bounded results; return whether the fitting-candidate cap was hit."""
    if c.net <= 0:
        return False
    bucket = single_leads if len(c.invoices) == 1 else combination_leads
    if bucket is not None:
        # Reserve different invoice choices, rather than several rates on one invoice.
        key = tuple(sorted(i.id for i in c.invoices))
        existing = next((v for v in bucket if tuple(sorted(i.id for i in v.invoices)) == key), None)
        if existing is None or lead_order(c) < lead_order(existing):
            if existing is not None:
                bucket.remove(existing)
            bucket.append(c)
            bucket.sort(key=lead_order)
            del bucket[2 if len(c.invoices) == 1 else 1:]
    overflow = False
    if abs(c.difference) <= tolerance:
        if len(matches) < cfg['max_candidates']:
            matches.append(c)
        else:
            overflow = True
    if len(closest) < 3 or abs(c.difference) < abs(closest[-1].difference):
        closest.append(c)
        closest.sort(key=lead_order)
        del closest[3:]
    return overflow


def bounded_combinations(invoices, size, minimum_nets, bounds, deferred_max=Decimal('0'), stop=None):
    """Skip only branches whose safe amount interval cannot improve results.

    Rounded aggregate deductions can differ from summed invoice deductions.
    Two cents per component plus a margin safely encloses that discrepancy.
    bounds() changes as closer candidates are found. No match is pruned merely
    because an earlier candidate happened to fit.
    """
    ordered = sorted(invoices, key=lambda i: (minimum_nets[i.id], i.id))
    prefix = [Decimal('0')]
    for inv in ordered:
        prefix.append(prefix[-1] + minimum_nets[inv.id])
    largest = sorted((i.outstanding for i in ordered), reverse=True)
    gross_bounds = [sum(largest[:k], Decimal('0')) for k in range(size + 1)]
    margin = CENT * 2 * (size + 1)

    def walk(start, chosen, low_net, gross):
        if stop is not None and stop():
            return
        needed = size - len(chosen)
        if not needed:
            yield tuple(chosen)
            return
        lower, upper = bounds()
        if gross + gross_bounds[needed] < lower:
            return
        for index in range(start, len(ordered) - needed + 1):
            lower, upper = bounds()
            minimum = low_net + prefix[index + needed] - prefix[index] - margin - deferred_max
            if minimum > upper:
                break
            inv = ordered[index]
            yield from walk(index + 1, chosen + [inv], low_net + minimum_nets[inv.id], gross + inv.outstanding)

    yield from walk(0, [], Decimal('0'), Decimal('0'))


def round_robin(iterators):
    """Give each customer a turn rather than exhaust one customer's search."""
    active = list(iterators)
    while active:
        remaining = []
        for iterator in active:
            try:
                yield next(iterator)
                remaining.append(iterator)
            except StopIteration:
                pass
        active = remaining


def reconcile(records, invoices, cfg, previous_fingerprints=None, secret='local-test-only'):
    started = time.monotonic()
    rates, tolerance = [Decimal(r) for r in cfg['rates']], Decimal(cfg['tolerance'])
    issues, outcomes = [], []
    previous_fingerprints = previous_fingerprints or set()
    groups = defaultdict(list)
    for r in records:
        if r.credit > 0:
            groups[identity(r, cfg['bank_profile'])].append(r)
    duplicate_count = sum(len(g) - 1 for g in groups.values())
    duplicate_total = sum((g[0].credit * (len(g) - 1) for g in groups.values()), Decimal('0'))
    customers = defaultdict(list)
    for invoice in invoices:
        customers[invoice.customer].append(invoice)
    normalized = defaultdict(set)
    for name in customers:
        normalized[norm(name)].add(name)
    for names in normalized.values():
        if len(names) > 1:
            rows = [str(i.row) for i in invoices if i.customer in names]
            issues.append(issue('Receivables', ', '.join(rows), 'customer_collision',
                                'Different source customer names normalize alike. Configure an explicit merge only after verification.'))

    component_cache = {i.id: basic_components((i,), cfg) for i in invoices}
    singles = {i.id: list(candidates_for((i,), Decimal('0'), rates, '', set(), cfg,
                                        component_cache=component_cache)) for i in invoices}
    minimum_nets = {key: min(c.net for c in values) for key, values in singles.items()}
    ordered_groups = sorted(groups.values(), key=lambda g: (g[0].date, g[0].reference, g[0].row))
    prepared = []
    total_evaluations = 0
    # All receipts get their single-invoice checks BEFORE any expensive
    # combinations. A previous receipt cannot consume a later receipt's pass.
    for duplicates in ordered_groups:
        receipt = duplicates[0]
        names, reliable, evidence, refs = identification(receipt, invoices, cfg)
        # Amount proximity must not override an identified payer or payer family.
        scoped = (sorted(names) if names else [] if evidence == 'Named payer not found in receivables'
                  else sorted(customers))
        eligible = {name: [i for i in customers[name] if i.date <= receipt.date] for name in scoped}
        matches, closest, limits = [], [], set()
        single_leads, combination_leads = [], []
        evaluations = 0
        for inv in (i for name in scoped for i in sorted(eligible[name], key=lambda i: i.id)):
            for template in singles[inv.id]:
                if evaluations >= cfg['max_evaluations']:
                    limits.add('per-credit evaluation limit during single-invoice checks')
                    break
                c = replace(template, difference=receipt.credit-template.net, evidence=evidence,
                            reference_hit=bool(refs) and refs <= {inv.id})
                evaluations += 1
                if keep_candidate(c, matches, closest, cfg, tolerance, single_leads, combination_leads):
                    limits.add('candidate display limit during single-invoice checks')
            if limits:
                break
        prepared.append((names, reliable, evidence, refs, eligible, matches, closest, evaluations, limits, single_leads, combination_leads))
    single_evaluations = sum(state[7] for state in prepared)

    # This budget covers expensive combinations, not the mandatory single pass.
    combination_started = time.monotonic()
    gross_proposals = defaultdict(list)
    for duplicates, state in zip(ordered_groups, prepared):
        receipt = duplicates[0]
        names, reliable, evidence, refs, eligible_by_name, matches, closest, evaluations, limits, single_leads, combination_leads = state
        flags = list(receipt.flags)
        review_codes = ['bank_details'] if flags else []
        if any('reference reused' in f.lower() for f in flags):
            review_codes = ['reused_reference']
            if len(flags) > 1:
                review_codes.append('bank_details')
        if len(duplicates) > 1:
            review_codes.append('duplicate_rows')
            flags.append('Identical bank row repeated; represented once and held for review.')
            issues.append(issue('Bank', ', '.join(str(r.row) for r in duplicates), 'duplicate_transaction', flags[-1]))
        previously_seen = fingerprint(receipt, cfg['bank_profile'], secret) in previous_fingerprints
        if previously_seen:
            flags.append('Seen in a previous completed run. Check whether this payment has already been recorded.')
        if not reliable:
            review_codes.append('payer_not_in_export' if evidence == 'Named payer not found in receivables' else
                                'confirm_customer' if names else 'unknown_payer')
            issues.append(issue('Bank', receipt.row, 'customer_uncertain', evidence))
            evidence += ('; searched only the indicated customer accounts; confirm customer/branch' if names else
                         '; no customer invoices searched' if not eligible_by_name else
                         '; amount-only leads; payer must be confirmed')
        if names and not any(eligible_by_name.values()):
            review_codes.append('no_eligible_invoices')
        priors = []
        if reliable and cfg.get('test_deferred_deductions', True):
            priors = [(r, c) for r, c in gross_proposals[next(iter(names))] if r.date < receipt.date]
        receipt_started = time.monotonic()
        def stop_search():
            if evaluations >= cfg['max_evaluations']:
                limits.add('per-credit evaluation limit')
            if time.monotonic() - combination_started >= cfg['max_run_seconds']:
                limits.add('shared combination time limit')
            if time.monotonic() - receipt_started >= cfg.get('max_receipt_seconds', 2):
                limits.add('per-credit combination time limit')
            return bool(limits)

        def bounds():
            distance = max(tolerance, abs(closest[-1].difference)) if len(closest) == 3 else Decimal('Infinity')
            # Singles must not prune away the separately reserved combination lead.
            distance = max(distance, abs(combination_leads[0].difference)) if combination_leads else Decimal('Infinity')
            return receipt.credit-distance, receipt.credit+distance

        def search_combinations():
            # Ordinary singles were already checked. Deferred singles need the
            # earlier chronological outcomes, and are evaluated in this phase.
            if priors:
                for name, eligible in eligible_by_name.items():
                    for inv in eligible:
                        for c in candidates_for((inv,), receipt.credit, rates, evidence, refs, cfg, priors, component_cache):
                            if c.prior_row is not None:
                                yield c
            deferred_max = max((c.basic * max(rates) for _, c in priors), default=Decimal('0')) + CENT
            for size in range(2, cfg['max_combination'] + 1):
                entity_groups = []
                for eligible in eligible_by_name.values():
                    if not eligible or size > combination_limit(eligible[0].customer, cfg):
                        continue
                    for scope in sorted({entity_scope(i.entity, cfg) for i in eligible}):
                        entity_groups.append([i for i in eligible if entity_scope(i.entity, cfg) == scope])
                iterators = [bounded_combinations(eligible, size, minimum_nets, bounds, deferred_max, stop_search)
                             for eligible in entity_groups if len(eligible) >= size]
                for combination in round_robin(iterators):
                    yield from candidates_for(combination, receipt.credit, rates, evidence, refs, cfg, priors, component_cache,
                                              mixed_bounds=bounds, stop=stop_search)

        if not limits:
            for c in search_combinations():
                if stop_search():
                    break
                evaluations += 1
                if keep_candidate(c, matches, closest, cfg, tolerance, single_leads, combination_leads):
                    limits.add('candidate display limit')
                    break
        matches.sort(key=lambda c: ranking(c, rates))
        incomplete = bool(limits)
        if incomplete:
            review_codes.append('search_incomplete')
            flags.append('Search incomplete: ' + ', '.join(sorted(limits)) +
                         f'. Evaluated {evaluations} scenarios for this credit. Candidates already found are retained; no unique allocation is asserted.')
        if matches:
            if len(matches) > 1:
                review_codes.append('multiple_options')
            for c in matches:
                if c.invoice_deductions:
                    review_codes.append('mixed_invoice_rates')
                if c.gst_withheld or c.additional_withheld:
                    review_codes.append('confirm_gst')
                if c.prior_row is not None:
                    review_codes.append('deferred_deduction')
                if len({i.entity for i in c.invoices}) > 1:
                    review_codes.append('mixed_entities')
                if c.review_notes and any(i.original is not None and i.outstanding < i.original for i in c.invoices):
                    review_codes.append('partial_balance')
            special_notes = list(dict.fromkeys(c.review_notes for c in matches if c.review_notes))
            status = 'Clear proposal' if reliable and len(matches) == 1 and not flags and not special_notes else 'Review required'
            reason = 'Unique candidate within configured search scope; pending human review.' if status == 'Clear proposal' else '; '.join(flags + ([evidence] if not reliable else []) + (['Multiple plausible candidates; none selected.'] if len(matches) > 1 else []) + special_notes)
            for c in matches:
                if c.review_notes:
                    issues.append(issue('Bank', receipt.row, 'deduction_basis_review', c.calculation))
            # Upload history is not accounting evidence. It must not change the
            # mathematical candidates when the identical statement is rerun.
            if reliable and len(matches) == 1 and not review_codes and matches[0].rate == 0:
                gross_proposals[next(iter(names))].append((receipt, matches[0]))
                reason += ' No deduction observed; this does not establish whether a deduction will be collected later.'
        elif incomplete or flags:
            status, reason = 'Review required', 'No invoice match found. ' + '; '.join(flags)
        else:
            status, reason = 'Unmatched', 'No eligible invoice or combination meets the configured tolerance.'
        if not matches and reliable:
            remaining = [i for i in invoices if i.customer in names and i.date <= receipt.date]
            if remaining and receipt.credit < min(c.net for i in remaining for c in candidates_for((i,), receipt.credit, rates, evidence, refs, cfg)):
                review_codes.append('possible_partial')
                reason += ' Possible partial payment; request remittance allocation.'
                issues.append(issue('Bank', receipt.row, 'possible_partial', 'Receipt is below the tested net balances; no automatic allocation.'))
            future = [i for i in invoices if i.customer in names and i.date > receipt.date]
            if any(abs(c.difference) <= tolerance for i in future for c in candidates_for((i,), receipt.credit, rates, evidence, refs, cfg)):
                review_codes.append('later_invoice')
                reason += ' A later-dated invoice fits; possible advance requires review.'
                issues.append(issue('Bank', receipt.row, 'possible_advance', 'Later-dated invoice options, not allocated: ' + '; '.join(f'{i.id} dated {i.date}, expected {c.net:.2f}, difference {c.difference:.2f}' for i in future for c in candidates_for((i,), receipt.credit, rates, evidence, refs, cfg) if abs(c.difference) <= tolerance)))
        if not matches:
            shortfall = closest[0] if closest and reliable and closest[0].difference < -tolerance else None
            if shortfall:
                residual = -shortfall.difference
                reason += f' The nearest option is {residual:.2f} above the receipt. Ask for invoice allocation and deduction details.'
                issues.append(issue('Bank', receipt.row, 'unexplained_shortfall',
                                    f'Unallocated residual {residual:.2f}; candidate customer {shortfall.invoices[0].customer}. '
                                    'Customer and allocation must be verified. Room rent or another adjustment cannot be inferred from amount alone. ' + shortfall.calculation))
            if not reliable:
                reason += (' Confirm the customer or branch and request the paid invoice numbers.' if names else
                           ' Ask for the payer name and paid invoice numbers. Amount-only leads do not identify the payer.')
        for flag in flags:
            issues.append(issue('Bank', receipt.row, 'review_flag', flag))
        limits_by_customer = {name: combination_limit(name, cfg) for name in eligible_by_name}
        outcomes.append(Outcome(receipt, status, '; '.join(sorted(names)), evidence, reason, matches, closest,
                                list(dict.fromkeys(review_codes)), previously_seen, limits_by_customer,
                                single_leads, combination_leads))
        total_evaluations += evaluations

    # Earlier receipts remain context, never another invoice allocation. Both ends
    # of an inferred carry need review, including reuse by several later receipts.
    deferred_uses = defaultdict(set)
    for o in outcomes:
        for c in o.candidates:
            if c.prior_row is not None:
                deferred_uses[c.prior_row].add(o.receipt.row)
    for prior_row, later_rows in deferred_uses.items():
        note = f'Earlier 0% receipt at bank row {prior_row} may supply a deferred deduction to rows {sorted(later_rows)}. Verify remittances; no carry balance is booked or consumed.'
        if len(later_rows) > 1:
            note += ' Competing uses of the same possible deferred deduction; none selected.'
        issues.append(issue('Bank', prior_row, 'possible_deferred_deduction', note))
        for o in outcomes:
            if o.receipt.row == prior_row or o.receipt.row in later_rows:
                o.status = 'Review required'
                o.review_codes.append('deferred_deduction')
                o.reason += ' ' + note

    # Resolve globally: even an alternative on another receipt prevents a clear allocation.
    uses = defaultdict(set)
    for index, outcome in enumerate(outcomes):
        for c in outcome.candidates:
            for invoice in c.invoices:
                uses[invoice.id].add(index)
    for identifier, indices in uses.items():
        if len(indices) > 1:
            rows = ', '.join(str(outcomes[i].receipt.row) for i in sorted(indices))
            issues.append(issue('Bank', rows, 'allocation_conflict', f'Invoice {identifier} appears in proposals for multiple receipts. None allocated.'))
            for index in indices:
                o = outcomes[index]
                o.status = 'Review required'
                o.review_codes.append('allocation_conflict')
                o.reason += ' Invoice is also a candidate for another bank credit; no allocation made.'

    # Small, bounded two-receipt split diagnostic. These are suggestions, never allocations.
    by_customer = defaultdict(list)
    for o in outcomes:
        if o.customer in customers and o.evidence in ('Full customer name or approved alias', 'Exact invoice reference'):
            by_customer[o.customer].append(o)
    split_checks = 0
    for name, customer_outcomes in by_customer.items():
        for a, b in itertools.combinations(customer_outcomes, 2):
            if a.candidates or b.candidates:
                continue
            if split_checks >= cfg['max_evaluations'] or time.monotonic() - started >= cfg['max_run_seconds']:
                break
            split_checks += 1
            for i in customers[name]:
                if i.date > min(a.receipt.date, b.receipt.date):
                    continue
                if any(abs(c.difference) <= tolerance for c in candidates_for((i,), a.receipt.credit + b.receipt.credit, rates, '', set(), cfg)):
                    reason = f'Possible two-receipt split for {i.id}; request remittance advice. Not allocated.'
                    issues.append(issue('Bank', f'{a.receipt.row}, {b.receipt.row}', 'possible_split', reason))
                    for o in (a, b):
                        o.status = 'Review required'
                        o.review_codes.append('possible_split')
                        o.reason += ' ' + reason
    stats = {'unique_credit_count': len(outcomes), 'unique_credit_total': sum((o.receipt.credit for o in outcomes), Decimal('0')),
             'single_invoice_scenarios_checked': single_evaluations,
             'total_scenarios_checked': total_evaluations,
             'search_incomplete_count': sum('Search incomplete:' in o.reason for o in outcomes),
             'amount_fit_count': sum(bool(o.candidates) for o in outcomes),
             'no_amount_fit_count': sum(not o.candidates for o in outcomes),
             'matching_seconds': round(time.monotonic() - started, 3),
             'duplicate_count': duplicate_count, 'duplicate_total': duplicate_total,
             'clear_count': sum(o.status == 'Clear proposal' for o in outcomes),
             'review_count': sum(o.status == 'Review required' for o in outcomes),
             'unmatched_count': sum(o.status == 'Unmatched' for o in outcomes)}
    for key, status in (('clear_total', 'Clear proposal'), ('review_total', 'Review required'), ('unmatched_total', 'Unmatched')):
        stats[key] = sum((o.receipt.credit for o in outcomes if o.status == status), Decimal('0'))
    return outcomes, issues, stats
