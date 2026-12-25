from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, getcontext
from typing import Literal


getcontext().prec = 34

EFFECTIVE_ACT365 = "NPV-ANNUAL-EFFECTIVE-ACT365-v1"
CONTINUOUS_ZERO_ACT365 = "NPV-CONTINUOUS-ZERO-ACT365-v1"
BoundaryPolicy = Literal["strict", "flat"]
ExtrapolatedSide = Literal["in_range", "left", "right"]
BASEL_IRRBB_SCENARIOS: tuple[str, ...] = (
    "parallel_up",
    "parallel_down",
    "steepener",
    "flattener",
    "short_up",
    "short_down",
)

# Стандартные параметры шоков BCBS d368 для RUB (в базисных пунктах, как в QuantumTeam) и константа затухания x = 4 года.
_BASEL_PARALLEL_BP = Decimal("400")
_BASEL_SHORT_BP = Decimal("500")
_BASEL_LONG_BP = Decimal("300")
_BASEL_DECAY_YEARS = Decimal("4")


@dataclass(frozen=True)
class DiscountPoint:
    tenor_years: Decimal
    rate_decimal: Decimal


@dataclass(frozen=True)
class ValuedEvent:
    deal_id: str
    payment_date: date
    amount: Decimal
    time_fraction: Decimal
    rate_decimal: Decimal
    discount_factor: Decimal
    present_value: Decimal
    extrapolated_side: ExtrapolatedSide = "in_range"


def act365(valuation_date: date, payment_date: date) -> Decimal:
    days = (payment_date - valuation_date).days
    if days <= 0:
        raise ValueError("Платёж должен быть позже даты оценки")
    return Decimal(days) / Decimal(365)


def interpolate_zero_rate_with_side(
    points: list[DiscountPoint],
    tenor: Decimal,
    *,
    boundary_policy: BoundaryPolicy = "flat",
) -> tuple[Decimal, ExtrapolatedSide]:
    """Линейно интерполировать ставку по сроку с явной политикой на границах кривой.

    Args:
        points: Точки дисконтной кривой.
        tenor: Срок до платежа в годах (ACT/365).
        boundary_policy: Политика на границах: "flat" (плоская фиксация крайних ставок)
            или "strict" (запрет выхода за диапазон кривой).

    Returns:
        Кортеж (ставка в долях, сторона экстраполяции: "in_range", "left" или "right").

    Raises:
        ValueError: Если кривая пуста, политика некорректна или при "strict" срок вне диапазона.
    """
    if boundary_policy not in ("strict", "flat"):
        raise ValueError(f"Неизвестная политика границ кривой: {boundary_policy}")
    ordered = sorted(points, key=lambda item: item.tenor_years)
    if not ordered:
        raise ValueError("Кривая пуста")
    if tenor < ordered[0].tenor_years:
        if boundary_policy == "strict":
            raise ValueError("Срок вне диапазона кривой; скрытая экстраполяция запрещена")
        return ordered[0].rate_decimal, "left"
    if tenor > ordered[-1].tenor_years:
        if boundary_policy == "strict":
            raise ValueError("Срок вне диапазона кривой; скрытая экстраполяция запрещена")
        return ordered[-1].rate_decimal, "right"
    for point in ordered:
        if tenor == point.tenor_years:
            return point.rate_decimal, "in_range"
    for left, right in zip(ordered, ordered[1:], strict=False):
        if left.tenor_years < tenor < right.tenor_years:
            weight = (tenor - left.tenor_years) / (right.tenor_years - left.tenor_years)
            return left.rate_decimal + (right.rate_decimal - left.rate_decimal) * weight, "in_range"
    raise ValueError("Не удалось интерполировать ставку")


def interpolate_zero_rate(
    points: list[DiscountPoint],
    tenor: Decimal,
    *,
    boundary_policy: BoundaryPolicy = "flat",
) -> Decimal:
    rate, _ = interpolate_zero_rate_with_side(points, tenor, boundary_policy=boundary_policy)
    return rate


