from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.domain.generator import generate_deals, largest_remainder, validate_deal_rows
from app.schemas import GeneratorRequest


def make_config(count: int = 10, seed: int = 42) -> GeneratorRequest:
    return GeneratorRequest(name="Тест", count=count, seed=seed, valuation_date=date(2026, 11, 21))


def test_largest_remainder_is_exact():
    assert largest_remainder(7, {"credit": 70, "deposit": 30}) == {"credit": 5, "deposit": 2}


def test_generator_is_reproducible_and_contract_valid():
    first, first_stats = generate_deals(make_config(100, 17))
    second, second_stats = generate_deals(make_config(100, 17))
    assert first == second
    assert first_stats["deals_hash"] == second_stats["deals_hash"]
    assert first_stats["credit_count"] == 70
    assert first_stats["deposit_count"] == 30
    assert first_stats["schedule_counts"] == {"ANN": 50, "RGM": 30, "SIMPLE": 20}
    assert validate_deal_rows(first) == []
    assert len({row["deal_id"] for row in first}) == 100


def test_generator_supports_one_and_thousand_rows():
    for count in (1, 1000):
        deals, stats = generate_deals(make_config(count))
        assert len(deals) == count
        assert stats["count"] == count


def test_float_deals_use_spread_range_not_fixed_rate_range():
    config = GeneratorRequest(
        name="Спреды FLOAT",
        count=40,
        seed=7,
        valuation_date=date(2026, 11, 21),
        fixed_share=50,
        min_rate_percent=Decimal("12"),
        max_rate_percent=Decimal("22"),
        min_float_spread_percent=1.0,
        max_float_spread_percent=3.5,
    )
    deals, _ = generate_deals(config)
    float_deals = [row for row in deals if row["rate_type_cd"] == "FLOAT"]
    fixed_deals = [row for row in deals if row["rate_type_cd"] == "FIXED"]
    assert len(float_deals) == 20
    assert len(fixed_deals) == 20
    for row in float_deals:
        rate = Decimal(row["interest_rate"])
        assert Decimal("0.01") <= rate <= Decimal("0.035")
    for row in fixed_deals:
        rate = Decimal(row["interest_rate"])
        assert Decimal("0.12") <= rate <= Decimal("0.22")

    with pytest.raises(ValidationError):
        GeneratorRequest(
            name="Bad spread",
            count=5,
            valuation_date=date(2026, 11, 21),
            min_float_spread_percent=6.0,
            max_float_spread_percent=2.0,
        )
    with pytest.raises(ValidationError):
        GeneratorRequest(
            name="Out of bounds spread",
            count=5,
            valuation_date=date(2026, 11, 21),
            max_float_spread_percent=35.0,
        )


def test_optional_caps_floors_and_segments_controls():
    default_deals, _ = generate_deals(make_config(20, 11))
    assert all(row["cap_limit_interest_rate"] == "" for row in default_deals)
    assert all(row["floor_limit_interest_rate"] == "" for row in default_deals)
    assert {row["product"] for row in default_deals} <= {"SYNTHETIC_CREDIT", "SYNTHETIC_DEPOSIT"}

    enriched_config = GeneratorRequest(
        name="Нелинейные и сегменты",
        count=40,
        seed=11,
        valuation_date=date(2026, 11, 21),
        fixed_share=50,
        include_caps_floors=True,
        include_segments=True,
    )
    enriched, _ = generate_deals(enriched_config)
    assert validate_deal_rows(enriched) == []
    float_deals = [row for row in enriched if row["rate_type_cd"] == "FLOAT"]
    assert float_deals
    for row in float_deals:
        floor_rate = Decimal(row["floor_limit_interest_rate"])
        cap_rate = Decimal(row["cap_limit_interest_rate"])
        assert floor_rate < cap_rate
    credit_products = {row["product"] for row in enriched if Decimal(row["current_principal_amt"]) > 0}
    deposit_products = {row["product"] for row in enriched if Decimal(row["current_principal_amt"]) < 0}
    assert credit_products <= {"CORP_LOAN", "RETAIL_MORTGAGE", "SME_CREDIT"}
    assert deposit_products <= {"VIP_DEPOSIT", "RETAIL_DEPOSIT"}


def test_validate_deal_rows_checks_dates_and_finite_numbers():
    valid_deals, _ = generate_deals(make_config(2, 5))
    bad_row = dict(valid_deals[0])
    bad_row["report_dttm"] = "2026-11-21"
    bad_row["deal_dttm"] = "not-a-date"
    bad_row["maturity_dttm"] = "2026-11-20"
    bad_row["start_principal_amt"] = "NaN"
    bad_row["interest_rate"] = "Infinity"
    bad_row["accrued_interest"] = "abc"
    bad_row["cap_limit_interest_rate"] = "0.10"
    bad_row["floor_limit_interest_rate"] = "0.20"

    issues = validate_deal_rows([bad_row])
    fields = {issue["field"] for issue in issues}
    assert "deal_dttm" in fields
    assert "maturity_dttm" in fields
    assert "start_principal_amt" in fields
    assert "interest_rate" in fields
    assert "accrued_interest" in fields
    assert "cap_limit_interest_rate" in fields
