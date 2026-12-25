"""Сценарные эталоны спринта 3: досрочки (H10) и стресс-сдвиг +200 б.п. (H3)."""

import csv
import datetime as dt

import pytest

from cf_reference import Scenario, generate, load_key_rate
from common import GOLDEN_DIR, KEY_RATE_CSV
from make_golden import PREPAY, SCENARIOS

KEY_RATE = load_key_rate(KEY_RATE_CSV)
REPORT = dt.date(2022, 8, 31)
BODY = ("principal_payment", "prepayment", "close_payment")


def input_deals(name):
    with (GOLDEN_DIR / "scenarios" / name / "input" / "deals.csv").open(encoding="utf-8") as f:
        return {int(d["deal_id"]): d for d in csv.DictReader(f)}


@pytest.mark.parametrize("i", sorted(PREPAY))
def test_prepay_invariants(i):
    deal = input_deals("prepay")[i]
    events = generate(deal, KEY_RATE, REPORT)
    body = [e for e in events if e["payment_type"] in BODY]
    assert [e["payment_type"] for e in body].count("prepayment") == 1
    # тело вместе с досрочкой = остатку; закрытие — в дату погашения (H10: срок прежний)
    assert sum(e["amount"] for e in body) == pytest.approx(float(deal["current_principal_amt"]), abs=1e-6)
    assert body[-1]["payment_type"] == "close_payment"
    assert body[-1]["payment_dttm"] == dt.date.fromisoformat(deal["maturity_dttm"])
    assert body[-1]["principal_after"] == 0
    # H12: досрочка в один день с плановым телом — после него
    order = [(e["payment_dttm"], e["payment_type"]) for e in events]
    for k, (d, t) in enumerate(order):
        if t == "prepayment" and k > 0 and order[k - 1][0] == d:
            assert order[k - 1][1] != "close_payment"


def test_prepay_after_scheduled_principal_same_day():
    events = generate(input_deals("prepay")[22], KEY_RATE, REPORT)  # RGM, досрочка 20.11 = дата тела
    day = [e for e in events if e["payment_dttm"] == dt.date(2022, 11, 20)]
    types = [e["payment_type"] for e in day]
    assert types.index("principal_payment") < types.index("prepayment")
    plain = generate(input_deals("prepay")[22] | {"prepayment_schedule": ""}, KEY_RATE, REPORT)
    same = [e for e in plain if e["payment_dttm"] == dt.date(2022, 11, 20) and e["payment_type"] == "principal_payment"]
    # плановое тело дня считается по старой доле, досрочка пересчитывает следующие
    assert day[types.index("principal_payment")]["amount"] == pytest.approx(same[0]["amount"])


def test_prepay_lowers_interest_and_subsidy_base():
    base = generate(input_deals("prepay")[47] | {"prepayment_schedule": ""}, KEY_RATE, REPORT)
    pre = generate(input_deals("prepay")[47], KEY_RATE, REPORT)
    total = lambda ev, t: sum(e["amount"] for e in ev if e["payment_type"] == t)  # noqa: E731
    assert total(pre, "interest_payment") < total(base, "interest_payment")
    # субсидия начисляется на остаток тела — после досрочки она тоже меньше
    assert total(pre, "sub_payment") < total(base, "sub_payment")


def test_shift_applies_only_after_report_date():
    deal = input_deals("shift200")[35]  # пересмотр 2M, последний день месяца: 31.08 = дата расчёта
    base = generate(deal, KEY_RATE, REPORT)
    stress = generate(deal, KEY_RATE, REPORT, Scenario(shift_bp=200))
    # ставка, зафиксированная 31.08, известна — сдвига нет; после следующего пересмотра — +2 п.п.
    assert base[0]["rate"] == stress[0]["rate"]
    rep = [e for e in stress if e["payment_type"] == "repricing"]
    assert rep and all(e["base_rate"] == pytest.approx(0.10) for e in rep)


