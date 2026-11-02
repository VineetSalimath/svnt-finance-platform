"""Independent arithmetic and uncertainty regressions; all amounts fictional."""
import json
from datetime import date
from decimal import Decimal as D

import pytest

from reconciliation.config import load_config
from reconciliation.matcher import candidate, reconcile
from reconciliation.types import Invoice, Receipt


def invoice(identifier='SVIN/26-27/9801', gross='11800', customer='SYNTHETIC BASIC WORKS'):
    return Invoice(2, customer, identifier, date(2026, 10, 1), D(gross), D(gross))


def receipt(amount, day=21, ref='SYNTHETIC-BASIC', customer='SYNTHETIC BASIC WORKS'):
    return Receipt(day, date(2026, 10, day), customer, ref, D(amount))


@pytest.mark.parametrize('rate,net', [('.001','11790'),('.02','11600'),('.10','10800')])
def test_deduction_is_on_basic_not_gross(rate, net):
    c = candidate((invoice(),), D(net), D(rate), '', set(), load_config())
    assert c.basic == D('10000')
    assert c.gst == D('1800')
    assert c.deduction == D('10000') * D(rate)
    assert c.net == D(net) and c.difference == 0


def test_mixed_gst_combination_and_zero_override():
    a, b = invoice(), invoice('SVIN/26-27/9802', '10500')
    cfg = load_config(); cfg['invoice_gst_rates'] = {b.id: '.05'}
    c = candidate((a, b), D('21900'), D('.02'), '', set(), cfg)
    assert c.base == D('22300') and c.basic == D('20000')
    assert c.deduction == D('400') and c.net == D('21900')
    cfg['invoice_gst_rates'][b.id] = '0'
    assert candidate((b,), D('10290'), D('.02'), '', set(), cfg).basic == D('10500')


def test_gst_held_separate_from_basic_deduction_and_always_review():
    cfg = load_config(); cfg['central_government_customers'] = [invoice().customer]
    out, issues, _ = reconcile([receipt('9800')], [invoice()], cfg)
    c = next(c for c in out[0].candidates if c.rate == D('.02'))
    assert c.basic == D('10000') and c.gst_withheld == D('1800')
    assert c.deduction == D('200') and c.net == D('9800')
    assert out[0].status == 'Review required'
    assert any(i['code'] == 'deduction_basis_review' for i in issues)


def test_additional_withholding_does_not_hide_residual_or_change_tolerance():
    cfg = load_config(); cfg['central_government_customers'] = [invoice().customer]
    out, _, _ = reconcile([receipt('9600')], [invoice()], cfg)
    c = out[0].candidates[0]
    assert c.deduction == D('200') and c.additional_withheld == D('200')
    assert c.gst_withheld == D('1800') and c.net == D('9600')
    assert out[0].status == 'Review required'
    out, _, _ = reconcile([receipt('9598.81')], [invoice()], cfg)
    assert not out[0].candidates
    assert out[0].closest[0].difference == D('-1.19')


def test_gross_payment_does_not_automatically_create_debt():
    out, _, _ = reconcile([receipt('11800')], [invoice()], load_config())
    assert out[0].status == 'Clear proposal'
    assert out[0].candidates[0].deferred_deduction == 0
    assert 'does not establish' in out[0].reason


def test_gst_tds_only_for_explicit_central_customer():
    inv = invoice()
    cfg = load_config()
    out, _, _ = reconcile([receipt('9600')], [inv], cfg)
    assert not out[0].candidates
    assert not any(c.additional_withheld for c in out[0].closest)
    assert not any(c.gst_withheld for c in out[0].closest)
    cfg['central_government_customers'] = ['SYNTHETIC SOME OTHER AGENCY']
    out, _, _ = reconcile([receipt('9600')], [inv], cfg)
    assert not out[0].candidates
    cfg['central_government_customers'] = [inv.customer]
    out, _, _ = reconcile([receipt('9600')], [inv], cfg)
    assert any(c.additional_withheld == D('200') for c in out[0].candidates)
    assert out[0].status == 'Review required'


