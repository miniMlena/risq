import os
import subprocess
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.domain.generator import NOSNITCHES_HEADERS, generate_deals
from app.integrations.cashflow import CashflowEngineAdapter
from app.schemas import GeneratorRequest


REPO = Path(os.environ.get("NOSNITCHES_REPO", "/nonexistent"))
BINARY = Path(os.environ.get("CFGEN_BIN", "/nonexistent"))


@pytest.mark.skipif(not (REPO / "testdata/deals/test_deals.csv").is_file() or not BINARY.is_file(), reason="Нужны NOSNITCHES_REPO и собранный CFGEN_BIN")
def test_official_golden_and_generated_contract(tmp_path):
    adapter = CashflowEngineAdapter(str(BINARY), timeout=120)
    # Официальный golden проверяется непосредственно CLI, чтобы не менять контракт команды.
    out = tmp_path / "official"
    subprocess.run([str(BINARY), "run", "--deals", str(REPO / "testdata/deals/test_deals.csv"), "--rates", str(REPO / "testdata/rates/key_rate.csv"), "--out-dir", str(out)], check=True)
    verify = subprocess.run([str(BINARY), "verify", "--result", str(out / "cashflow.csv"), "--golden-dir", str(REPO / "testdata/golden")], capture_output=True, text=True)
    assert verify.returncode == 0, verify.stdout + verify.stderr

    config = GeneratorRequest(name="cfgen", portfolio_type="credit", count=10, valuation_date=date(2026, 11, 21), fixed_share=100, credit_share=100)
    deals, _ = generate_deals(config)
    result = adapter.calculate(deals, REPO / "testdata/rates/key_rate.csv", f"generated-contract-{tmp_path.name}")
    assert result.status == "succeeded", result.issues
    assert {event["deal_id"] for event in result.events} == {deal["deal_id"] for deal in deals}


@pytest.mark.skipif(not BINARY.is_file(), reason="Нужен собранный CFGEN_BIN")
def test_end_to_end_cf_df_npv_and_scenario(client):
    generated = client.post("/api/portfolios/generate", json={
        "name": "Сквозной тест", "portfolio_type": "credit", "count": 10,
        "valuation_date": "2026-11-21", "seed": 42, "credit_share": 100,
        "fixed_share": 100,
    }).json()
    assert generated["status"] == "succeeded", generated
    portfolio_id = generated["result"]["portfolio_id"]

    snapshot = client.post("/api/curves/import", json={
        "source": "educational_reference",
        "trade_date": "2026-11-21",
        "convention": "continuous_zero_rate_ACT365",
        "points": [
            {"bucket_code": "1d", "tenor_years": "0.0027", "rate_percent": "10"},
            {"bucket_code": "30y", "tenor_years": "30", "rate_percent": "10"},
        ],
    }).json()
    calculated = client.post(f"/api/portfolios/{portfolio_id}/calculate", json={"snapshot_id": snapshot["id"]}).json()
    assert calculated["status"] == "succeeded", calculated
    assert calculated["result"]["cashflow_event_count"] > 0
    assert calculated["result"]["event_count"] > 0

    scenario = client.post("/api/analysis/scenario", json={
        "portfolio_id": portfolio_id,
        "base_run_id": calculated["run_id"],
        "name": "+100 bp",
        "factors": [{"kind": "discount_shift_bp", "value": "100"}],
    }).json()
    assert scenario["status"] == "succeeded", scenario
    result = scenario["result"]
    assert result["cashflows_reused"] is True
    assert result["cfgen_invoked"] is False
    assert result["delta_npv"] != "0"
    assert sum(Decimal(item["contribution"]) for item in result["waterfall"]) == Decimal(result["delta_npv"])


def _build_deal_row(**overrides: str) -> dict[str, str]:
    """Создает строку сделки в полном контракте заголовков nosnitches.

    Args:
        **overrides: Значения конкретных колонок сделки.

    Returns:
        Словарь со всеми обязательными и опциональными колонками CSV.
    """
    row = {header: "" for header in NOSNITCHES_HEADERS}
    row.update(overrides)
    return row


