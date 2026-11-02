"""Synthetic regressions for match results, history, ambiguity and report parity."""
from datetime import date
from decimal import Decimal as D
from dataclasses import replace
import pytest
from openpyxl import load_workbook
from reconciliation.config import load_config
from reconciliation.types import Receipt, Invoice
from reconciliation.matcher import reconcile, fingerprint
from reconciliation.review import review_details, review_summary, candidate_details
from reconciliation.reporting import export_workbook


def fixtures(amount='11600'):
    inv = Invoice(2, 'SYNTHETIC REVIEW WORKS', 'SVIN/26-27/9901', date(2026,10,1), D('11800'), D('11800'), entity='SVINFO')
    row = Receipt(2, date(2026,10,12), inv.customer, 'SYN-REVIEW-1', D(amount))
    return row, inv, load_config()


def test_seen_history_does_not_change_fit_or_turn_no_match_into_review():
    for amount, expected in [('11600','matched'), ('999','unmatched')]:
        r,i,cfg=fixtures(amount)
        first,_,_=reconcile([r],[i],cfg)
        repeated,_,_=reconcile([r],[i],cfg,{fingerprint(r,cfg['bank_profile'],'synthetic')},'synthetic')
        assert review_details(first[0])['match_key']==expected
        assert review_details(repeated[0])['match_key']==expected
        assert review_details(repeated[0])['history_note']
        assert repeated[0].status=='Review required'  # legacy audit safety is preserved
        assert [c.net for c in repeated[0].candidates]==[c.net for c in first[0].candidates]


def test_multiple_equal_invoices_are_not_cleared_by_amount():
    r,i,cfg=fixtures()
    other=replace(i,row=3,id='SVIN/26-27/9902')
    out,_,_=reconcile([r],[i,other],cfg)
    assert len(out[0].candidates)==2
    assert review_details(out[0])['match_key']=='check'
    assert 'multiple_options' in out[0].review_codes


def test_unknown_cheque_payer_cannot_be_matched_from_amount_alone():
    r,i,cfg=fixtures();r.description='CHQ DEP CTS'
    out,_,_=reconcile([r],[i],cfg)
    assert out[0].candidates and review_details(out[0])['match_key']=='check'
    assert 'unknown_payer' in out[0].review_codes


def test_gst_summary_includes_all_subtractions():
    r,i,cfg=fixtures('9600');cfg['central_government_customers']=[i.customer]
    out,_,_=reconcile([r],[i],cfg)
    assert review_details(out[0])['match_key']=='check'
    c=out[0].candidates[0]
    parts=candidate_details(c)['parts']
    assert [D(p['amount']) for p in parts]==[D('11800'),D('-200'),D('-1800'),D('-200'),D('9600'),D('0')]
    assert sum(D(p['amount']) for p in parts[:-2])==c.net


def test_deferred_calculations_identical_on_explicit_repeat():
    prior,i,cfg=fixtures('11800')
    later=replace(prior,row=3,date=date(2026,10,14),reference='SYN-REVIEW-2',credit=D('23000'))
    other=replace(i,row=3,id='SVIN/26-27/9902',outstanding=D('23600'),original=D('23600'))
    first,_,_=reconcile([prior,later],[i,other],cfg)
    previous={fingerprint(r,cfg['bank_profile'],'synthetic') for r in [prior,later]}
    repeat,_,_=reconcile([prior,later],[i,other],cfg,previous,'synthetic')
    assert any(c.prior_row is not None for o in first for c in o.candidates)
    assert [[c.calculation for c in o.candidates] for o in first]==[[c.calculation for c in o.candidates] for o in repeat]
    assert all(review_details(o)['match_key']=='check' for o in repeat)
    assert all('deferred_deduction' in o.review_codes for o in repeat)


@pytest.mark.parametrize('flag',['duplicate_rows','reused_reference','bank_details','search_incomplete','partial_balance','mixed_entities','allocation_conflict','future_unknown_code'])
def test_safety_flags_cannot_display_as_matched(flag):
    r,i,cfg=fixtures();out,_,_=reconcile([r],[i],cfg)
    out[0].review_codes=[flag]
    assert review_details(out[0])['match_key']=='check'
    assert review_details(out[0])['checks']


def test_incomplete_search_is_not_classified_as_no_match():
    r,i,cfg=fixtures('999');out,_,_=reconcile([r],[i],cfg)
    out[0].review_codes=['search_incomplete']
    assert review_details(out[0])['match_key']=='incomplete'


def test_global_invoice_conflict_explained_on_both_receipts():
    r,i,cfg=fixtures();other=replace(r,row=3,reference='SYN-REVIEW-2',date=date(2026,10,14))
    out,_,_=reconcile([r,other],[i],cfg)
    assert all('allocation_conflict' in o.review_codes for o in out)
    assert all(review_details(o)['match_key']=='check' for o in out)


def test_workbook_and_summary_use_same_categories_and_history(tmp_path):
    r,i,cfg=fixtures();other=replace(r,row=3,reference='SYN-NO-FIT',credit=D('999'))
    previous={fingerprint(x,cfg['bank_profile'],'synthetic') for x in [r,other]}
    out,issues,_=reconcile([r,other],[i],cfg,previous,'synthetic')
    summary=review_summary(out)
    assert summary['display_matched_count']==1 and summary['display_unmatched_count']==1
    assert sum(summary[f'display_{key}_total'] for key in ['matched','check','unmatched','incomplete'])==D('12599')
    path=tmp_path/'synthetic.xlsx';export_workbook(path,out,issues,summary,cfg)
    wb=load_workbook(path,data_only=True)
    try:
        matched=list(wb['Matched – Review'].values);unmatched=list(wb['Unmatched'].values)
        assert matched[1][17]=='Matched'
        assert 'Seen in an earlier upload' in matched[1][18]
        assert unmatched[1][-1]=='No match'
        values=dict(list(wb['Run Summary'].values)[1:])
        assert values['Matched receipts']==1 and values['No match receipts']==1
    finally: wb.close()


def test_later_only_invoice_explains_empty_search_without_force_matching():
    r,i,cfg=fixtures();i.date=date(2026,10,20)
    out,_,_=reconcile([r],[i],cfg)
    details=review_details(out[0])
    assert details['match_key']=='unmatched' and not out[0].candidates
    assert 'no_eligible_invoices' in out[0].review_codes
    assert 'No invoices dated on or before' in details['match_explanation']
