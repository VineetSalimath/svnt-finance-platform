from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal


@dataclass
class Receipt:
    row: int
    date: date
    description: str
    reference: str
    credit: Decimal
    debit: Decimal = Decimal('0')
    flags: list[str] = field(default_factory=list)


@dataclass
class Invoice:
    row: int
    customer: str
    id: str
    date: date
    outstanding: Decimal
    original: Decimal | None = None
    po: str = ''
    entity: str = ''


@dataclass
class Candidate:
    invoices: tuple[Invoice, ...]
    rate: Decimal | None
    base: Decimal
    deduction: Decimal
    net: Decimal
    difference: Decimal
    evidence: str
    reference_hit: bool = False
    basic: Decimal = Decimal('0')
    gst: Decimal = Decimal('0')
    gst_withheld: Decimal = Decimal('0')
    additional_rate: Decimal = Decimal('0')
    additional_withheld: Decimal = Decimal('0')
    deferred_basic: Decimal = Decimal('0')
    deferred_deduction: Decimal = Decimal('0')
    prior_reference: str = ''
    prior_row: int | None = None
    prior_invoices: str = ''
    basic_breakdown: str = ''
    review_notes: str = ''
    # (invoice ID, reconstructed basic, possible deduction rate, deduction)
    invoice_deductions: tuple[tuple[str, Decimal, Decimal, Decimal], ...] = ()

    @property
    def scenario(self):
        if self.invoice_deductions:
            return 'Possible different deduction rates per invoice'
        if self.prior_row is not None:
            return 'Possible deduction carried from earlier receipt'
        if self.additional_rate:
            return 'Possible GST TDS' + (' and GST held' if self.gst_withheld else '')
        if self.gst_withheld:
            return 'Possible GST held'
        return 'Gross payment' if not self.rate else 'Possible deduction on basic'

    @property
    def calculation(self):
        amounts = ' + '.join(f'{i.outstanding:.2f}' for i in self.invoices)
        current = ('; '.join(f'{identifier}: {basic:.2f} x {rate * 100:g}% = {amount:.2f}'
                            for identifier, basic, rate, amount in self.invoice_deductions)
                   + f'; total = {self.deduction:.2f}' if self.invoice_deductions else
                   f'{self.basic:.2f} x {self.rate * 100:g}% = {self.deduction:.2f}')
        deferred = (f' Prior bank row {self.prior_row}, reference {self.prior_reference}, '
                    f'invoices {self.prior_invoices}: basic {self.deferred_basic:.2f} x '
                    f'{self.rate * 100:g}% = possible deferred deduction {self.deferred_deduction:.2f}. '
                    'Earlier invoice is context only, not allocated again.' if self.prior_row is not None else '')
        return (f'{self.scenario}. Outstanding ({amounts}) = {self.base:.2f}. '
                f'Basic reconstruction: {self.basic_breakdown}. Combined basic = {self.basic:.2f}; '
                f'GST component = {self.gst:.2f}. Current possible deduction '
                f'{current}. '
                f'GST held = {self.gst_withheld:.2f}; possible GST TDS on basic '
                f'{self.basic:.2f} x {self.additional_rate * 100:g}% = {self.additional_withheld:.2f}.'
                f'{deferred} Expected net {self.base:.2f} - {self.deduction:.2f} '
                f'- {self.gst_withheld:.2f} - {self.additional_withheld:.2f} '
                f'- {self.deferred_deduction:.2f} = {self.net:.2f}; '
                f'credit minus net = {self.difference:.2f}. {self.review_notes}')


@dataclass
class Outcome:
    receipt: Receipt
    status: str
    customer: str
    evidence: str
    reason: str
    candidates: list[Candidate] = field(default_factory=list)
    closest: list[Candidate] = field(default_factory=list)
    review_codes: list[str] = field(default_factory=list)
    previously_seen: bool = False
    combination_limits: dict[str, int] = field(default_factory=dict)
    single_leads: list[Candidate] = field(default_factory=list)
    combination_leads: list[Candidate] = field(default_factory=list)


def issue(source, row, code, reason):
    return {'source': source, 'row': row, 'code': code, 'reason': reason}
