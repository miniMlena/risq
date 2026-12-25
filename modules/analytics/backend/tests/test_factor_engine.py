from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.factor_analysis.config import FactorAnalysisConfig
from app.factor_analysis.engine import _mean_pairwise_spearman, run_factor_analysis
from app.factor_analysis.nonlinearity import detect_nonlinear_pattern, quantify_interactions


def _assert_strict_json(payload: dict) -> None:
    """Проверить, что структура сериализуется в строгий JSON без NaN и Infinity."""
    serialized = json.dumps(payload, allow_nan=False)
    assert isinstance(serialized, str) and len(serialized) > 2


def test_detect_nonlinear_pattern_unit_classification() -> None:
    grid_x = np.linspace(-4.0, 4.0, 33)
    x_obs = np.linspace(-4.0, 4.0, 120)

    # Линейный паттерн.
    pdp_lin = 3.5 * grid_x + 1.0
    res_lin = detect_nonlinear_pattern(x_obs, pdp_lin, 3.5 * x_obs, grid_x, feature_name="lin")
    assert res_lin["pattern_type"] == "linear"
    assert res_lin["linear_r2"] > 0.99
    assert res_lin["nonlinearity_score"] < 0.05

    # Перевёрнутая U-форма.
    pdp_inv_u = -15.0 * (grid_x - 0.5) ** 2 + 50.0
    res_inv_u = detect_nonlinear_pattern(
        x_obs, pdp_inv_u, -15.0 * (x_obs - 0.5) ** 2, grid_x, feature_name="inv_u"
    )
    assert res_inv_u["pattern_type"] == "inverted_u"
    assert res_inv_u["threshold_or_turning_point"] is not None
    assert abs(res_inv_u["threshold_or_turning_point"] - 0.5) < 0.6

    # Смена режима (оба наклона одного знака и активны, но наклон резко усиливается).
    grid_pos = np.linspace(0.0, 10.0, 33)
    x_pos = np.linspace(0.0, 10.0, 120)
    pdp_reg = np.where(grid_pos <= 5.0, 4.0 * grid_pos, 20.0 + 10.0 * (grid_pos - 5.0))
    shap_reg = np.where(x_pos <= 5.0, 4.0 * x_pos, 20.0 + 10.0 * (x_pos - 5.0))
    res_reg = detect_nonlinear_pattern(x_pos, pdp_reg, shap_reg, grid_pos, feature_name="reg")
    assert res_reg["pattern_type"] == "regime_shift"
    assert res_reg["threshold_or_turning_point"] is not None
    assert abs(res_reg["threshold_or_turning_point"] - 5.0) < 1.0

    # Сложная нелинейность (синусоида).
    pdp_sin = 20.0 * np.sin(2.0 * grid_x)
    res_sin = detect_nonlinear_pattern(x_obs, pdp_sin, 20.0 * np.sin(2.0 * x_obs), grid_x, feature_name="sin")
    assert res_sin["pattern_type"] == "nonlinear_complex"
    assert res_sin["nonlinearity_score"] > 0.5


def test_benchmark_threshold_detection_and_beats_baseline() -> None:
    rng = np.random.default_rng(101)
    n_base, n_compare = 160, 160
    x_base = rng.uniform(0.0, 10.0, size=n_base)
    x_compare = rng.uniform(2.0, 10.0, size=n_compare)
    x_all = np.concatenate([x_base, x_compare])
    noise_feat = rng.normal(0.0, 1.0, size=n_base + n_compare)
    periods = ["2025-Q1"] * n_base + ["2025-Q2"] * n_compare

    # Истинный порог при x = 6.0: до 6 эффект почти нулевой, после 6 резкий линейный рост.
    y = 25.0 * np.maximum(0.0, x_all - 6.0) + rng.normal(0.0, 1.2, size=len(x_all))

    df = pd.DataFrame({"period": periods, "x": x_all, "z_noise": noise_feat, "target": y})
    result = run_factor_analysis(
        df,
        period_column="period",
        target_column="target",
        base_period="2025-Q1",
        compare_period="2025-Q2",
        aggregation="mean",
    )
    _assert_strict_json(result)

    nl_r2 = result["baseline_comparison"]["nonlinear"]["test"]["r2"]
    lin_r2 = result["baseline_comparison"]["linear_ridge"]["test"]["r2"]
    assert nl_r2 > 0.90
    assert nl_r2 > lin_r2 + 0.08
    assert result["global_importance"][0]["feature"] == "x"

    patterns = {item["feature"]: item for item in result["nonlinear_patterns"]}
    assert "x" in patterns
    assert patterns["x"]["pattern_type"] == "threshold"
    assert patterns["x"]["threshold_or_turning_point"] is not None
    assert abs(patterns["x"]["threshold_or_turning_point"] - 6.0) < 1.2


