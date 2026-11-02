"""Customer-specific search boundaries and concise option groups; fictional data."""
from datetime import date
from decimal import Decimal as D
import json
import pytest
from reconciliation.config import load_config
from reconciliation.matcher import reconcile,candidates_for
from reconciliation.types import Invoice,Receipt
from reconciliation.review import grouped_candidates


def inv(n,amount,name='SYNTHETIC MINING LIMITED - NORTH'):
    return Invoice(n,name,f'SVNT/26-27/{n:03}',date(2026,10,1),D(amount),entity='SVNT')


def rec(amount,name='SYNTHETIC MINING LIMITED'):
    return Receipt(20,date(2026,10,14),name,'SYNTHETIC-REF',D(amount))


def test_customer_cap_removes_four_invoice_matches_but_keeps_triples():
    invoices=[inv(n,'11800') for n in range(1,5)]
    cfg=load_config();cfg['customer_max_combination']={invoices[0].customer:3}
    out,_,_=reconcile([rec('47200')],invoices,cfg)
    assert not out[0].candidates
    assert all(len(c.invoices)<=3 for c in out[0].closest)
    out,_,_=reconcile([rec('34800')],invoices,cfg)
    assert len(out[0].candidates)==4
    assert all(len(c.invoices)==3 and c.rate==D('.02') for c in out[0].candidates)
    assert list(candidates_for(tuple(invoices),D('47200'),[D(0)],'',set(),cfg))==[]
    other=[inv(n,'11800','SYNTHETIC OTHER LIMITED') for n in range(1,5)]
    out,_,_=reconcile([rec('47200',other[0].customer)],other,cfg)
    assert any(len(c.invoices)==4 for c in out[0].candidates)


def test_legal_family_with_site_suffixes_excludes_separate_alloy_company():
    invoices=[inv(1,'11800'),inv(2,'11800','SYNTHETIC MINING LIMITED - SOUTH'),
              inv(3,'11800','SYNTHETIC MINING ALLOY PRIVATE LIMITED')]
    out,_,_=reconcile([rec('11600')],invoices,load_config())
    assert len(out[0].candidates)==2
    assert all('ALLOY' not in c.invoices[0].customer for c in out[0].candidates+out[0].closest)
    assert out[0].status=='Review required'


def test_grouping_preserves_every_choice_and_customer_and_rate():
    invoices=[inv(n,'11800') for n in range(1,5)]
    cfg=load_config();cfg['customer_max_combination']={invoices[0].customer:3}
    out,_,_=reconcile([rec('34800')],invoices,cfg)
    groups=grouped_candidates(out[0].candidates)
    assert len(groups)==1 and groups[0]['count']==4
    assert len({o['invoices'] for o in groups[0]['options']})==4
    assert all(o['calculation'] for o in groups[0]['options'])
    from django.template.loader import render_to_string
    html=render_to_string('candidate_group.html',{'g':groups[0]})
    assert 'Show all 4 invoice options and calculations' in html
    assert 'None has been allocated' in html
    for option in groups[0]['options']:
        assert option['invoices'] in html
    extra=inv(5,'35400','SYNTHETIC MINING LIMITED - SOUTH')
    out,_,_=reconcile([rec('34800')],invoices+[extra],cfg)
    assert len(grouped_candidates(out[0].candidates))==2


@pytest.mark.parametrize('caps',[{'CLIENT':0},{'CLIENT':6},{'CLIENT':True},{'CLIENT':'3'},{'':3},[]])
def test_invalid_customer_cap_is_rejected(tmp_path,caps):
    cfg=load_config();cfg['customer_max_combination']=caps
    p=tmp_path/'rules.json';p.write_text(json.dumps(cfg))
    with pytest.raises(ValueError):load_config(p)
