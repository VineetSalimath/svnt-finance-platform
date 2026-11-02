"""Fictional regressions for invoice-specific rates and reserved single leads."""
from datetime import date
from decimal import Decimal as D, ROUND_HALF_UP
import itertools
import random

from openpyxl import load_workbook
from reconciliation.config import load_config
from reconciliation.matcher import reconcile, candidates_for
from reconciliation.review import candidate_details, review_details, review_leads, grouped_candidates
from reconciliation.reporting import export_workbook
from reconciliation.types import Invoice, Receipt


def invoice(n, amount, customer='SYNTHETIC MIXED WORKS', entity='SVINFO'):
    return Invoice(n, customer, f'SVIN/26-27/{9000+n}', date(2026,10,1), D(amount), D(amount), entity=entity)


def receipt(amount, customer='SYNTHETIC MIXED WORKS', row=1):
    return Receipt(row, date(2026,10,20), customer, f'SYNTHETIC-MIXED-{row}', D(amount))


def test_mixed_rates_match_with_explicit_invoice_arithmetic_and_review(tmp_path):
    invoices=[invoice(1,'27969'), invoice(2,'1298')]
    cfg=load_config()
    out, issues, stats=reconcile([receipt('26895.60')],invoices,cfg)
    c=next(c for c in out[0].candidates if c.invoice_deductions)
    assert c.rate is None and c.net==D('26895.65') and c.difference==D('-.05')
    by_id={i:(basic,rate,deduction) for i,basic,rate,deduction in c.invoice_deductions}
    assert by_id[invoices[0].id]==(D('23702.54'),D('.10'),D('2370.25'))
    assert by_id[invoices[1].id]==(D('1100'),D('.001'),D('1.10'))
    assert review_details(out[0])['match_key']=='check'
    assert 'mixed_invoice_rates' in out[0].review_codes
    assert '10.00%' in c.calculation and '0.100%' in c.calculation
    parts=candidate_details(c)['parts']
    assert sum(D(p['amount']) for p in parts[:-2])==c.net
    path=tmp_path/'synthetic-mixed.xlsx'
    export_workbook(path,out,issues,stats,cfg)
    book=load_workbook(path,data_only=True)
    try:
        rows=list(book['Matched – Review'].values)
        assert rows[1][10]=='Mixed; see calculation'
        assert rows[1][12]==float(c.net)
        assert '0.100%' in rows[1][15] and '10.00%' in rows[1][15]
        assert rows[1][17]=='Check match'
    finally:
        book.close()


def test_mixed_rates_can_be_disabled_and_do_not_enable_one_percent():
    cfg=load_config();cfg['test_mixed_invoice_rates']=False
    out,_,_=reconcile([receipt('26895.60')],[invoice(1,'27969'),invoice(2,'1298')],cfg)
    assert not out[0].candidates
    cfg['test_mixed_invoice_rates']=True
    all_candidates=list(candidates_for((invoice(1,'11800'),invoice(2,'23600')),D('35000'),list(map(D,cfg['rates'])),'',set(),cfg))
    assert all(r in (D('0'),D('.001'),D('.02'),D('.10')) for c in all_candidates for _,_,r,_ in c.invoice_deductions)
    assert not any(c.gst_withheld or c.prior_row is not None or c.additional_withheld for c in all_candidates if c.invoice_deductions)


def test_equal_amount_rate_assignments_remain_separate_choices():
    invoices=[invoice(1,'11800'),invoice(2,'11800')]
    out,_,_=reconcile([receipt('22590')],invoices,load_config())
    mixed=[c for c in out[0].candidates if c.invoice_deductions]
    assert len(mixed)==2
    assert len(grouped_candidates(mixed))==2
    assert 'multiple_options' in out[0].review_codes