def test_benchmark_saturation_detection_and_beats_baseline() -> None:
    rng = np.random.default_rng(202)
    n_base, n_compare = 160, 160
    x_base = rng.uniform(0.0, 10.0, size=n_base)
    x_compare = rng.uniform(1.0, 10.0, size=n_compare)
    x_all = np.concatenate([x_base, x_compare])
    noise_feat = rng.normal(0.0, 1.0, size=n_base + n_compare)
    periods = ["P1"] * n_base + ["P2"] * n_compare

    # Насыщение: быстрый рост до x = 4.0, далее плато.
    y = 30.0 * np.minimum(x_all, 4.0) + rng.normal(0.0, 1.5, size=len(x_all))

    df = pd.DataFrame({"period": periods, "x": x_all, "z_noise": noise_feat, "target": y})
    result = run_factor_analysis(
        df,
        period_column="period",
        target_column="target",
        base_period="P1",
        compare_period="P2",
        aggregation="mean",
    )
    _assert_strict_json(result)

    nl_r2 = result["baseline_comparison"]["nonlinear"]["test"]["r2"]
    lin_r2 = result["baseline_comparison"]["linear_ridge"]["test"]["r2"]
    assert nl_r2 > 0.90
    assert nl_r2 > lin_r2 + 0.08

    patterns = {item["feature"]: item for item in result["nonlinear_patterns"]}
    assert patterns["x"]["pattern_type"] == "saturation"
    assert patterns["x"]["threshold_or_turning_point"] is not None
    assert abs(patterns["x"]["threshold_or_turning_point"] - 4.0) < 1.2


def test_benchmark_u_shape_missed_by_linear() -> None:
    rng = np.random.default_rng(303)
    n_base, n_compare = 180, 180
    # Симметричное распределение вокруг 0 на [-3, 3], чтобы линейная корреляция была близка к 0.
    x_base = rng.uniform(-2.2, 2.2, size=n_base)
    x_compare = rng.uniform(-3.0, 3.0, size=n_compare)
    x_all = np.concatenate([x_base, x_compare])
    z_distractor = rng.normal(0.0, 1.0, size=len(x_all))
    periods = ["2025-01"] * n_base + ["2025-02"] * n_compare

    y = 20.0 * (x_all ** 2) + rng.normal(0.0, 2.0, size=len(x_all))

    df = pd.DataFrame({"period": periods, "x": x_all, "z": z_distractor, "target": y})
    result = run_factor_analysis(
        df,
        period_column="period",
        target_column="target",
        base_period="2025-01",
        compare_period="2025-02",
        aggregation="mean",
    )
    _assert_strict_json(result)

    top_feature = result["global_importance"][0]
    assert top_feature["feature"] == "x"
    assert top_feature["pearson"] is not None
    assert abs(top_feature["pearson"]) < 0.2

    lin_r2 = result["baseline_comparison"]["linear_ridge"]["test"]["r2"]
    nl_r2 = result["baseline_comparison"]["nonlinear"]["test"]["r2"]
    assert lin_r2 < 0.2
    assert nl_r2 > 0.85

    patterns = {item["feature"]: item for item in result["nonlinear_patterns"]}
    assert patterns["x"]["pattern_type"] == "u_shape"
    assert patterns["x"]["threshold_or_turning_point"] is not None
    assert abs(patterns["x"]["threshold_or_turning_point"]) < 0.6

    missed_names = [item["name"] for item in result["baseline_comparison"]["missed_by_linear"]]
    assert "x" in missed_names


