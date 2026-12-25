from __future__ import annotations

import math
import re
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats


_VIF_CAP = 9999.0
_CORR_THRESHOLD = 0.7
_CRAMERS_V_THRESHOLD = 0.5
_HIGH_MISSINGNESS_THRESHOLD = 0.30
_HIGH_OUTLIER_THRESHOLD = 0.10
_HIGH_VIF_THRESHOLD = 10.0
_HIGH_PAIRWISE_CORR_THRESHOLD = 0.95
_SMALL_SAMPLE_TOTAL = 30
_SMALL_SAMPLE_PERIOD = 15
_UNBALANCED_PERIOD_RATIO = 3.0
_MAX_CRAMERS_CARDINALITY = 50

_BOOLEAN_STRINGS = frozenset({"true", "false", "yes", "no", "да", "нет"})
_ISO_DATE_PATTERN = re.compile(
    r"^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?$"
)


def _safe_float(value: float | np.floating[Any] | int | np.integer[Any] | None) -> float | None:
    if value is None:
        return None
    result = float(value)
    if not math.isfinite(result):
        return None
    return result


def _sanitize_json(value: Any) -> Any:
    """Рекурсивно привести значения к чистым JSON-совместимым типам Python без NaN/Inf."""
    if value is None:
        return None
    if isinstance(value, (bool, np.bool_)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        numeric = float(value)
        if not math.isfinite(numeric):
            raise ValueError(f"Обнаружено неконечное числовое значение при сериализации профиля: {numeric}")
        return numeric
    if isinstance(value, dict):
        return {str(key): _sanitize_json(val) for key, val in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_json(item) for item in value]
    return str(value)


def _sort_period_labels(labels: list[str]) -> list[str]:
    """Отсортировать метки периодов хронологически, численно или лексикографически."""
    unique_labels = list(dict.fromkeys(labels))
    if len(unique_labels) <= 1:
        return unique_labels

    # Пробуем числовую сортировку (например, номера периодов 1, 2, 10).
    numeric_parsed = pd.to_numeric(pd.Series(unique_labels), errors="coerce")
    if numeric_parsed.notna().all():
        return [label for _, label in sorted(zip(numeric_parsed.tolist(), unique_labels, strict=True))]

    # Пробуем сортировку по дате/времени (ISO-даты и стандартные форматы).
    if all(_ISO_DATE_PATTERN.match(label) for label in unique_labels):
        dt_parsed = pd.to_datetime(pd.Series(unique_labels), errors="coerce")
        if dt_parsed.notna().all():
            return [label for _, label in sorted(zip(dt_parsed.tolist(), unique_labels, strict=True))]

    return sorted(unique_labels)


def _looks_like_datetime(non_null: pd.Series) -> bool:
    if len(non_null) == 0:
        return False
    str_values = non_null.astype(str).str.strip()
    if str_values.str.match(_ISO_DATE_PATTERN).all():
        parsed = pd.to_datetime(str_values, errors="coerce")
        return bool(parsed.notna().all())
    return False


def _looks_like_boolean_strings(non_null: pd.Series) -> bool:
    if len(non_null) == 0:
        return False
    lowered = set(non_null.astype(str).str.strip().str.lower().unique().tolist())
    return bool(lowered) and lowered.issubset(_BOOLEAN_STRINGS)


def _infer_column_type(series: pd.Series, column_name: str, role: str) -> str:
    """Определить логический тип колонки с учётом её роли в датасете.

    Args:
        series: Серия значений колонки.
        column_name: Имя колонки.
        role: Роль колонки ("period", "target", "entity_id", "feature").

    Returns:
        Один из типов: "numeric", "categorical", "boolean", "datetime", "id_like", "constant".
    """
    if role == "target":
        return "numeric"
    if role == "entity_id":
        return "id_like"

    non_null = series.dropna()
    non_null_count = len(non_null)
    n_unique = int(non_null.nunique(dropna=True))
    unique_share = (n_unique / non_null_count) if non_null_count > 0 else 0.0

    if role == "feature" and n_unique <= 1:
        return "constant"

    if pd.api.types.is_bool_dtype(series):
        return "boolean"

    if pd.api.types.is_datetime64_any_dtype(series):
        return "datetime"

    if pd.api.types.is_numeric_dtype(series):
        lower_name = column_name.lower()
        is_id_name = lower_name == "id" or lower_name.endswith("_id")
        if (
            role == "feature"
            and is_id_name
            and pd.api.types.is_integer_dtype(series)
            and n_unique >= 5
            and unique_share >= 0.95
        ):
            return "id_like"
        return "numeric"

    # Для строковых / объектных колонок проверяем boolean, datetime, numeric, id_like.
    if _looks_like_boolean_strings(non_null):
        return "boolean"
    if _looks_like_datetime(non_null):
        return "datetime"

    if non_null_count > 0:
        coerced = pd.to_numeric(non_null, errors="coerce")
        if coerced.notna().all() and np.isfinite(coerced.to_numpy(dtype=float)).all():
            return "numeric"

    if role == "feature" and n_unique >= 5 and unique_share >= 0.95:
        return "id_like"

    return "categorical"


def _numeric_column_stats(series: pd.Series) -> dict[str, Any]:
    """Вычислить расширенные числовые статистики и счётчики выбросов для числовой колонки."""
    numeric = pd.to_numeric(series, errors="coerce")
    raw_values = numeric.dropna().to_numpy(dtype=float)
    values = raw_values[np.isfinite(raw_values)]
    count = int(len(values))

    if count == 0:
        return {
            "mean": None,
            "std": None,
            "min": None,
            "p05": None,
            "p25": None,
            "median": None,
            "p75": None,
            "p95": None,
            "max": None,
            "skewness": None,
            "kurtosis": None,
            "iqr_outlier_count": 0,
            "iqr_outlier_share": 0.0,
            "zscore_outlier_count": 0,
        }

    mean_val = float(np.mean(values))
    std_val = float(np.std(values, ddof=1)) if count >= 2 else 0.0
    quantiles = np.percentile(values, [0, 5, 25, 50, 75, 95, 100])
    min_val, p05, p25, median_val, p75, p95, max_val = [float(q) for q in quantiles]

    if count >= 3 and std_val > 0.0:
        skew_raw = float(stats.skew(values, bias=False))
        skew_val = _safe_float(skew_raw)
    else:
        skew_val = 0.0

    if count >= 4 and std_val > 0.0:
        kurt_raw = float(stats.kurtosis(values, bias=False))
        kurt_val = _safe_float(kurt_raw)
    else:
        kurt_val = 0.0

    iqr = p75 - p25
    if iqr > 0.0:
        lower = p25 - 1.5 * iqr
        upper = p75 + 1.5 * iqr
        iqr_outliers = int(np.sum((values < lower) | (values > upper)))
    else:
        iqr_outliers = 0
    iqr_share = float(iqr_outliers / count)

    mad = float(np.median(np.abs(values - median_val)))
    if mad > 0.0:
        modified_zscores = 0.6745 * np.abs(values - median_val) / mad
        z_outliers = int(np.sum(modified_zscores > 3.5))
    else:
        z_outliers = 0

    return {
        "mean": mean_val,
        "std": std_val,
        "min": min_val,
        "p05": p05,
        "p25": p25,
        "median": median_val,
        "p75": p75,
        "p95": p95,
        "max": max_val,
        "skewness": skew_val if skew_val is not None else 0.0,
        "kurtosis": kurt_val if kurt_val is not None else 0.0,
        "iqr_outlier_count": iqr_outliers,
        "iqr_outlier_share": iqr_share,
        "zscore_outlier_count": z_outliers,
    }


def _top_values_stats(series: pd.Series, limit: int = 10) -> list[dict[str, Any]]:
    non_null = series.dropna()
    total = len(non_null)
    if total == 0:
        return []
    counts = non_null.astype(str).value_counts()
    sorted_items = sorted(counts.items(), key=lambda pair: (-int(pair[1]), str(pair[0])))
    return [
        {"value": str(val), "count": int(cnt), "share": float(int(cnt) / total)}
        for val, cnt in sorted_items[:limit]
    ]


def _pairwise_pearson_spearman(left: pd.Series, right: pd.Series) -> tuple[float, float] | None:
    frame = pd.DataFrame({"a": pd.to_numeric(left, errors="coerce"), "b": pd.to_numeric(right, errors="coerce")})
    frame = frame.replace([np.inf, -np.inf], np.nan).dropna()
    if len(frame) < 3:
        return None
    a_vals = frame["a"].to_numpy(dtype=float)
    b_vals = frame["b"].to_numpy(dtype=float)
    if np.std(a_vals) == 0.0 or np.std(b_vals) == 0.0:
        return None
    pearson_val = float(stats.pearsonr(a_vals, b_vals).statistic)
    spearman_val = float(stats.spearmanr(a_vals, b_vals).statistic)
    if not (math.isfinite(pearson_val) and math.isfinite(spearman_val)):
        return None
    return pearson_val, spearman_val


def _cramers_v(left: pd.Series, right: pd.Series) -> float | None:
    """Рассчитать коэффициент Крамера (V) с поправкой Бергсмы (2013) на смещение."""
    frame = pd.DataFrame({"a": left, "b": right}).dropna()
    if len(frame) < 2:
        return None
    table = pd.crosstab(frame["a"].astype(str), frame["b"].astype(str))
    rows, cols = table.shape
    if rows < 2 or cols < 2:
        return 0.0
    total = float(table.to_numpy().sum())
    if total <= 1.0:
        return 0.0
    chi2_stat = float(stats.chi2_contingency(table, correction=False)[0])
    phi2 = chi2_stat / total
    phi2_corr = max(0.0, phi2 - ((rows - 1) * (cols - 1)) / (total - 1.0))
    r_corr = rows - ((rows - 1) ** 2) / (total - 1.0)
    c_corr = cols - ((cols - 1) ** 2) / (total - 1.0)
    denom = min(r_corr - 1.0, c_corr - 1.0)
    if denom <= 0.0:
        return 0.0
    value = math.sqrt(phi2_corr / denom)
    return min(1.0, value) if math.isfinite(value) else None


def _compute_vif(df: pd.DataFrame, numeric_features: list[str]) -> tuple[dict[str, float], list[str]]:
    """Рассчитать VIF для числовых признаков через устойчивый SVD-МНК без падения на коллинеарности.

    Args:
        df: Исходный DataFrame.
        numeric_features: Список числовых признаков для оценки VIF.

    Returns:
        Кортеж (словарь {признак: VIF}, список признаков, достигших порога 9999.0).
    """
    if not numeric_features:
        return {}, []
    if len(numeric_features) == 1:
        return {numeric_features[0]: 1.0}, []

    matrix_df = df[numeric_features].apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan)
    medians = matrix_df.median(numeric_only=True)
    matrix_df = matrix_df.fillna(medians)
    # Если какой-то столбец полностью пуст, заменяем нулём, он получит нулевую дисперсию.
    matrix_df = matrix_df.fillna(0.0)
    raw = matrix_df.to_numpy(dtype=float)

    means = np.mean(raw, axis=0)
    stds = np.std(raw, axis=0)

    vif_result: dict[str, float] = {}
    capped: list[str] = []

    valid_indices = [idx for idx, s in enumerate(stds) if s > 0.0]
    for idx, feat in enumerate(numeric_features):
        if stds[idx] == 0.0:
            vif_result[feat] = _VIF_CAP
            capped.append(feat)

    if len(valid_indices) == 1:
        vif_result[numeric_features[valid_indices[0]]] = 1.0
        return vif_result, capped
    if len(valid_indices) == 0:
        return vif_result, capped

    valid_raw = raw[:, valid_indices]
    valid_std = (valid_raw - means[valid_indices]) / stds[valid_indices]

    for local_idx, orig_idx in enumerate(valid_indices):
        feat = numeric_features[orig_idx]
        y_col = valid_std[:, local_idx]
        x_other = np.delete(valid_std, local_idx, axis=1)
        # Используем SVD-псевдообратную матрицу (lstsq), чтобы избежать LinAlgError.
        coef, _, _, _ = np.linalg.lstsq(x_other, y_col, rcond=None)
        y_hat = x_other @ coef
        ss_res = float(np.sum((y_col - y_hat) ** 2))
        ss_tot = float(np.sum((y_col - np.mean(y_col)) ** 2))
        r2 = min(1.0, max(0.0, 1.0 - (ss_res / ss_tot))) if ss_tot > 0.0 else 1.0
        one_minus_r2 = 1.0 - r2
        if one_minus_r2 <= 1e-4:
            vif_val = _VIF_CAP
            capped.append(feat)
        else:
            vif_val = min(_VIF_CAP, 1.0 / one_minus_r2)
            if vif_val >= _VIF_CAP:
                capped.append(feat)
        vif_result[feat] = float(vif_val)

    return vif_result, capped


