from __future__ import annotations

from typing import Any

from app.factor_analysis.fact_checker import (
    extract_allowed_facts,
    verify_explanation_facts,
)


def _sample_factor_result(reliability_status: str = "reliable") -> dict[str, Any]:
    """Собрать синтетический результат факторного анализа для тестов факт-чекера."""
    return {
        "meta": {
            "method": "lightgbm_treeshap",
            "period_column": "period",
            "target_column": "npv",
            "entity_id_column": "deal_id",
            "base_period": "2025-01-15",
            "compare_period": "2025-02-15",
            "aggregation": "sum",
            "n_total": 120,
            "n_base": 60,
            "n_compare": 60,
            "n_train": 96,
            "n_test": 24,
            "periods": ["2025-01-15", "2025-02-15"],
            "usable_features": ["x1", "rate_1y", "segment"],
            "column_metadata": {
                "x1": {"label": "Ставка кредита", "unit": "%"},
                "rate_1y": {"label": "Кривая 1Y", "unit": "%"},
            },
        },
        "summary": {
            "base_value": 10_000.0,
            "compare_value": 11_250.50,
            "actual_delta": 1_250.50,
            "explained_delta": 1_030.50,
            "volume_base_effect": 0.0,
            "unexplained_residual": 220.0,
            "explained_share": 0.82407,
            "residual_share": 0.17593,
        },
        "metrics": {
            "nonlinear": {
                "train": {"r2": 0.94, "mae": 12.5, "rmse": 18.2},
                "test": {"r2": 0.86, "mae": 19.4, "rmse": 25.1},
            },
            "baseline": {
                "train": {"r2": 0.71, "mae": 32.0, "rmse": 41.5},
                "test": {"r2": 0.65, "mae": 35.2, "rmse": 44.0},
            },
        },
        "global_importance": [
            {
                "feature": "x1",
                "label": "Ставка кредита",
                "feature_type": "numeric",
                "mean_abs_shap": 24.5,
                "shap_share": 0.61,
                "perm_importance_mean": 0.48,
                "perm_importance_std": 0.04,
                "pearson": 0.72,
                "spearman": 0.75,
            },
            {
                "feature": "rate_1y",
                "label": "Кривая 1Y",
                "feature_type": "numeric",
                "mean_abs_shap": 15.6,
                "shap_share": 0.39,
                "perm_importance_mean": 0.29,
                "perm_importance_std": 0.03,
                "pearson": -0.45,
                "spearman": -0.48,
            },
        ],
        "local_attribution": [
            {
                "feature": "x1",
                "label": "Ставка кредита",
                "feature_type": "numeric",
                "contribution": 15.0,
                "contribution_share": 0.012,
                "abs_contribution_share": 0.60,
                "base_mean_shap": 1.5,
                "compare_mean_shap": 1.75,
                "base_mean_value": 8.5,
                "compare_mean_value": 10.2,
                "ci_low": -2.5,
                "ci_high": 28.0,
                "sign_stability": 0.90,
            },
            {
                "feature": "rate_1y",
                "label": "Кривая 1Y",
                "feature_type": "numeric",
                "contribution": -10.0,
                "contribution_share": -0.008,
                "abs_contribution_share": 0.40,
                "base_mean_shap": -0.5,
                "compare_mean_shap": -0.67,
                "base_mean_value": 11.0,
                "compare_mean_value": 14.0,
                "ci_low": -18.0,
                "ci_high": -3.0,
                "sign_stability": 0.95,
            },
        ],
        "entity_bridge": {
            "existing_count": 55,
            "new_count": 5,
            "exited_count": 5,
            "existing_entities_delta": 1_100.50,
            "new_entities_delta": 250.0,
            "exited_entities_delta": -100.0,
            "top_movers": [
                {
                    "entity_id": "CR-0001",
                    "status": "existing",
                    "base_target": 500.0,
                    "compare_target": 620.0,
                    "delta_target": 120.0,
                    "top_drivers": [{"feature": "x1", "delta_shap": 95.0}],
                }
            ],
        },
        "nonlinear_patterns": [
            {
                "feature": "x1",
                "label": "Ставка кредита",
                "pattern_type": "threshold",
                "nonlinearity_score": 0.38,
                "linear_r2": 0.62,
                "best_fit_r2": 0.93,
                "threshold_or_turning_point": 9.5,
                "left_slope": 1.2,
                "right_slope": 8.4,
            }
        ],
        "interactions": [
            {
                "feature_a": "x1",
                "feature_b": "rate_1y",
                "mean_abs_interaction": 4.2,
                "interaction_share": 0.52,
                "local_interaction_delta": 35.0,
                "threshold_a": 9.0,
                "effect_at_low_a": 0.8,
                "effect_at_high_a": 3.6,
            }
        ],
        "stability": {
            "n_bootstrap": 10,
            "rank_stability": 0.88,
            "param_rank_stability": 0.91,
            "cross_period_r2": None,
        },
        "reliability": {
            "status": reliability_status,
            "confidence_score": 0.87 if reliability_status == "reliable" else 0.25,
            "reasons": [
                {
                    "code": "TEST_REASON",
                    "severity": "info" if reliability_status == "reliable" else "error",
                    "message": "Диагностика модели завершена.",
                }
            ],
            "limitations": [
                "Статистическая оценка вкладов не доказывает причинность.",
            ],
        },
        "baseline_comparison": {
            "r2_gain": 0.21,
            "mae_reduction_pct": 44.89,
            "nonlinear": {"test": {"r2": 0.86, "mae": 19.4, "rmse": 25.1}},
            "linear_ridge": {"test": {"r2": 0.65, "mae": 35.2, "rmse": 44.0}},
            "linear_local_attribution": [
                {"feature": "x1", "contribution": 11.0},
            ],
            "missed_by_linear": [],
        },
    }