def test_benchmark_pairwise_interaction_detection() -> None:
    rng = np.random.default_rng(404)
    n_base, n_compare = 180, 180
    a_base = rng.uniform(0.0, 8.0, size=n_base)
    a_compare = rng.uniform(2.0, 10.0, size=n_compare)
    b_all = rng.uniform(0.0, 6.0, size=n_base + n_compare)
    c_noise = rng.uniform(0.0, 5.0, size=n_base + n_compare)
    a_all = np.concatenate([a_base, a_compare])
    periods = ["T1"] * n_base + ["T2"] * n_compare

    # Эталонное взаимодействие из ТЗ п. 3: y = 2*A + 2*B + 30*(A > 5)*B + шум.
    y = 2.0 * a_all + 2.0 * b_all + 30.0 * (a_all > 5.0).astype(float) * b_all + rng.normal(
        0.0, 2.0, size=len(a_all)
    )

    df = pd.DataFrame({"period": periods, "A": a_all, "B": b_all, "C": c_noise, "target": y})
    result = run_factor_analysis(
        df,
        period_column="period",
        target_column="target",
        base_period="T1",
        compare_period="T2",
        aggregation="mean",
    )
    _assert_strict_json(result)

    assert len(result["interactions"]) >= 1
    top_inter = result["interactions"][0]
    assert {top_inter["feature_a"], top_inter["feature_b"]} == {"A", "B"}
    assert top_inter["mean_abs_interaction"] > 5.0
    assert top_inter["effect_at_high_a"] > top_inter["effect_at_low_a"]
    assert result["baseline_comparison"]["nonlinear"]["test"]["r2"] > (
        result["baseline_comparison"]["linear_ridge"]["test"]["r2"] + 0.05
    )


