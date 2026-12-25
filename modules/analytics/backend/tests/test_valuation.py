from datetime import date
from decimal import Decimal

import pytest

from app.domain.valuation import (
    BASEL_IRRBB_SCENARIOS,
    EFFECTIVE_ACT365,
    DiscountPoint,
    calculate_npv,
    compute_economic_capital,
    continuous_discount_factor,
    generate_basel_shock_points,
    interpolate_zero_rate,
    sequential_waterfall,
    shifted_points,
)


POINTS = [DiscountPoint(Decimal("0.1"), Decimal("0.10")), DiscountPoint(Decimal("5"), Decimal("0.10"))]


def test_manual_signed_npv_formula():
    events = [
        {"deal_id": "CR-1", "payment_date": date(2027, 11, 21), "amount": Decimal("110")},
        {"deal_id": "DP-1", "payment_date": date(2027, 11, 21), "amount": Decimal("-55")},
    ]
    result = calculate_npv(events, {"CR-1": Decimal("100"), "DP-1": Decimal("-50")}, date(2026, 11, 21), POINTS)
    df = continuous_discount_factor(Decimal("0.10"), Decimal(1))
    # События аккумулируются отдельно: это сохраняет аудируемый порядок CF
    # и может отличаться от предварительного неттинга на последний знак Decimal.
    expected = Decimal("110") * df + Decimal("-55") * df - Decimal("50")
    assert Decimal(result["npv"]) == expected
    assert Decimal(result["npv"]) == sum((Decimal(item["npv"]) for item in result["by_deal"].values()), Decimal(0))
    assert result["extrapolated_left_count"] == 0
    assert result["extrapolated_right_count"] == 0


def test_zero_scenario_and_waterfall_telescope():
    base = Decimal("100")
    waterfall = sequential_waterfall(base, [("zero", Decimal("100")), ("change", Decimal("93.25"))])
    assert Decimal(waterfall[0]["contribution"]) == 0
    assert sum((Decimal(item["contribution"]) for item in waterfall), Decimal(0)) == Decimal("-6.75")


def test_discount_shift_changes_df_not_cashflows():
    shifted = shifted_points(POINTS, Decimal("100"))
    assert shifted[0].rate_decimal == Decimal("0.11")
    assert continuous_discount_factor(shifted[0].rate_decimal, Decimal(1)) < continuous_discount_factor(POINTS[0].rate_decimal, Decimal(1))


def test_out_of_curve_fails_instead_of_hidden_extrapolation():
    with pytest.raises(ValueError, match="вне диапазона"):
        calculate_npv(
            [{"deal_id": "1", "payment_date": date(2036, 1, 1), "amount": Decimal("1")}],
            {"1": Decimal("1")},
            date(2026, 1, 1),
            POINTS,
            boundary_policy="strict",
        )


def test_flat_boundary_policy_clamps_1d_and_30y_leap_and_tracks_counts():
    curve = [
        DiscountPoint(Decimal("0.0028"), Decimal("0.13")),
        DiscountPoint(Decimal("1.0"), Decimal("0.15")),
        DiscountPoint(Decimal("30.0"), Decimal("0.17")),
    ]
    valuation_date = date(2026, 11, 21)
    # 1 день: 1/365 ~ 0.0027397 < 0.0028; 30 лет с високосными днями: 10958/365 ~ 30.0219 > 30.0
    events = [
        {"deal_id": "CR-1", "payment_date": date(2026, 11, 22), "amount": Decimal("100")},
        {"deal_id": "CR-1", "payment_date": date(2027, 11, 21), "amount": Decimal("100")},
        {"deal_id": "CR-1", "payment_date": date(2056, 11, 21), "amount": Decimal("100")},
    ]
    assert interpolate_zero_rate(curve, Decimal(1) / Decimal(365), boundary_policy="flat") == Decimal("0.13")
    assert interpolate_zero_rate(curve, Decimal(10958) / Decimal(365), boundary_policy="flat") == Decimal("0.17")
    with pytest.raises(ValueError, match="вне диапазона"):
        interpolate_zero_rate(curve, Decimal(1) / Decimal(365), boundary_policy="strict")
    with pytest.raises(ValueError, match="вне диапазона"):
        interpolate_zero_rate(curve, Decimal(10958) / Decimal(365), boundary_policy="strict")

    result = calculate_npv(
        events,
        {"CR-1": Decimal("200")},
        valuation_date,
        curve,
        method=EFFECTIVE_ACT365,
        boundary_policy="flat",
    )
    assert result["boundary_policy"] == "flat"
    assert result["extrapolated_left_count"] == 1
    assert result["extrapolated_right_count"] == 1
    assert result["event_count"] == 3