def test_extract_allowed_facts_collects_numeric_paths_and_percent_forms() -> None:
    result = _sample_factor_result()
    facts = extract_allowed_facts(result)

    paths = {item["source_path"] for item in facts}
    assert "summary.actual_delta" in paths
    assert "local_attribution[0].contribution" in paths
    assert "metrics.nonlinear.test.r2" in paths

    # Доли и метрики R2 должны присутствовать и в процентном масштабе (* 100).
    explained_entries = [item for item in facts if item["source_path"] == "summary.explained_share"]
    assert any(abs(item["value"] - 0.82407) < 1e-6 for item in explained_entries)
    assert any(abs(item["value"] - 82.407) < 1e-4 and item["is_percent_scaled"] for item in explained_entries)


def test_verify_valid_russian_text_with_formatted_numbers_and_ignored_tokens() -> None:
    result = _sample_factor_result("reliable")
    text = (
        "1. За период с 2025-01-15 по 15.02.2025 фактическое изменение NPV составило +1 250,50 "
        "(объяснено 82,4%, остаток 220.0).\n"
        "2. Качество модели: R2 = 0,86 на тесте, прирост к линейной модели +0,21, снижение MAE на 44,9%.\n"
        "3. Признак x1 (Ставка кредита) дал вклад +15,0 (доверительный интервал [-2,5; +28,0], "
        "устойчивость знака 90%). Признак rate_1y (кривая 1Y и 10Y) дал вклад -10,0.\n"
        "4. Крупнейшая сделка CR-0001 выросла на +120,0."
    )

    report = verify_explanation_facts(text, result)

    assert report["status"] == "passed", report
    assert report["unverified_claims"] == []
    assert report["sign_mismatches"] == []
    assert report["reliability_warning_present"] is True
    assert report["checked_numbers_count"] >= 8
    assert report["verified_count"] == report["checked_numbers_count"]

    by_path = {claim["matched_source_path"]: claim for claim in report["verified_claims"]}
    assert "summary.actual_delta" in by_path
    assert "summary.explained_share" in by_path
    assert "local_attribution[0].contribution" in by_path
    assert "local_attribution[1].contribution" in by_path
    assert "entity_bridge.top_movers[0].delta_target" in by_path