def test_mixed_types_missing_values_scales_and_exact_additive_identity() -> None:
    rng = np.random.default_rng(505)
    # Разное число строк в периодах (110 vs 150) для проверки volume_base_effect при sum.
    n_base, n_compare = 110, 150
    n_total = n_base + n_compare

    rate = rng.uniform(0.05, 0.20, size=n_total)
    volume = rng.uniform(1e5, 5e6, size=n_total)
    segment = rng.choice(["CORP", "SME", "RETAIL"], size=n_total, p=[0.3, 0.4, 0.3])
    is_vip = rng.choice([True, False], size=n_total)
    periods = ["2025-Q1"] * n_base + ["2025-Q2"] * n_compare

    # Сдвиг признаков во втором периоде.
    rate[n_base:] += 0.03
    volume[n_base:] *= 1.15

    seg_effect = np.where(segment == "CORP", 45000.0, np.where(segment == "SME", 15000.0, -10000.0))
    vip_effect = np.where(is_vip, 20000.0, 0.0)
    y = 0.02 * volume + 300000.0 * rate + seg_effect + vip_effect + rng.normal(0.0, 2500.0, size=n_total)

    # Вносим пропуски в числовой и категориальный признаки + константную и id-подобную колонки.
    rate_with_nan = rate.astype(object)
    rate_with_nan[rng.choice(n_total, size=15, replace=False)] = np.nan
    segment_with_nan = segment.astype(object)
    segment_with_nan[rng.choice(n_total, size=12, replace=False)] = np.nan

    entity_ids = [f"E-{i:04d}" for i in range(n_base)] + [
        f"E-{i:04d}" for i in range(20, 20 + n_compare)
    ]

    df = pd.DataFrame(
        {
            "period": periods,
            "entity_id": entity_ids,
            "rate": rate_with_nan,
            "volume": volume,
            "segment": segment_with_nan,
            "is_vip": is_vip,
            "const_col": "ONLY_ONE",
            "row_id": np.arange(n_total),
            "target": y,
        }
    )

    # Проверка агрегации "sum".
    res_sum = run_factor_analysis(
        df,
        period_column="period",
        target_column="target",
        base_period="2025-Q1",
        compare_period="2025-Q2",
        entity_id_column="entity_id",
        aggregation="sum",
    )
    _assert_strict_json(res_sum)

    dropped_names = {item["name"] for item in res_sum["meta"]["dropped_features"]}
    assert "const_col" in dropped_names
    assert "row_id" in dropped_names

    contrib_sum = sum(item["contribution"] for item in res_sum["local_attribution"])
    vol_base = res_sum["summary"]["volume_base_effect"]
    residual = res_sum["summary"]["unexplained_residual"]
    actual_delta = res_sum["summary"]["actual_delta"]
    assert vol_base != 0.0
    assert actual_delta == pytest.approx(contrib_sum + vol_base + residual, rel=1e-7, abs=1e-5)

    # Проверка entity_bridge.
    bridge = res_sum["entity_bridge"]
    assert bridge is not None
    bridge_total = (
        bridge["existing_entities_delta"]
        + bridge["new_entities_delta"]
        + bridge["exited_entities_delta"]
    )
    assert bridge_total == pytest.approx(actual_delta, rel=1e-7, abs=1e-5)
    assert len(bridge["top_movers"]) > 0
    assert len(bridge["top_movers"][0]["top_drivers"]) > 0

    # Проверка агрегации "mean".
    res_mean = run_factor_analysis(
        df,
        period_column="period",
        target_column="target",
        base_period="2025-Q1",
        compare_period="2025-Q2",
        entity_id_column="entity_id",
        aggregation="mean",
    )
    _assert_strict_json(res_mean)
    contrib_mean = sum(item["contribution"] for item in res_mean["local_attribution"])
    assert res_mean["summary"]["volume_base_effect"] == 0.0
    assert res_mean["summary"]["actual_delta"] == pytest.approx(
        contrib_mean + res_mean["summary"]["unexplained_residual"], rel=1e-7, abs=1e-5
    )


