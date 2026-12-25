from __future__ import annotations

import io
import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.db import SessionLocal
from app.domain.valuation import CONTINUOUS_ZERO_ACT365
from app.models import (
    CalculationRun,
    CashflowEvent,
    CurvePoint,
    Deal,
    FactorAnalysisRun,
    MarketDataSnapshot,
    Portfolio,
    PortfolioVersion,
)


def _build_synthetic_csv_bytes() -> bytes:
    rng = np.random.default_rng(42)
    n_base, n_compare = 90, 90
    x1 = np.concatenate([rng.uniform(0.0, 9.0, n_base), rng.uniform(2.0, 10.0, n_compare)])
    x2 = rng.uniform(-3.0, 3.0, n_base + n_compare)
    seg = rng.choice(["A", "B", "C"], size=n_base + n_compare)
    y = (
        20.0 * np.maximum(0.0, x1 - 5.0)
        + 12.0 * (x2 ** 2)
        + np.where(seg == "A", 15.0, 0.0)
        + rng.normal(0.0, 2.0, n_base + n_compare)
    )
    df = pd.DataFrame(
        {
            "period": ["2025-Q1"] * n_base + ["2025-Q2"] * n_compare,
            "deal_code": [f"D-{i:03d}" for i in range(n_base)]
            + [f"D-{i:03d}" for i in range(10, 10 + n_compare)],
            "x1": x1,
            "x2": x2,
            "seg": seg,
            "profit": y,
        }
    )
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    return buf.getvalue().encode("utf-8")