def continuous_discount_factor(rate_decimal: Decimal, tenor: Decimal) -> Decimal:
    return (-rate_decimal * tenor).exp()


def _discount_factor(rate_decimal: Decimal, tenor: Decimal, method: str | None) -> Decimal:
    if method == EFFECTIVE_ACT365:
        if rate_decimal <= -1:
            raise ValueError("Для годового дисконтирования ставка должна быть больше -100%")
        return (1 + rate_decimal) ** (-tenor)
    if method is None or method == CONTINUOUS_ZERO_ACT365:
        return continuous_discount_factor(rate_decimal, tenor)
    raise ValueError(f"Неизвестный метод дисконтирования: {method}")


def value_events(
    events: list[dict],
    valuation_date: date,
    points: list[DiscountPoint],
    *,
    method: str | None = None,
    boundary_policy: BoundaryPolicy = "flat",
) -> tuple[list[ValuedEvent], Decimal]:
    """Продисконтировать список денежных потоков на дату оценки.

    Args:
        events: Список событий с полями deal_id, payment_date, amount.
        valuation_date: Дата оценки.
        points: Точки дисконтной кривой.
        method: Код конвенции дисконтирования (годовая эффективная или непрерывная).
        boundary_policy: Политика на границах кривой ("flat" или "strict").

    Returns:
        Кортеж (список продисконтированных событий, суммарная PV).

    Raises:
        ValueError: При некорректной дате платежа, ставке или нарушении строгих границ кривой.
    """
    valued: list[ValuedEvent] = []
    total_pv = Decimal(0)
    discount_by_date: dict[date, tuple[Decimal, Decimal, Decimal, ExtrapolatedSide]] = {}
    for event in events:
        amount = Decimal(str(event["amount"]))
        if amount == 0:
            continue
        payment_date = (
            event["payment_date"]
            if isinstance(event["payment_date"], date)
            else date.fromisoformat(str(event["payment_date"]))
        )
        if payment_date not in discount_by_date:
            try:
                tenor = act365(valuation_date, payment_date)
                rate, side = interpolate_zero_rate_with_side(
                    points, tenor, boundary_policy=boundary_policy,
                )
                factor = _discount_factor(rate, tenor, method)
            except ValueError as exc:
                raise ValueError(f"Сделка {event['deal_id']}, платёж {payment_date}: {exc}") from exc
            discount_by_date[payment_date] = (tenor, rate, factor, side)
        tenor, rate, factor, side = discount_by_date[payment_date]
        pv = amount * factor
        valued.append(
            ValuedEvent(str(event["deal_id"]), payment_date, amount, tenor, rate, factor, pv, side),
        )
        total_pv += pv
    return valued, total_pv


def calculate_npv(
    events: list[dict],
    balances: dict[str, Decimal],
    valuation_date: date,
    points: list[DiscountPoint],
    *,
    method: str | None = None,
    boundary_policy: BoundaryPolicy = "flat",
) -> dict:
    """Рассчитать PV, баланс, NPV портфеля и статистику по границам кривой.

    Args:
        events: Денежные потоки портфеля.
        balances: Текущие остатки со знаком по deal_id (кредиты > 0, депозиты < 0).
        valuation_date: Дата оценки.
        points: Точки дисконтной кривой.
        method: Код конвенции дисконтирования.
        boundary_policy: Политика на границах кривой ("flat" или "strict").

    Returns:
        Словарь с PV, балансом, NPV, разбивкой по сделкам и счётчиками экстраполяции.
    """
    valued, total_pv = value_events(
        events, valuation_date, points, method=method, boundary_policy=boundary_policy,
    )
    total_balance = sum(balances.values(), Decimal(0))
    by_deal_pv: dict[str, Decimal] = {}
    extrapolated_left_count = 0
    extrapolated_right_count = 0
    for event in valued:
        by_deal_pv[event.deal_id] = by_deal_pv.get(event.deal_id, Decimal(0)) + event.present_value
        if event.extrapolated_side == "left":
            extrapolated_left_count += 1
        elif event.extrapolated_side == "right":
            extrapolated_right_count += 1
    by_deal = {
        deal_id: {
            "pv": str(by_deal_pv.get(deal_id, Decimal(0))),
            "balance": str(balance),
            "npv": str(by_deal_pv.get(deal_id, Decimal(0)) - balance),
        }
        for deal_id, balance in balances.items()
    }
    return {
        "pv": str(total_pv),
        "balance": str(total_balance),
        "npv": str(total_pv - total_balance),
        "by_deal": by_deal,
        "event_count": len(valued),
        "boundary_policy": boundary_policy,
        "extrapolated_left_count": extrapolated_left_count,
        "extrapolated_right_count": extrapolated_right_count,
    }