@pytest.mark.skipif(not BINARY.is_file(), reason="Нужен собранный CFGEN_BIN")
def test_real_cfgen_b19_audit_fixes_regression(tmp_path: Path) -> None:
    """Проверяет регрессии CF-01 (accrued_interest > аннуитета) и CF-04 (дневной лаг -5D/-10D) на реальном cfgen."""
    adapter = CashflowEngineAdapter(str(BINARY), timeout=60)

    # 1. Регрессия CF-01: ANN-кредит с accrued_interest больше аннуитетного платежа.
    cf01_deal = _build_deal_row(
        report_dttm="2022-08-31",
        discriminator="ANN",
        deal_id="CF01-ANN-001",
        currency_id="RUB",
        start_principal_amt="1000000.00",
        current_principal_amt="1000000.00",
        deal_dttm="2022-08-31",
        maturity_dttm="2023-02-28",
        rate_type_cd="FIXED",
        interest_rate="0.12",
        day_convention_cd="ACT/365",
        regular_payment_rule_start_dttm="2022-08-31",
        regular_payment_rule_period_cd="1M",
        regular_payment_rule_day_num="-1",
        accrued_interest="300000.00",
        deal_report_dttm="2022-08-31",
    )
    cf01_result = adapter.calculate(
        [cf01_deal],
        b"indicator,date,rate\n",
        f"cf01-regression-{tmp_path.name}",
        artifacts_dir=tmp_path,
    )
    assert cf01_result.status == "succeeded", cf01_result.issues
    principal_events = [
        event
        for event in cf01_result.events
        if event["payment_type"] in {"principal_payment", "close_payment"}
    ]
    assert principal_events, "Ожидались события погашения основного долга"
    assert all(Decimal(event["amount"]) >= 0 for event in principal_events)
    assert all(event["payment_dttm"] != "2022-09-30" for event in principal_events)
    total_principal = sum((Decimal(event["amount"]) for event in principal_events), Decimal("0"))
    assert abs(total_principal - Decimal("1000000.00")) <= Decimal("0.01")

    # 2. Регрессия CF-04: FLOAT-сделка с дневными лагами -5D и -10D вокруг скачка ставки за 6 дней до фиксинга.
    step_rates_csv = (
        b"indicator,date,rate\n"
        b"CBKEY1M,2022-07-01,0.08\n"
        b"CBKEY1M,2022-07-26,0.12\n"
    )
    base_float_fields = {
        "report_dttm": "2022-08-31",
        "discriminator": "SIMPLE",
        "deal_id": "CF04-FLOAT-001",
        "currency_id": "RUB",
        "start_principal_amt": "1000000.00",
        "current_principal_amt": "1000000.00",
        "deal_dttm": "2022-07-01",
        "maturity_dttm": "2022-12-31",
        "rate_type_cd": "FLOAT",
        "interest_rate": "0.01",
        "base_indicator": "CBKEY1M",
        "day_convention_cd": "ACT/365",
        "interest_payment": "2022-10-31",
        "repricing_dttm_schedule": "2022-08-01",
        "accrued_interest": "0",
        "deal_report_dttm": "2022-08-31",
    }

    lag_5d_deal = _build_deal_row(**base_float_fields, indicator_lag_cd="-5D")
    lag_10d_deal = _build_deal_row(**base_float_fields, indicator_lag_cd="-10D")

    res_5d = adapter.calculate(
        [lag_5d_deal],
        step_rates_csv,
        f"cf04-lag-5d-{tmp_path.name}",
        artifacts_dir=tmp_path,
    )
    res_10d = adapter.calculate(
        [lag_10d_deal],
        step_rates_csv,
        f"cf04-lag-10d-{tmp_path.name}",
        artifacts_dir=tmp_path,
    )
    assert res_5d.status == "succeeded", res_5d.issues
    assert res_10d.status == "succeeded", res_10d.issues

    interest_5d = next(
        event for event in res_5d.events if event["payment_type"] == "interest_payment"
    )
    interest_10d = next(
        event for event in res_10d.events if event["payment_type"] == "interest_payment"
    )
    assert abs(Decimal(interest_5d["base_rate"]) - Decimal("0.12")) < Decimal("1e-9")
    assert abs(Decimal(interest_10d["base_rate"]) - Decimal("0.08")) < Decimal("1e-9")
    assert Decimal(interest_5d["amount"]) > Decimal(interest_10d["amount"])


