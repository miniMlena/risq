from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd
import pytest

from app.factor_analysis.profiler import _cramers_v, profile_dataset


def _build_rich_dataframe() -> pd.DataFrame:
    """Собрать тестовый многопериодный датасет со всеми типами колонок и проблемами качества."""
    rng = np.random.default_rng(42)
    rows: list[dict[str, object]] = []
    periods = ["2026-01-01", "2026-02-01", "2026-03-01"]
    entity_sets = [
        [f"ENT-{i:03d}" for i in range(1, 21)],   # 20 сущностей
        [f"ENT-{i:03d}" for i in range(6, 26)],   # 15 общих, 5 новых, 5 выбывших
        [f"ENT-{i:03d}" for i in range(11, 31)],  # 15 общих, 5 новых, 5 выбывших
    ]
    global_idx = 0
    for period, entities in zip(periods, entity_sets, strict=True):
        for ent in entities:
            global_idx += 1
            x_base = float(rng.normal(100.0, 15.0))
            x_collinear = 2.0 * x_base + 5.0  # Точная линейная зависимость -> VIF cap 9999.0
            segment = "CORP" if global_idx % 2 == 0 else "RETAIL"
            segment_mirror = "SEG_A" if segment == "CORP" else "SEG_B"  # Идеальная связь Cramer's V = 1.0
            is_active = bool(global_idx % 3 != 0)
            opened_at = f"2025-{(global_idx % 12) + 1:02d}-15"
            # Вставим выраженные выбросы (>10% строк) в колонку noisy_metric.
            noisy_metric = 1000.0 if global_idx <= 8 else float(rng.normal(10.0, 1.0))
            # Высокая доля пропусков (>30%) в колонке sparse_col.
            sparse_col = None if global_idx % 2 == 0 else float(rng.normal(5.0, 1.0))
            target = 3.5 * x_base + (50.0 if segment == "CORP" else -20.0) + float(rng.normal(0.0, 5.0))
            rows.append(
                {
                    "period": period,
                    "entity_id": ent,
                    "target_npv": target,
                    "x_base": x_base,
                    "x_collinear": x_collinear,
                    "segment": segment,
                    "segment_mirror": segment_mirror,
                    "is_active": is_active,
                    "opened_at": opened_at,
                    "row_uid": f"UID-{global_idx:05d}",
                    "const_flag": "FIXED_VAL",
                    "noisy_metric": noisy_metric,
                    "sparse_col": sparse_col,
                }
            )
    return pd.DataFrame(rows)