def test_verify_detects_hallucinated_number() -> None:
    result = _sample_factor_result("reliable")
    text = (
        "Фактическое изменение составило +1 250,50, однако дополнительный скрытый эффект "
        "достиг 999.42 по оценке модели."
    )

    report = verify_explanation_facts(text, result)

    assert report["status"] == "failed"
    assert len(report["unverified_claims"]) == 1
    assert abs(report["unverified_claims"][0]["parsed_value"] - 999.42) < 1e-6
    assert report["issues"]


def test_verify_detects_sign_mismatch_on_factor_contribution() -> None:
    result = _sample_factor_result("reliable")
    text = (
        "Фактическое изменение составило +1 250,50. "
        "Вклад фактора x1 (Ставка кредита) составил -15,0."
    )

    report = verify_explanation_facts(text, result)

    assert report["status"] == "failed"
    assert len(report["sign_mismatches"]) >= 1
    mismatch = report["sign_mismatches"][0]
    assert mismatch["source_path"] == "local_attribution[0].contribution"
    assert mismatch["parsed_value"] == -15.0
    assert mismatch["expected_value"] == 15.0


def test_verify_detects_sign_mismatch_on_summary_actual_delta() -> None:
    result = _sample_factor_result("reliable")
    text = "Фактическое изменение цели составило -1 250,50 при R2 = 0,86."

    report = verify_explanation_facts(text, result)

    assert report["status"] == "failed"
    assert any(item["source_path"] == "summary.actual_delta" for item in report["sign_mismatches"])


def test_verify_requires_reliability_warning_for_unstable_and_insufficient_data() -> None:
    for bad_status in ("unstable", "insufficient_data"):
        result = _sample_factor_result(bad_status)

        text_without_warning = "Фактическое изменение составило +1 250,50. Фактор x1 дал +15,0."
        failed_report = verify_explanation_facts(text_without_warning, result)
        assert failed_report["status"] == "failed"
        assert failed_report["reliability_warning_present"] is False
        assert failed_report["issues"]

        text_with_warning = (
            "Предупреждение: модель неустойчива и данных недостаточно, результаты имеют высокую "
            "неопределённость и ограничения модели. Фактическое изменение составило +1 250,50."
        )
        passed_report = verify_explanation_facts(text_with_warning, result)
        assert passed_report["reliability_warning_present"] is True
        assert passed_report["status"] == "passed", passed_report


def test_small_number_adaptive_tolerance_and_zero_non_absorption() -> None:
    result = _sample_factor_result("reliable")
    result["baseline_comparison"]["r2_gain"] = 0.04
    result["summary"]["volume_base_effect"] = 0.0
    result["stability"]["rank_stability"] = 0.25
    result["global_importance"][1]["perm_importance_mean"] = 0.19

    # 0.29 не должно проходить по допуску против 0.25.
    bad_small = verify_explanation_facts("Устойчивость ранжирования равна 0.29.", result)
    assert bad_small["status"] == "failed"
    assert any(abs(item["parsed_value"] - 0.29) < 1e-6 for item in bad_small["unverified_claims"])

    # 0.0 не должно поглощать ненулевое 0.02 (когда в фактах нет 0.02).
    bad_zero = verify_explanation_facts("Скрытый коэффициент составил 0.02.", result)
    assert bad_zero["status"] == "failed"
    assert any(abs(item["parsed_value"] - 0.02) < 1e-6 for item in bad_zero["unverified_claims"])

    # Смена знака на малой метрике r2_gain (+0.04 -> -0.04) должна ловиться.
    bad_small_sign = verify_explanation_facts("Прирост R2 к линейной модели составил -0.04.", result)
    assert bad_small_sign["status"] == "failed"
    assert any(item["source_path"] == "baseline_comparison.r2_gain" for item in bad_small_sign["sign_mismatches"])