@pytest.mark.skipif(not BINARY.is_file(), reason="Нужен собранный CFGEN_BIN")
def test_end_to_end_real_cfgen_economic_capital_factor_analysis_and_llm(client: TestClient) -> None:
    """Проверяет сквозной конвейер: cfgen -> IRRBB -> датасет -> ML-факторы -> офлайн LLM с факт-чеком."""
    # 1. Загрузка истории ключевой ставки CBKEY1M.
    key_rate_csv = (
        b"indicator,date,rate\n"
        b"CBKEY1M,2026-01-15,0.1300\n"
        b"CBKEY1M,2026-05-15,0.1400\n"
        b"CBKEY1M,2026-08-15,0.1650\n"
    )
    history_resp = client.post(
        "/api/data/key-rates/import",
        data={"source": "Интеграционный тест CBKEY1M"},
        files={"file": ("key_rate.csv", key_rate_csv, "text/csv")},
    )
    assert history_resp.status_code == 201, history_resp.text
    history_id = history_resp.json()["id"]

    # 2. Генерация смешанного портфеля из 60 сделок на 2026-06-01.
    generated = client.post(
        "/api/portfolios/generate",
        json={
            "name": "Сквозной тест IRRBB и ML",
            "portfolio_type": "mixed",
            "count": 60,
            "credit_share": 70,
            "fixed_share": 50,
            "min_float_spread_percent": 1.0,
            "max_float_spread_percent": 4.0,
            "include_caps_floors": True,
            "include_segments": True,
            "valuation_date": "2026-06-01",
            "seed": 101,
        },
    ).json()
    assert generated["status"] == "succeeded", generated
    portfolio_id = generated["result"]["portfolio_id"]

    # 3. Импорт первого снимка срочной кривой (2026-06-01, 12%-14%) и расчет версии 1.
    snap1_resp = client.post(
        "/api/curves/import",
        json={
            "source": "quantum_cached",
            "trade_date": "2026-06-01",
            "curve_type": "quantum_term",
            "convention": "annual_effective_ACT365",
            "points": [
                {"bucket_code": "3m", "tenor_years": "0.25", "rate_percent": "12.0"},
                {"bucket_code": "1y", "tenor_years": "1", "rate_percent": "12.5"},
                {"bucket_code": "3y", "tenor_years": "3", "rate_percent": "13.0"},
                {"bucket_code": "5y", "tenor_years": "5", "rate_percent": "13.5"},
                {"bucket_code": "10y", "tenor_years": "10", "rate_percent": "14.0"},
            ],
        },
    )
    assert snap1_resp.status_code == 201, snap1_resp.text
    snap1_id = snap1_resp.json()["id"]

    run1 = client.post(
        f"/api/portfolios/{portfolio_id}/calculate",
        json={"snapshot_id": snap1_id, "history_id": history_id},
    ).json()
    assert run1["status"] == "succeeded", run1
    assert run1["result"]["cashflow_event_count"] > 0
    assert run1["result"]["event_count"] > 0

    # 4. Создание версии 2 в режиме roll_forward на 2026-09-01.
    version2_resp = client.post(
        f"/api/portfolios/{portfolio_id}/versions",
        json={"mode": "roll_forward", "valuation_date": "2026-09-01"},
    )
    assert version2_resp.status_code == 201, version2_resp.text
    assert version2_resp.json()["version_no"] == 2

    # 5. Импорт второго снимка кривой со сдвигом +250 б.п. (14.5%-16.5%) и расчет версии 2.
    snap2_resp = client.post(
        "/api/curves/import",
        json={
            "source": "quantum_cached",
            "trade_date": "2026-09-01",
            "curve_type": "quantum_term",
            "convention": "annual_effective_ACT365",
            "points": [
                {"bucket_code": "3m", "tenor_years": "0.25", "rate_percent": "14.5"},
                {"bucket_code": "1y", "tenor_years": "1", "rate_percent": "15.0"},
                {"bucket_code": "3y", "tenor_years": "3", "rate_percent": "15.5"},
                {"bucket_code": "5y", "tenor_years": "5", "rate_percent": "16.0"},
                {"bucket_code": "10y", "tenor_years": "10", "rate_percent": "16.5"},
            ],
        },
    )
    assert snap2_resp.status_code == 201, snap2_resp.text
    snap2_id = snap2_resp.json()["id"]

    run2 = client.post(
        f"/api/portfolios/{portfolio_id}/calculate",
        json={"snapshot_id": snap2_id, "history_id": history_id},
    ).json()
    assert run2["status"] == "succeeded", run2
    assert run2["result"]["cashflow_event_count"] > 0
    assert run2["result"]["event_count"] > 0
    assert Decimal(run1["result"]["npv"]) != Decimal(run2["result"]["npv"])

    # 6. Расчет экономического капитала (IRRBB) по запуску версии 2.
    ec_resp = client.post(
        "/api/analysis/economic-capital",
        json={"base_run_id": run2["run_id"]},
    )
    assert ec_resp.status_code == 200, ec_resp.text
    ec = ec_resp.json()
    assert len(ec["scenarios"]) == 6
    assert ec["worst_scenario"]
    assert Decimal(ec["economic_capital"]) >= Decimal("0")
    assert ec["has_float_deals"] is True

    # 7. Сборка аналитического датасета из двух запусков Risq.
    dataset_resp = client.post(
        "/api/factor-datasets/from-runs",
        json={
            "run_ids": [run1["run_id"], run2["run_id"]],
            "target_metric": "npv",
            "name": "Реальный cfgen NPV 2 даты",
        },
    )
    assert dataset_resp.status_code == 201, dataset_resp.text
    dataset = dataset_resp.json()
    assert dataset["row_count"] >= 100
    assert len(dataset["periods"]) == 2
    assert {"npv", "pv", "balance"}.isdisjoint(set(dataset["feature_columns"]))
    assert isinstance(dataset["profile"], dict) and dataset["profile"]

    # 8. Запуск нелинейного факторного анализа.
    factor_resp = client.post(
        "/api/factor-analysis/run",
        json={
            "dataset_id": dataset["id"],
            "base_period": "2026-06-01",
            "compare_period": "2026-09-01",
            "aggregation": "sum",
            "n_bootstrap": 4,
        },
    )
    assert factor_resp.status_code == 201, factor_resp.text
    factor_body = factor_resp.json()
    assert factor_body["status"] == "succeeded"
    factor_result = factor_body["result"]
    summary = factor_result["summary"]
    reconstructed = (
        float(summary["explained_delta"])
        + float(summary["volume_base_effect"])
        + float(summary["unexplained_residual"])
    )
    assert abs(float(summary["actual_delta"]) - reconstructed) < 1e-4
    assert factor_result["reliability"]["status"] != "insufficient_data"
    assert len(factor_result["local_attribution"]) > 0
    assert len(factor_result["global_importance"]) > 0
    assert factor_result["baseline_comparison"]

    # 9. Офлайн-объяснение и Q&A с проверкой факт-чека.
    factor_run_id = factor_body["id"]
    general_resp = client.post(
        f"/api/factor-analysis/runs/{factor_run_id}/explain",
        json={"provider": "offline"},
    )
    assert general_resp.status_code == 201, general_resp.text
    general_body = general_resp.json()
    assert general_body["fact_check_status"] == "passed", general_body["fact_check"]
    assert general_body["fact_check"]["unverified_claims"] == []
    assert general_body["fact_check"]["sign_mismatches"] == []

    qa_resp = client.post(
        f"/api/factor-analysis/runs/{factor_run_id}/explain",
        json={
            "provider": "offline",
            "question": "Какой главный фактор определил изменение NPV?",
        },
    )
    assert qa_resp.status_code == 201, qa_resp.text
    qa_body = qa_resp.json()
    assert qa_body["fact_check_status"] == "passed", qa_body["fact_check"]
    assert qa_body["fact_check"]["unverified_claims"] == []
    assert qa_body["fact_check"]["sign_mismatches"] == []
