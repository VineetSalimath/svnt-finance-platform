"""Synthetic account boundaries, appended exports and payer scope regressions."""
import csv
from datetime import date
from decimal import Decimal as D

import pytest

from reconciliation.accounts import scope_account
from reconciliation.config import load_config
from reconciliation.matcher import reconcile, fingerprint
from reconciliation.readers import InputError, read_bank, read_receivables
from reconciliation.types import Invoice, Receipt


def config():
    cfg = load_config()
    cfg['bank_accounts'] = {
        '1111': {'label': 'Synthetic primary', 'bank_profile': 'synthetic-primary', 'invoice_entities': ['SVINFO', 'SVBLR']},
        '2222': {'label': 'Synthetic network', 'bank_profile': 'synthetic-network', 'invoice_entities': ['SVNT']}}
    return cfg


def invoice(n, customer='SYNTHETIC CLIENT', entity='SVINFO', amount='11800'):
    return Invoice(n, customer, f'{entity}/26-27/{n:04d}', date(2026, 10, 1), D(amount), entity=entity)


def receipt(description='SYNTHETIC CLIENT', amount='11600'):
    return Receipt(23, date(2026, 10, 22), description, 'SYN-REF', D(amount))


def test_account_scope_and_fingerprints_are_separate():
    invoices = [invoice(1), invoice(2, entity='SVBLR'), invoice(3, entity='SVNT')]
    cfg, eligible, issues, summary = scope_account(config(), '1111', invoices)
    assert [i.entity for i in eligible] == ['SVINFO', 'SVBLR']
    assert issues[0]['code'] == 'other_bank_account'
    assert summary['other_account_invoice_count'] == 1
    network, eligible, _, _ = scope_account(config(), '2222', invoices)
    assert [i.entity for i in eligible] == ['SVNT']
    assert fingerprint(receipt(), cfg['bank_profile'], 'synthetic') != fingerprint(receipt(), network['bank_profile'], 'synthetic')


@pytest.mark.parametrize('detected,selected', [('1111','2222'), ('9999',''), ('','')])
def test_unknown_missing_or_conflicting_account_is_rejected(detected, selected):
    cfg = config(); cfg['selected_bank_account'] = selected
    with pytest.raises(InputError):
        scope_account(cfg, detected, [invoice(1)])


def test_explicit_csv_selection_and_empty_account():
    cfg = config(); cfg['selected_bank_account'] = '1111'
    _, eligible, _, summary = scope_account(cfg, '', [invoice(1)])
    assert eligible and 'User selected' in summary['account_identification']
    with pytest.raises(InputError):
        scope_account(config(), '2222', [invoice(1)])


def test_bank_reads_labelled_header_not_narration_or_filename(tmp_path):
    path = tmp_path / 'synthetic_9999.csv'
    with path.open('w', newline='') as f:
        csv.writer(f).writerows([
            ['Account No :XXXXXXXX1111 Preferred Customer'],
            ['Date','Narration','Chq./Ref.No.','Withdrawal Amt.','Deposit Amt.'],
            ['22/10/26','TRANSFER Account No :XXXXXXXX2222','SYN-REF','','11600']])
    _, _, stats = read_bank(path, config())
    assert stats['bank_account_suffix'] == '1111'


def test_appended_receivables_remap_headers_and_quarantine_adjustments(tmp_path):
    path = tmp_path / 'synthetic_combined.csv'
    with path.open('w', newline='') as f:
        csv.writer(f).writerows([
            ['Customer','Voucher No','Voucher Date','Outstanding Amount','Voucher Amount','PO Number'],
            ['SYNTHETIC CLIENT','SVINFO/26-27/9001','2026-10-01','11800','11800','SVNT/26-27/9999'],
            ['Report Name','Accounts Receivable Report'],
            ['Company Name','SYNTHETIC NETWORK'],
            ['Voucher No','Customer','Outstanding Amount','Voucher Date','Voucher Amount'],
            ['SVNT/26-27/9001','SYNTHETIC CLIENT','23600','2026-10-01','23600'],
            ['SVBLR/26-27/9001','SYNTHETIC CLIENT','35400','2026-10-01','35400'],
            ['SVNT/26-27/RM001','SYNTHETIC CLIENT','10000','2026-10-01','10000'],
            ['SVBLR/26-27/REC-0001','SYNTHETIC CLIENT','500','2026-10-01','500'],
            ['JV-0001','SYNTHETIC CLIENT','500','2026-10-01','500'],
            ['SVBLR/26-27/9002','SYNTHETIC CLIENT','500','2026-10-01','500'],
            ['SVBLR/26-27/9002','SYNTHETIC CLIENT','600','2026-10-01','600'],
        ])
    invoices, issues, stats = read_receivables(path, config())
    assert len(invoices) == 4
    assert {i.entity for i in invoices} == {'SVINFO','SVNT','SVBLR'}
    assert invoices[0].po == 'SVNT/26-27/9999'
    assert all(i.id != invoices[0].po for i in invoices)
    assert invoices[1].row == 6 and invoices[1].po == ''
    assert stats['adjustment_voucher_count'] == 1
    assert {'receipt_adjustment_review','excluded_voucher','duplicate_invoice'} <= {i['code'] for i in issues}