def profile_dataset(
    df: pd.DataFrame,
    *,
    period_column: str,
    target_column: str,
    entity_id_column: str | None = None,
    feature_columns: list[str] | None = None,
) -> dict[str, Any]:
    """Построить комплексный JSON-профиль многопериодного аналитического датасета.

    Args:
        df: Входной DataFrame с данными по периодам.
        period_column: Название колонки с меткой периода.
        target_column: Название числовой целевой колонки.
        entity_id_column: Необязательное название колонки идентификатора сущности.
        feature_columns: Необязательный явный список колонок-признаков.

    Returns:
        JSON-сериализуемый словарь со статистиками overview, columns,
        temporal_structure, relationships и quality_warnings.

    Raises:
        ValueError: Если датасет пуст, отсутствуют обязательные колонки,
            нарушены роли колонок или целевая колонка не является конечной числовой.
    """
    if df.empty or len(df) == 0:
        raise ValueError("Датасет пуст")
    if period_column not in df.columns:
        raise ValueError(f"Отсутствует колонка периода: {period_column}")
    if target_column not in df.columns:
        raise ValueError(f"Отсутствует целевая колонка: {target_column}")
    if period_column == target_column:
        raise ValueError("Колонка периода и целевая колонка не могут совпадать")
    if entity_id_column is not None:
        if entity_id_column not in df.columns:
            raise ValueError(f"Отсутствует колонка идентификатора сущности: {entity_id_column}")
        if entity_id_column in {period_column, target_column}:
            raise ValueError("Колонка идентификатора сущности не может совпадать с периодом или целью")

    # Проверяем колонку периода на отсутствие пустых значений.
    raw_period = df[period_column]
    if raw_period.isna().any() or (raw_period.astype(str).str.strip() == "").any():
        raise ValueError(f"Колонка периода '{period_column}' содержит пропущенные значения")

    # Проверяем, что целевая колонка строго приводится к конечным числам.
    target_numeric = pd.to_numeric(df[target_column], errors="coerce")
    if target_numeric.isna().any():
        raise ValueError(f"Целевая колонка '{target_column}' должна содержать только числовые значения")
    target_array = target_numeric.to_numpy(dtype=float)
    if not np.isfinite(target_array).all():
        raise ValueError(f"Целевая колонка '{target_column}' должна содержать только конечные числовые значения")

    reserved = {period_column, target_column} | ({entity_id_column} if entity_id_column else set())
    if feature_columns is not None:
        if len(feature_columns) != len(set(feature_columns)):
            raise ValueError("Список признаков содержит повторяющиеся названия колонок")
        missing_features = [col for col in feature_columns if col not in df.columns]
        if missing_features:
            raise ValueError(f"Отсутствуют указанные признаки: {', '.join(missing_features)}")
        overlapping = [col for col in feature_columns if col in reserved]
        if overlapping:
            raise ValueError(
                f"Признаки не должны пересекаться с ролевыми колонками: {', '.join(overlapping)}"
            )
        selected_features = list(feature_columns)
    else:
        selected_features = [str(col) for col in df.columns if col not in reserved]

    active_set = reserved | set(selected_features)
    active_columns = [str(col) for col in df.columns if col in active_set]
    active_df = df[active_columns]

    row_count = int(len(active_df))
    column_count = int(len(active_columns))
    total_cells = row_count * column_count
    missing_cells = int(active_df.isna().sum().sum())
    missing_cells_share = float(missing_cells / total_cells) if total_cells > 0 else 0.0
    duplicate_row_count = int(active_df.duplicated().sum())

    period_series = raw_period.astype(str).str.strip()
    sorted_periods = _sort_period_labels(period_series.unique().tolist())

    # Профилирование каждой активной колонки.
    column_profiles: list[dict[str, Any]] = []
    inferred_types: dict[str, str] = {}
    for col in active_columns:
        if col == period_column:
            role = "period"
        elif col == target_column:
            role = "target"
        elif entity_id_column is not None and col == entity_id_column:
            role = "entity_id"
        else:
            role = "feature"

        series = active_df[col]
        inferred = _infer_column_type(series, col, role)
        inferred_types[col] = inferred

        missing_count = int(series.isna().sum())
        missing_share = float(missing_count / row_count) if row_count > 0 else 0.0
        non_null = series.dropna()
        non_null_count = int(len(non_null))
        n_unique = int(non_null.nunique(dropna=True))
        unique_share = float(n_unique / non_null_count) if non_null_count > 0 else 0.0

        col_entry: dict[str, Any] = {
            "name": col,
            "role": role,
            "inferred_type": inferred,
            "missing_count": missing_count,
            "missing_share": missing_share,
            "n_unique": n_unique,
            "unique_share": unique_share,
        }
        if inferred == "numeric":
            col_entry.update(_numeric_column_stats(series))
        else:
            col_entry["top_values"] = _top_values_stats(series, limit=10)
        column_profiles.append(col_entry)

    # Временная структура по периодам и ротация сущностей.
    period_summaries: list[dict[str, Any]] = []
    for period_label in sorted_periods:
        mask = period_series == period_label
        sub_values = target_numeric[mask].to_numpy(dtype=float)
        sub_count = int(len(sub_values))
        period_summaries.append(
            {
                "period": period_label,
                "row_count": sub_count,
                "target_mean": float(np.mean(sub_values)),
                "target_sum": float(np.sum(sub_values)),
                "target_std": float(np.std(sub_values, ddof=1)) if sub_count >= 2 else 0.0,
                "target_median": float(np.median(sub_values)),
            }
        )

    entity_turnover: list[dict[str, Any]] = []
    if entity_id_column is not None and len(sorted_periods) >= 2:
        entity_series = active_df[entity_id_column]
        for prev_period, curr_period in zip(sorted_periods, sorted_periods[1:], strict=False):
            prev_ids = set(entity_series[period_series == prev_period].dropna().astype(str))
            curr_ids = set(entity_series[period_series == curr_period].dropna().astype(str))
            entity_turnover.append(
                {
                    "from_period": prev_period,
                    "to_period": curr_period,
                    "common_count": int(len(prev_ids & curr_ids)),
                    "new_count": int(len(curr_ids - prev_ids)),
                    "exited_count": int(len(prev_ids - curr_ids)),
                }
            )

    # Взаимосвязи между признаками и с целевой переменной.
    numeric_features = [col for col in selected_features if inferred_types[col] == "numeric"]
    categorical_features = [
        col
        for col in selected_features
        if inferred_types[col] in {"categorical", "boolean"}
        and int(active_df[col].dropna().nunique()) <= _MAX_CRAMERS_CARDINALITY
    ]

    numeric_correlations: list[dict[str, Any]] = []
    for idx_a, feat_a in enumerate(numeric_features):
        for feat_b in numeric_features[idx_a + 1 :]:
            pair_corr = _pairwise_pearson_spearman(active_df[feat_a], active_df[feat_b])
            if pair_corr is None:
                continue
            pearson_val, spearman_val = pair_corr
            if max(abs(pearson_val), abs(spearman_val)) >= _CORR_THRESHOLD:
                numeric_correlations.append(
                    {
                        "feature_a": feat_a,
                        "feature_b": feat_b,
                        "pearson": pearson_val,
                        "spearman": spearman_val,
                    }
                )
    numeric_correlations.sort(
        key=lambda item: (-max(abs(item["pearson"]), abs(item["spearman"])), item["feature_a"], item["feature_b"])
    )

    categorical_associations: list[dict[str, Any]] = []
    for idx_a, feat_a in enumerate(categorical_features):
        for feat_b in categorical_features[idx_a + 1 :]:
            v_val = _cramers_v(active_df[feat_a], active_df[feat_b])
            if v_val is not None and v_val >= _CRAMERS_V_THRESHOLD:
                categorical_associations.append(
                    {
                        "feature_a": feat_a,
                        "feature_b": feat_b,
                        "cramers_v": v_val,
                    }
                )
    categorical_associations.sort(key=lambda item: (-item["cramers_v"], item["feature_a"], item["feature_b"]))

    vif_map, vif_capped_features = _compute_vif(active_df, numeric_features)

    target_correlations: list[dict[str, Any]] = []
    for feat in numeric_features:
        pair_corr = _pairwise_pearson_spearman(active_df[feat], target_numeric)
        if pair_corr is None:
            continue
        pearson_val, spearman_val = pair_corr
        target_correlations.append(
            {
                "feature": feat,
                "pearson": pearson_val,
                "spearman": spearman_val,
            }
        )
    target_correlations.sort(
        key=lambda item: (-max(abs(item["pearson"]), abs(item["spearman"])), item["feature"])
    )

    # Формирование предупреждений о качестве данных.
    quality_warnings: list[dict[str, Any]] = []
    small_periods = [p for p in period_summaries if p["row_count"] < _SMALL_SAMPLE_PERIOD]
    if row_count < _SMALL_SAMPLE_TOTAL or small_periods:
        details_parts: list[str] = []
        if row_count < _SMALL_SAMPLE_TOTAL:
            details_parts.append(f"всего {row_count} строк (< {_SMALL_SAMPLE_TOTAL})")
        if small_periods:
            small_desc = ", ".join(f"{p['period']} ({p['row_count']})" for p in small_periods)
            details_parts.append(f"мало наблюдений в периодах: {small_desc}")
        quality_warnings.append(
            {
                "code": "SMALL_SAMPLE",
                "severity": "warning",
                "column": period_column if small_periods and row_count >= _SMALL_SAMPLE_TOTAL else None,
                "message": f"Малый размер выборки: {'; '.join(details_parts)}",
            }
        )

    if len(sorted_periods) < 2:
        quality_warnings.append(
            {
                "code": "SINGLE_PERIOD",
                "severity": "error",
                "column": period_column,
                "message": "В датасете присутствует меньше двух периодов; сравнение динамики невозможно",
            }
        )
    else:
        min_period_rows = min(p["row_count"] for p in period_summaries)
        max_period_rows = max(p["row_count"] for p in period_summaries)
        if min_period_rows > 0 and (max_period_rows / min_period_rows) > _UNBALANCED_PERIOD_RATIO:
            ratio = max_period_rows / min_period_rows
            quality_warnings.append(
                {
                    "code": "UNBALANCED_PERIODS",
                    "severity": "warning",
                    "column": period_column,
                    "message": (
                        f"Сильный дисбаланс числа строк между периодами "
                        f"(максимум {max_period_rows}, минимум {min_period_rows}, отношение {ratio:.2f}x)"
                    ),
                }
            )

    for col_info in column_profiles:
        col_name = col_info["name"]
        if col_info["missing_share"] > _HIGH_MISSINGNESS_THRESHOLD:
            pct = col_info["missing_share"] * 100.0
            quality_warnings.append(
                {
                    "code": "HIGH_MISSINGNESS",
                    "severity": "warning",
                    "column": col_name,
                    "message": f"Высокая доля пропусков в колонке '{col_name}': {pct:.1f}%",
                }
            )
        if col_info["role"] == "feature" and col_info["inferred_type"] == "constant":
            quality_warnings.append(
                {
                    "code": "CONSTANT_FEATURE",
                    "severity": "warning",
                    "column": col_name,
                    "message": f"Признак '{col_name}' имеет константное значение и не несёт информации",
                }
            )
        if col_info["role"] == "feature" and col_info["inferred_type"] == "id_like":
            quality_warnings.append(
                {
                    "code": "ID_LIKE_FEATURE",
                    "severity": "warning",
                    "column": col_name,
                    "message": f"Признак '{col_name}' похож на уникальный идентификатор и может приводить к переобучению",
                }
            )
        if col_info["inferred_type"] == "numeric" and col_info["iqr_outlier_share"] > _HIGH_OUTLIER_THRESHOLD:
            pct = col_info["iqr_outlier_share"] * 100.0
            quality_warnings.append(
                {
                    "code": "HIGH_OUTLIER_SHARE",
                    "severity": "warning",
                    "column": col_name,
                    "message": f"Высокая доля IQR-выбросов в колонке '{col_name}': {pct:.1f}%",
                }
            )

    collinear_flagged: set[str] = set()
    for feat, vif_val in vif_map.items():
        if vif_val > _HIGH_VIF_THRESHOLD:
            collinear_flagged.add(feat)
            capped_note = " (достигнут потолок из-за точной коллинеарности)" if feat in vif_capped_features else ""
            quality_warnings.append(
                {
                    "code": "HIGH_MULTICOLLINEARITY",
                    "severity": "warning",
                    "column": feat,
                    "message": f"Высокая мультиколлинеарность признака '{feat}': VIF = {vif_val:.2f}{capped_note}",
                }
            )

    for corr_item in numeric_correlations:
        if abs(corr_item["pearson"]) > _HIGH_PAIRWISE_CORR_THRESHOLD:
            feat_a = corr_item["feature_a"]
            feat_b = corr_item["feature_b"]
            if feat_a not in collinear_flagged and feat_b not in collinear_flagged:
                quality_warnings.append(
                    {
                        "code": "HIGH_MULTICOLLINEARITY",
                        "severity": "warning",
                        "column": feat_a,
                        "message": (
                            f"Сильная линейная корреляция между '{feat_a}' и '{feat_b}': "
                            f"r = {corr_item['pearson']:.3f}"
                        ),
                    }
                )

    result: dict[str, Any] = {
        "overview": {
            "row_count": row_count,
            "column_count": column_count,
            "feature_count": len(selected_features),
            "missing_cells_share": missing_cells_share,
            "duplicate_row_count": duplicate_row_count,
            "period_count": len(sorted_periods),
            "periods": sorted_periods,
        },
        "columns": column_profiles,
        "temporal_structure": {
            "periods": period_summaries,
            "entity_turnover": entity_turnover,
        },
        "relationships": {
            "numeric_correlations": numeric_correlations,
            "categorical_associations": categorical_associations,
            "vif": vif_map,
            "vif_capped_features": vif_capped_features,
            "target_correlations": target_correlations,
        },
        "quality_warnings": quality_warnings,
    }
    return _sanitize_json(result)
