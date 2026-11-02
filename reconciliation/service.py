import hashlib
import json
import re
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from .readers import read_bank, read_receivables
from .matcher import reconcile
from .reporting import export_workbook
from .accounts import scope_account
from .review import review_summary


def safe_filename(name):
    # Filenames may contain an unmasked account number. Do not copy that into audit.
    name = str(name).replace('\\', '/').split('/')[-1]
    name = re.sub(r'\d[\d _-]{4,}\d', '[redacted]', name)
    return re.sub(r'[^\w .\-\[\]()]+', '_', name)[:180]


def config_hash(cfg):
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()


def run_reconciliation(bank_path, ar_path, output_path, cfg, *, run_id, user,
                       bank_name=None, ar_name=None, previous=None, secret='local-test-only', explicit_rerun=False):
    input_config_hash = config_hash(cfg)
    records, bank_issues, bank_stats = read_bank(bank_path, cfg)
    invoices, ar_issues, ar_stats = read_receivables(ar_path, cfg)
    cfg, invoices, account_issues, account_stats = scope_account(cfg, bank_stats.get('bank_account_suffix', ''), invoices)
    outcomes, match_issues, stats = reconcile(records, invoices, cfg, previous, secret)
    issues = bank_issues + ar_issues + account_issues + match_issues
    now = datetime.now(ZoneInfo('Asia/Kolkata'))
    summary = {'run_id': str(run_id), 'user': user, 'run_time_ist': now.strftime('%d-%b-%Y %H:%M:%S IST'),
               'bank_filename': safe_filename(bank_name or Path(bank_path).name),
               'receivables_filename': safe_filename(ar_name or Path(ar_path).name),
               'bank_date_from': min(r.date for r in records).isoformat(),
               'bank_date_to': max(r.date for r in records).isoformat(),
               'receivables_snapshot': 'Latest uploaded export; as-of date not provided as a structured field',
               'config_hash': input_config_hash, 'resolved_config_hash': config_hash(cfg),
               'explicit_rerun': 'Yes' if explicit_rerun else 'No', **bank_stats, **ar_stats, **stats, **account_stats,
               'bank_profile': cfg['bank_profile'], 'exception_events': len(issues), **review_summary(outcomes)}
    summary['customer_combination_limits'] = '; '.join(f'{name}: maximum {cap}' for name, cap in sorted(cfg.get('customer_max_combination', {}).items())) or 'Global combination limit applies'
    summary['count_control'] = ('OK' if bank_stats['raw_credit_count'] == stats['unique_credit_count'] + stats['duplicate_count'] + bank_stats['invalid_credit_count'] else 'ERROR')
    summary['value_control'] = ('OK' if bank_stats['raw_credit_total'] == stats['unique_credit_total'] + stats['duplicate_total'] + bank_stats['invalid_credit_total'] else 'ERROR')
    summary['input_completeness'] = 'Review invalid/unquantified rows' if bank_stats['unquantified_bank_rows'] else 'All positive credit amounts quantified'
    if summary['count_control'] != 'OK' or summary['value_control'] != 'OK':
        raise RuntimeError('Internal reconciliation control failed.')
    export_workbook(output_path, outcomes, issues, summary, cfg)
    return outcomes, issues, summary