def test_profile_dataset_types_stats_relationships_and_warnings() -> None:
    df = _build_rich_dataframe()
    profile = profile_dataset(
        df,
        period_column="period",
        target_column="target_npv",
        entity_id_column="entity_id",
    )

    # Проверяем, что результат полностью сериализуем в строгий JSON без NaN/Inf.
    serialized = json.dumps(profile, allow_nan=False)
    assert isinstance(serialized, str) and len(serialized) > 0

    overview = profile["overview"]
    assert overview["row_count"] == 60
    assert overview["column_count"] == 13
    assert overview["feature_count"] == 10
    assert overview["period_count"] == 3
    assert overview["periods"] == ["2026-01-01", "2026-02-01", "2026-03-01"]
    assert overview["duplicate_row_count"] == 0
    assert 0.0 < overview["missing_cells_share"] < 1.0

    cols = {item["name"]: item for item in profile["columns"]}
    assert cols["period"]["role"] == "period"
    assert cols["target_npv"]["role"] == "target"
    assert cols["target_npv"]["inferred_type"] == "numeric"
    assert cols["entity_id"]["role"] == "entity_id"
    assert cols["entity_id"]["inferred_type"] == "id_like"

    assert cols["x_base"]["inferred_type"] == "numeric"
    for key in (
        "mean",
        "std",
        "min",
        "p05",
        "p25",
        "median",
        "p75",
        "p95",
        "max",
        "skewness",
        "kurtosis",
        "iqr_outlier_count",
        "iqr_outlier_share",
        "zscore_outlier_count",
    ):
        assert key in cols["x_base"]
        assert cols["x_base"][key] is not None

    assert cols["segment"]["inferred_type"] == "categorical"
    assert len(cols["segment"]["top_values"]) == 2
    assert cols["is_active"]["inferred_type"] == "boolean"
    assert cols["opened_at"]["inferred_type"] == "datetime"
    assert cols["row_uid"]["inferred_type"] == "id_like"
    assert cols["const_flag"]["inferred_type"] == "constant"

    # Проверка выбросов и пропусков.
    assert cols["noisy_metric"]["iqr_outlier_count"] >= 8
    assert cols["noisy_metric"]["iqr_outlier_share"] > 0.10
    assert cols["noisy_metric"]["zscore_outlier_count"] >= 8
    assert cols["sparse_col"]["missing_count"] == 30
    assert math.isclose(cols["sparse_col"]["missing_share"], 0.5, rel_tol=1e-6)

    # Проверка временной структуры и ротации сущностей.
    temporal = profile["temporal_structure"]
    assert len(temporal["periods"]) == 3
    assert all(item["row_count"] == 20 for item in temporal["periods"])
    assert len(temporal["entity_turnover"]) == 2
    first_transition = temporal["entity_turnover"][0]
    assert first_transition == {
        "from_period": "2026-01-01",
        "to_period": "2026-02-01",
        "common_count": 15,
        "new_count": 5,
        "exited_count": 5,
    }

    # Проверка взаимосвязей: корреляции, Cramer's V, VIF с ограничением без краша.
    rel = profile["relationships"]
    num_corr_pairs = {(item["feature_a"], item["feature_b"]) for item in rel["numeric_correlations"]}
    assert ("x_base", "x_collinear") in num_corr_pairs or ("x_collinear", "x_base") in num_corr_pairs

    cat_pairs = {(item["feature_a"], item["feature_b"]): item["cramers_v"] for item in rel["categorical_associations"]}
    pair_key = ("segment", "segment_mirror") if ("segment", "segment_mirror") in cat_pairs else ("segment_mirror", "segment")
    assert pair_key in cat_pairs
    assert cat_pairs[pair_key] >= 0.99

    assert rel["vif"]["x_base"] == 9999.0
    assert rel["vif"]["x_collinear"] == 9999.0
    assert "x_base" in rel["vif_capped_features"]
    assert "x_collinear" in rel["vif_capped_features"]

    target_corrs = {item["feature"]: item for item in rel["target_correlations"]}
    assert "x_base" in target_corrs
    assert target_corrs["x_base"]["pearson"] > 0.8

    # Проверка предупреждений качества.
    warning_codes = {item["code"] for item in profile["quality_warnings"]}
    assert "HIGH_MISSINGNESS" in warning_codes
    assert "CONSTANT_FEATURE" in warning_codes
    assert "ID_LIKE_FEATURE" in warning_codes
    assert "HIGH_MULTICOLLINEARITY" in warning_codes
    assert "HIGH_OUTLIER_SHARE" in warning_codes


def test_profile_dataset_small_sample_single_period_and_unbalanced_warnings() -> None:
    single_period_df = pd.DataFrame(
        {
            "period": ["2026-01-01"] * 10,
            "target": [float(i) for i in range(10)],
            "feat_a": [float(i * 2) for i in range(10)],
        }
    )
    single_profile = profile_dataset(single_period_df, period_column="period", target_column="target")
    codes = {w["code"] for w in single_profile["quality_warnings"]}
    assert "SMALL_SAMPLE" in codes
    assert "SINGLE_PERIOD" in codes
    assert single_profile["temporal_structure"]["entity_turnover"] == []

    unbalanced_df = pd.DataFrame(
        {
            "period": ["2026-01-01"] * 5 + ["2026-02-01"] * 40,
            "target": [float(i) for i in range(45)],
            "feat_a": [float(i % 7) for i in range(45)],
        }
    )
    unbalanced_profile = profile_dataset(unbalanced_df, period_column="period", target_column="target")
    unb_codes = {w["code"] for w in unbalanced_profile["quality_warnings"]}
    assert "UNBALANCED_PERIODS" in unb_codes
    assert "SMALL_SAMPLE" in unb_codes  # В первом периоде всего 5 строк (< 15).


def test_profile_dataset_explicit_feature_columns_subset() -> None:
    df = pd.DataFrame(
        {
            "period": ["2026-01-01"] * 20 + ["2026-02-01"] * 20,
            "target": [float(i) for i in range(40)],
            "keep_me": [float(i * 3) for i in range(40)],
            "ignore_me": ["CONST"] * 40,
        }
    )
    profile = profile_dataset(
        df,
        period_column="period",
        target_column="target",
        feature_columns=["keep_me"],
    )
    assert profile["overview"]["feature_count"] == 1
    names = [col["name"] for col in profile["columns"]]
    assert names == ["period", "target", "keep_me"]
    assert "CONSTANT_FEATURE" not in {w["code"] for w in profile["quality_warnings"]}