def test_same_customer_entities_are_not_combined():
    invoices = [invoice(1, amount='6000'), invoice(2, entity='SVBLR', amount='4000')]
    out, _, _ = reconcile([receipt(amount='10000')], invoices, config())
    assert not out[0].candidates
    assert all(len({i.entity for i in c.invoices}) == 1 for c in out[0].closest)


def test_named_partial_customer_does_not_search_unrelated_exact_amount():
    invoices = [invoice(1, 'SYNTHETIC CONSULTANCY SERVICES-DEBTOR', amount='1000'), invoice(2, 'UNRELATED CONSULTANCY SERVICES')]
    out, _, _ = reconcile([receipt('NEFT CR-ABCD0001234-SYNTHETIC CONSULTANCY SERVICES-OUR BENEFICIARY')], invoices, config())
    assert not out[0].candidates
    assert all(c.invoices[0].customer == invoices[0].customer for c in out[0].closest)
    assert 'unexplained' not in out[0].reason


def test_missing_customer_amount_lead_stays_uncertain():
    out, _, _ = reconcile([receipt('CHQ DEP - CTS CLEARING')], [invoice(1)], config())
    assert out[0].candidates and out[0].status == 'Review required'
    assert 'amount-only leads' in out[0].evidence


def test_named_unknown_payer_is_not_replaced_with_amount_match():
    out, _, _ = reconcile([receipt('NEFT CR-ABCD0001234-UNKNOWN SENDER-OUR BENEFICIARY')], [invoice(1)], config())
    assert not out[0].candidates and not out[0].closest
    assert 'Named payer not found' in out[0].evidence


def test_beneficiary_is_not_mistaken_for_payer():
    cfg = config(); cfg['beneficiary_names'] = ['OUR BENEFICIARY PVT LTD']
    invoices = [invoice(1, 'SYNTHETIC CLIENT'), invoice(2, 'OUR BENEFICIARY PVT LTD')]
    out, _, _ = reconcile([receipt('NEFT CR-ABCD0001234-SYNTHETIC CLIENT-OUR BENEFICIARY PVT. LTD.-SYN-REF')], invoices, cfg)
    assert out[0].customer == 'SYNTHETIC CLIENT'
    assert all(c.invoices[0].customer == 'SYNTHETIC CLIENT' for c in out[0].candidates)


def test_new_entities_require_account_configuration():
    with pytest.raises(InputError, match='routing'):
        scope_account(load_config(), '', [invoice(1, entity='SVBLR')])


def test_deferred_deductions_do_not_cross_entities():
    from reconciliation.matcher import candidates_for, candidate
    prior = invoice(1)
    current = invoice(2, entity='SVBLR', amount='23600')
    cfg = config()
    earlier = candidate((prior,), D('11800'), D('0'), '', set(), cfg)
    candidates = list(candidates_for((current,), D('23000'), [D('0'),D('.02')], '', set(), cfg,
                                    priors=[(receipt(), earlier)]))
    assert all(c.prior_row is None for c in candidates)


def test_customer_group_alias_adds_branch_without_claiming_identity():
    cfg = config()
    cfg['customer_search_groups'] = {'SYNTHETIC HOTELS LIMITED':['SYNTHETIC WINDSOR']}
    invoices = [invoice(1, 'SYNTHETIC WINDSOR', entity='SVBLR'), invoice(2, 'UNRELATED CLIENT')]
    out, _, _ = reconcile([receipt('NEFT CR-ABCD0001234-SYNTHETIC HOTELS LIMITED-OUR BENEFICIARY')], invoices, cfg)
    assert out[0].status == 'Review required'
    assert out[0].candidates and all(c.invoices[0].customer == 'SYNTHETIC WINDSOR' for c in out[0].candidates)


def test_approved_same_account_mixed_entity_combination_requires_review():
    from webapp.views import view_payload
    cfg = config()
    cfg['bank_accounts']['1111']['allow_mixed_entity_combinations'] = True
    invoices = [invoice(1, amount='7080'), invoice(2, entity='SVBLR', amount='4720'),
                invoice(3, entity='SVNT', amount='11600')]
    scoped, eligible, _, _ = scope_account(cfg, '1111', invoices)
    out, _, _ = reconcile([receipt(amount='11600')], eligible, scoped)
    assert len(out[0].candidates) == 1
    c = out[0].candidates[0]
    assert c.rate == D('.02') and c.deduction == D('200') and c.net == D('11600')
    assert {i.entity for i in c.invoices} == {'SVINFO', 'SVBLR'}
    assert out[0].status == 'Review required' and 'Invoices span' in out[0].reason
    assert view_payload(out, [], {})['outcomes'][0]['candidates'][0]['entity'] == 'SVBLR + SVINFO'
    assert 'mixed_entity_groups' not in cfg
    network, network_invoices, _, _ = scope_account(cfg, '2222', invoices)
    assert network['mixed_entity_groups'] == []
    assert {i.entity for i in network_invoices} == {'SVNT'}


def test_approved_mixed_entities_do_not_mix_customers():
    cfg = config(); cfg['bank_accounts']['1111']['allow_mixed_entity_combinations'] = True
    invoices = [invoice(1, 'SYNTHETIC FIRST', amount='7080'),
                invoice(2, 'SYNTHETIC SECOND', entity='SVBLR', amount='4720')]
    scoped, eligible, _, _ = scope_account(cfg, '1111', invoices)
    out, _, _ = reconcile([receipt('CHQ DEP', '11600')], eligible, scoped)
    assert not out[0].candidates