def test_economic_capital_synthetic_and_snapshot_basel_scenarios():
    curve = [
        DiscountPoint(Decimal("0.25"), Decimal("0.12")),
        DiscountPoint(Decimal("1.0"), Decimal("0.13")),
        DiscountPoint(Decimal("5.0"), Decimal("0.14")),
        DiscountPoint(Decimal("10.0"), Decimal("0.15")),
    ]
    valuation_date = date(2026, 11, 21)
    events = [
        {"deal_id": "CR-1", "payment_date": date(2027, 11, 21), "amount": Decimal("15")},
        {"deal_id": "CR-1", "payment_date": date(2031, 11, 21), "amount": Decimal("115")},
    ]
    balances = {"CR-1": Decimal("100")}

    ec_synthetic = compute_economic_capital(
        events,
        balances,
        valuation_date,
        curve,
        method=EFFECTIVE_ACT365,
    )
    assert ec_synthetic["synthetic_basel_shocks"] is True
    assert set(ec_synthetic["synthetic_scenarios"]) == set(BASEL_IRRBB_SCENARIOS)
    assert [item["scenario"] for item in ec_synthetic["scenarios"]] == list(BASEL_IRRBB_SCENARIOS)
    assert Decimal(ec_synthetic["npv"]) == Decimal(ec_synthetic["pv"]) - Decimal(ec_synthetic["balance"])
    assert Decimal(ec_synthetic["min_delta_npv"]) < 0
    assert Decimal(ec_synthetic["economic_capital"]) == -Decimal(ec_synthetic["min_delta_npv"])
    assert ec_synthetic["worst_scenario"] in BASEL_IRRBB_SCENARIOS
    assert "pv_formula" in ec_synthetic["sign_convention"]
    assert "npv_formula" in ec_synthetic["sign_convention"]
    assert "economic_capital_formula" in ec_synthetic["sign_convention"]

    # Когда все 6 сценариев переданы из снимка, синтетические шоки не используются.
    snapshot_scenarios = {name: shifted_points(curve, Decimal("-50")) for name in BASEL_IRRBB_SCENARIOS}
    ec_snapshot = compute_economic_capital(
        events,
        balances,
        valuation_date,
        curve,
        scenario_points=snapshot_scenarios,
        method=EFFECTIVE_ACT365,
    )
    assert ec_snapshot["synthetic_basel_shocks"] is False
    assert ec_snapshot["synthetic_scenarios"] == []
    # При снижении ставок PV кредита растёт, delta_npv > 0 -> economic_capital == 0.
    assert Decimal(ec_snapshot["min_delta_npv"]) > 0
    assert Decimal(ec_snapshot["economic_capital"]) == Decimal("0")
    assert ec_snapshot["cashflows_reused"] is True
    assert ec_snapshot["basel_shock_parameters"] == {
        "parallel_bp": "400",
        "short_bp": "500",
        "long_bp": "300",
        "decay_years": "4",
    }


def test_basel_steepener_and_flattener_analytical_at_four_years():
    base_rate = Decimal("0.14")
    point_4y = [DiscountPoint(Decimal("4"), base_rate)]
    short_scalar = Decimal("-1").exp()
    long_scalar = Decimal(1) - short_scalar

    steepener = generate_basel_shock_points(point_4y, "steepener")
    expected_steep_bp = Decimal("-0.65") * Decimal("500") * short_scalar + Decimal("0.9") * Decimal("300") * long_scalar
    assert steepener[0].rate_decimal == base_rate + expected_steep_bp / Decimal(10_000)

    flattener = generate_basel_shock_points(point_4y, "flattener")
    expected_flat_bp = Decimal("0.8") * Decimal("500") * short_scalar - Decimal("0.6") * Decimal("300") * long_scalar
    assert flattener[0].rate_decimal == base_rate + expected_flat_bp / Decimal(10_000)


def test_economic_capital_deposit_heavy_portfolio():
    curve = [
        DiscountPoint(Decimal("0.25"), Decimal("0.12")),
        DiscountPoint(Decimal("1.0"), Decimal("0.13")),
        DiscountPoint(Decimal("5.0"), Decimal("0.14")),
    ]
    valuation_date = date(2026, 11, 21)
    # Депозитный (пассивный) портфель: отрицательные платежи и отрицательный баланс.
    events = [
        {"deal_id": "DP-1", "payment_date": date(2027, 11, 21), "amount": Decimal("-14")},
        {"deal_id": "DP-1", "payment_date": date(2031, 11, 21), "amount": Decimal("-114")},
    ]
    balances = {"DP-1": Decimal("-100")}

    ec = compute_economic_capital(events, balances, valuation_date, curve, method=EFFECTIVE_ACT365)
    by_name = {item["scenario"]: item for item in ec["scenarios"]}
    # При снижении ставок обязательства дорожают (PV становится более отрицательным -> убыток).
    assert Decimal(by_name["parallel_down"]["delta_npv"]) < 0
    assert Decimal(by_name["parallel_up"]["delta_npv"]) > 0
    assert ec["worst_scenario"] == "parallel_down"
    assert Decimal(ec["economic_capital"]) == -Decimal(by_name["parallel_down"]["delta_npv"])
    assert Decimal(ec["economic_capital"]) > 0