def test_profile_dataset_fail_fast_on_invalid_inputs() -> None:
    with pytest.raises(ValueError, match="пуст"):
        profile_dataset(pd.DataFrame(), period_column="p", target_column="y")

    df = pd.DataFrame({"p": ["2026-01-01", "2026-02-01"], "y": [1.0, 2.0], "x": [3.0, 4.0]})

    with pytest.raises(ValueError, match="периода"):
        profile_dataset(df, period_column="missing_p", target_column="y")

    with pytest.raises(ValueError, match="целев"):
        profile_dataset(df, period_column="p", target_column="missing_y")

    with pytest.raises(ValueError, match="сущност"):
        profile_dataset(df, period_column="p", target_column="y", entity_id_column="missing_id")

    bad_target_df = pd.DataFrame({"p": ["2026-01-01", "2026-02-01"], "y": ["1.0", "not_a_number"]})
    with pytest.raises(ValueError, match="числов"):
        profile_dataset(bad_target_df, period_column="p", target_column="y")

    inf_target_df = pd.DataFrame({"p": ["2026-01-01", "2026-02-01"], "y": [1.0, float("inf")]})
    with pytest.raises(ValueError, match="конечн"):
        profile_dataset(inf_target_df, period_column="p", target_column="y")


def test_profile_dataset_vif_handles_underdetermined_and_sparse_matrix_without_crash() -> None:
    # Число числовых признаков превышает число строк, плюс есть пропуски и точная коллинеарность.
    df = pd.DataFrame(
        {
            "period": ["2026-01-01", "2026-01-01", "2026-02-01", "2026-02-01"],
            "target": [10.0, 20.0, 30.0, 40.0],
            "f1": [1.0, 2.0, 3.0, 4.0],
            "f2": [2.0, 4.0, 6.0, 8.0],
            "f3": [1.0, None, 4.0, 9.0],
            "f4": [5.0, 3.0, 1.0, 2.0],
            "f5": [0.1, 0.2, None, 0.5],
        }
    )
    profile = profile_dataset(df, period_column="period", target_column="target")
    json.dumps(profile, allow_nan=False)
    for feat, vif_val in profile["relationships"]["vif"].items():
        assert math.isfinite(vif_val), f"VIF для {feat} не конечен"
        assert 1.0 <= vif_val <= 9999.0


def test_profile_dataset_edge_cases_mad_iqr_all_null_bool_id_and_cramers_v() -> None:
    df = pd.DataFrame(
        {
            "period": ["2026-01-01"] * 10 + ["2026-02-01"] * 10,
            "target": [float(i + 1) * 10.0 for i in range(20)],
            # Более 50% значений равны 5.0 -> MAD == 0 и IQR == 0.
            "zero_mad_iqr": [5.0] * 16 + [100.0, 200.0, 300.0, 400.0],
            # Полностью пустая колонка.
            "all_null": [None] * 20,
            # Числовой 0/1 признак и булев признак с пропусками.
            "binary_numeric": [0, 1] * 10,
            "bool_with_nan": [True, False, None, True, False] * 4,
            # Целочисленный *_id с уникальными значениями -> id_like, непрерывный float -> numeric.
            "customer_id": list(range(1, 21)),
            "continuous_float": [float(i) + 0.123 for i in range(20)],
        }
    )
    profile = profile_dataset(df, period_column="period", target_column="target")
    json.dumps(profile, allow_nan=False)

    cols = {item["name"]: item for item in profile["columns"]}

    assert cols["zero_mad_iqr"]["inferred_type"] == "numeric"
    assert cols["zero_mad_iqr"]["iqr_outlier_count"] == 0
    assert cols["zero_mad_iqr"]["zscore_outlier_count"] == 0

    assert cols["all_null"]["inferred_type"] == "constant"
    assert cols["all_null"]["missing_count"] == 20
    assert math.isclose(cols["all_null"]["missing_share"], 1.0, rel_tol=1e-6)

    assert cols["binary_numeric"]["inferred_type"] == "numeric"
    assert cols["bool_with_nan"]["inferred_type"] == "boolean"
    assert cols["customer_id"]["inferred_type"] == "id_like"
    assert cols["continuous_float"]["inferred_type"] == "numeric"

    # Проверка поправки Бергсмы (2013) на таблице 1xK и независимой таблице.
    single_row_v = _cramers_v(pd.Series(["ONLY"] * 10), pd.Series(["A", "B"] * 5))
    assert single_row_v == 0.0

    # Проверка отсутствия ложноположительного Cramer's V на строго независимой таблице 2x2.
    indep_v = _cramers_v(pd.Series(["A", "A", "B", "B"] * 5), pd.Series(["X", "Y", "X", "Y"] * 5))
    assert indep_v == 0.0