def test_curve_replaces_h3():
    deal = input_deals("shift200")[22]
    curve = Scenario(curves={"CBKEY1M": [(dt.date(2023, 1, 1), 0.12)]})
    ev = generate(deal, KEY_RATE, REPORT, curve)
    rates = {e["payment_dttm"]: e["base_rate"] for e in ev if e["payment_type"] == "repricing"}
    assert rates[dt.date(2022, 12, 15)] == pytest.approx(0.08)  # до начала кривой — H3
    assert rates[dt.date(2023, 1, 15)] == pytest.approx(0.12)


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_scenario_golden_up_to_date(name, tmp_path):
    from cf_reference import write_events

    spec = SCENARIOS[name]
    for i, deal in input_deals(name).items():
        path = tmp_path / f"deal_{i}.csv"
        write_events(path, generate(deal, KEY_RATE, REPORT, spec["scenario"]))
        golden = GOLDEN_DIR / "scenarios" / name / f"deal_{i}.csv"
        assert path.read_text(encoding="utf-8") == golden.read_text(encoding="utf-8"), (name, i)


@pytest.mark.parametrize("i", sorted(SCENARIOS["behavior"]["deals"]))
def test_behavior_prepayments_capped_and_keep_term(i):
    from cf_reference import BEHAVIOR_BUILTIN, H13_MAX_MONTHLY_PREPAY

    deal = input_deals("behavior")[i]
    events = generate(deal, KEY_RATE, REPORT, Scenario(behavior=BEHAVIOR_BUILTIN))
    pre = [e for e in events if e["payment_type"] == "prepayment"]
    if deal["discriminator"] == "SIMPLE":
        assert not pre, "у SIMPLE поведенческих досрочек нет"
        return
    assert pre, "модель должна дать досрочки"
    prev = REPORT
    for e in pre:
        months = (e["payment_dttm"] - prev).days * 12 / 365
        prev = e["payment_dttm"]
        cap = 1 - (1 - H13_MAX_MONTHLY_PREPAY) ** months
        assert abs(e["amount"]) <= abs(e["principal_before"]) * cap + 1e-9
    body = [e for e in events if e["payment_type"] in BODY]
    assert sum(e["amount"] for e in body) == pytest.approx(float(deal["current_principal_amt"]), abs=1e-6)
    assert body[-1]["payment_type"] == "close_payment"
    assert body[-1]["payment_dttm"] == dt.date.fromisoformat(deal["maturity_dttm"])


def test_behavior_skipped_when_explicit_schedule():
    from cf_reference import BEHAVIOR_BUILTIN

    deal = input_deals("prepay")[1]  # есть prepayment_schedule — модель не применяется
    a = generate(deal, KEY_RATE, REPORT)
    b = generate(deal, KEY_RATE, REPORT, Scenario(behavior=BEHAVIOR_BUILTIN))
    assert a == b


def test_ann_payment_below_interest_keeps_principal():
    # накопленные проценты больше аннуитета: тело не гасится и не «выдаётся» обратно
    deal = input_deals("prepay")[1] | {"prepayment_schedule": "", "accrued_interest": "5000000"}
    events = generate(deal, KEY_RATE, REPORT)
    body = [e for e in events if e["payment_type"] in BODY]
    assert all(e["amount"] >= 0 for e in body)
    assert body[0]["payment_dttm"] > events[0]["payment_dttm"]
    assert sum(e["amount"] for e in body) == pytest.approx(float(deal["current_principal_amt"]), abs=1e-6)


def test_full_prepayment_pays_subsidy_tail():
    # досрочка на весь остаток 20.12 — между датами субсидии (13-е числа): хвост субсидии в тот же день
    deal = input_deals("prepay")[47] | {"prepayment_schedule": "2022-12-20,1000000000"}
    events = generate(deal, KEY_RATE, REPORT)
    tail = [e for e in events if e["payment_type"] == "sub_payment" and e["payment_dttm"] == dt.date(2022, 12, 20)]
    assert len(tail) == 1 and tail[0]["amount"] > 0
    assert tail[0]["accrual_start_dttm"] == dt.date(2022, 12, 13)
    assert max(e["payment_dttm"] for e in events) == dt.date(2022, 12, 20)