def test_gst_tds_can_be_withheld_without_holding_whole_gst():
    cfg = load_config(); cfg['central_government_customers'] = [invoice().customer]
    out, _, _ = reconcile([receipt('11400')], [invoice()], cfg)
    c = next(c for c in out[0].candidates if c.additional_withheld)
    assert c.deduction == D('200') and c.additional_withheld == D('200')
    assert c.gst_withheld == 0
    assert out[0].status == 'Review required'


@pytest.mark.parametrize('reverse', [False, True])
def test_deferred_two_receipts_no_double_invoice_allocation(reverse):
    a, b = invoice(), invoice('SVIN/26-27/9802', '23600')
    rows = [receipt('11800', 15, 'SYN-PRIOR'), receipt('23000', 21, 'SYN-NEXT')]
    out, issues, _ = reconcile(rows[::-1] if reverse else rows, [a,b], load_config())
    later = next(o for o in out if o.receipt.reference == 'SYN-NEXT')
    c = next(c for c in later.candidates if c.prior_reference)
    assert [i.id for i in c.invoices] == [b.id]
    assert c.prior_invoices == a.id and c.deferred_basic == D('10000')
    assert c.deferred_deduction == D('200') and c.deduction == D('400')
    assert c.net == D('23000')
    assert all(o.status == 'Review required' for o in out)
    assert not any(i['code'] == 'allocation_conflict' for i in issues)


def test_deferred_requires_reliable_customer_and_earlier_date():
    cfg = load_config()
    a, b = invoice(), invoice('SVIN/26-27/9802', '23600')
    for prior in (receipt('11800', 21, 'SYN-PRIOR'), receipt('11800', 15, 'SYN-PRIOR', 'PAYMENT')):
        out, _, _ = reconcile([prior, receipt('23000')], [a,b], cfg)
        later = next(o for o in out if o.receipt.reference == 'SYNTHETIC-BASIC')
        assert not any(c.prior_reference for c in later.candidates)


def test_deferred_does_not_cross_customer_or_use_flagged_prior():
    a = invoice(customer='SYNTHETIC OTHER WORKS')
    b = invoice('SVIN/26-27/9802', '23600')
    out, _, _ = reconcile([receipt('11800', 15, 'SYN-PRIOR', a.customer), receipt('23000')], [a,b], load_config())
    assert not out[-1].candidates
    a.customer = b.customer
    prior = receipt('11800', 15, 'SYN-PRIOR'); prior.flags.append('Duplicate reference')
    out, _, _ = reconcile([prior, receipt('23000')], [a,b], load_config())
    assert not out[-1].candidates


def test_room_rent_is_unexplained_exception_not_an_auto_match():
    out, issues, _ = reconcile([receipt('11500')], [invoice()], load_config())
    assert not out[0].candidates and out[0].status == 'Unmatched'
    assert out[0].closest[0].net == D('11600')
    assert any(i['code'] == 'unexplained_shortfall' and '100.00' in i['reason'] for i in issues)


def test_partly_settled_basic_assumption_is_visible():
    inv = invoice(); inv.original = D('23600')
    out, _, _ = reconcile([receipt('11600')], [inv], load_config())
    assert out[0].status == 'Review required'
    assert out[0].candidates[0].base == D('11800')
    assert 'proportional' in out[0].reason


@pytest.mark.parametrize('changes', [
    {'rates':['0','.98305085']}, {'gst_rate':'NaN'}, {'gst_rate':'-.18'},
    {'invoice_gst_rates':{'SVIN/26-27/9801':'Infinity'}},
    {'gst_tds_rate':'NaN'}, {'test_gst_withheld':'yes'}, {'central_government_customers':'ALL'}])
def test_invalid_config_fails_before_processing(tmp_path, changes):
    cfg = load_config(); cfg.update(changes)
    path = tmp_path/'rules.json'; path.write_text(json.dumps(cfg))
    with pytest.raises(ValueError): load_config(path)