def test_strict_fact_scoping_excludes_curve_points_and_enforces_percent_and_count_typing() -> None:
    result = _sample_factor_result("reliable")
    result["nonlinear_patterns"][0]["curve_points"] = [
        {"x": 4.321, "pdp_y": 333.33, "mean_shap": 77.77},
    ]
    result["artifacts"] = {"size_bytes": 44444}
    result["meta"]["column_metadata"]["x1"]["custom_code"] = 55555

    facts = extract_allowed_facts(result)
    paths = {item["source_path"] for item in facts}
    assert not any("curve_points" in path for path in paths)
    assert not any("artifacts" in path for path in paths)
    assert not any("column_metadata" in path for path in paths)

    # Числа из curve_points не должны проходить верификацию.
    curve_report = verify_explanation_facts("Эффект составил 333.33.", result)
    assert curve_report["status"] == "failed"
    assert any(abs(item["parsed_value"] - 333.33) < 1e-6 for item in curve_report["unverified_claims"])

    # Процентный токен 60% не должен матчиться на meta.n_base=60 (is_count) когда нет 60% доли.
    result["local_attribution"][0]["abs_contribution_share"] = 0.55
    result["local_attribution"][1]["abs_contribution_share"] = 0.45
    pct_vs_count = verify_explanation_facts("Доля фактора составила 60%.", result)
    assert pct_vs_count["status"] == "failed"
    assert any(item["text_token"] == "60%" for item in pct_vs_count["unverified_claims"])

    # Подписанный или дробный токен не должен матчиться на целочисленный счётчик meta.n_base=60.
    signed_vs_count = verify_explanation_facts("Сдвиг составил +60.", result)
    assert signed_vs_count["status"] == "failed"
    assert any(item["text_token"] == "+60" for item in signed_vs_count["unverified_claims"])

    float_vs_count = verify_explanation_facts("Сдвиг составил 60.0.", result)
    assert float_vs_count["status"] == "failed"
    assert any(item["text_token"] == "60.0" for item in float_vs_count["unverified_claims"])

    # Колонка с единицей измерения '%' в column_metadata может цитироваться с '%'.
    unit_pct = verify_explanation_facts(
        "Средняя ставка кредита выросла с 8.5% до 10.2%.",
        result,
        column_metadata={"x1": {"label": "Ставка кредита", "unit": "%"}},
    )
    assert unit_pct["status"] == "passed", unit_pct


def test_negation_aware_reliability_warning_blocks_bypass() -> None:
    for bad_status in ("unstable", "insufficient_data"):
        result = _sample_factor_result(bad_status)
        bypass_ru = (
            "Нет нестабильности, ограничений модели нет, рисков отказа нет. "
            "Фактическое изменение составило +1 250,50."
        )
        report_ru = verify_explanation_facts(bypass_ru, result)
        assert report_ru["reliability_warning_present"] is False, report_ru
        assert report_ru["status"] == "failed"

        bypass_en = "The model is not unstable and has no limitations. Actual delta is +1250.50."
        report_en = verify_explanation_facts(bypass_en, result)
        assert report_en["reliability_warning_present"] is False, report_en
        assert report_en["status"] == "failed"

    # Для insufficient_data фраза только про неустойчивость без упоминания нехватки данных недостаточна.
    insuff_result = _sample_factor_result("insufficient_data")
    wrong_warning = "Модель неустойчива. Фактическое изменение составило +1 250,50."
    report_wrong = verify_explanation_facts(wrong_warning, insuff_result)
    assert report_wrong["reliability_warning_present"] is False
    assert report_wrong["status"] == "failed"