def test_sufficiency_gate_and_noise_stability_gate() -> None:
    # 1) Малая выборка (n = 12) -> insufficient_data, без вымышленных вкладов.
    df_tiny = pd.DataFrame(
        {
            "period": ["P1"] * 6 + ["P2"] * 6,
            "x": np.linspace(1.0, 12.0, 12),
            "target": np.linspace(10.0, 120.0, 12),
        }
    )
    res_tiny = run_factor_analysis(
        df_tiny,
        period_column="period",
        target_column="target",
        base_period="P1",
        compare_period="P2",
        aggregation="sum",
    )
    _assert_strict_json(res_tiny)
    assert res_tiny["reliability"]["status"] == "insufficient_data"
    assert res_tiny["local_attribution"] == []
    assert res_tiny["global_importance"] == []
    assert len(res_tiny["reliability"]["reasons"]) >= 1
    assert res_tiny["summary"]["actual_delta"] == pytest.approx(
        float(df_tiny.loc[df_tiny["period"] == "P2", "target"].sum())
        - float(df_tiny.loc[df_tiny["period"] == "P1", "target"].sum())
    )

    # 2) Чистый случайный шум -> unstable.
    rng = np.random.default_rng(606)
    n = 220
    df_noise = pd.DataFrame(
        {
            "period": ["P1"] * (n // 2) + ["P2"] * (n // 2),
            "f1": rng.normal(size=n),
            "f2": rng.normal(size=n),
            "f3": rng.normal(size=n),
            "target": rng.normal(0.0, 50.0, size=n),
        }
    )
    res_noise = run_factor_analysis(
        df_noise,
        period_column="period",
        target_column="target",
        base_period="P1",
        compare_period="P2",
        aggregation="mean",
    )
    _assert_strict_json(res_noise)
    assert res_noise["reliability"]["status"] == "unstable"
    assert res_noise["reliability"]["confidence_score"] < 0.45


def test_artifact_persistence_and_three_period_cross_generalization(tmp_path: Path) -> None:
    rng = np.random.default_rng(707)
    n_per = 80
    x1 = rng.uniform(0.0, 10.0, size=n_per * 3)
    x2 = rng.uniform(-2.0, 2.0, size=n_per * 3)
    periods = ["2025-Q1"] * n_per + ["2025-Q2"] * n_per + ["2025-Q3"] * n_per
    y = 15.0 * np.maximum(0.0, x1 - 4.0) + 10.0 * (x2 ** 2) + rng.normal(0.0, 1.5, size=len(x1))

    df = pd.DataFrame({"period": periods, "x1": x1, "x2": x2, "target": y})
    out_dir = tmp_path / "run_artifacts"
    cfg = FactorAnalysisConfig(n_bootstrap=4, save_models=True)

    result = run_factor_analysis(
        df,
        period_column="period",
        target_column="target",
        base_period="2025-Q1",
        compare_period="2025-Q3",
        aggregation="mean",
        config=cfg,
        artifact_dir=out_dir,
    )
    _assert_strict_json(result)

    assert (out_dir / "model.joblib").is_file()
    assert (out_dir / "baseline_model.joblib").is_file()
    assert (out_dir / "hyperparameters.json").is_file()
    assert (out_dir / "predictions_train.csv").is_file()
    assert (out_dir / "predictions_test.csv").is_file()

    train_preds = pd.read_csv(out_dir / "predictions_train.csv")
    test_preds = pd.read_csv(out_dir / "predictions_test.csv")
    assert len(train_preds) + len(test_preds) == len(df)
    assert {"y_true", "y_pred_nonlinear", "y_pred_baseline"}.issubset(train_preds.columns)

    assert result["stability"]["cross_period_r2"] is not None
    assert result["stability"]["cross_period_r2"] > 0.70
    assert result["reliability"]["status"] == "reliable"


def test_categories_with_json_special_chars_and_missing_values() -> None:
    rng = np.random.default_rng(901)
    n_base, n_compare = 90, 90
    n_total = n_base + n_compare
    x_num = rng.uniform(0.0, 10.0, size=n_total)
    cats = rng.choice(["[VIP]", "a: b, c", '"quoted"', "plain"], size=n_total).astype(object)
    cats[rng.choice(n_total, size=14, replace=False)] = np.nan

    effect = np.where(
        pd.Series(cats).eq("[VIP]").to_numpy(),
        25.0 * x_num,
        np.where(pd.Series(cats).eq("a: b, c").to_numpy(), -10.0 * x_num, 3.0 * x_num),
    )
    y = effect + rng.normal(0.0, 2.0, size=n_total)
    df = pd.DataFrame(
        {
            "period": ["P1"] * n_base + ["P2"] * n_compare,
            "x_num": x_num,
            "segment": cats,
            "target": y,
        },
        index=np.arange(500, 500 + n_total),
    )

    result = run_factor_analysis(
        df,
        period_column="period",
        target_column="target",
        base_period="P1",
        compare_period="P2",
        aggregation="mean",
        config=FactorAnalysisConfig(n_bootstrap=3),
    )
    _assert_strict_json(result)
    assert len(result["interactions"]) >= 1
    top = result["interactions"][0]
    assert {top["feature_a"], top["feature_b"]} == {"segment", "x_num"}
    assert top["feature_a"] == "segment"
    assert top["category_effects"] is not None
    cat_names = {entry["category"] for entry in top["category_effects"]}
    assert "nan" not in cat_names


def test_large_scale_u_shape_is_scale_invariant() -> None:
    # Большие рублевые масштабы (x в диапазоне 2e7 .. 8e7, вершина 5e7).
    center = 5.0e7
    grid_x = np.linspace(2.0e7, 8.0e7, 33)
    x_obs = np.linspace(2.0e7, 8.0e7, 120)
    scaled_u = (grid_x - center) / 1.0e7
    pdp_y = 20.0 * (scaled_u ** 2) + 100.0
    shap_y = 20.0 * (((x_obs - center) / 1.0e7) ** 2)

    res = detect_nonlinear_pattern(x_obs, pdp_y, shap_y, grid_x, feature_name="principal_rub")
    assert res["pattern_type"] == "u_shape"
    assert res["threshold_or_turning_point"] is not None
    assert abs(res["threshold_or_turning_point"] - center) < 2.0e6
    assert res["left_slope"] < 0.0
    assert res["right_slope"] > 0.0


def test_only_inf_column_is_dropped_and_all_nan_train_column_safe() -> None:
    rng = np.random.default_rng(902)
    n_base, n_compare = 60, 60
    n_total = n_base + n_compare
    x_good = rng.uniform(0.0, 10.0, size=n_total)
    only_inf = np.where(np.arange(n_total) % 2 == 0, np.inf, -np.inf)
    # Колонка, где лишь 1 конечное значение (после split может быть all-NaN в train).
    sparse_num = np.full(n_total, np.nan, dtype=float)
    sparse_num[0] = 1.0
    sparse_num[1] = 2.0
    y = 8.0 * x_good + rng.normal(0.0, 1.0, size=n_total)

    df = pd.DataFrame(
        {
            "period": ["P1"] * n_base + ["P2"] * n_compare,
            "x_good": x_good,
            "only_inf": only_inf,
            "sparse_num": sparse_num,
            "target": y,
        }
    )

    result = run_factor_analysis(
        df,
        period_column="period",
        target_column="target",
        base_period="P1",
        compare_period="P2",
        aggregation="mean",
        config=FactorAnalysisConfig(n_bootstrap=3),
    )
    _assert_strict_json(result)
    dropped = {item["name"]: item["reason"] for item in result["meta"]["dropped_features"]}
    assert "only_inf" in dropped
    assert "only_inf" not in result["meta"]["usable_features"]
    assert "x_good" in result["meta"]["usable_features"]


def test_single_feature_and_zero_actual_delta() -> None:
    rng = np.random.default_rng(903)
    n_per = 60
    x_half = rng.uniform(0.0, 10.0, size=n_per)
    y_half = 10.0 * np.maximum(0.0, x_half - 5.0) + 5.0
    # Одинаковые распределения в P1 и P2 -> actual_delta == 0.0.
    df = pd.DataFrame(
        {
            "period": ["P1"] * n_per + ["P2"] * n_per,
            "only_x": np.concatenate([x_half, x_half]),
            "target": np.concatenate([y_half, y_half]),
        }
    )

    result = run_factor_analysis(
        df,
        period_column="period",
        target_column="target",
        base_period="P1",
        compare_period="P2",
        aggregation="mean",
        config=FactorAnalysisConfig(n_bootstrap=3),
    )
    _assert_strict_json(result)
    assert result["meta"]["usable_features"] == ["only_x"]
    assert result["summary"]["actual_delta"] == pytest.approx(0.0, abs=1e-12)
    assert result["summary"]["explained_share"] == 0.0
    assert result["summary"]["residual_share"] == 0.0
    assert result["interactions"] == []
    assert result["stability"]["rank_stability"] == 1.0


def test_reliability_downgrades_on_low_cross_period_r2_and_high_residual() -> None:
    # 1) 3 периода со структурным сдвигом в P3 -> высокий test R2 (стратифицированный), но низкий cross_period_r2.
    rng = np.random.default_rng(904)
    n_per = 70
    x1 = rng.uniform(0.0, 10.0, size=n_per * 3)
    x2 = rng.uniform(0.0, 10.0, size=n_per * 3)
    periods = ["P1"] * n_per + ["P2"] * n_per + ["P3"] * n_per
    y = np.concatenate(
        [
            10.0 * x1[:n_per] + 2.0 * x2[:n_per],
            10.0 * x1[n_per : 2 * n_per] + 2.0 * x2[n_per : 2 * n_per],
            # В P3 зависимость сдвинута на огромную константу, так что модель без P3 даёт плохой cross_period_r2,
            # а признак regime_hint отличает P3 только частично (или сдвиг остаётся в остатке).
            10.0 * x1[2 * n_per :] + 2.0 * x2[2 * n_per :] + 500.0,
        ]
    ) + rng.normal(0.0, 1.0, size=n_per * 3)
    # Добавим признак-индикатор с шумом, чтобы стратифицированный test_r2 был высоким, а cross_period_r2 низким.
    period_signal = np.concatenate(
        [
            rng.uniform(0.0, 1.0, size=n_per),
            rng.uniform(0.0, 1.0, size=n_per),
            rng.uniform(5.0, 6.0, size=n_per),
        ]
    )
    df_shift = pd.DataFrame(
        {"period": periods, "x1": x1, "x2": x2, "p_sig": period_signal, "target": y}
    )
    res_shift = run_factor_analysis(
        df_shift,
        period_column="period",
        target_column="target",
        base_period="P1",
        compare_period="P3",
        aggregation="mean",
        config=FactorAnalysisConfig(n_bootstrap=3),
    )
    _assert_strict_json(res_shift)
    assert res_shift["stability"]["cross_period_r2"] is not None
    assert res_shift["stability"]["cross_period_r2"] < 0.25
    reason_codes = {item["code"] for item in res_shift["reliability"]["reasons"]}
    assert "LOW_CROSS_PERIOD_R2" in reason_codes
    assert res_shift["reliability"]["status"] != "reliable"

    # 2) Высокий необъяснённый остаток (периодный сдвиг не виден в признаках, но дисперсия x1 велика -> test R2 > 0.6).
    n_p = 100
    x_strong = rng.uniform(0.0, 100.0, size=n_p * 2)
    x_weak = rng.uniform(0.0, 10.0, size=n_p * 2)
    # y_P2 = y_P1 + 12 (остаток = 12, actual_delta ~= 12 -> residual_share ~= 100%, но общая std(y) >> 12 -> R2 > 0.9).
    y_resid = np.concatenate(
        [
            10.0 * x_strong[:n_p] + 2.0 * x_weak[:n_p],
            10.0 * x_strong[n_p:] + 2.0 * x_weak[n_p:] + 18.0,
        ]
    )
    # Выравниваем средние x_strong и x_weak между P1 и P2, чтобы модель объяснила ~0, а фактическая дельта была ~18.
    x_strong[n_p:] = x_strong[:n_p]
    x_weak[n_p:] = x_weak[:n_p]
    y_resid = np.concatenate(
        [
            10.0 * x_strong[:n_p] + 2.0 * x_weak[:n_p],
            10.0 * x_strong[n_p:] + 2.0 * x_weak[n_p:] + 18.0,
        ]
    )
    df_resid = pd.DataFrame(
        {
            "period": ["P1"] * n_p + ["P2"] * n_p,
            "x_strong": x_strong,
            "x_weak": x_weak,
            "target": y_resid,
        }
    )
    res_resid = run_factor_analysis(
        df_resid,
        period_column="period",
        target_column="target",
        base_period="P1",
        compare_period="P2",
        aggregation="mean",
        config=FactorAnalysisConfig(n_bootstrap=3),
    )
    _assert_strict_json(res_resid)
    assert res_resid["metrics"]["nonlinear"]["test"]["r2"] > 0.90
    resid_codes = {item["code"] for item in res_resid["reliability"]["reasons"]}
    assert "HIGH_UNEXPLAINED_RESIDUAL" in resid_codes
    assert res_resid["reliability"]["status"] != "reliable"


def test_mean_pairwise_spearman_all_zero_vectors_returns_zero() -> None:
    zeros = [np.zeros(4, dtype=float), np.zeros(4, dtype=float), np.zeros(4, dtype=float)]
    assert _mean_pairwise_spearman(zeros) == 0.0


def test_detect_nonlinear_pattern_edge_cases_and_validation() -> None:
    # 1 точка на сетке и плоская PDP.
    res_one = detect_nonlinear_pattern(np.array([5.0, 5.0]), np.array([10.0]), np.array([0.0, 0.0]), np.array([5.0]))
    assert res_one["pattern_type"] == "linear"
    assert len(res_one["curve_points"]) == 1

    # 2 точки на сетке.
    res_two = detect_nonlinear_pattern(
        np.array([1.0, 2.0]), np.array([3.0, 6.0]), np.array([1.0, 2.0]), np.array([1.0, 2.0])
    )
    assert res_two["pattern_type"] == "linear"

    # Константный x при плоской PDP.
    res_flat = detect_nonlinear_pattern(
        np.full(10, 3.0), np.full(5, 7.0), np.zeros(10), np.linspace(1.0, 5.0, 5)
    )
    assert res_flat["pattern_type"] == "linear"
    assert res_flat["nonlinearity_score"] == 0.0

    # Неконечные значения grid_x или pdp_y -> ValueError.
    with pytest.raises(ValueError):
        detect_nonlinear_pattern(
            np.array([1.0, 2.0]), np.array([1.0, np.nan]), np.array([0.0, 0.0]), np.array([1.0, 2.0])
        )
    with pytest.raises(ValueError):
        detect_nonlinear_pattern(
            np.array([1.0, 2.0]), np.array([1.0, 2.0]), np.array([0.0, 0.0]), np.array([1.0, np.inf])
        )


def test_quantify_interactions_subsampling_and_validation() -> None:
    rng = np.random.default_rng(905)
    n_sample = 40
    x_df = pd.DataFrame(
        {
            "cat": pd.Series(["A"] * 18 + ["B"] * 18 + [None] * 4),
            "num": rng.uniform(0.0, 10.0, size=n_sample),
        }
    )
    siv = np.zeros((n_sample, 2, 2), dtype=float)
    # Для категории "A" сильный положительный эффект num, для "B" слабый.
    is_a = (x_df["cat"] == "A").to_numpy()
    siv[:, 1, 1] = 2.0 * x_df["num"].to_numpy()
    siv[:, 0, 1] = np.where(is_a, 5.0 * x_df["num"].to_numpy(), -1.0 * x_df["num"].to_numpy())
    siv[:, 1, 0] = siv[:, 0, 1]

    mask_base = np.array([True] * 20 + [False] * 20)
    mask_compare = ~mask_base

    # Режим mean и режим sum при подвыборке (n_base_total=100, n_compare_total=150 > n_sample).
    res_mean = quantify_interactions(
        x_df,
        siv,
        feature_names=["cat", "num"],
        period_mask_base=mask_base,
        period_mask_compare=mask_compare,
        aggregation="mean",
        n_base_total=100,
        n_compare_total=150,
        categorical_features={"cat"},
    )
    res_sum = quantify_interactions(
        x_df,
        siv,
        feature_names=["cat", "num"],
        period_mask_base=mask_base,
        period_mask_compare=mask_compare,
        aggregation="sum",
        n_base_total=100,
        n_compare_total=150,
        categorical_features={"cat"},
    )
    assert len(res_mean) == 1 and len(res_sum) == 1
    assert res_mean[0]["feature_a"] == "cat"
    assert res_mean[0]["feature_b"] == "num"
    cat_names = {c["category"] for c in res_mean[0]["category_effects"]}
    assert "__MISSING__" in cat_names
    assert "None" not in cat_names
    assert res_sum[0]["local_interaction_delta"] != res_mean[0]["local_interaction_delta"]

    # Валидация несовпадающих размеров тензора и масок.
    with pytest.raises(ValueError):
        quantify_interactions(
            x_df,
            siv[:10],
            feature_names=["cat", "num"],
            period_mask_base=mask_base,
            period_mask_compare=mask_compare,
            aggregation="mean",
            n_base_total=20,
            n_compare_total=20,
        )
    with pytest.raises(ValueError):
        quantify_interactions(
            x_df,
            siv,
            feature_names=["cat", "num"],
            period_mask_base=mask_base[:10],
            period_mask_compare=mask_compare,
            aggregation="mean",
            n_base_total=20,
            n_compare_total=20,
        )