def test_two_distinct_single_leads_survive_closer_combinations(tmp_path):
    cfg=load_config();cfg['rates']=['0'];cfg['max_combination']=2
    invoices=[invoice(1,'10060'),invoice(2,'10100'),invoice(3,'4000'),invoice(4,'6002'),
              invoice(5,'6003'),invoice(6,'6004')]
    out,issues,stats=reconcile([receipt('10000')],invoices,cfg)
    o=out[0]
    assert not o.candidates and review_details(o)['match_key']=='unmatched'
    assert all(len(c.invoices)==2 for c in o.closest)  # Old global shortlist loses singles.
    leads=review_leads(o)
    assert [len(c.invoices) for c in leads]==[1,1,2]
    assert [c.difference for c in leads]==[D('-60'),D('-100'),D('-2')]
    assert 'Additional unexplained shortfall: 60.00' in candidate_details(leads[0])['residual_note']
    from webapp.views import view_payload
    from django.template.loader import render_to_string
    from types import SimpleNamespace
    from uuid import uuid4
    payload=view_payload(out,issues,stats)
    assert [c['invoice_count'] for c in payload['outcomes'][0]['closest']]==[1,1,2]
    html=render_to_string('detail.html',{'available':True,'result':payload,'shown':payload['outcomes'],
                                       'run':SimpleNamespace(id=uuid4())})
    assert 'Single-invoice option' in html and 'Combination option' in html
    assert 'Additional unexplained shortfall: 60.00' in html
    assert 'No invoice has been allocated' in html
    path=tmp_path/'synthetic-leads.xlsx';export_workbook(path,out,issues,stats,cfg)
    book=load_workbook(path,data_only=True)
    try:
        rows=list(book['Unmatched'].values)[1:]
        assert len(rows)==3 and rows[0][6]==invoices[0].id
        assert 'Additional unexplained shortfall: 60.00' in rows[0][12]
    finally:book.close()


def test_combination_lead_is_not_pruned_by_close_singles():
    cfg=load_config();cfg['rates']=['0'];cfg['max_combination']=2
    invoices=[invoice(1,'10002'),invoice(2,'10003'),invoice(3,'10004')]
    out,_,_=reconcile([receipt('10000')],invoices,cfg)
    assert out[0].combination_leads[0].net==D('20005')
    assert len(out[0].single_leads)==2


def test_mixed_rate_safety_customer_entity_age_and_three_invoice_cap():
    cfg=load_config();a,b=invoice(1,'27969'),invoice(2,'1298')
    b.customer='SYNTHETIC OTHER'
    out,_,_=reconcile([receipt('26895.60')],[a,b],cfg);assert not out[0].candidates
    b.customer=a.customer;b.entity='SVBLR'
    out,_,_=reconcile([receipt('26895.60')],[a,b],cfg);assert not out[0].candidates
    cfg['mixed_entity_groups']=[['SVINFO','SVBLR']]
    out,_,_=reconcile([receipt('26895.60')],[a,b],cfg)
    assert out[0].candidates and 'mixed_entities' in out[0].review_codes
    b.date=date(2026,10,21)
    out,_,_=reconcile([receipt('26895.60')],[a,b],cfg);assert not out[0].candidates
    cfg['customer_max_combination']={a.customer:3}
    four=tuple(invoice(n,'11800') for n in range(1,5))
    assert not list(candidates_for(four,D('45000'),list(map(D,cfg['rates'])),'',set(),cfg))


def test_mixed_fit_is_protected_against_reuse_by_another_receipt():
    out,_,_=reconcile([receipt('26895.60'),receipt('26895.60',row=2)],
                      [invoice(1,'27969'),invoice(2,'1298')],load_config())
    assert all('allocation_conflict' in o.review_codes for o in out)


def test_mixed_pruning_against_independent_exhaustive_arithmetic():
    rng=random.Random(2710)
    for _ in range(8):
        cfg=load_config();cfg.update(max_combination=3,max_candidates=10000,max_receipt_seconds=30,max_run_seconds=60)
        invoices=[invoice(n,str(D(rng.randrange(10000,80000))/100)) for n in range(1,6)]
        rates=list(map(D,cfg['rates']))
        expected=[]
        for size in (2,3):
            for group in itertools.combinations(invoices,size):
                basics=[(i.outstanding/D('1.18')).quantize(D('.01'),rounding=ROUND_HALF_UP) for i in group]
                for selected in itertools.product(rates,repeat=size):
                    if len(set(selected))==1:continue
                    deduction=sum((b*r).quantize(D('.01'),rounding=ROUND_HALF_UP) for b,r in zip(basics,selected))
                    net=sum(i.outstanding for i in group)-deduction
                    expected.append((tuple(sorted((i.id,r) for i,r in zip(group,selected))),net))
        amount=rng.choice(expected)[1]+D('.03')
        out,_,_=reconcile([receipt(str(amount))],invoices,cfg)
        actual={(tuple(sorted((i,r) for i,b,r,d in c.invoice_deductions)),c.net)
                for c in out[0].candidates if c.invoice_deductions}
        assert 'search_incomplete' not in out[0].review_codes
        assert actual=={(key,net) for key,net in expected if abs(amount-net)<=D('1')}
