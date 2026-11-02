"""Account routing from statement metadata or an explicit CSV selection."""
from copy import deepcopy

from .readers import InputError
from .types import issue


def scope_account(cfg, detected_suffix, invoices):
    profiles = cfg.get('bank_accounts', {})
    selected = cfg.get('selected_bank_account', '')
    if not profiles:
        if any(i.entity in ('SVNT', 'SVBLR') for i in invoices):
            raise InputError('Configure bank-account routing before processing SVNT/SVBLR receivables.')
        return cfg, invoices, [], {}
    if selected and detected_suffix and selected != detected_suffix:
        raise InputError('The selected bank account does not match the statement header. Choose the correct account.')
    suffix = detected_suffix or selected
    if not suffix:
        raise InputError('Bank account was not found in the statement header. Select the account before uploading (required for CSV).')
    if suffix not in profiles:
        raise InputError('This bank account has no configured receivables mapping. Ask your administrator to add it.')
    profile = profiles[suffix]
    scoped = deepcopy(cfg)
    scoped['bank_profile'] = profile['bank_profile']
    scoped['selected_bank_account'] = suffix
    allowed = set(profile['invoice_entities'])
    # Search permission comes from the resolved bank account, never from an
    # invoice's payer name or a coincidentally similar amount.
    scoped['mixed_entity_groups'] = ([sorted(allowed)] if profile.get('allow_mixed_entity_combinations', False) else [])
    eligible = [i for i in invoices if i.entity in allowed]
    excluded = [i for i in invoices if i.entity not in allowed]
    issues = []
    if excluded:
        issues.append(issue('Receivables', ', '.join(str(i.row) for i in excluded), 'other_bank_account',
                            f'{len(excluded)} invoices belong to another bank account and were not searched.'))
    if not eligible:
        raise InputError('No eligible invoices belong to this bank account. Upload the matching receivables export or a combined export.')
    summary = {'bank_account': profile['label'], 'bank_profile': profile['bank_profile'],
               'account_identification': 'Statement header' if detected_suffix else 'User selected; header unavailable',
               'allowed_invoice_entities': ', '.join(profile['invoice_entities']),
               'mixed_entity_combinations': 'Allowed within this account; review required' if scoped['mixed_entity_groups'] else 'Disabled',
               'other_account_invoice_count': len(excluded), 'account_eligible_invoice_count': len(eligible)}
    return scoped, eligible, issues, summary
