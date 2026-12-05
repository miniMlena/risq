"""Reference reconstruction from annuity-payment-schedule.xlsx.

This is a *reference test* for a specific workbook, not a replacement for cfgen.
Excel method: fixed annuity = outstanding principal / sum(actual-date discount factors).
"""
from __future__ import annotations
from calendar import monthrange
from datetime import date
from decimal import Decimal, getcontext

getcontext().prec = 34

def monthly_date(year: int, month: int, day: int) -> date:
    year += (month - 1) // 12
    month = (month - 1) % 12 + 1
    return date(year, month, min(day, monthrange(year, month)[1]))

def payment_and_factors(
    principal: Decimal,
    annual_rate: Decimal,
    report_date: date,
    first_month: int,
    first_year: int,
    payment_day: int,
    maturity: date,
):
    factors: list[tuple[date, Decimal]] = []
    prev = report_date
    factor = Decimal(1)
    month_no = 0
    while True:
        candidate = monthly_date(first_year, first_month + month_no, payment_day)
        current = min(candidate, maturity)
        if current <= prev:
            break
        days = (current - prev).days
        factor /= Decimal(1) + annual_rate * Decimal(days) / Decimal(365)
        factors.append((current, factor))
        prev = current
        if current == maturity:
            break
        month_no += 1
        if month_no > 1000:
            raise ValueError('Invalid schedule: too many months')
    if not factors:
        raise ValueError('No future payments')
    payment = principal / sum((f for _, f in factors), Decimal(0))
    return payment, factors

if __name__ == '__main__':
    p, factors = payment_and_factors(Decimal('3646037.89'), Decimal('0.075'),
        date(2022,8,31), 9, 2022, 22, date(2050,6,15))
    print('number of payments:', len(factors))
    print('sum of discount coefficients:', sum((f for _,f in factors), Decimal(0)))
    print('monthly payment:', p)
