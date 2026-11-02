"""Synthetic coverage for customer scope, fair budgets and safe pruning."""
import itertools
import random
from datetime import date
from decimal import Decimal as D

from reconciliation.config import load_config
from reconciliation.matcher import reconcile, candidates_for
from reconciliation.types import Invoice, Receipt


def inv(n, amount, customer):
    return Invoice(n, customer, f'SVIN/26-27/{n:04d}', date(2026,10,1), D(str(amount)))


def rec(n, amount, customer):
    return Receipt(n, date(2026,10,20), customer, f'SYNTHETIC-{n}', D(str(amount)))


def test_ambiguous_parent_does_not_hide_branch_invoice():
    invoices = [inv(9100,20000,'SYNTHETIC PARENT LIMITED'),
                inv(9101,22000,'Synthetic Parent Limited'),
                inv(9102,14160,'SYNTHETIC PARENT - EAST DIVISION')]
    out, _, _ = reconcile([rec(1,'13920.01','SYNTHETIC PARENT LIMITED')], invoices, load_config())
    target = next(c for c in out[0].candidates if c.invoices[0].id == invoices[-1].id)
    assert target.rate == D('.02') and target.net == D('13920')
    assert target.difference == D('.01')
    assert out[0].status == 'Review required'
    assert not any(c.gst_withheld or c.additional_withheld for c in out[0].candidates + out[0].closest)


def test_single_generic_parent_spelling_does_not_assert_branch_identity():
    invoices=[inv(9100,20000,'SYNTHETIC PARENT LIMITED'),
              inv(9101,14160,'SYNTHETIC PARENT LIMITED - EAST DIVISION')]
    out, _, _=reconcile([rec(1,'13919.99','SYNTHETIC PARENT LIMITED')],invoices,load_config())
    assert any(c.invoices[0].id==invoices[1].id for c in out[0].candidates)
    assert out[0].status=='Review required'
    assert 'Generic customer name' in out[0].evidence


def test_combination_time_limit_cannot_starve_later_single(monkeypatch):
    import reconciliation.matcher as matcher
    cfg=load_config(); cfg['max_run_seconds']=1
    ticks=iter(range(100000))
    monkeypatch.setattr(matcher.time,'monotonic',lambda: next(ticks))
    invoices = [inv(9100,5000,'SYNTHETIC FIRST'), inv(9101,7000,'SYNTHETIC FIRST'),
                inv(9102,11800,'SYNTHETIC LAST'), inv(9103,99000,'SYNTHETIC LAST')]
    out, _, _ = reconcile([rec(1,12100,'SYNTHETIC FIRST'),rec(2,11600,'SYNTHETIC LAST')], invoices, cfg)
    last=next(o for o in out if o.receipt.row==2)
    assert any(c.invoices[0].id==invoices[2].id and c.rate==D('.02') for c in last.candidates)
    assert last.status=='Review required'
    assert 'shared combination time limit' in last.reason


def test_evaluation_budget_is_per_credit_and_preserves_single_results():
    cfg=load_config(); cfg['max_evaluations']=4
    invoices=[inv(9100,11800,'SYNTHETIC FIRST'), inv(9101,20000,'SYNTHETIC FIRST'),
              inv(9102,23600,'SYNTHETIC LAST')]
    out, _, _=reconcile([rec(1,11600,'SYNTHETIC FIRST'),rec(2,23200,'SYNTHETIC LAST')],invoices,cfg)
    assert out[0].candidates and 'per-credit evaluation limit' in out[0].reason
    assert out[1].candidates[0].net==D('23200')


def candidate_key(c):
    return (tuple(sorted(i.id for i in c.invoices)),c.rate,c.gst_withheld,c.additional_rate,c.net)


def test_pruned_search_matches_exhaustive_oracle_with_mixed_gst_and_rounding():
    rng=random.Random(8812)
    for government in (False,True):
        for trial in range(18):
            cfg=load_config(); cfg.update(max_combination=3,max_receipt_seconds=30,max_run_seconds=60,max_candidates=500)
            name='SYNTHETIC ORACLE'
            if government: cfg['central_government_customers']=[name]
            invoices=[inv(9100+n,D(rng.randrange(10000,80000))/100,name) for n in range(7)]
            cfg['invoice_gst_rates']={i.id: rng.choice(['0','.05','.18']) for i in invoices}
            amount=D(rng.randrange(10000,170000))/100
            rates=list(map(D,cfg['rates']))
            exhaustive=[]
            for size in range(1,4):
                for combination in itertools.combinations(invoices,size):
                    exhaustive.extend(candidates_for(combination,amount,rates,'',set(),cfg))
            if trial%2==0:
                amount=rng.choice([c.net for c in exhaustive if c.net>0])+D('.01')
                for c in exhaustive: c.difference=amount-c.net
            valid=[c for c in exhaustive if c.net>0]
            out, _, _=reconcile([rec(1,amount,name)],invoices,cfg)
            assert 'Search incomplete' not in out[0].reason
            assert {candidate_key(c) for c in out[0].candidates} == {candidate_key(c) for c in valid if abs(c.difference)<=D(cfg['tolerance'])}
            assert sorted(abs(c.difference) for c in out[0].closest)==sorted(abs(c.difference) for c in valid)[:3]