def _seed_risq_portfolio_two_dates(n_common: int = 24, n_exited: int = 4, n_new: int = 5) -> tuple[str, str]:
    """Создать в БД два прогона оценки Risq на разные даты с >= 25 сделками для факторного анализа."""
    date_1 = date(2026, 11, 21)
    date_2 = date(2026, 12, 21)
    rng = np.random.default_rng(808)

    with SessionLocal() as db:
        portfolio = Portfolio(name="Risq портфель для ML-факторов", portfolio_type="mixed")
        db.add(portfolio)
        db.flush()

        version_1 = PortfolioVersion(
            portfolio_id=portfolio.id,
            version_no=1,
            valuation_date=date_1,
            config_hash="ml_v1",
            seed=10,
            generator_version="test/1.0",
            config={},
        )
        version_2 = PortfolioVersion(
            portfolio_id=portfolio.id,
            version_no=2,
            valuation_date=date_2,
            config_hash="ml_v2",
            seed=11,
            generator_version="test/1.0",
            config={},
        )
        db.add_all([version_1, version_2])
        db.flush()

        snap_1 = MarketDataSnapshot(
            source="educational_reference",
            trade_date=date_1,
            curve_type="zero_rate",
            scenario="base",
            convention=CONTINUOUS_ZERO_ACT365,
            rate_unit_source="decimal",
            data_hash="ml_snap1",
            raw_response={},
            points=[
                CurvePoint(bucket_code="1y", tenor_years=Decimal("1"), rate_decimal=Decimal("0.11")),
                CurvePoint(bucket_code="3y", tenor_years=Decimal("3"), rate_decimal=Decimal("0.12")),
                CurvePoint(bucket_code="5y", tenor_years=Decimal("5"), rate_decimal=Decimal("0.13")),
                CurvePoint(bucket_code="10y", tenor_years=Decimal("10"), rate_decimal=Decimal("0.14")),
            ],
        )
        snap_2 = MarketDataSnapshot(
            source="educational_reference",
            trade_date=date_2,
            curve_type="zero_rate",
            scenario="base",
            convention=CONTINUOUS_ZERO_ACT365,
            rate_unit_source="decimal",
            data_hash="ml_snap2",
            raw_response={},
            points=[
                CurvePoint(bucket_code="1y", tenor_years=Decimal("1"), rate_decimal=Decimal("0.15")),
                CurvePoint(bucket_code="3y", tenor_years=Decimal("3"), rate_decimal=Decimal("0.155")),
                CurvePoint(bucket_code="5y", tenor_years=Decimal("5"), rate_decimal=Decimal("0.16")),
                CurvePoint(bucket_code="10y", tenor_years=Decimal("10"), rate_decimal=Decimal("0.165")),
            ],
        )
        db.add_all([snap_1, snap_2])
        db.flush()

        run_1 = CalculationRun(
            run_type="valuation",
            portfolio_version_id=version_1.id,
            valuation_date=date_1,
            status="succeeded",
            stage="completed",
            market_snapshot_id=snap_1.id,
            method_version=CONTINUOUS_ZERO_ACT365,
            args_hash="ml_run_1",
            inputs={"discount_scenario": "base", "boundary_policy": "flat"},
        )
        run_2 = CalculationRun(
            run_type="valuation",
            portfolio_version_id=version_2.id,
            valuation_date=date_2,
            status="succeeded",
            stage="completed",
            market_snapshot_id=snap_2.id,
            method_version=CONTINUOUS_ZERO_ACT365,
            args_hash="ml_run_2",
            inputs={"discount_scenario": "base", "boundary_policy": "flat"},
        )
        db.add_all([run_1, run_2])
        db.flush()

        def _make_deal(
            version_id: str,
            deal_code: str,
            val_date: date,
            principal: float,
            rate: float,
            term_days: int,
            product: str,
        ) -> Deal:
            is_credit = principal > 0
            return Deal(
                portfolio_version_id=version_id,
                business_deal_id=deal_code,
                kind="credit" if is_credit else "deposit",
                discriminator="ANN" if is_credit else "SIMPLE",
                rate_type="FIXED",
                principal=Decimal(f"{principal:.2f}"),
                interest_rate=Decimal(f"{rate:.4f}"),
                deal_date=val_date - timedelta(days=180),
                maturity_date=val_date + timedelta(days=term_days),
                raw_fields={"product": product, "accrued_interest": "0"},
            )

        deals_1: list[Deal] = []
        deals_2: list[Deal] = []

        # Общие сделки на обе даты.
        for idx in range(n_common):
            is_credit = idx % 4 != 0
            sign = 1.0 if is_credit else -1.0
            principal = sign * float(rng.uniform(300_000, 3_000_000))
            rate = float(rng.uniform(0.10, 0.21))
            term_days = int(rng.integers(365, 365 * 5))
            product = "CORP_LOAN" if is_credit else "CORP_DEPOSIT"
            code = f"COMMON-{idx:03d}"
            deals_1.append(_make_deal(version_1.id, code, date_1, principal, rate, term_days, product))
            deals_2.append(
                _make_deal(version_2.id, code, date_2, principal * 0.98, rate, max(180, term_days - 30), product)
            )

        # Выбывшие сделки (только в дате 1).
        for idx in range(n_exited):
            principal = float(rng.uniform(500_000, 1_500_000))
            deals_1.append(
                _make_deal(version_1.id, f"EXIT-{idx:03d}", date_1, principal, 0.14, 540, "SME_CREDIT")
            )

        # Новые сделки (только в дате 2).
        for idx in range(n_new):
            principal = float(rng.uniform(600_000, 2_000_000))
            deals_2.append(
                _make_deal(version_2.id, f"NEW-{idx:03d}", date_2, principal, 0.18, 900, "RETAIL_LOAN")
            )

        db.add_all(deals_1 + deals_2)
        db.flush()

        for run_obj, deals_list, val_date in ((run_1, deals_1, date_1), (run_2, deals_2, date_2)):
            for deal in deals_list:
                years = Decimal((deal.maturity_date - val_date).days) / Decimal("365")
                interest_amt = (deal.principal * deal.interest_rate * years).quantize(Decimal("0.01"))
                mid_date = val_date + timedelta(days=max(60, (deal.maturity_date - val_date).days // 2))
                db.add_all(
                    [
                        CashflowEvent(
                            run_id=run_obj.id,
                            deal_id=deal.id,
                            business_deal_id=deal.business_deal_id,
                            event_order=1,
                            payment_date=mid_date,
                            payment_type="interest",
                            stream="interest",
                            amount=interest_amt,
                            raw_fields={},
                        ),
                        CashflowEvent(
                            run_id=run_obj.id,
                            deal_id=deal.id,
                            business_deal_id=deal.business_deal_id,
                            event_order=2,
                            payment_date=deal.maturity_date,
                            payment_type="principal",
                            stream="principal",
                            amount=deal.principal,
                            raw_fields={},
                        ),
                    ]
                )

        db.commit()
        return run_1.id, run_2.id


def test_factor_analysis_api_full_csv_workflow_and_capabilities(client: TestClient) -> None:
    caps_resp = client.get("/api/capabilities")
    assert caps_resp.status_code == 200
    caps = {item["code"]: item for item in caps_resp.json()["capabilities"]}
    assert "nonlinear_factor_analysis" in caps
    assert caps["nonlinear_factor_analysis"]["status"] == "Работает"

    upload = client.post(
        "/api/factor-datasets/upload",
        data={
            "name": "Синтетический CSV для ML",
            "period_column": "period",
            "target_column": "profit",
            "entity_id_column": "deal_code",
        },
        files={"file": ("synth.csv", _build_synthetic_csv_bytes(), "text/csv")},
    )
    assert upload.status_code == 201, upload.text
    dataset_id = upload.json()["id"]

    run_resp = client.post(
        "/api/factor-analysis/run",
        json={
            "dataset_id": dataset_id,
            "base_period": "2025-Q1",
            "compare_period": "2025-Q2",
            "aggregation": "sum",
            "n_bootstrap": 4,
            "save_models": True,
        },
    )
    assert run_resp.status_code == 201, run_resp.text
    run_body = run_resp.json()
    # Строгий JSON без NaN/Inf.
    json.dumps(run_body, allow_nan=False)

    run_id = run_body["id"]
    assert run_body["dataset_id"] == dataset_id
    assert run_body["status"] == "succeeded"
    assert run_body["result"]["reliability"]["status"] in {"reliable", "caution"}
    assert run_body["artifact_dir"] is not None

    # Проверяем сохранённые артефакты на диске.
    artifact_root = get_settings().artifacts_dir.resolve() / Path(run_body["artifact_dir"])
    assert (artifact_root / "model.joblib").is_file()
    assert (artifact_root / "baseline_model.joblib").is_file()
    assert (artifact_root / "hyperparameters.json").is_file()
    assert (artifact_root / "predictions_train.csv").is_file()
    assert (artifact_root / "predictions_test.csv").is_file()

    # Список запусков (с фильтром и без).
    list_all = client.get("/api/factor-analysis/runs")
    assert list_all.status_code == 200
    assert any(item["id"] == run_id for item in list_all.json())

    list_filtered = client.get("/api/factor-analysis/runs", params={"dataset_id": dataset_id})
    assert list_filtered.status_code == 200
    assert len(list_filtered.json()) == 1
    assert list_filtered.json()[0]["id"] == run_id

    # Детальный запрос запуска.
    detail = client.get(f"/api/factor-analysis/runs/{run_id}")
    assert detail.status_code == 200
    detail_body = detail.json()
    assert detail_body["id"] == run_id
    assert detail_body["result"]["summary"]["actual_delta"] == run_body["result"]["summary"]["actual_delta"]


def test_factor_analysis_api_risq_runs_integration_entity_bridge(client: TestClient) -> None:
    run_1_id, run_2_id = _seed_risq_portfolio_two_dates()

    dataset_resp = client.post(
        "/api/factor-datasets/from-runs",
        json={"run_ids": [run_1_id, run_2_id], "target_metric": "npv", "name": "Risq 2 даты"},
    )
    assert dataset_resp.status_code == 201, dataset_resp.text
    dataset = dataset_resp.json()
    assert len(dataset["periods"]) == 2
    base_period, compare_period = dataset["periods"]

    run_resp = client.post(
        "/api/factor-analysis/run",
        json={
            "dataset_id": dataset["id"],
            "base_period": base_period,
            "compare_period": compare_period,
            "aggregation": "sum",
            "n_bootstrap": 4,
            "save_models": False,
        },
    )
    assert run_resp.status_code == 201, run_resp.text
    body = run_resp.json()
    json.dumps(body, allow_nan=False)

    result = body["result"]
    assert result["entity_bridge"] is not None
    bridge = result["entity_bridge"]
    assert bridge["existing_count"] == 24
    assert bridge["exited_count"] == 4
    assert bridge["new_count"] == 5
    assert len(bridge["top_movers"]) > 0

    # При save_models=False предсказания и гиперпараметры всё равно сохранены, а .joblib нет.
    artifact_root = get_settings().artifacts_dir.resolve() / Path(body["artifact_dir"])
    assert (artifact_root / "hyperparameters.json").is_file()
    assert (artifact_root / "predictions_train.csv").is_file()
    assert (artifact_root / "predictions_test.csv").is_file()
    assert not (artifact_root / "model.joblib").exists()


def test_factor_analysis_api_error_cases(client: TestClient) -> None:
    # Несуществующий датасет -> 404.
    missing_ds = client.post(
        "/api/factor-analysis/run",
        json={
            "dataset_id": "00000000-0000-0000-0000-000000000000",
            "base_period": "P1",
            "compare_period": "P2",
        },
    )
    assert missing_ds.status_code == 404

    # Несуществующий запуск -> 404.
    missing_run = client.get("/api/factor-analysis/runs/00000000-0000-0000-0000-000000000000")
    assert missing_run.status_code == 404

    # Загрузим датасет и проверим невалидные периоды -> 422.
    upload = client.post(
        "/api/factor-datasets/upload",
        data={
            "name": "Датасет для проверки ошибок",
            "period_column": "period",
            "target_column": "profit",
        },
        files={"file": ("synth.csv", _build_synthetic_csv_bytes(), "text/csv")},
    )
    assert upload.status_code == 201
    dataset_id = upload.json()["id"]

    bad_period = client.post(
        "/api/factor-analysis/run",
        json={
            "dataset_id": dataset_id,
            "base_period": "2025-Q1",
            "compare_period": "NON_EXISTENT",
        },
    )
    assert bad_period.status_code == 422

    same_period = client.post(
        "/api/factor-analysis/run",
        json={
            "dataset_id": dataset_id,
            "base_period": "2025-Q1",
            "compare_period": "2025-Q1",
        },
    )
    assert same_period.status_code == 422

    # Невалидный список feature_columns -> 422.
    bad_features = client.post(
        "/api/factor-analysis/run",
        json={
            "dataset_id": dataset_id,
            "base_period": "2025-Q1",
            "compare_period": "2025-Q2",
            "feature_columns": ["non_existent_feature"],
        },
    )
    assert bad_features.status_code == 422


def test_factor_analysis_api_insufficient_data_has_no_artifact_dir_and_failed_run_persisted(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1) Малый датасет (12 строк) -> insufficient_data и artifact_dir is None.
    df_tiny = pd.DataFrame(
        {
            "period": ["P1"] * 6 + ["P2"] * 6,
            "x": np.linspace(1.0, 12.0, 12),
            "target": np.linspace(10.0, 120.0, 12),
        }
    )
    buf = io.StringIO()
    df_tiny.to_csv(buf, index=False)
    upload_tiny = client.post(
        "/api/factor-datasets/upload",
        data={"name": "Малый CSV", "period_column": "period", "target_column": "target"},
        files={"file": ("tiny.csv", buf.getvalue().encode("utf-8"), "text/csv")},
    )
    assert upload_tiny.status_code == 201
    tiny_id = upload_tiny.json()["id"]

    tiny_run = client.post(
        "/api/factor-analysis/run",
        json={"dataset_id": tiny_id, "base_period": "P1", "compare_period": "P2"},
    )
    assert tiny_run.status_code == 201, tiny_run.text
    tiny_body = tiny_run.json()
    assert tiny_body["result"]["reliability"]["status"] == "insufficient_data"
    assert tiny_body["artifact_dir"] is None
    assert tiny_body["artifacts"] == {}

    # 2) Неожиданное исключение движка -> запись в БД сохраняется со статусом "failed" и error_message.
    def _boom(*args: object, **kwargs: object) -> dict:
        raise RuntimeError("Искусственный сбой движка")

    monkeypatch.setattr("app.factor_analysis.service.run_factor_analysis", _boom)

    with pytest.raises(RuntimeError, match="Искусственный сбой движка"):
        client.post(
            "/api/factor-analysis/run",
            json={"dataset_id": tiny_id, "base_period": "P1", "compare_period": "P2"},
        )

    with SessionLocal() as db:
        failed_runs = (
            db.query(FactorAnalysisRun)
            .filter(FactorAnalysisRun.dataset_id == tiny_id, FactorAnalysisRun.status == "failed")
            .all()
        )
        assert len(failed_runs) == 1
        assert failed_runs[0].error_message == "Искусственный сбой движка"
        assert failed_runs[0].artifact_dir is None
        assert failed_runs[0].completed_at is not None

