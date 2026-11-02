import json
from decimal import Decimal
from pathlib import Path
import re

DEFAULT_CONFIG = Path(__file__).resolve().parent.parent / 'config' / 'reconciliation.json'


def load_config(path=None):
    data = json.loads(Path(path or DEFAULT_CONFIG).read_text(encoding='utf-8'))
    tolerance = Decimal(data['tolerance'])
    rates = [Decimal(x) for x in data['rates']]
    if not tolerance.is_finite() or tolerance < 0:
        raise ValueError('Tolerance must be finite and nonnegative.')
    if not rates or rates[0] != 0 or len(set(rates)) != len(rates):
        raise ValueError('Rates must be unique and start with zero.')
    if any(not r.is_finite() or r < 0 or r > Decimal('.50') for r in rates):
        raise ValueError('Deduction rates must be between 0 and .50. Enter .02 for 2%, not a net-payment multiplier.')
    # Defaults let existing private profiles adopt the corrected basic-value rules.
    data.setdefault('gst_rate', '0.18')
    data.setdefault('invoice_gst_rates', {})
    data.setdefault('test_gst_withheld', True)
    data.setdefault('gst_tds_rate', '.02')
    data.setdefault('central_government_customers', [])
    data.setdefault('test_deferred_deductions', True)
    data.setdefault('test_mixed_invoice_rates', True)
    data.setdefault('max_receipt_seconds', 2)
    data.setdefault('bank_accounts', {})
    data.setdefault('beneficiary_names', [])
    data.setdefault('customer_search_groups', {})
    data.setdefault('customer_max_combination', {})
    caps = data['customer_max_combination']
    if not isinstance(caps, dict) or any(not isinstance(name, str) or not name.strip() or
            type(cap) is not int or cap < 1 or cap > data['max_combination'] for name, cap in caps.items()):
        raise ValueError('Customer combination limits require exact customer names and integers from 1 to the global maximum.')
    if not isinstance(data['customer_search_groups'], dict) or any(
            not isinstance(key, str) or not key.strip() or not isinstance(values, list) or
            any(not isinstance(v, str) or not v.strip() for v in values)
            for key, values in data['customer_search_groups'].items()):
        raise ValueError('Customer search groups map bank phrases to lists of possible customer accounts.')
    if not isinstance(data['bank_accounts'], dict):
        raise ValueError('Bank accounts must be a mapping of account suffixes to profiles.')
    bank_profiles = set()
    for suffix, profile in data['bank_accounts'].items():
        if not re.fullmatch(r'\d{4}', suffix) or not isinstance(profile, dict):
            raise ValueError('Account mappings require four-digit suffixes and profile objects.')
        if not isinstance(profile.get('label'), str) or not profile['label'].strip():
            raise ValueError('Each bank account requires a label.')
        identity = profile.get('bank_profile')
        if not isinstance(identity, str) or not identity or identity in bank_profiles:
            raise ValueError('Each bank account requires a unique fingerprint profile.')
        bank_profiles.add(identity)
        entities = profile.get('invoice_entities')
        if not isinstance(entities, list) or not entities or not set(entities) <= {'SVINFO', 'SVNT', 'SVBLR'}:
            raise ValueError('Account invoice entities must be SVINFO, SVNT or SVBLR.')
        if not isinstance(profile.get('allow_mixed_entity_combinations', False), bool):
            raise ValueError('Mixed-entity combinations must be explicitly true or false per bank account.')
    if not isinstance(data['beneficiary_names'], list) or any(not isinstance(v, str) or not v.strip() for v in data['beneficiary_names']):
        raise ValueError('Beneficiary names must be a list of nonempty strings.')
    for value in [data['gst_rate'], *data['invoice_gst_rates'].values(), data['gst_tds_rate']]:
        rate = Decimal(value)
        if not rate.is_finite() or rate < 0 or rate > Decimal('.50'):
            raise ValueError('GST and additional withholding rates must be between 0 and .50.')
    approved = data['central_government_customers']
    if not isinstance(approved, list) or any(not isinstance(name, str) or not name.strip() for name in approved) or len(set(approved)) != len(approved):
        raise ValueError('Central-government customers must be a unique list of exact canonical names.')
    for key in ('test_gst_withheld', 'test_deferred_deductions', 'test_mixed_invoice_rates'):
        if not isinstance(data[key], bool):
            raise ValueError(f'{key} must be true or false.')
    for key in ('max_combination', 'max_evaluations', 'max_candidates', 'max_run_seconds', 'max_receipt_seconds',
                'max_file_bytes', 'max_uncompressed_bytes', 'max_rows', 'max_columns', 'max_credits'):
        if not isinstance(data[key], int) or data[key] < 1:
            raise ValueError(f'{key} must be a positive integer.')
    if data['max_combination'] > 10:
        raise ValueError('Maximum combination cannot exceed 10 in this version.')
    for expression in data['exclude_voucher_patterns'] + data['invoice_patterns']:
        re.compile(expression)
    for name in ('bank', 'receivables'):
        profile = data[name]
        values = list(profile['columns'].values())
        if len(set(values)) != len(values):
            raise ValueError('Mapped column names must be unique.')
    return data
