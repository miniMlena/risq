from datetime import date
from decimal import Decimal
from reference.annuity import payment_and_factors

def test_annuity_expert_workbook():
    amount, factors = payment_and_factors(
        Decimal('3646037.89'), Decimal('0.075'),
        date(2022,8,31), 9, 2022, 22, date(2050,6,15),
    )
    # Ground truth: annuity-payment-schedule.xlsx, 'Расчет платежа'!E5,
    # 'График платежей'!F5 and the 334 scheduled payments.
    assert len(factors) == 334
    factor_sum = sum((f for _, f in factors), Decimal(0))
    assert abs(factor_sum - Decimal('140.2149596068776')) < Decimal('0.0000000001')
    assert abs(amount - Decimal('26003.201799739778')) < Decimal('0.0000001')


def test_analytics_excel_single_deal_pv_delta():
    # 'Расчеты_Analytics_1 сделка.xlsx', '1 сделка', bottom of J/M/N columns.
    pv_base = Decimal('2056999.4971249553')
    pv_stress = Decimal('1892477.0845143073')
    expected = Decimal('-164522.41261064797')
    assert abs(pv_stress - pv_base - expected) < Decimal('0.00000001')