def shifted_points(points: list[DiscountPoint], shift_bp: Decimal) -> list[DiscountPoint]:
    shift = shift_bp / Decimal(10_000)
    return [DiscountPoint(point.tenor_years, point.rate_decimal + shift) for point in points]


def generate_basel_shock_points(
    base_points: list[DiscountPoint],
    scenario: str,
) -> list[DiscountPoint]:
    """Сформировать точки кривой для стандартного стресс-сценария Basel IRRBB.

    Args:
        base_points: Базовые точки дисконтной кривой.
        scenario: Код сценария из BASEL_IRRBB_SCENARIOS.

    Returns:
        Новый список точек кривой со сдвигом ставок по формулам BCBS d368.

    Raises:
        ValueError: Если передан неизвестный код сценария.
    """
    if scenario not in BASEL_IRRBB_SCENARIOS:
        raise ValueError(f"Неизвестный сценарий Basel IRRBB: {scenario}")
    result: list[DiscountPoint] = []
    for point in base_points:
        short_scalar = (-point.tenor_years / _BASEL_DECAY_YEARS).exp()
        long_scalar = Decimal(1) - short_scalar
        if scenario == "parallel_up":
            shift_bp = _BASEL_PARALLEL_BP
        elif scenario == "parallel_down":
            shift_bp = -_BASEL_PARALLEL_BP
        elif scenario == "short_up":
            shift_bp = _BASEL_SHORT_BP * short_scalar
        elif scenario == "short_down":
            shift_bp = -_BASEL_SHORT_BP * short_scalar
        elif scenario == "steepener":
            shift_bp = Decimal("-0.65") * _BASEL_SHORT_BP * short_scalar + Decimal("0.9") * _BASEL_LONG_BP * long_scalar
        else:  # flattener
            shift_bp = Decimal("0.8") * _BASEL_SHORT_BP * short_scalar - Decimal("0.6") * _BASEL_LONG_BP * long_scalar
        shift = shift_bp / Decimal(10_000)
        result.append(DiscountPoint(point.tenor_years, point.rate_decimal + shift))
    return result


