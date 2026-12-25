from __future__ import annotations

import math
from typing import Any, Literal

import numpy as np
import pandas as pd


PatternType = Literal[
    "linear",
    "threshold",
    "saturation",
    "u_shape",
    "inverted_u",
    "regime_shift",
    "nonlinear_complex",
]

_KNOT_QUANTILES = (0.15, 0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.85)
_INTERACTION_QUANTILES = (0.25, 0.35, 0.50, 0.65, 0.75)


def _r2_1d(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    ss_tot = float(np.sum((y_true - np.mean(y_true)) ** 2))
    if ss_tot <= 1e-12:
        return 1.0
    ss_res = float(np.sum((y_true - y_pred) ** 2))
    value = 1.0 - (ss_res / ss_tot)
    if not math.isfinite(value):
        return 0.0
    return float(max(-1.0, min(1.0, value)))


def _ols_slope(x: np.ndarray, y: np.ndarray) -> float:
    if len(x) < 2:
        return 0.0
    x_centered = x - float(np.mean(x))
    denom = float(np.dot(x_centered, x_centered))
    if denom <= 1e-12:
        return 0.0
    slope = float(np.dot(x_centered, y - float(np.mean(y))) / denom)
    return slope if math.isfinite(slope) else 0.0


def _fit_linear(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    design = np.column_stack([np.ones(len(x), dtype=float), x])
    coef, _, _, _ = np.linalg.lstsq(design, y, rcond=None)
    pred = design @ coef
    return float(coef[1]), _r2_1d(y, pred)


def _fit_quadratic(x: np.ndarray, y: np.ndarray) -> tuple[float, float | None, float, float, float]:
    """Аппроксимировать квадратичную кривую в стандартизованных координатах (инвариантно к масштабу x)."""
    if len(x) < 3:
        return 0.0, None, 0.0, 0.0, 0.0
    x_mean = float(np.mean(x))
    x_std = float(np.std(x))
    if x_std <= 1e-12:
        return 0.0, None, 0.0, 0.0, 0.0
    u = (x - x_mean) / x_std
    design = np.column_stack([np.ones(len(x), dtype=float), u, u ** 2])
    coef, _, _, _ = np.linalg.lstsq(design, y, rcond=None)
    pred = design @ coef
    r2 = _r2_1d(y, pred)

    # Вершину и граничные производные вычисляем напрямую из стандартизованных коэффициентов.
    quad_coef = float(coef[2])
    lin_coef = float(coef[1])
    vertex = (
        float(x_mean - (lin_coef * x_std) / (2.0 * quad_coef))
        if abs(quad_coef) > 1e-12
        else None
    )
    u_left = float(u[0])
    u_right = float(u[-1])
    left_deriv = float((lin_coef + 2.0 * quad_coef * u_left) / x_std)
    right_deriv = float((lin_coef + 2.0 * quad_coef * u_right) / x_std)
    return quad_coef, vertex, left_deriv, right_deriv, r2


def _candidate_knots(x_values: np.ndarray, grid_x: np.ndarray) -> list[float]:
    if len(grid_x) < 4:
        return []
    low_bound = float(grid_x[1])
    high_bound = float(grid_x[-2])
    if high_bound <= low_bound:
        return []

    raw_knots: list[float] = []
    if len(x_values) >= 4:
        raw_knots.extend(float(q) for q in np.quantile(x_values, _KNOT_QUANTILES))
    raw_knots.extend(float(val) for val in grid_x[2:-2])

    unique_knots = sorted({round(k, 8) for k in raw_knots if low_bound < k < high_bound})
    return unique_knots


def _fit_piecewise_hinge(
    grid_x: np.ndarray,
    pdp_y: np.ndarray,
    knots: list[float],
) -> tuple[float | None, float, float, float]:
    best_r2 = -1.0
    best_knot: float | None = None
    best_left_slope = 0.0
    best_right_slope = 0.0

    for knot in knots:
        hinge = np.maximum(0.0, grid_x - knot)
        if np.std(hinge) <= 1e-12:
            continue
        design = np.column_stack([np.ones(len(grid_x), dtype=float), grid_x, hinge])
        coef, _, _, _ = np.linalg.lstsq(design, pdp_y, rcond=None)
        pred = design @ coef
        r2 = _r2_1d(pdp_y, pred)
        if r2 > best_r2:
            best_r2 = r2
            best_knot = float(knot)
            best_left_slope = float(coef[1])
            best_right_slope = float(coef[1] + coef[2])

    if best_knot is None:
        return None, 0.0, 0.0, 0.0
    return best_knot, best_left_slope, best_right_slope, best_r2


def _fit_step_jump(
    grid_x: np.ndarray,
    pdp_y: np.ndarray,
    knots: list[float],
) -> tuple[float | None, float, float]:
    best_r2 = -1.0
    best_knot: float | None = None
    best_jump = 0.0

    for knot in knots:
        indicator = (grid_x >= knot).astype(float)
        if np.std(indicator) <= 1e-12:
            continue
        design = np.column_stack([np.ones(len(grid_x), dtype=float), indicator])
        coef, _, _, _ = np.linalg.lstsq(design, pdp_y, rcond=None)
        pred = design @ coef
        r2 = _r2_1d(pdp_y, pred)
        if r2 > best_r2:
            best_r2 = r2
            best_knot = float(knot)
            best_jump = float(coef[1])

    if best_knot is None:
        return None, 0.0, 0.0
    return best_knot, best_jump, best_r2


def _compute_mean_shap_on_grid(
    x_values: np.ndarray,
    shap_values: np.ndarray,
    grid_x: np.ndarray,
) -> np.ndarray:
    """Агрегировать среднее значение SHAP по ближайшим узлам сетки без пустых NaN."""
    n_grid = len(grid_x)
    if n_grid == 0:
        return np.array([], dtype=float)
    if len(x_values) == 0 or len(shap_values) == 0:
        return np.zeros(n_grid, dtype=float)

    if n_grid == 1:
        return np.array([float(np.mean(shap_values))], dtype=float)

    midpoints = 0.5 * (grid_x[:-1] + grid_x[1:])
    bin_indices = np.searchsorted(midpoints, x_values)

    sums = np.zeros(n_grid, dtype=float)
    counts = np.zeros(n_grid, dtype=int)
    for idx_bin, s_val in zip(bin_indices, shap_values, strict=True):
        sums[int(idx_bin)] += float(s_val)
        counts[int(idx_bin)] += 1

    valid = counts > 0
    if not np.any(valid):
        return np.zeros(n_grid, dtype=float)

    means = np.zeros(n_grid, dtype=float)
    means[valid] = sums[valid] / counts[valid]
    if not np.all(valid):
        means[~valid] = np.interp(grid_x[~valid], grid_x[valid], means[valid])
    return means


def _build_pattern_summary(
    feature_name: str,
    pattern_type: PatternType,
    threshold: float | None,
    left_slope: float,
    right_slope: float,
    linear_r2: float,
) -> str:
    prefix = f"Признак '{feature_name}'" if feature_name else "Признак"
    if pattern_type == "linear":
        direction = "возрастает" if left_slope > 0 else "убывает" if left_slope < 0 else "практически не меняется"
        return f"{prefix} влияет близко к линейному (R2={linear_r2:.2f}): отклик {direction} с наклоном {left_slope:.3g}."
    if pattern_type == "threshold":
        knot_str = f"{threshold:.4g}" if threshold is not None else "порогового уровня"
        return (
            f"{prefix} демонстрирует пороговый эффект около {knot_str}: "
            f"до порога влияние слабое ({left_slope:.3g}), после порога усиливается ({right_slope:.3g})."
        )
    if pattern_type == "saturation":
        knot_str = f"{threshold:.4g}" if threshold is not None else "уровня насыщения"
        return (
            f"{prefix} демонстрирует эффект насыщения после {knot_str}: "
            f"начальный наклон {left_slope:.3g} замедляется до {right_slope:.3g}."
        )
    if pattern_type == "u_shape":
        knot_str = f"{threshold:.4g}" if threshold is not None else "центра диапазона"
        return (
            f"{prefix} имеет U-образную зависимость с минимумом около {knot_str}: "
            f"слева отклик снижается ({left_slope:.3g}), справа растёт ({right_slope:.3g})."
        )
    if pattern_type == "inverted_u":
        knot_str = f"{threshold:.4g}" if threshold is not None else "центра диапазона"
        return (
            f"{prefix} имеет перевёрнутую U-образную зависимость с максимумом около {knot_str}: "
            f"слева отклик растёт ({left_slope:.3g}), справа снижается ({right_slope:.3g})."
        )
    if pattern_type == "regime_shift":
        knot_str = f"{threshold:.4g}" if threshold is not None else "точки перелома"
        return (
            f"{prefix} демонстрирует смену режима около {knot_str}: "
            f"наклон меняется с {left_slope:.3g} на {right_slope:.3g}."
        )
    return (
        f"{prefix} имеет сложную нелинейную зависимость (линейный R2={linear_r2:.2f}), "
        f"не сводимую к простой линейной или одноузловой кривой."
    )


def detect_nonlinear_pattern(
    x_values: np.ndarray,
    pdp_y: np.ndarray,
    shap_values: np.ndarray,
    grid_x: np.ndarray,
    *,
    feature_name: str = "",
) -> dict[str, Any]:
    """Классифицировать форму нелинейного влияния числового признака по кривой PDP и SHAP.

    Args:
        x_values: Одномерный массив наблюдаемых значений числового признака без пропусков.
        pdp_y: Одномерный массив значений кривой частичной зависимости (PDP) на `grid_x`.
        shap_values: Одномерный массив SHAP-значений признака, соответствующий `x_values`.
        grid_x: Отсортированная сетка значений признака, на которой вычислен `pdp_y`.
        feature_name: Название признака для формирования текстового резюме.

    Returns:
        Словарь с типом паттерна, оценкой нелинейности, метриками аппроксимации,
        точкой перелома/порога, наклонами, точками кривой и русскоязычным описанием.
    """
    x_arr = np.asarray(x_values, dtype=float)
    pdp_arr = np.asarray(pdp_y, dtype=float)
    shap_arr = np.asarray(shap_values, dtype=float)
    grid_arr = np.asarray(grid_x, dtype=float)

    if len(grid_arr) != len(pdp_arr):
        raise ValueError("Длины grid_x и pdp_y должны совпадать")
    if len(x_arr) != len(shap_arr):
        raise ValueError("Длины x_values и shap_values должны совпадать")
    if len(grid_arr) == 0:
        raise ValueError("Сетка grid_x не должна быть пустой")
    if not np.isfinite(grid_arr).all():
        raise ValueError("Сетка grid_x содержит неконечные значения (NaN/Inf)")
    if not np.isfinite(pdp_arr).all():
        raise ValueError("Значения pdp_y содержат неконечные значения (NaN/Inf)")

    finite_mask = np.isfinite(x_arr) & np.isfinite(shap_arr)
    x_clean = x_arr[finite_mask]
    shap_clean = shap_arr[finite_mask]

    order = np.argsort(grid_arr)
    grid_sorted = grid_arr[order]
    pdp_sorted = pdp_arr[order]
    mean_shap_grid = _compute_mean_shap_on_grid(x_clean, shap_clean, grid_sorted)

    curve_points = [
        {"x": float(gx), "pdp_y": float(gy), "mean_shap": float(ms)}
        for gx, gy, ms in zip(grid_sorted, pdp_sorted, mean_shap_grid, strict=True)
    ]

    pdp_std = float(np.std(pdp_sorted))
    pdp_range = float(np.max(pdp_sorted) - np.min(pdp_sorted))
    if len(grid_sorted) < 2 or pdp_std <= 1e-12 or pdp_range <= 1e-12:
        summary = _build_pattern_summary(feature_name, "linear", None, 0.0, 0.0, 1.0)
        return {
            "pattern_type": "linear",
            "nonlinearity_score": 0.0,
            "linear_r2": 1.0,
            "best_fit_r2": 1.0,
            "threshold_or_turning_point": None,
            "left_slope": 0.0,
            "right_slope": 0.0,
            "curve_points": curve_points,
            "summary": summary,
        }

    lin_slope, linear_r2 = _fit_linear(grid_sorted, pdp_sorted)
    quad_coef, quad_vertex, quad_left_deriv, quad_right_deriv, quad_r2 = _fit_quadratic(
        grid_sorted, pdp_sorted
    )
    knots = _candidate_knots(x_clean, grid_sorted)
    pw_knot, pw_left, pw_right, pw_r2 = _fit_piecewise_hinge(grid_sorted, pdp_sorted, knots)
    step_knot, step_jump, step_r2 = _fit_step_jump(grid_sorted, pdp_sorted, knots)

    best_fit_r2 = float(max(linear_r2, quad_r2, pw_r2, step_r2))
    nonlinearity_score = float(max(0.0, min(1.0, 1.0 - max(0.0, linear_r2))))

    x_min = float(grid_sorted[0])
    x_max = float(grid_sorted[-1])
    x_span = max(x_max - x_min, 1e-12)

    pattern_type: PatternType = "nonlinear_complex"
    turning_point: float | None = pw_knot
    left_slope = pw_left if pw_knot is not None else lin_slope
    right_slope = pw_right if pw_knot is not None else lin_slope

    # Проверяем U-образный и перевёрнутый U-образный профиль с выраженным внутренним экстремумом.
    has_interior_vertex = (
        quad_vertex is not None
        and (x_min + 0.10 * x_span) <= quad_vertex <= (x_max - 0.10 * x_span)
    )

    if quad_coef > 0.0:
        extremum_y = float(np.min(pdp_sorted))
    else:
        extremum_y = float(np.max(pdp_sorted))
    left_arm_move = abs(float(pdp_sorted[0]) - extremum_y)
    right_arm_move = abs(float(pdp_sorted[-1]) - extremum_y)
    both_arms_turn = (left_arm_move >= 0.15 * pdp_range) and (right_arm_move >= 0.15 * pdp_range)

    abs_pw_l = abs(pw_left)
    abs_pw_r = abs(pw_right)
    max_pw_slope = max(abs_pw_l, abs_pw_r, 1e-12)
    min_pw_slope = min(abs_pw_l, abs_pw_r)
    hinge_opposite = (
        pw_knot is not None
        and (pw_left * pw_right < 0.0)
        and abs_pw_l >= 0.15 * max_pw_slope
        and abs_pw_r >= 0.15 * max_pw_slope
    )
    strong_same_sign_regime_shift = (
        pw_knot is not None
        and pw_r2 >= 0.95
        and (pw_r2 - linear_r2) >= 0.025
        and (pw_left * pw_right > 0.0)
        and min_pw_slope > 0.35 * max_pw_slope
        and (max_pw_slope / max(min_pw_slope, 1e-12) >= 1.8)
    )

    if linear_r2 >= 0.985 or (
        not strong_same_sign_regime_shift
        and (linear_r2 >= 0.92 or (linear_r2 >= 0.85 and (best_fit_r2 - linear_r2) < 0.04))
    ):
        pattern_type = "linear"
        turning_point = None
        left_slope = lin_slope
        right_slope = lin_slope
    elif (
        quad_r2 >= 0.80
        and has_interior_vertex
        and both_arms_turn
        and (quad_r2 >= pw_r2 - 0.04 or (hinge_opposite and quad_r2 >= 0.85))
    ):
        pattern_type = "u_shape" if quad_coef > 0.0 else "inverted_u"
        turning_point = quad_vertex
        left_slope = pw_left if hinge_opposite else float(quad_left_deriv)
        right_slope = pw_right if hinge_opposite else float(quad_right_deriv)
    elif pw_r2 >= 0.80 and hinge_opposite:
        pattern_type = "u_shape" if pw_left < 0.0 else "inverted_u"
        turning_point = pw_knot
        left_slope = pw_left
        right_slope = pw_right
    elif step_knot is not None and step_r2 >= 0.85 and step_r2 > max(pw_r2, quad_r2) + 0.04:
        pattern_type = "threshold"
        turning_point = step_knot
        left_slope = 0.0
        right_slope = step_jump
    elif pw_knot is not None and (
        (pw_r2 >= 0.80 and (pw_r2 - linear_r2) >= 0.04) or strong_same_sign_regime_shift
    ):
        turning_point = pw_knot
        left_slope = pw_left
        right_slope = pw_right
        if abs_pw_l <= 0.35 * abs_pw_r:
            pattern_type = "threshold"
        elif abs_pw_r <= 0.40 * abs_pw_l:
            pattern_type = "saturation"
        elif (pw_left * pw_right > 0.0) and (max_pw_slope / max(min_pw_slope, 1e-12) >= 1.5):
            pattern_type = "regime_shift"
        else:
            pattern_type = "nonlinear_complex"
    elif quad_r2 >= 0.85 and (quad_r2 - linear_r2) >= 0.04:
        left_slope = float(quad_left_deriv)
        right_slope = float(quad_right_deriv)
        turning_point = pw_knot
        if abs(quad_right_deriv) <= 0.40 * max(abs(quad_left_deriv), 1e-12):
            pattern_type = "saturation"
        elif abs(quad_left_deriv) <= 0.35 * max(abs(quad_right_deriv), 1e-12):
            pattern_type = "threshold"
        else:
            pattern_type = "regime_shift"
    else:
        pattern_type = "nonlinear_complex"
        turning_point = pw_knot

    summary = _build_pattern_summary(
        feature_name,
        pattern_type,
        turning_point,
        left_slope,
        right_slope,
        linear_r2,
    )
    return {
        "pattern_type": pattern_type,
        "nonlinearity_score": nonlinearity_score,
        "linear_r2": linear_r2,
        "best_fit_r2": best_fit_r2,
        "threshold_or_turning_point": turning_point,
        "left_slope": float(left_slope),
        "right_slope": float(right_slope),
        "curve_points": curve_points,
        "summary": summary,
    }


def _conditional_effect_numeric_a(
    a_vals: np.ndarray,
    b_vals: np.ndarray | None,
    shap_b: np.ndarray,
) -> tuple[float | None, float, float, float]:
    """Оценить влияние признака B при низких и высоких значениях числового признака A."""
    valid_a = np.isfinite(a_vals)
    if b_vals is not None:
        valid_mask = valid_a & np.isfinite(b_vals) & np.isfinite(shap_b)
    else:
        valid_mask = valid_a & np.isfinite(shap_b)

    if int(np.sum(valid_mask)) < 8:
        return None, 0.0, 0.0, 0.0

    a_clean = a_vals[valid_mask]
    shap_clean = shap_b[valid_mask]
    b_clean = b_vals[valid_mask] if b_vals is not None else None

    candidates = sorted({float(q) for q in np.quantile(a_clean, _INTERACTION_QUANTILES)})
    best_threshold: float | None = None
    best_low = 0.0
    best_high = 0.0
    best_gap = -1.0

    for thr in candidates:
        low_mask = a_clean <= thr
        high_mask = a_clean > thr
        if int(np.sum(low_mask)) < 3 or int(np.sum(high_mask)) < 3:
            continue

        if b_clean is not None:
            eff_low = _ols_slope(b_clean[low_mask], shap_clean[low_mask])
            eff_high = _ols_slope(b_clean[high_mask], shap_clean[high_mask])
        else:
            eff_low = float(np.mean(np.abs(shap_clean[low_mask])))
            eff_high = float(np.mean(np.abs(shap_clean[high_mask])))

        gap = abs(eff_high - eff_low)
        if gap > best_gap:
            best_gap = gap
            best_threshold = thr
            best_low = eff_low
            best_high = eff_high

    if best_threshold is None:
        med = float(np.median(a_clean))
        return med, 0.0, 0.0, 0.0

    shap_scale = float(np.std(shap_clean)) + 1e-9
    b_scale = float(np.std(b_clean)) if b_clean is not None else 1.0
    norm_gap = best_gap * max(b_scale, 1e-9) / shap_scale
    return best_threshold, float(best_low), float(best_high), float(norm_gap)


def _conditional_effect_categorical_a(
    a_series: pd.Series,
    b_vals: np.ndarray | None,
    shap_b: np.ndarray,
) -> tuple[float, float, list[dict[str, Any]], str, str]:
    """Оценить влияние признака B в разрезе основных категорий признака A."""
    categories = a_series.where(a_series.notna(), "__MISSING__").astype(str).to_numpy()
    unique_counts = pd.Series(categories).value_counts()
    top_categories = unique_counts.index.tolist()[:5]

    category_effects: list[dict[str, Any]] = []
    for cat in top_categories:
        mask = categories == cat
        if b_vals is not None:
            valid = mask & np.isfinite(b_vals) & np.isfinite(shap_b)
            eff = _ols_slope(b_vals[valid], shap_b[valid]) if int(np.sum(valid)) >= 3 else 0.0
        else:
            valid = mask & np.isfinite(shap_b)
            eff = float(np.mean(shap_b[valid])) if int(np.sum(valid)) >= 1 else 0.0
        category_effects.append(
            {"category": str(cat), "effect": float(eff), "count": int(np.sum(mask))}
        )

    if not category_effects:
        return 0.0, 0.0, [], "", ""

    low_entry = min(category_effects, key=lambda item: item["effect"])
    high_entry = max(category_effects, key=lambda item: item["effect"])
    return (
        float(low_entry["effect"]),
        float(high_entry["effect"]),
        category_effects,
        str(low_entry["category"]),
        str(high_entry["category"]),
    )


def quantify_interactions(
    x_sample: pd.DataFrame,
    shap_interaction_values: np.ndarray,
    *,
    feature_names: list[str],
    period_mask_base: np.ndarray,
    period_mask_compare: np.ndarray,
    aggregation: Literal["sum", "mean"],
    n_base_total: int,
    n_compare_total: int,
    top_k: int = 10,
    categorical_features: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Количественно оценить попарные взаимодействия TreeSHAP (2 * внедиагональные элементы).

    Args:
        x_sample: Подвыборка признаков, на которой рассчитана матрица взаимодействий.
        shap_interaction_values: Тензор формы (n_samples, n_features, n_features).
        feature_names: Упорядоченный список имён признаков.
        period_mask_base: Булева маска строк базового периода внутри `x_sample`.
        period_mask_compare: Булева маска строк сравниваемого периода внутри `x_sample`.
        aggregation: Способ агрегации целевой метрики ("sum" или "mean").
        n_base_total: Полное число строк в базовом периоде.
        n_compare_total: Полное число строк в сравниваемом периоде.
        top_k: Максимальное число возвращаемых пар.
        categorical_features: Множество категориальных признаков.

    Returns:
        Отсортированный список словарей с глобальной и локальной оценкой взаимодействий
        и условным разбором эффекта признака B при разных значениях признака A.
    """
    n_features = len(feature_names)
    if n_features < 2 or len(x_sample) == 0:
        return []

    inter_arr = np.asarray(shap_interaction_values, dtype=float)
    n_rows = len(x_sample)
    if (
        inter_arr.ndim != 3
        or inter_arr.shape[0] != n_rows
        or inter_arr.shape[1] != n_features
        or inter_arr.shape[2] != n_features
    ):
        raise ValueError(
            f"Ожидался тензор взаимодействий ({n_rows}, {n_features}, {n_features}), получено {inter_arr.shape}"
        )
    if len(period_mask_base) != n_rows or len(period_mask_compare) != n_rows:
        raise ValueError(
            f"Длины масок периодов ({len(period_mask_base)}, {len(period_mask_compare)}) "
            f"должны совпадать с числом строк подвыборки ({n_rows})"
        )

    cat_set = categorical_features or set()
    # Полные SHAP-вклады каждого признака на подвыборке (сумма строки матрицы взаимодействий).
    total_shap = np.sum(inter_arr, axis=2)

    raw_pairs: list[tuple[int, int, float, float]] = []
    total_interaction_mass = 0.0

    for idx_i in range(n_features):
        for idx_j in range(idx_i + 1, n_features):
            pair_effect = 2.0 * inter_arr[:, idx_i, idx_j]
            mean_abs = float(np.mean(np.abs(pair_effect)))
            total_interaction_mass += mean_abs

            mean_base = float(np.mean(pair_effect[period_mask_base])) if np.any(period_mask_base) else 0.0
            mean_compare = (
                float(np.mean(pair_effect[period_mask_compare])) if np.any(period_mask_compare) else 0.0
            )
            if aggregation == "mean":
                local_delta = mean_compare - mean_base
            else:
                local_delta = (n_compare_total * mean_compare) - (n_base_total * mean_base)

            raw_pairs.append((idx_i, idx_j, mean_abs, float(local_delta)))

    raw_pairs.sort(key=lambda item: (-item[2], feature_names[item[0]], feature_names[item[1]]))

    results: list[dict[str, Any]] = []
    for idx_i, idx_j, mean_abs, local_delta in raw_pairs[:top_k]:
        if mean_abs <= 1e-12:
            continue
        name_i = feature_names[idx_i]
        name_j = feature_names[idx_j]
        i_is_cat = name_i in cat_set
        j_is_cat = name_j in cat_set

        # Выбираем ориентацию пары (feature_a, feature_b): категориальный признак ставим на роль A,
        # а для пары числовых признаков выбираем направление с более выраженным разделением режимов.
        if j_is_cat and not i_is_cat:
            a_idx, b_idx = idx_j, idx_i
        elif i_is_cat and not j_is_cat:
            a_idx, b_idx = idx_i, idx_j
        elif not i_is_cat and not j_is_cat:
            vals_i = pd.to_numeric(x_sample[name_i], errors="coerce").to_numpy(dtype=float)
            vals_j = pd.to_numeric(x_sample[name_j], errors="coerce").to_numpy(dtype=float)
            _, _, _, gap_ij = _conditional_effect_numeric_a(vals_i, vals_j, total_shap[:, idx_j])
            _, _, _, gap_ji = _conditional_effect_numeric_a(vals_j, vals_i, total_shap[:, idx_i])
            if gap_ji > gap_ij * 1.05:
                a_idx, b_idx = idx_j, idx_i
            else:
                a_idx, b_idx = idx_i, idx_j
        else:
            a_idx, b_idx = idx_i, idx_j

        feat_a = feature_names[a_idx]
        feat_b = feature_names[b_idx]
        a_is_cat = feat_a in cat_set
        b_is_cat = feat_b in cat_set

        b_numeric = (
            None
            if b_is_cat
            else pd.to_numeric(x_sample[feat_b], errors="coerce").to_numpy(dtype=float)
        )
        shap_b = total_shap[:, b_idx]

        category_effects: list[dict[str, Any]] | None = None
        if a_is_cat:
            threshold_a = None
            eff_low, eff_high, category_effects, low_cat, high_cat = _conditional_effect_categorical_a(
                x_sample[feat_a], b_numeric, shap_b
            )
            summary = (
                f"Взаимодействие '{feat_a}' и '{feat_b}': влияние '{feat_b}' минимально в категории "
                f"'{low_cat}' ({eff_low:.3g}) и максимально в категории '{high_cat}' ({eff_high:.3g})."
            )
        else:
            a_numeric = pd.to_numeric(x_sample[feat_a], errors="coerce").to_numpy(dtype=float)
            threshold_a, eff_low, eff_high, _ = _conditional_effect_numeric_a(a_numeric, b_numeric, shap_b)
            thr_text = f"{threshold_a:.4g}" if threshold_a is not None else "медианы"
            summary = (
                f"Взаимодействие '{feat_a}' и '{feat_b}': при '{feat_a}' <= {thr_text} эффект '{feat_b}' "
                f"составляет {eff_low:.3g}, а при '{feat_a}' > {thr_text} изменяется до {eff_high:.3g}."
            )

        share = float(mean_abs / total_interaction_mass) if total_interaction_mass > 1e-12 else 0.0
        results.append(
            {
                "feature_a": feat_a,
                "feature_b": feat_b,
                "mean_abs_interaction": mean_abs,
                "interaction_share": share,
                "local_interaction_delta": local_delta,
                "threshold_a": threshold_a,
                "effect_at_low_a": eff_low,
                "effect_at_high_a": eff_high,
                "category_effects": category_effects,
                "summary": summary,
            }
        )

    return results
