"""Plain-language presentation, separate from allocation safety and run history."""
from collections import Counter
from decimal import Decimal


CHECKS = {
    'confirm_customer': 'Confirm the customer or branch named on the invoice.',
    'unknown_payer': 'Confirm who sent the payment; the amount alone does not identify them.',
    'payer_not_in_export': 'The named payer was not found in this receivables export.',
    'multiple_options': 'More than one invoice option fits. Use remittance advice to choose.',
    'confirm_gst': 'Confirm the GST withholding and deduction amounts against the remittance or certificate.',
    'partial_balance': 'This invoice was partly settled. Confirm the remaining basic and GST amounts.',
    'mixed_entities': 'Confirm that this receipt covers both SVINFO and SVBLR invoices.',
    'mixed_invoice_rates': 'Different deduction rates fit these invoices. Confirm each rate against the remittance.',
    'deferred_deduction': 'Confirm the deduction carried from the earlier receipt before using either proposal.',
    'allocation_conflict': 'An invoice also fits another receipt. Check both before recording either.',
    'duplicate_rows': 'The same bank transaction occurs more than once. Count the payment only once.',
    'reused_reference': 'The bank reference occurs on other rows. Check those rows for duplicates or reversals.',
    'bank_details': 'Check the missing or invalid bank details listed in the technical notes.',
    'search_incomplete': 'The search reached a limit. More invoice options may exist.',
    'possible_partial': 'This may be a part-payment. Request the paid invoice numbers and allocation.',
    'later_invoice': 'A later-dated invoice fits. Confirm whether this was an advance payment.',
    'possible_split': 'Two receipts may pay one invoice. Confirm their allocation together.',
    'no_eligible_invoices': 'Only invoices dated after this receipt are available for the indicated customer(s).',
}


def review_details(outcome):
    codes = list(dict.fromkeys(outcome.review_codes))
    # Unknown warnings stay visible; never silently make an old/unsupported
    # warning into a clean match.
    checks = [CHECKS.get(code, 'Check the additional warning in the technical notes.') for code in codes]
    if outcome.candidates:
        label = 'Check match' if checks else 'Matched'
        key = 'check' if checks else 'matched'
        description = ('The amount fits, but the checks below need confirmation.' if checks else
                       'One invoice option fits the amount and customer within the configured rules.')
        action = 'Confirm the items below before accounting for this payment.' if checks else 'Verify the remittance, then account for the payment in ERP.'
    elif 'search_incomplete' in codes:
        label, key = 'Search incomplete', 'incomplete'
        description = 'No amount fit found yet; the search did not finish.'
        action = 'Obtain invoice allocation or ask the administrator to review the search limits.'
    else:
        label, key = 'No match', 'unmatched'
        description = 'No invoice option fits within the configured tolerance.'
        action = ('Request the payer name and paid invoice numbers.' if 'unknown_payer' in codes else
                  'Request the paid invoice numbers and deduction details; check that the export includes them.')
        if 'payer_not_in_export' in codes:
            description = 'The bank names a payer, but no corresponding customer account was identified in this export.'
            action = 'Check the payer name or approved alias and obtain the relevant receivables export.'
        elif 'no_eligible_invoices' in codes:
            description = 'No invoices dated on or before this payment were available for the indicated customer(s).'
            action = 'Check the invoice dates and earlier ledger; confirm whether this was an advance.'
        elif 'unknown_payer' in codes:
            description = 'The payer is unidentified, and no tested invoice amount fits.'
    return {'match_label': label, 'match_key': key, 'match_explanation': description,
            'checks': checks, 'next_action': action,
            'history_note': ('Seen in an earlier upload. This does not mean it was booked; check your accounting records before posting again.'
                             if outcome.previously_seen else ''),
            'accounting_status': 'Not recorded by this tool'}


def review_summary(outcomes):
    counts = Counter()
    totals = {key: Decimal('0') for key in ('matched','check','unmatched','incomplete')}
    for outcome in outcomes:
        key = review_details(outcome)['match_key']
        counts[key] += 1
        totals[key] += outcome.receipt.credit
    return {'review_schema': 2,
            **{f'display_{k}_count': counts[k] for k in totals},
            **{f'display_{k}_total': totals[k] for k in totals},
            'previously_seen_count': sum(o.previously_seen for o in outcomes)}


def candidate_details(candidate):
    c = candidate
    parts = [('Outstanding', c.base)]
    if c.invoice_deductions:
        for identifier, basic, rate, amount in c.invoice_deductions:
            parts.append((f'{identifier}: possible deduction ({rate * 100:g}% of basic {basic:.2f})', -amount))
    elif c.deduction:
        parts.append((f'Possible deduction ({c.rate * 100:g}% of basic)', -c.deduction))
    if c.gst_withheld:
        parts.append(('GST held', -c.gst_withheld))
    if c.additional_withheld:
        parts.append((f'Possible GST TDS ({c.additional_rate * 100:g}% of basic)', -c.additional_withheld))
    if c.deferred_deduction:
        parts.append(('Possible deduction from earlier receipt', -c.deferred_deduction))
    parts += [('Expected receipt', c.net), ('Difference: received minus expected', c.difference)]
    return {'parts': [{'label': label, 'amount': str(amount)} for label, amount in parts],
            'calculation': c.calculation, 'difference': str(c.difference),
            'invoices': ', '.join(i.id for i in c.invoices), 'customer': c.invoices[0].customer,
            'entity': ' + '.join(sorted({i.entity for i in c.invoices})), 'scenario': c.scenario,
            'invoice_count': len(c.invoices),
            'lead_kind': 'Single-invoice option' if len(c.invoices) == 1 else 'Combination option',
            'residual_note': (f'Additional unexplained shortfall: {abs(c.difference):.2f}. Confirm invoice allocation and any extra deduction.'
                              if c.difference < 0 else
                              f'Receipt exceeds this expected amount by {c.difference:.2f}. Confirm invoice allocation.'
                              if c.difference > 0 else '')}


def review_leads(outcome):
    """Two distinct single invoices plus one combination, without allocating any."""
    return outcome.single_leads + outcome.combination_leads or outcome.closest


def grouped_candidates(candidates):
    """Collapse repeated arithmetic, preserving every invoice selection."""
    groups = {}
    for index, c in enumerate(candidates, 1):
        key = (c.invoices[0].customer, tuple(sorted({i.entity for i in c.invoices})),
               c.base, c.basic, c.rate, c.deduction, c.gst_withheld, c.additional_rate,
               c.additional_withheld, c.deferred_deduction, c.prior_row, c.prior_reference,
               c.prior_invoices, c.net, c.difference, c.review_notes, c.invoice_deductions)
        group = groups.setdefault(key, {'summary': candidate_details(c), 'options': [], 'count': 0})
        group['options'].append({**candidate_details(c), 'number': index})
        group['count'] += 1
    return list(groups.values())