def test_verbal_sign_flip_detection_and_non_contribution_context_protection() -> None:
    result = _sample_factor_result("reliable")
    result["nonlinear_patterns"][0]["left_slope"] = -15.0

    # Словесная инверсия знака: x1.contribution = +15.0, но текст утверждает "снизил на 15,0".
    flip_pos = verify_explanation_facts("Фактор x1 снизил NPV на 15,0.", result)
    assert flip_pos["status"] == "failed"
    assert any(item["source_path"] == "local_attribution[0].contribution" for item in flip_pos["sign_mismatches"])

    # Словесная инверсия знака: rate_1y.contribution = -10.0, но текст утверждает "увеличил на 10,0".
    flip_neg = verify_explanation_facts("Фактор rate_1y увеличил NPV на 10,0.", result)
    assert flip_neg["status"] == "failed"
    assert any(item["source_path"] == "local_attribution[1].contribution" for item in flip_neg["sign_mismatches"])

    # Упоминание отрицательного left_slope (-15.0) рядом с x1 не должно считаться ошибкой знака вклада.
    slope_ok = verify_explanation_facts(
        "Признак x1 имеет пороговый эффект: наклон слева -15.0, справа 8.4.",
        result,
    )
    assert slope_ok["status"] == "passed", slope_ok
    assert slope_ok["sign_mismatches"] == []


def test_numeric_entity_id_and_period_contextual_handling() -> None:
    result = _sample_factor_result("reliable")
    result["meta"]["base_period"] = "202501"
    result["meta"]["compare_period"] = "202502"
    result["meta"]["periods"] = ["202501", "202502"]
    result["entity_bridge"]["top_movers"][0]["entity_id"] = "77042"

    # В контексте периодов и сущностей числовые ID не вызывают ложных ошибок.
    valid_text = (
        "Динамика показателя с 202501 по 202502: фактическое изменение +1 250,50.\n"
        "- 77042 (existing): 500.00 -> 620.00, дельта +120.00.\n"
        "Сделка 77042 внесла вклад +120.00."
    )
    ok_report = verify_explanation_facts(valid_text, result)
    assert ok_report["status"] == "passed", ok_report

    # Вне контекста сущности/периода те же числа не должны проходить как метрики.
    bad_entity_metric = verify_explanation_facts("Дополнительная прибыль составила 77042.", result)
    assert bad_entity_metric["status"] == "failed"
    assert any(item["text_token"] == "77042" for item in bad_entity_metric["unverified_claims"])

    bad_period_metric = verify_explanation_facts("Дополнительная прибыль составила 202501.", result)
    assert bad_period_metric["status"] == "failed"
    assert any(item["text_token"] == "202501" for item in bad_period_metric["unverified_claims"])


def test_english_thousands_headings_scientific_separate_numbers_and_unmasked_hallucinations() -> None:
    result = _sample_factor_result("reliable")
    result["nonlinear_patterns"][0]["left_slope"] = 0.0015

    valid_text = (
        "### 1. Обзор динамики\n"
        "1) Базовое значение составило 10,000, изменение составило +1,250.50.\n"
        "## 2) Детализация нелинейности\n"
        "2) Наклон слева составил 1.5e-3 при R2 = 0.86."
    )
    ok_report = verify_explanation_facts(valid_text, result)
    assert ok_report["status"] == "passed", ok_report

    # Раздельные числа "2 3" не должны склеиваться в одно число и проверяются отдельно.
    sep_report = verify_explanation_facts("Найдено 2 3 эффекта.", result)
    assert sep_report["checked_numbers_count"] == 2
    assert sep_report["status"] == "failed"
    assert any(item["parsed_value"] == 2.0 for item in sep_report["unverified_claims"])

    sep_two_bad = verify_explanation_facts("Найдено 7 13 эффекта.", result)
    assert sep_two_bad["checked_numbers_count"] == 2
    unverified_vals = {item["parsed_value"] for item in sep_two_bad["unverified_claims"]}
    assert {7.0, 13.0}.issubset(unverified_vals)

    # Дефисные галлюцинации вроде NPV-999 и delta-500 не должны маскироваться как идентификаторы.
    result["entity_bridge"]["top_movers"][0]["base_target"] = 410.0
    hyphen_report = verify_explanation_facts(
        "Отклонение NPV-999 и сдвиг delta-500 искажают картину.",
        result,
    )
    assert hyphen_report["status"] == "failed"
    unverified_vals = {item["parsed_value"] for item in hyphen_report["unverified_claims"]}
    assert 999.0 in unverified_vals
    assert 500.0 in unverified_vals

