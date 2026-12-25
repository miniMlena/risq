from __future__ import annotations

import json
import math
from datetime import date
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect

from app.core.config import get_settings
from app.core.errors import DomainError
from app.db import SessionLocal
from app.domain.valuation import CONTINUOUS_ZERO_ACT365, EFFECTIVE_ACT365, DiscountPoint, value_events
from app.factor_analysis.datasets import _resolve_dataset_path
from app.market_data import QUANTUM_TERM_CURVE
from app.models import (
    CalculationRun,
    CashflowEvent,
    CurvePoint,
    Deal,
    MarketDataSnapshot,
    Portfolio,
    PortfolioVersion,
)


def _seed_two_valuation_runs() -> tuple[str, str, dict[tuple[str, str], Decimal]]:
    """Создать в БД два прогона оценки на разные даты с потоками и кривыми."""
    date_1 = date(2026, 11, 21)
    date_2 = date(2026, 12, 21)

    with SessionLocal() as db:
        portfolio = Portfolio(name="Тестовый портфель факторного анализа", portfolio_type="mixed")
        db.add(portfolio)
        db.flush()

        version_1 = PortfolioVersion(
            portfolio_id=portfolio.id,
            version_no=1,
            valuation_date=date_1,
            config_hash="hash_v1",
            seed=1,
            generator_version="test/1.0",
            config={},
        )
        version_2 = PortfolioVersion(
            portfolio_id=portfolio.id,
            version_no=2,
            valuation_date=date_2,
            config_hash="hash_v2",
            seed=2,
            generator_version="test/1.0",
            config={},
        )
        db.add_all([version_1, version_2])
        db.flush()

        # Дата 1: CR-001 (выбывает), CR-002 (остаётся), DP-001 (остаётся).
        # Дата 2: CR-002 (остаётся), DP-001 (остаётся), CR-003 (новая).
        deals_v1 = [
            Deal(
                portfolio_version_id=version_1.id,
                business_deal_id="CR-001",
                kind="credit",
                discriminator="ANN",
                rate_type="FIXED",
                principal=Decimal("1000000"),
                interest_rate=Decimal("0.15"),
                deal_date=date(2026, 5, 21),
                maturity_date=date(2027, 11, 21),
                raw_fields={
                    "product": "CORP_LOAN",
                    "accrued_interest": "1200.50",
                    "cap_limit_interest_rate": "",
                    "floor_limit_interest_rate": "",
                    "sub_rate_type_cd": "",
                },
            ),
            Deal(
                portfolio_version_id=version_1.id,
                business_deal_id="CR-002",
                kind="credit",
                discriminator="RGM",
                rate_type="FLOAT",
                principal=Decimal("2000000"),
                interest_rate=Decimal("0.03"),
                deal_date=date(2026, 1, 21),
                maturity_date=date(2029, 11, 21),
                raw_fields={
                    "product": "SME_CREDIT",
                    "accrued_interest": "0",
                    "cap_limit_interest_rate": "0.24",
                    "floor_limit_interest_rate": "0.10",
                    "sub_rate_type_cd": "FIXED",
                },
            ),
            Deal(
                portfolio_version_id=version_1.id,
                business_deal_id="DP-001",
                kind="deposit",
                discriminator="SIMPLE",
                rate_type="FIXED",
                principal=Decimal("-500000"),
                interest_rate=Decimal("0.11"),
                deal_date=date(2026, 6, 21),
                maturity_date=date(2028, 11, 21),
                raw_fields={
                    "product": "VIP_DEPOSIT",
                    "accrued_interest": "500",
                    "cap_limit_interest_rate": "",
                    "floor_limit_interest_rate": "",
                    "sub_rate_type_cd": "",
                },
            ),
        ]
        deals_v2 = [
            Deal(
                portfolio_version_id=version_2.id,
                business_deal_id="CR-002",
                kind="credit",
                discriminator="RGM",
                rate_type="FLOAT",
                principal=Decimal("1950000"),
                interest_rate=Decimal("0.03"),
                deal_date=date(2026, 1, 21),
                maturity_date=date(2029, 11, 21),
                raw_fields={
                    "product": "SME_CREDIT",
                    "accrued_interest": "300",
                    "cap_limit_interest_rate": "0.24",
                    "floor_limit_interest_rate": "0.10",
                    "sub_rate_type_cd": "FIXED",
                },
            ),
            Deal(
                portfolio_version_id=version_2.id,
                business_deal_id="DP-001",
                kind="deposit",
                discriminator="SIMPLE",
                rate_type="FIXED",
                principal=Decimal("-500000"),
                interest_rate=Decimal("0.11"),
                deal_date=date(2026, 6, 21),
                maturity_date=date(2028, 11, 21),
                raw_fields={
                    "product": "VIP_DEPOSIT",
                    "accrued_interest": "750",
                    "cap_limit_interest_rate": "",
                    "floor_limit_interest_rate": "",
                    "sub_rate_type_cd": "",
                },
            ),
            Deal(
                portfolio_version_id=version_2.id,
                business_deal_id="CR-003",
                kind="credit",
                discriminator="ANN",
                rate_type="FIXED",
                principal=Decimal("1500000"),
                interest_rate=Decimal("0.17"),
                deal_date=date(2026, 12, 21),
                maturity_date=date(2031, 12, 21),
                raw_fields={
                    "product": "RETAIL_MORTGAGE",
                    "accrued_interest": "0",
                    "cap_limit_interest_rate": "",
                    "floor_limit_interest_rate": "",
                    "sub_rate_type_cd": "",
                },
            ),
        ]
        db.add_all(deals_v1 + deals_v2)
        db.flush()

        snap_1 = MarketDataSnapshot(
            source="educational_reference",
            trade_date=date_1,
            curve_type="zero_rate",
            scenario="base",
            convention=CONTINUOUS_ZERO_ACT365,
            rate_unit_source="decimal",
            data_hash="snap1",
            raw_response={},
            points=[
                CurvePoint(bucket_code="1y", tenor_years=Decimal("1"), rate_decimal=Decimal("0.12")),
                CurvePoint(bucket_code="3y", tenor_years=Decimal("3"), rate_decimal=Decimal("0.13")),
                CurvePoint(bucket_code="5y", tenor_years=Decimal("5"), rate_decimal=Decimal("0.14")),
                CurvePoint(bucket_code="10y", tenor_years=Decimal("10"), rate_decimal=Decimal("0.15")),
            ],
        )
        snap_2 = MarketDataSnapshot(
            source="educational_reference",
            trade_date=date_2,
            curve_type="zero_rate",
            scenario="base",
            convention=CONTINUOUS_ZERO_ACT365,
            rate_unit_source="decimal",
            data_hash="snap2",
            raw_response={},
            points=[
                CurvePoint(bucket_code="1y", tenor_years=Decimal("1"), rate_decimal=Decimal("0.14")),
                CurvePoint(bucket_code="3y", tenor_years=Decimal("3"), rate_decimal=Decimal("0.145")),
                CurvePoint(bucket_code="5y", tenor_years=Decimal("5"), rate_decimal=Decimal("0.15")),
                CurvePoint(bucket_code="10y", tenor_years=Decimal("10"), rate_decimal=Decimal("0.16")),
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
            args_hash="args_run_1",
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
            args_hash="args_run_2",
            inputs={"discount_scenario": "base", "boundary_policy": "flat"},
        )
        db.add_all([run_1, run_2])
        db.flush()

        events_spec_1 = [
            (deals_v1[0], 1, date(2027, 5, 21), "interest", Decimal("75000")),
            (deals_v1[0], 2, date(2027, 11, 21), "principal", Decimal("1075000")),
            (deals_v1[1], 1, date(2027, 11, 21), "interest", Decimal("300000")),
            (deals_v1[1], 2, date(2029, 11, 21), "principal", Decimal("2300000")),
            (deals_v1[2], 1, date(2028, 11, 21), "principal", Decimal("-610000")),
        ]
        events_spec_2 = [
            (deals_v2[0], 1, date(2027, 12, 21), "interest", Decimal("292500")),
            (deals_v2[0], 2, date(2029, 11, 21), "principal", Decimal("2242500")),
            (deals_v2[1], 1, date(2028, 11, 21), "principal", Decimal("-610000")),
            (deals_v2[2], 1, date(2028, 12, 21), "interest", Decimal("255000")),
            (deals_v2[2], 2, date(2031, 12, 21), "principal", Decimal("1755000")),
        ]

        for run_obj, specs in ((run_1, events_spec_1), (run_2, events_spec_2)):
            for deal, order, pay_date, stream, amount in specs:
                db.add(
                    CashflowEvent(
                        run_id=run_obj.id,
                        deal_id=deal.id,
                        business_deal_id=deal.business_deal_id,
                        event_order=order,
                        payment_date=pay_date,
                        payment_type=stream.upper(),
                        stream=stream,
                        amount=amount,
                        raw_fields={
                            "deal_id": deal.business_deal_id,
                            "payment_dttm": pay_date.isoformat(),
                            "amount": str(amount),
                        },
                    )
                )

        # Рассчитаем эталонные NPV по сделкам через value_events.
        expected_npv: dict[tuple[str, str], Decimal] = {}
        for val_date, snap, deals_list, specs in (
            (date_1, snap_1, deals_v1, events_spec_1),
            (date_2, snap_2, deals_v2, events_spec_2),
        ):
            pts = [DiscountPoint(p.tenor_years, p.rate_decimal) for p in snap.points]
            ev_dicts = [
                {"deal_id": deal.business_deal_id, "payment_date": pay_date, "amount": amount}
                for deal, _, pay_date, _, amount in specs
            ]
            valued, _ = value_events(ev_dicts, val_date, pts, method=CONTINUOUS_ZERO_ACT365, boundary_policy="flat")
            pv_map: dict[str, Decimal] = {}
            for item in valued:
                pv_map[item.deal_id] = pv_map.get(item.deal_id, Decimal(0)) + item.present_value
            for deal in deals_list:
                expected_npv[(val_date.isoformat(), deal.business_deal_id)] = (
                    pv_map.get(deal.business_deal_id, Decimal(0)) - deal.principal
                )

        run_1_id = run_1.id
        run_2_id = run_2.id
        db.commit()

    return run_1_id, run_2_id, expected_npv


def test_capabilities_exposes_data_profiler(client: TestClient) -> None:
    response = client.get("/api/capabilities")
    assert response.status_code == 200
    caps = {item["code"]: item for item in response.json()["capabilities"]}
    assert "data_profiler" in caps
    assert caps["data_profiler"]["status"] == "Работает"


def test_csv_upload_comma_and_semicolon_and_profile_endpoints(client: TestClient) -> None:
    comma_csv = (
        "\ufeffperiod,deal_id,npv,rate,segment\n"
        "2026-01-01,D1,100.5,0.12,CORP\n"
        "2026-01-01,D2,200.0,0.14,RETAIL\n"
        "2026-02-01,D1,110.0,0.13,CORP\n"
        "2026-02-01,D3,250.5,0.15,RETAIL\n"
    ).encode("utf-8")

    meta = {"rate": {"label": "Ставка", "description": "Годовая ставка сделки", "unit": "доли"}}
    response = client.post(
        "/api/factor-datasets/upload",
        files={"file": ("sample.csv", comma_csv, "text/csv")},
        data={
            "name": "Тестовый CSV запятая",
            "period_column": "period",
            "target_column": "npv",
            "entity_id_column": "deal_id",
            "feature_columns": json.dumps(["rate", "segment"]),
            "column_metadata": json.dumps(meta, ensure_ascii=False),
        },
    )
    assert response.status_code == 201, response.json()
    created = response.json()
    dataset_id = created["id"]
    assert created["source_type"] == "uploaded_csv"
    assert created["row_count"] == 4
    assert created["periods"] == ["2026-01-01", "2026-02-01"]
    assert created["feature_columns"] == ["rate", "segment"]
    assert created["column_metadata"]["rate"]["label"] == "Ставка"
    assert created["profile"]["temporal_structure"]["entity_turnover"] == [
        {
            "from_period": "2026-01-01",
            "to_period": "2026-02-01",
            "common_count": 1,
            "new_count": 1,
            "exited_count": 1,
        }
    ]

    # Проверяем, что нормализованный CSV сохранён в artifacts_dir/factor_datasets.
    saved_path = get_settings().artifacts_dir / created["storage_path"]
    assert saved_path.is_file()

    # Загрузка CSV с разделителем точка с запятой.
    semicolon_csv = (
        "period;target;x1;x2\n"
        "2026-Q1;10.0;1.0;A\n"
        "2026-Q2;15.0;2.0;B\n"
    ).encode("utf-8")
    semi_resp = client.post(
        "/api/factor-datasets/upload",
        files={"file": ("semi.csv", semicolon_csv, "text/csv")},
        data={
            "name": "Тестовый CSV точка с запятой",
            "period_column": "period",
            "target_column": "target",
        },
    )
    assert semi_resp.status_code == 201, semi_resp.json()
    assert semi_resp.json()["feature_columns"] == ["x1", "x2"]
    assert semi_resp.json()["periods"] == ["2026-Q1", "2026-Q2"]

    # Список датасетов.
    listed = client.get("/api/factor-datasets")
    assert listed.status_code == 200
    assert len(listed.json()) == 2

    # Получение одного датасета.
    detail = client.get(f"/api/factor-datasets/{dataset_id}")
    assert detail.status_code == 200
    assert detail.json()["id"] == dataset_id
    assert detail.json()["profile"]["overview"]["row_count"] == 4

    # Перерасчёт профиля.
    reprofiled = client.post(f"/api/factor-datasets/{dataset_id}/profile")
    assert reprofiled.status_code == 200
    assert reprofiled.json()["dataset_id"] == dataset_id
    assert reprofiled.json()["profile"]["overview"]["row_count"] == 4

    # Несуществующий датасет -> 404.
    assert client.get("/api/factor-datasets/non-existent").status_code == 404
    assert client.post("/api/factor-datasets/non-existent/profile").status_code == 404


def test_csv_upload_validation_errors_return_422(client: TestClient) -> None:
    bad_target = b"period,target,x\n2026-01,abc,1\n2026-02,2.0,2\n"
    resp = client.post(
        "/api/factor-datasets/upload",
        files={"file": ("bad.csv", bad_target, "text/csv")},
        data={"name": "Bad target", "period_column": "period", "target_column": "target"},
    )
    assert resp.status_code == 422

    nan_target = b"period,target,x\n2026-01,NaN,1\n2026-02,2.0,2\n"
    resp_nan = client.post(
        "/api/factor-datasets/upload",
        files={"file": ("nan.csv", nan_target, "text/csv")},
        data={"name": "NaN target", "period_column": "period", "target_column": "target"},
    )
    assert resp_nan.status_code == 422

    missing_col = b"period,target,x\n2026-01,1.0,1\n"
    resp2 = client.post(
        "/api/factor-datasets/upload",
        files={"file": ("missing.csv", missing_col, "text/csv")},
        data={"name": "Missing col", "period_column": "no_such_col", "target_column": "target"},
    )
    assert resp2.status_code == 422

    resp3 = client.post(
        "/api/factor-datasets/upload",
        files={"file": ("empty.csv", b"", "text/csv")},
        data={"name": "Empty", "period_column": "period", "target_column": "target"},
    )
    assert resp3.status_code == 422

    resp4 = client.post(
        "/api/factor-datasets/upload",
        files={"file": ("bad_json.csv", missing_col, "text/csv")},
        data={
            "name": "Bad json",
            "period_column": "period",
            "target_column": "target",
            "feature_columns": "{not_a_list}",
        },
    )
    assert resp4.status_code == 422

    dup_cols = b"period,target,x,x\n2026-01,1.0,1,2\n2026-02,2.0,3,4\n"
    resp_dup = client.post(
        "/api/factor-datasets/upload",
        files={"file": ("dup.csv", dup_cols, "text/csv")},
        data={"name": "Dup cols", "period_column": "period", "target_column": "target"},
    )
    assert resp_dup.status_code == 422
    assert resp_dup.json()["code"] == "DUPLICATE_COLUMNS"

    empty_header = b"period,target,\n2026-01,1.0,1\n"
    resp_empty_hdr = client.post(
        "/api/factor-datasets/upload",
        files={"file": ("empty_hdr.csv", empty_header, "text/csv")},
        data={"name": "Empty hdr", "period_column": "period", "target_column": "target"},
    )
    assert resp_empty_hdr.status_code == 422

    non_utf8 = b"period,target,x\n2026-01,1.0,\xff\xfe\n"
    resp_utf8 = client.post(
        "/api/factor-datasets/upload",
        files={"file": ("latin.csv", non_utf8, "text/csv")},
        data={"name": "Bad UTF8", "period_column": "period", "target_column": "target"},
    )
    assert resp_utf8.status_code == 422
    assert resp_utf8.json()["code"] == "BAD_CSV"

    oversized = b"a" * (50 * 1024 * 1024 + 1)
    resp_large = client.post(
        "/api/factor-datasets/upload",
        files={"file": ("huge.csv", oversized, "text/csv")},
        data={"name": "Huge", "period_column": "period", "target_column": "target"},
    )
    assert resp_large.status_code == 413
    assert resp_large.json()["code"] == "FILE_TOO_LARGE"


def test_csv_upload_strips_headers_periods_and_entity_ids_before_saving(client: TestClient) -> None:
    padded_csv = (
        " period , entity_id , target , x \n"
        " 001 ,  0007 , 10.5 , 1.0 \n"
        " 002 ,  0007 , 20.5 , 2.0 \n"
    ).encode("utf-8")
    resp = client.post(
        "/api/factor-datasets/upload",
        files={"file": ("padded.csv", padded_csv, "text/csv")},
        data={
            "name": "Padded CSV",
            "period_column": "period",
            "target_column": "target",
            "entity_id_column": "entity_id",
        },
    )
    assert resp.status_code == 201, resp.json()
    body = resp.json()
    assert body["periods"] == ["001", "002"]
    assert body["feature_columns"] == ["x"]

    saved_path = get_settings().artifacts_dir / body["storage_path"]
    df_saved = pd.read_csv(saved_path, dtype={"period": str, "entity_id": str})
    assert list(df_saved.columns) == ["period", "entity_id", "target", "x"]
    assert df_saved["period"].tolist() == ["001", "002"]
    assert df_saved["entity_id"].tolist() == ["0007", "0007"]


def test_resolve_dataset_path_blocks_traversal_and_external_absolute_paths() -> None:
    with pytest.raises(DomainError) as exc_traversal:
        _resolve_dataset_path("../../etc/passwd")
    assert exc_traversal.value.code == "INVALID_DATASET_PATH"
    assert exc_traversal.value.status_code == 400

    with pytest.raises(DomainError) as exc_abs:
        _resolve_dataset_path("/etc/passwd")
    assert exc_abs.value.code == "INVALID_DATASET_PATH"
    assert exc_abs.value.status_code == 400

    valid_rel = _resolve_dataset_path("factor_datasets/sample.csv")
    assert get_settings().artifacts_dir.resolve() in valid_rel.parents


def test_create_dataset_from_risq_runs_npv_curve_features_turnover_and_no_leakage(client: TestClient) -> None:
    run_1_id, run_2_id, expected_npv = _seed_two_valuation_runs()

    response = client.post(
        "/api/factor-datasets/from-runs",
        json={
            "run_ids": [run_1_id, run_2_id],
            "target_metric": "npv",
            "name": "Портфель Risq на две даты",
        },
    )
    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["source_type"] == "risq_runs"
    assert body["period_column"] == "period_date"
    assert body["target_column"] == "npv"
    assert body["entity_id_column"] == "deal_id"
    assert body["row_count"] == 6
    assert body["periods"] == ["2026-11-21", "2026-12-21"]
    assert body["source_run_ids"] == [run_1_id, run_2_id]

    features = set(body["feature_columns"])
    # Строгий запрет утечки целевых величин в признаки.
    for forbidden in ("pv", "npv", "present_value", "discounted_cashflow", "balance"):
        assert forbidden not in features

    expected_features = {
        "current_principal_amt",
        "interest_rate",
        "discriminator",
        "rate_type_cd",
        "product",
        "is_credit",
        "remaining_term_years",
        "deal_age_years",
        "cap_limit_interest_rate",
        "floor_limit_interest_rate",
        "has_cap",
        "has_floor",
        "has_subsidy",
        "accrued_interest",
        "payment_event_count",
        "weighted_avg_life_years",
        "curve_rate_1y",
        "curve_rate_3y",
        "curve_rate_5y",
        "curve_rate_10y",
        "curve_slope_10y_1y",
        "curve_curvature",
        "curve_mean_rate",
    }
    assert expected_features.issubset(features)

    # Проверяем русские метаданные для всех колонок.
    metadata = body["column_metadata"]
    for col in ("period_date", "deal_id", "npv", *expected_features):
        assert col in metadata
        assert metadata[col]["label"]
        assert metadata[col]["description"]

    # Проверяем entity turnover между двумя датами.
    turnover = body["profile"]["temporal_structure"]["entity_turnover"]
    assert turnover == [
        {
            "from_period": "2026-11-21",
            "to_period": "2026-12-21",
            "common_count": 2,
            "new_count": 1,
            "exited_count": 1,
        }
    ]

    # Читаем сохранённый CSV и сверяем значения NPV и признаков кривой.
    csv_path = get_settings().artifacts_dir / body["storage_path"]
    df = pd.read_csv(csv_path)
    assert len(df) == 6
    for _, row in df.iterrows():
        key = (str(row["period_date"]), str(row["deal_id"]))
        assert math.isclose(float(row["npv"]), float(expected_npv[key]), rel_tol=1e-6, abs_tol=1e-4)

    row_d1 = df[df["period_date"] == "2026-11-21"].iloc[0]
    assert math.isclose(float(row_d1["curve_rate_1y"]), 0.12, rel_tol=1e-6)
    assert math.isclose(float(row_d1["curve_rate_3y"]), 0.13, rel_tol=1e-6)
    assert math.isclose(float(row_d1["curve_rate_5y"]), 0.14, rel_tol=1e-6)
    assert math.isclose(float(row_d1["curve_rate_10y"]), 0.15, rel_tol=1e-6)
    assert math.isclose(float(row_d1["curve_slope_10y_1y"]), 0.03, rel_tol=1e-6)
    assert math.isclose(float(row_d1["curve_curvature"]), 2.0 * 0.14 - 0.12 - 0.15, rel_tol=1e-6)

    # При target_metric == "balance" поле current_principal_amt не должно попадать в признаки.
    bal_resp = client.post(
        "/api/factor-datasets/from-runs",
        json={"run_ids": [run_1_id, run_2_id], "target_metric": "balance"},
    )
    assert bal_resp.status_code == 201, bal_resp.json()
    bal_features = set(bal_resp.json()["feature_columns"])
    assert "current_principal_amt" not in bal_features
    assert "pv" not in bal_features
    assert "npv" not in bal_features

    # При target_metric == "pv" current_principal_amt остаётся признаком, а pv/npv исключены.
    pv_resp = client.post(
        "/api/factor-datasets/from-runs",
        json={"run_ids": [run_1_id, run_2_id], "target_metric": "pv"},
    )
    assert pv_resp.status_code == 201, pv_resp.json()
    pv_features = set(pv_resp.json()["feature_columns"])
    assert "current_principal_amt" in pv_features
    assert "pv" not in pv_features
    assert "npv" not in pv_features


def test_create_dataset_from_risq_runs_disambiguates_same_valuation_date(client: TestClient) -> None:
    run_1_id, _, _ = _seed_two_valuation_runs()

    # Клонируем запуск на ту же valuation_date с другим id.
    with SessionLocal() as db:
        base_run = db.get(CalculationRun, run_1_id)
        assert base_run is not None
        same_date_run = CalculationRun(
            run_type="valuation",
            portfolio_version_id=base_run.portfolio_version_id,
            valuation_date=base_run.valuation_date,
            status="succeeded",
            stage="completed",
            market_snapshot_id=base_run.market_snapshot_id,
            method_version=base_run.method_version,
            args_hash="args_same_date_clone",
            inputs=base_run.inputs,
        )
        db.add(same_date_run)
        db.flush()
        base_events = db.query(CashflowEvent).filter(CashflowEvent.run_id == run_1_id).all()
        for ev in base_events:
            db.add(
                CashflowEvent(
                    run_id=same_date_run.id,
                    deal_id=ev.deal_id,
                    business_deal_id=ev.business_deal_id,
                    event_order=ev.event_order,
                    payment_date=ev.payment_date,
                    payment_type=ev.payment_type,
                    stream=ev.stream,
                    amount=ev.amount,
                    raw_fields=ev.raw_fields,
                )
            )
        same_date_run_id = same_date_run.id
        db.commit()

    resp = client.post(
        "/api/factor-datasets/from-runs",
        json={"run_ids": [run_1_id, same_date_run_id], "target_metric": "npv"},
    )
    assert resp.status_code == 201, resp.json()
    periods = resp.json()["periods"]
    assert len(periods) == 2
    assert any(run_1_id[:8] in p for p in periods)
    assert any(same_date_run_id[:8] in p for p in periods)


def test_create_dataset_from_risq_runs_fail_fast_missing_run_or_events(client: TestClient) -> None:
    not_found = client.post(
        "/api/factor-datasets/from-runs",
        json={"run_ids": ["non-existent-run"], "target_metric": "npv"},
    )
    assert not_found.status_code == 404

    with SessionLocal() as db:
        empty_run = CalculationRun(
            run_type="valuation",
            status="succeeded",
            stage="completed",
            args_hash="no_events_run",
        )
        db.add(empty_run)
        db.commit()
        empty_run_id = empty_run.id

    incomplete = client.post(
        "/api/factor-datasets/from-runs",
        json={"run_ids": [empty_run_id], "target_metric": "npv"},
    )
    assert incomplete.status_code == 422

    run_1_id, _, _ = _seed_two_valuation_runs()
    for bad_status in ("failed", "partial"):
        with SessionLocal() as db:
            run_obj = db.get(CalculationRun, run_1_id)
            assert run_obj is not None
            run_obj.status = bad_status
            db.commit()
        resp_bad = client.post(
            "/api/factor-datasets/from-runs",
            json={"run_ids": [run_1_id], "target_metric": "npv"},
        )
        assert resp_bad.status_code == 422
        assert resp_bad.json()["code"] == "RUN_NOT_SUCCEEDED"


def test_create_dataset_from_risq_runs_quantum_term_boundary_policy_and_event_count(client: TestClient) -> None:
    val_date = date(2026, 11, 21)
    with SessionLocal() as db:
        portfolio = Portfolio(name="Quantum портфель", portfolio_type="credit")
        db.add(portfolio)
        db.flush()
        version = PortfolioVersion(
            portfolio_id=portfolio.id,
            version_no=1,
            valuation_date=val_date,
            config_hash="hash_q",
            seed=7,
            generator_version="test/1.0",
            config={},
        )
        db.add(version)
        db.flush()
        deal = Deal(
            portfolio_version_id=version.id,
            business_deal_id="Q-001",
            kind="credit",
            discriminator="ANN",
            rate_type="FIXED",
            principal=Decimal("1000000"),
            interest_rate=Decimal("0.16"),
            deal_date=date(2026, 11, 21),
            maturity_date=date(2028, 11, 21),
            raw_fields={"product": "CORP_LOAN", "accrued_interest": "0"},
        )
        db.add(deal)
        db.flush()

        snapshot = MarketDataSnapshot(
            source="quantum_live",
            trade_date=val_date,
            curve_type=QUANTUM_TERM_CURVE,
            scenario="base",
            convention=EFFECTIVE_ACT365,
            rate_unit_source="decimal",
            data_hash="snap_q",
            raw_response={},
            points=[
                CurvePoint(bucket_code="1y", tenor_years=Decimal("1"), rate_decimal=Decimal("0.15")),
                CurvePoint(bucket_code="3y", tenor_years=Decimal("3"), rate_decimal=Decimal("0.16")),
            ],
        )
        db.add(snapshot)
        db.flush()

        run_flat = CalculationRun(
            run_type="valuation",
            portfolio_version_id=version.id,
            valuation_date=val_date,
            status="succeeded",
            stage="completed",
            market_snapshot_id=snapshot.id,
            method_version=None,
            args_hash="args_quantum_flat",
            inputs={"discount_scenario": "base", "boundary_policy": "flat"},
        )
        run_strict = CalculationRun(
            run_type="valuation",
            portfolio_version_id=version.id,
            valuation_date=val_date,
            status="succeeded",
            stage="completed",
            market_snapshot_id=snapshot.id,
            method_version=None,
            args_hash="args_quantum_strict",
            inputs={"discount_scenario": "base", "boundary_policy": "strict"},
        )
        db.add_all([run_flat, run_strict])
        db.flush()

        # Вставляем 1 прошлый платёж (amount=0), 1 нулевой будущий платёж, 2 реальных будущих платежа
        # (один на 0.5y вне диапазона кривой [1y, 3y], один на 2y внутри).
        specs = [
            (1, date(2026, 11, 21), "interest", Decimal("0")),
            (2, date(2027, 5, 21), "interest", Decimal("80000")),
            (3, date(2027, 8, 21), "interest", Decimal("0")),
            (4, date(2028, 11, 21), "principal", Decimal("1080000")),
        ]
        for target_run in (run_flat, run_strict):
            for order, pay_date, stream, amount in specs:
                db.add(
                    CashflowEvent(
                        run_id=target_run.id,
                        deal_id=deal.id,
                        business_deal_id=deal.business_deal_id,
                        event_order=order,
                        payment_date=pay_date,
                        payment_type=stream.upper(),
                        stream=stream,
                        amount=amount,
                        raw_fields={
                            "deal_id": deal.business_deal_id,
                            "payment_dttm": pay_date.isoformat(),
                            "amount": str(amount),
                        },
                    )
                )
        run_flat_id = run_flat.id
        run_strict_id = run_strict.id
        pts = [DiscountPoint(p.tenor_years, p.rate_decimal) for p in snapshot.points]
        valued, _ = value_events(
            [{"deal_id": "Q-001", "payment_date": p_date, "amount": amt} for _, p_date, _, amt in specs],
            val_date,
            pts,
            method=EFFECTIVE_ACT365,
            boundary_policy="flat",
        )
        expected_npv = sum((item.present_value for item in valued), Decimal(0)) - deal.principal
        db.commit()

    resp_flat = client.post(
        "/api/factor-datasets/from-runs",
        json={"run_ids": [run_flat_id], "target_metric": "npv"},
    )
    assert resp_flat.status_code == 201, resp_flat.json()
    csv_path = get_settings().artifacts_dir / resp_flat.json()["storage_path"]
    df = pd.read_csv(csv_path)
    assert math.isclose(float(df.iloc[0]["npv"]), float(expected_npv), rel_tol=1e-6, abs_tol=1e-4)
    # Учитываются только будущие ненулевые платежи (2 из 4).
    assert int(df.iloc[0]["payment_event_count"]) == 2

    # С boundary_policy="strict" платёж на 0.5y вне кривой [1y, 3y] должен отклоняться с 422.
    resp_strict = client.post(
        "/api/factor-datasets/from-runs",
        json={"run_ids": [run_strict_id], "target_metric": "npv"},
    )
    assert resp_strict.status_code == 422
    assert resp_strict.json()["code"] == "VALUATION_FAILED"


def test_alembic_migration_0003_factor_analysis_upgrade_and_downgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "alembic_test.sqlite3"
    db_url = f"sqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    try:
        backend_dir = Path(__file__).resolve().parents[1]
        cfg = Config(str(backend_dir / "alembic.ini"))
        cfg.set_main_option("script_location", str(backend_dir / "alembic"))
        cfg.set_main_option("sqlalchemy.url", db_url)

        command.upgrade(cfg, "head")
        eng = create_engine(db_url)
        tables = set(inspect(eng).get_table_names())
        assert {"analytical_datasets", "factor_analysis_runs", "llm_explanations"}.issubset(tables)

        command.downgrade(cfg, "0002_market_integration")
        tables_after_down = set(inspect(eng).get_table_names())
        assert "analytical_datasets" not in tables_after_down
        assert "factor_analysis_runs" not in tables_after_down
        assert "llm_explanations" not in tables_after_down

        command.upgrade(cfg, "head")
        tables_after_reup = set(inspect(eng).get_table_names())
        assert {"analytical_datasets", "factor_analysis_runs", "llm_explanations"}.issubset(tables_after_reup)
        eng.dispose()
    finally:
        get_settings.cache_clear()