def compute_economic_capital(
    events: list[dict],
    balances: dict[str, Decimal],
    valuation_date: date,
    base_points: list[DiscountPoint],
    *,
    scenario_points: Mapping[str, list[DiscountPoint]] | None = None,
    method: str | None = None,
    boundary_policy: BoundaryPolicy = "flat",
) -> dict:
    """Рассчитать экономический капитал под процентный риск (IRRBB) по 6 сценариям Базеля.

    Args:
        events: Денежные потоки портфеля.
        balances: Текущие остатки сделок со знаком.
        valuation_date: Дата оценки.
        base_points: Базовая дисконтная кривая.
        scenario_points: Необязательный словарь готовых сценарных кривых из снимка рынка.
            Для отсутствующих сценариев применяются синтетические шоки Базеля с явной пометкой.
        method: Конвенция дисконтирования.
        boundary_policy: Политика на границах кривой ("flat" или "strict").

    Returns:
        Словарь с базовыми PV/NPV, результатами 6 сценариев, худшим delta_npv,
        экономическим капиталом и явными метаданными знаковой конвенции.
    """
    base_result = calculate_npv(
        events, balances, valuation_date, base_points, method=method, boundary_policy=boundary_policy,
    )
    base_pv = Decimal(base_result["pv"])
    balance = Decimal(base_result["balance"])
    base_npv = Decimal(base_result["npv"])

    provided = scenario_points or {}
    scenarios: list[dict] = []
    for scenario_name in BASEL_IRRBB_SCENARIOS:
        if scenario_name in provided:
            points = provided[scenario_name]
            is_synthetic = False
        else:
            points = generate_basel_shock_points(base_points, scenario_name)
            is_synthetic = True
        stressed = calculate_npv(
            events, balances, valuation_date, points, method=method, boundary_policy=boundary_policy,
        )
        scen_pv = Decimal(stressed["pv"])
        scen_npv = Decimal(stressed["npv"])
        delta_pv = scen_pv - base_pv
        delta_npv = scen_npv - base_npv
        scenarios.append(
            {
                "scenario": scenario_name,
                "pv": str(scen_pv),
                "npv": str(scen_npv),
                "delta_pv": str(delta_pv),
                "delta_npv": str(delta_npv),
                "synthetic_basel_shocks": is_synthetic,
                "extrapolated_left_count": stressed["extrapolated_left_count"],
                "extrapolated_right_count": stressed["extrapolated_right_count"],
            }
        )

    worst = min(scenarios, key=lambda item: Decimal(item["delta_npv"]))
    min_delta_npv = Decimal(worst["delta_npv"])
    economic_capital = max(Decimal("0"), -min_delta_npv)
    synthetic_scenarios = [item["scenario"] for item in scenarios if item["synthetic_basel_shocks"]]

    return {
        "pv": str(base_pv),
        "balance": str(balance),
        "npv": str(base_npv),
        "base": {
            "pv": str(base_pv),
            "balance": str(balance),
            "npv": str(base_npv),
            "extrapolated_left_count": base_result["extrapolated_left_count"],
            "extrapolated_right_count": base_result["extrapolated_right_count"],
        },
        "scenarios": scenarios,
        "min_delta_npv": str(min_delta_npv),
        "worst_scenario": worst["scenario"],
        "economic_capital": str(economic_capital),
        "synthetic_basel_shocks": bool(synthetic_scenarios),
        "synthetic_scenarios": synthetic_scenarios,
        "cashflows_reused": True,
        "basel_shock_parameters": {
            "parallel_bp": str(_BASEL_PARALLEL_BP),
            "short_bp": str(_BASEL_SHORT_BP),
            "long_bp": str(_BASEL_LONG_BP),
            "decay_years": str(_BASEL_DECAY_YEARS),
        },
        "method_version": method or CONTINUOUS_ZERO_ACT365,
        "boundary_policy": boundary_policy,
        "extrapolated_left_count": base_result["extrapolated_left_count"],
        "extrapolated_right_count": base_result["extrapolated_right_count"],
        "sign_convention": {
            "credit_principal": "positive (+)",
            "deposit_principal": "negative (-)",
            "pv_formula": "sum(discounted_cashflows)",
            "npv_formula": "pv - balance",
            "delta_npv_formula": "scenario_npv - base_npv",
            "economic_capital_formula": "max(0, -min(delta_npv))",
            "loss_sign": "negative delta_npv represents economic value loss",
        },
    }


def sequential_waterfall(base_npv: Decimal, step_npvs: list[tuple[str, Decimal]]) -> list[dict]:
    previous = base_npv
    waterfall: list[dict] = []
    for factor, current in step_npvs:
        waterfall.append(
            {
                "factor": factor,
                "npv_before": str(previous),
                "npv_after": str(current),
                "contribution": str(current - previous),
            }
        )
        previous = current
    if sum((Decimal(item["contribution"]) for item in waterfall), Decimal(0)) != previous - base_npv:
        raise ArithmeticError("Waterfall не телескопируется")
    return waterfall