def test_ambiguous_customers_are_searched_separately_never_combined():
    invoices=[inv(9100,6000,'SYNTHETIC PARENT'), inv(9101,4000,'Synthetic Parent')]
    out, _, _=reconcile([rec(1,10000,'SYNTHETIC PARENT')],invoices,load_config())
    assert not out[0].candidates


def test_deferred_deduction_survives_combination_pruning():
    name='SYNTHETIC DEFERRED GROUP'
    invoices=[inv(9100,11800,name),inv(9101,23600,name),inv(9102,35400,name)]
    prior=rec(1,11800,name); prior.date=date(2026,10,19)
    later=rec(2,57800,name)
    out, _, _=reconcile([prior,later],invoices,load_config())
    c=next(c for c in out[-1].candidates if c.prior_row is not None)
    assert {i.id for i in c.invoices}=={invoices[1].id,invoices[2].id}
    assert c.deduction==D('1000') and c.deferred_deduction==D('200')
    assert c.net==D('57800')


def test_identical_amount_invoices_remain_ambiguous():
    name='SYNTHETIC EAST DIVISION'
    invoices=[inv(9100,14160,name),inv(9101,14160,name)]
    out, _, _=reconcile([rec(1,'13919.99',name)],invoices,load_config())
    assert len(out[0].candidates)==2
    assert all(c.difference==D('-.01') for c in out[0].candidates)
    assert out[0].status=='Review required'


def test_legal_spelling_variations_find_family_without_merging_branches():
    cfg=load_config()
    invoices=[inv(9900,11800,'SYNTHETIC SERVICES INDIA PVT. LTD.'),
              inv(9901,23600,'SYNTHETIC SERVICES INDIA PVT LTD - EAST'),
              inv(9902,11800,'UNRELATED SERVICES LIMITED')]
    out,_,_=reconcile([rec(1,11600,'NEFT CR-ABCD0001234-SYNTHETIC SERVICES INDIA PRIVATE LIMITED-BENEFICIARY')],invoices,cfg)
    assert out[0].candidates and all(c.invoices[0].customer!='UNRELATED SERVICES LIMITED' for c in out[0].candidates)
    assert 'Generic customer name' in out[0].evidence
    assert out[0].status=='Review required'


def test_legal_equivalence_does_not_merge_invoice_combinations():
    invoices=[inv(9900,6000,'SYNTHETIC SERVICES PVT LTD'),inv(9901,4000,'SYNTHETIC SERVICES PRIVATE LIMITED')]
    out,_,_=reconcile([rec(1,10000,'SYNTHETIC SERVICES PRIVATE LIMITED')],invoices,load_config())
    assert not out[0].candidates
    assert 'confirm_customer' in out[0].review_codes


def test_single_word_customer_with_ms_prefix_is_not_unknown_amount_search():
    invoices=[inv(9900,807,'M/S. SYNTHETICCO'),inv(9901,104866,'UNRELATED FIRM')]
    out,_,_=reconcile([rec(1,104866,'TPT-SYNTHETICCO')],invoices,load_config())
    assert out[0].customer=='M/S. SYNTHETICCO'
    assert not out[0].candidates
    assert all(c.invoices[0].customer=='M/S. SYNTHETICCO' for c in out[0].closest)


def test_specific_truncated_name_does_not_search_sibling_company():
    invoices=[inv(9900,11800,'SYNTHETIC PARENT ENERGY AND SERVICES LIMITED'),
              inv(9901,23600,'SYNTHETIC PARENT INFRA PRIVATE LIMITED')]
    out,_,_=reconcile([rec(1,11600,'NEFT CR-ABCD0001234-SYNTHETIC PARENT ENERGY AND SERVICES L-BENEFICIARY')],invoices,load_config())
    assert out[0].customer==invoices[0].customer
    assert out[0].status=='Review required'  # truncated name still needs confirmation
    assert all(c.invoices[0].customer==invoices[0].customer for c in out[0].candidates+out[0].closest)


def test_debtor_suffix_is_identity_label_not_new_customer():
    invoices=[inv(9900,11800,'SYNTHETIC CLIENT-DEBTOR')]
    out,_,_=reconcile([rec(1,11600,'SYNTHETIC CLIENT')],invoices,load_config())
    assert out[0].status=='Clear proposal'
    invoices.append(inv(9901,4000,'SYNTHETIC CLIENT'))
    out,_,_=reconcile([rec(1,15800,'SYNTHETIC CLIENT')],invoices,load_config())
    assert not out[0].candidates  # normalized names are never combined without an approved merge
