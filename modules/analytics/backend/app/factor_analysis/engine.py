from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Any, Literal

import joblib
import numpy as np
import pandas as pd
import shap
from lightgbm import LGBMRegressor
from scipy import stats
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.inspection import permutation_importance
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

from app.factor_analysis.config import FactorAnalysisConfig
from app.factor_analysis.nonlinearity import detect_nonlinear_pattern, quantify_interactions
from app.factor_analysis.profiler import _infer_column_type, _sanitize_json, _sort_period_labels


logger = logging.getLogger(__name__)

AggregationMode = Literal["sum", "mean"]

_TRUE_STRINGS = frozenset({"true", "1", "yes", "да"})
_FALSE_STRINGS = frozenset({"false", "0", "no", "нет"})
_MAX_OHE_CATEGORIES_INTERACTION = 15
_PDP_GRID_SIZE = 25
_PDP_MAX_SAMPLE = 250


def _to_bool_float_series(series: pd.Series) -> pd.Series:
    """Преобразовать логическую или строково-логическую колонку в float (0.0 / 1.0 / NaN)."""
    if pd.api.types.is_bool_dtype(series):
        return series.astype(float)

    def _convert(val: Any) -> float:
        if pd.isna(val):
            return float("nan")
        if isinstance(val, (bool, np.bool_)):
            return 1.0 if bool(val) else 0.0
        text = str(val).strip().lower()
        if text in _TRUE_STRINGS:
            return 1.0
        if text in _FALSE_STRINGS:
            return 0.0
        return float("nan")

    return series.map(_convert).astype(float)


def _prepare_feature_frames(
    df: pd.DataFrame,
    *,
    numeric_features: list[str],
    boolean_features: list[str],
    categorical_features: list[str],
    category_levels: dict[str, list[str]] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, list[str]]]:
    """Подготовить признаки для LightGBM (с category dtype) и Ridge-пайплайна без утечки данных.

    Args:
        df: Входной DataFrame (train, test или полный набор).
        numeric_features: Список числовых признаков.
        boolean_features: Список логических признаков.
        categorical_features: Список категориальных признаков.
        category_levels: Заранее выученные уровни категорий (из train) для кодирования test.

    Returns:
        Кортеж (DataFrame для LightGBM, DataFrame для Ridge, словарь уровней категорий).
    """
    ordered = [*numeric_features, *boolean_features, *categorical_features]
    lgb_data: dict[str, Any] = {}
    ridge_data: dict[str, Any] = {}
    learned_levels: dict[str, list[str]] = {}

    for col in numeric_features:
        col_num = pd.to_numeric(df[col], errors="coerce").replace([np.inf, -np.inf], np.nan).astype(float)
        lgb_data[col] = col_num
        ridge_data[col] = col_num

    for col in boolean_features:
        col_bool = _to_bool_float_series(df[col])
        lgb_data[col] = col_bool
        ridge_data[col] = col_bool

    for col in categorical_features:
        raw_str = df[col].where(df[col].notna(), "__MISSING__").astype(str).str.strip()
        raw_str = raw_str.replace("", "__MISSING__")
        if category_levels is not None and col in category_levels:
            levels = list(category_levels[col])
        else:
            levels = sorted(raw_str.unique().tolist())
        learned_levels[col] = levels
        lgb_data[col] = pd.Categorical(raw_str, categories=levels)
        ridge_data[col] = raw_str

    lgb_df = pd.DataFrame(lgb_data, index=df.index)[ordered]
    ridge_df = pd.DataFrame(ridge_data, index=df.index)[ordered]
    return lgb_df, ridge_df, learned_levels


def _build_ridge_pipeline(
    numeric_and_bool: list[str],
    categorical_features: list[str],
) -> Pipeline:
    transformers: list[tuple[str, Any, list[str]]] = []
    if numeric_and_bool:
        num_pipe = Pipeline(
            [
                ("imputer", SimpleImputer(strategy="median", keep_empty_features=True)),
                ("scaler", StandardScaler()),
            ]
        )
        transformers.append(("num", num_pipe, numeric_and_bool))
    if categorical_features:
        cat_pipe = Pipeline(
            [
                (
                    "imputer",
                    SimpleImputer(strategy="constant", fill_value="__MISSING__", keep_empty_features=True),
                ),
                ("ohe", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
            ]
        )
        transformers.append(("cat", cat_pipe, categorical_features))

    preprocessor = ColumnTransformer(transformers=transformers, remainder="drop")
    return Pipeline([("preprocessor", preprocessor), ("ridge", Ridge(alpha=1.0))])


def _build_lgbm_regressor(
    cfg: FactorAnalysisConfig,
    *,
    n_samples: int,
    random_state: int | None = None,
    max_depth_override: int | None = None,
    num_leaves_override: int | None = None,
) -> LGBMRegressor:
    effective_min_child = min(cfg.min_child_samples, max(2, n_samples // 10))
    return LGBMRegressor(
        n_estimators=cfg.n_estimators,
        learning_rate=cfg.learning_rate,
        max_depth=max_depth_override if max_depth_override is not None else cfg.max_depth,
        num_leaves=num_leaves_override if num_leaves_override is not None else cfg.num_leaves,
        min_child_samples=effective_min_child,
        subsample_for_bin=50_000,
        random_state=cfg.random_state if random_state is None else random_state,
        n_jobs=1,
        verbose=-1,
        force_col_wise=True,
    )


def _regression_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    y_t = np.asarray(y_true, dtype=float)
    y_p = np.asarray(y_pred, dtype=float)
    r2_val = float(r2_score(y_t, y_p)) if float(np.std(y_t)) > 1e-12 else 0.0
    if not math.isfinite(r2_val):
        r2_val = 0.0
    mae_val = float(mean_absolute_error(y_t, y_p))
    rmse_val = float(root_mean_squared_error(y_t, y_p))
    return {"r2": r2_val, "mae": mae_val, "rmse": rmse_val}


def _compute_linear_local_attribution(
    baseline_model: Pipeline,
    ridge_df: pd.DataFrame,
    *,
    base_mask: np.ndarray,
    compare_mask: np.ndarray,
    numeric_and_bool: list[str],
    categorical_features: list[str],
    aggregation: AggregationMode,
) -> list[dict[str, Any]]:
    """Рассчитать точные линейные вклады Ridge-модели между базовым и сравниваемым периодами."""
    preprocessor: ColumnTransformer = baseline_model.named_steps["preprocessor"]
    ridge: Ridge = baseline_model.named_steps["ridge"]
    transformed = np.asarray(preprocessor.transform(ridge_df), dtype=float)
    coefs = np.asarray(ridge.coef_, dtype=float).reshape(-1)
    contrib_matrix = transformed * coefs[np.newaxis, :]

    col_slices: dict[str, list[int]] = {}
    cursor = 0
    if numeric_and_bool:
        for col in numeric_and_bool:
            col_slices[col] = [cursor]
            cursor += 1
    if categorical_features:
        ohe: OneHotEncoder = preprocessor.named_transformers_["cat"].named_steps["ohe"]
        for col, cats in zip(categorical_features, ohe.categories_, strict=True):
            count = len(cats)
            col_slices[col] = list(range(cursor, cursor + count))
            cursor += count

    items: list[dict[str, Any]] = []
    for col, indices in col_slices.items():
        feat_vals = np.sum(contrib_matrix[:, indices], axis=1)
        if aggregation == "mean":
            delta = float(np.mean(feat_vals[compare_mask]) - np.mean(feat_vals[base_mask]))
        else:
            delta = float(np.sum(feat_vals[compare_mask]) - np.sum(feat_vals[base_mask]))
        items.append({"feature": col, "contribution": delta})

    items.sort(key=lambda item: (-abs(item["contribution"]), item["feature"]))
    return items


def _compute_entity_bridge(
    df: pd.DataFrame,
    *,
    entity_id_column: str,
    target_values: np.ndarray,
    base_mask: np.ndarray,
    compare_mask: np.ndarray,
    shap_values: np.ndarray | None,
    feature_names: list[str],
    top_movers_limit: int,
) -> dict[str, Any]:
    """Рассчитать разложение изменения целевой метрики по сущностям (существующие, новые, выбывшие)."""
    entities = df[entity_id_column].where(df[entity_id_column].notna(), "__MISSING__").astype(str).to_numpy()

    base_targets: dict[str, float] = {}
    compare_targets: dict[str, float] = {}
    base_shaps: dict[str, np.ndarray] = {}
    compare_shaps: dict[str, np.ndarray] = {}
    n_feat = len(feature_names)

    for idx in np.where(base_mask)[0]:
        eid = str(entities[idx])
        base_targets[eid] = base_targets.get(eid, 0.0) + float(target_values[idx])
        if shap_values is not None:
            if eid not in base_shaps:
                base_shaps[eid] = np.zeros(n_feat, dtype=float)
            base_shaps[eid] += shap_values[idx]

    for idx in np.where(compare_mask)[0]:
        eid = str(entities[idx])
        compare_targets[eid] = compare_targets.get(eid, 0.0) + float(target_values[idx])
        if shap_values is not None:
            if eid not in compare_shaps:
                compare_shaps[eid] = np.zeros(n_feat, dtype=float)
            compare_shaps[eid] += shap_values[idx]

    base_ids = set(base_targets.keys())
    compare_ids = set(compare_targets.keys())
    existing_ids = base_ids & compare_ids
    new_ids = compare_ids - base_ids
    exited_ids = base_ids - compare_ids

    existing_delta = sum(compare_targets[eid] - base_targets[eid] for eid in existing_ids)
    new_delta = sum(compare_targets[eid] for eid in new_ids)
    exited_delta = -sum(base_targets[eid] for eid in exited_ids)

    movers: list[dict[str, Any]] = []
    for eid in sorted(base_ids | compare_ids):
        if eid in existing_ids:
            status_label = "existing"
            b_val = base_targets[eid]
            c_val = compare_targets[eid]
            delta = c_val - b_val
            d_shap = (compare_shaps[eid] - base_shaps[eid]) if shap_values is not None else None
        elif eid in new_ids:
            status_label = "new"
            b_val = 0.0
            c_val = compare_targets[eid]
            delta = c_val
            d_shap = compare_shaps[eid] if shap_values is not None else None
        else:
            status_label = "exited"
            b_val = base_targets[eid]
            c_val = 0.0
            delta = -b_val
            d_shap = (-base_shaps[eid]) if shap_values is not None else None

        top_drivers: list[dict[str, Any]] = []
        if d_shap is not None and n_feat > 0:
            ranked_idx = np.argsort(-np.abs(d_shap))[:3]
            for f_idx in ranked_idx:
                val = float(d_shap[int(f_idx)])
                if abs(val) > 1e-12:
                    top_drivers.append({"feature": feature_names[int(f_idx)], "delta_shap": val})

        movers.append(
            {
                "entity_id": eid,
                "status": status_label,
                "base_target": float(b_val),
                "compare_target": float(c_val),
                "delta_target": float(delta),
                "top_drivers": top_drivers,
            }
        )

    movers.sort(key=lambda item: (-abs(item["delta_target"]), item["entity_id"]))
    return {
        "existing_count": len(existing_ids),
        "new_count": len(new_ids),
        "exited_count": len(exited_ids),
        "existing_entities_delta": float(existing_delta),
        "new_entities_delta": float(new_delta),
        "exited_entities_delta": float(exited_delta),
        "top_movers": movers[:top_movers_limit],
    }


def _stratified_train_test_indices(
    period_labels: np.ndarray,
    *,
    test_size: float,
    random_state: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Построить стратифицированное по периодам разбиение train/test без падения на редких периодах."""
    indices = np.arange(len(period_labels))
    counts = pd.Series(period_labels).value_counts()
    # Если все периоды содержат >= 2 наблюдений и в тесте хватит места для всех классов, стратифицируем строго.
    n_test = max(1, int(round(len(indices) * test_size)))
    if int(counts.min()) >= 2 and n_test >= len(counts):
        train_idx, test_idx = train_test_split(
            indices,
            test_size=test_size,
            random_state=random_state,
            stratify=period_labels,
        )
        return np.sort(train_idx), np.sort(test_idx)

    train_idx, test_idx = train_test_split(
        indices,
        test_size=test_size,
        random_state=random_state,
    )
    return np.sort(train_idx), np.sort(test_idx)


def _compute_pdp_curve(
    model: LGBMRegressor,
    x_lgb: pd.DataFrame,
    feature_name: str,
    rng: np.random.Generator,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Построить сетку значений и кривую частичной зависимости (PDP) для числового признака."""
    col_vals = x_lgb[feature_name].to_numpy(dtype=float)
    valid_vals = col_vals[np.isfinite(col_vals)]
    unique_vals = np.unique(valid_vals)
    if len(unique_vals) == 0:
        return np.array([0.0]), np.array([0.0]), valid_vals

    if len(unique_vals) <= _PDP_GRID_SIZE:
        grid_x = unique_vals.astype(float)
    else:
        low, high = np.quantile(valid_vals, [0.02, 0.98])
        if high <= low:
            low, high = float(np.min(valid_vals)), float(np.max(valid_vals))
        grid_x = np.linspace(float(low), float(high), _PDP_GRID_SIZE)

    if len(x_lgb) > _PDP_MAX_SAMPLE:
        sample_idx = rng.choice(len(x_lgb), size=_PDP_MAX_SAMPLE, replace=False)
        x_eval = x_lgb.iloc[sample_idx].copy()
    else:
        x_eval = x_lgb.copy()

    pdp_y = np.zeros(len(grid_x), dtype=float)
    for idx, gx in enumerate(grid_x):
        x_eval[feature_name] = float(gx)
        pdp_y[idx] = float(np.mean(model.predict(x_eval)))
    return grid_x, pdp_y, valid_vals


def _compute_interaction_tensor(
    full_model: LGBMRegressor,
    x_full_lgb: pd.DataFrame,
    y_all: np.ndarray,
    *,
    sample_indices: np.ndarray,
    feature_names: list[str],
    categorical_features: list[str],
    cfg: FactorAnalysisConfig,
) -> np.ndarray:
    """Рассчитать точный тензор взаимодействий TreeSHAP, корректно поддерживая категориальные признаки."""
    if not categorical_features:
        explainer = shap.TreeExplainer(full_model)
        x_sub = x_full_lgb.iloc[sample_indices]
        return np.asarray(explainer.shap_interaction_values(x_sub), dtype=float)

    # SHAP C++ TreeEnsemble не поддерживает битовые разбиения категорий LightGBM при расчёте взаимодействий.
    # Кодируем категориальные колонки через OHE с безопасными синтетическими именами колонок f_{idx},
    # чтобы спецсимволы JSON в значениях категорий не вызывали ошибку LightGBM.
    encoded_cols: list[pd.Series] = []
    feature_groups: list[list[int]] = []
    col_cursor = 0

    for feat in feature_names:
        if feat in categorical_features:
            series = x_full_lgb[feat]
            raw_cat = series.where(series.notna(), "__MISSING__").astype(str)
            top_cats = raw_cat.value_counts().index.tolist()[:_MAX_OHE_CATEGORIES_INTERACTION]
            grouped = raw_cat.where(raw_cat.isin(top_cats), "__OTHER__")
            dummies = pd.get_dummies(grouped, dtype=float)
            group_indices: list[int] = []
            for d_col in dummies.columns:
                encoded_cols.append(dummies[d_col].rename(f"f_{col_cursor}"))
                group_indices.append(col_cursor)
                col_cursor += 1
            feature_groups.append(group_indices)
        else:
            encoded_cols.append(x_full_lgb[feat].astype(float).rename(f"f_{col_cursor}"))
            feature_groups.append([col_cursor])
            col_cursor += 1

    x_ohe = pd.concat(encoded_cols, axis=1)
    ohe_model = _build_lgbm_regressor(cfg, n_samples=len(x_ohe))
    ohe_model.fit(x_ohe, y_all)
    ohe_explainer = shap.TreeExplainer(ohe_model)
    siv_ohe = np.asarray(ohe_explainer.shap_interaction_values(x_ohe.iloc[sample_indices]), dtype=float)

    n_samples = len(sample_indices)
    n_orig = len(feature_names)
    aggregated = np.zeros((n_samples, n_orig, n_orig), dtype=float)
    for idx_i, grp_i in enumerate(feature_groups):
        for idx_j, grp_j in enumerate(feature_groups):
            aggregated[:, idx_i, idx_j] = np.sum(siv_ohe[:, grp_i, :][:, :, grp_j], axis=(1, 2))
    return aggregated


def _mean_pairwise_spearman(importance_vectors: list[np.ndarray]) -> float:
    """Вычислить среднюю попарную ранговую корреляцию Спирмена между векторами важности."""
    if not importance_vectors:
        return 0.0
    n_features = len(importance_vectors[0])
    if n_features <= 1:
        return 1.0
    if len(importance_vectors) < 2:
        return 1.0

    correlations: list[float] = []
    for idx_a in range(len(importance_vectors)):
        for idx_b in range(idx_a + 1, len(importance_vectors)):
            vec_a = importance_vectors[idx_a]
            vec_b = importance_vectors[idx_b]
            if float(np.std(vec_a)) <= 1e-12 or float(np.std(vec_b)) <= 1e-12:
                if np.allclose(vec_a, 0.0) and np.allclose(vec_b, 0.0):
                    correlations.append(0.0)
                else:
                    correlations.append(1.0 if np.allclose(vec_a, vec_b) else 0.0)
                continue
            corr = float(stats.spearmanr(vec_a, vec_b).statistic)
            correlations.append(corr if math.isfinite(corr) else 0.0)
    return float(np.mean(correlations)) if correlations else 0.0


def _detect_collinear_pairs(df: pd.DataFrame, numeric_features: list[str]) -> list[tuple[str, str, float]]:
    pairs: list[tuple[str, str, float]] = []
    for idx_a, feat_a in enumerate(numeric_features):
        a_num = pd.to_numeric(df[feat_a], errors="coerce")
        for feat_b in numeric_features[idx_a + 1 :]:
            b_num = pd.to_numeric(df[feat_b], errors="coerce")
            pair_df = pd.DataFrame({"a": a_num, "b": b_num}).replace([np.inf, -np.inf], np.nan).dropna()
            if len(pair_df) < 5:
                continue
            a_arr = pair_df["a"].to_numpy(dtype=float)
            b_arr = pair_df["b"].to_numpy(dtype=float)
            if float(np.std(a_arr)) <= 1e-12 or float(np.std(b_arr)) <= 1e-12:
                continue
            corr = float(stats.pearsonr(a_arr, b_arr).statistic)
            if math.isfinite(corr) and abs(corr) >= 0.75:
                pairs.append((feat_a, feat_b, corr))
    pairs.sort(key=lambda item: -abs(item[2]))
    return pairs


def _build_insufficient_result(
    *,
    period_column: str,
    target_column: str,
    entity_id_column: str | None,
    base_period: str,
    compare_period: str,
    aggregation: AggregationMode,
    sorted_periods: list[str],
    n_total: int,
    n_base: int,
    n_compare: int,
    usable_features: list[str],
    dropped_features: list[dict[str, str]],
    column_metadata: dict[str, Any],
    base_value: float,
    compare_value: float,
    actual_delta: float,
    reasons: list[dict[str, str]],
    entity_bridge: dict[str, Any] | None,
) -> dict[str, Any]:
    return _sanitize_json(
        {
            "meta": {
                "method": "lightgbm_treeshap",
                "period_column": period_column,
                "target_column": target_column,
                "entity_id_column": entity_id_column,
                "base_period": base_period,
                "compare_period": compare_period,
                "aggregation": aggregation,
                "n_total": n_total,
                "n_base": n_base,
                "n_compare": n_compare,
                "n_train": 0,
                "n_test": 0,
                "periods": sorted_periods,
                "usable_features": usable_features,
                "numeric_features": [],
                "boolean_features": [],
                "categorical_features": [],
                "dropped_features": dropped_features,
                "column_metadata": column_metadata,
            },
            "summary": {
                "base_value": base_value,
                "compare_value": compare_value,
                "actual_delta": actual_delta,
                "explained_delta": 0.0,
                "volume_base_effect": 0.0,
                "unexplained_residual": actual_delta,
                "explained_share": 0.0,
                "residual_share": 1.0 if abs(actual_delta) > 1e-12 else 0.0,
            },
            "metrics": None,
            "global_importance": [],
            "local_attribution": [],
            "entity_bridge": entity_bridge,
            "nonlinear_patterns": [],
            "interactions": [],
            "stability": {
                "n_bootstrap": 0,
                "rank_stability": None,
                "param_rank_stability": None,
                "cross_period_r2": None,
            },
            "reliability": {
                "status": "insufficient_data",
                "confidence_score": 0.0,
                "reasons": reasons,
                "limitations": [
                    "Данных недостаточно для надёжного обучения ML-модели; вклады факторов не вычислялись во избежание ложных выводов.",
                ],
            },
            "baseline_comparison": None,
            "artifacts": {},
        }
    )


def run_factor_analysis(
    df: pd.DataFrame,
    *,
    period_column: str,
    target_column: str,
    base_period: str,
    compare_period: str,
    entity_id_column: str | None = None,
    feature_columns: list[str] | None = None,
    column_metadata: dict[str, Any] | None = None,
    aggregation: AggregationMode = "sum",
    config: FactorAnalysisConfig | None = None,
    artifact_dir: Path | None = None,
) -> dict[str, Any]:
    """Выполнить универсальный нелинейный факторный анализ (LightGBM + TreeSHAP) между двумя периодами.

    Args:
        df: Многопериодный DataFrame с данными.
        period_column: Название колонки с метками периодов.
        target_column: Название числовой целевой колонки.
        base_period: Метка базового периода.
        compare_period: Метка сравниваемого периода.
        entity_id_column: Необязательная колонка идентификатора сущности для построения entity_bridge.
        feature_columns: Необязательный явный список признаков.
        column_metadata: Необязательные бизнес-описания колонок.
        aggregation: Режим агрегации целевой метрики ("sum" или "mean").
        config: Конфигурация гиперпараметров и порогов (по умолчанию FactorAnalysisConfig()).
        artifact_dir: Необязательный каталог для сохранения артефактов (модели, предсказания, гиперпараметры).

    Returns:
        Строго сериализуемый в JSON словарь с метриками, глобальной важностью, локальной атрибуцией,
        нелинейными паттернами, взаимодействиями, проверками устойчивости и сравнением с линейным baseline.

    Raises:
        ValueError: При пустом датасете, отсутствии обязательных колонок/периодов или невалидной цели.
    """
    cfg = config if config is not None else FactorAnalysisConfig()
    metadata = dict(column_metadata) if column_metadata else {}

    # Шаг 1. Валидация входных данных и проверка порогов достаточности.
    logger.info(
        "Шаг 1/7: валидация данных и проверка достаточности (%s -> %s, aggregation=%s)",
        base_period,
        compare_period,
        aggregation,
    )
    if df.empty or len(df) == 0:
        raise ValueError("Датасет пуст")
    df = df.reset_index(drop=True)
    if aggregation not in ("sum", "mean"):
        raise ValueError(f"Неподдерживаемый режим агрегации: {aggregation}")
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

    base_label = str(base_period).strip()
    compare_label = str(compare_period).strip()
    if base_label == compare_label:
        raise ValueError("Базовый и сравниваемый периоды должны различаться")

    raw_periods = df[period_column]
    if raw_periods.isna().any() or (raw_periods.astype(str).str.strip() == "").any():
        raise ValueError(f"Колонка периода '{period_column}' содержит пропуски")
    period_series = raw_periods.astype(str).str.strip()
    period_array = period_series.to_numpy(dtype=str)
    sorted_periods = _sort_period_labels(period_series.unique().tolist())

    if base_label not in sorted_periods:
        raise ValueError(f"Базовый период '{base_label}' отсутствует в датасете")
    if compare_label not in sorted_periods:
        raise ValueError(f"Сравниваемый период '{compare_label}' отсутствует в датасете")

    target_numeric = pd.to_numeric(df[target_column], errors="coerce")
    if target_numeric.isna().any():
        raise ValueError(f"Целевая колонка '{target_column}' содержит нечисловые значения")
    y_all = target_numeric.to_numpy(dtype=float)
    if not np.isfinite(y_all).all():
        raise ValueError(f"Целевая колонка '{target_column}' содержит бесконечные значения")

    reserved = {period_column, target_column} | ({entity_id_column} if entity_id_column else set())
    if feature_columns is not None:
        if len(feature_columns) != len(set(feature_columns)):
            raise ValueError("Список признаков содержит дубликаты")
        missing_cols = [col for col in feature_columns if col not in df.columns]
        if missing_cols:
            raise ValueError(f"Отсутствуют указанные признаки: {', '.join(missing_cols)}")
        overlapping = [col for col in feature_columns if col in reserved]
        if overlapping:
            raise ValueError(
                f"Признаки пересекаются с ролевыми колонками: {', '.join(overlapping)}"
            )
        candidate_features = list(feature_columns)
    else:
        candidate_features = [str(col) for col in df.columns if col not in reserved]

    base_mask = period_array == base_label
    compare_mask = period_array == compare_label
    n_total = int(len(df))
    n_base = int(np.sum(base_mask))
    n_compare = int(np.sum(compare_mask))

    if aggregation == "sum":
        base_value = float(np.sum(y_all[base_mask]))
        compare_value = float(np.sum(y_all[compare_mask]))
    else:
        base_value = float(np.mean(y_all[base_mask]))
        compare_value = float(np.mean(y_all[compare_mask]))
    actual_delta = float(compare_value - base_value)

    # Классифицируем признаки и отбрасываем константные / id-подобные / непригодные колонки.
    numeric_features: list[str] = []
    boolean_features: list[str] = []
    categorical_features: list[str] = []
    dropped_features: list[dict[str, str]] = []
    feature_type_map: dict[str, str] = {}

    for col in candidate_features:
        inferred = _infer_column_type(df[col], col, "feature")
        if inferred in {"constant", "id_like"}:
            dropped_features.append({"name": col, "reason": inferred})
            continue
        if inferred == "datetime":
            dropped_features.append({"name": col, "reason": "datetime"})
            continue
        if inferred == "numeric":
            cleaned_num = pd.to_numeric(df[col], errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
            if len(cleaned_num) == 0:
                dropped_features.append({"name": col, "reason": "all_missing"})
                continue
            if int(cleaned_num.nunique()) <= 1:
                dropped_features.append({"name": col, "reason": "constant"})
                continue
            feature_type_map[col] = inferred
            numeric_features.append(col)
        elif inferred == "boolean":
            cleaned_bool = _to_bool_float_series(df[col]).dropna()
            if len(cleaned_bool) == 0:
                dropped_features.append({"name": col, "reason": "all_missing"})
                continue
            if int(cleaned_bool.nunique()) <= 1:
                dropped_features.append({"name": col, "reason": "constant"})
                continue
            feature_type_map[col] = inferred
            boolean_features.append(col)
        else:
            feature_type_map[col] = inferred
            categorical_features.append(col)

    usable_features = [*numeric_features, *boolean_features, *categorical_features]

    # Проверяем пороги достаточности данных до обучения моделей.
    insufficient_reasons: list[dict[str, str]] = []
    if n_total < cfg.min_total_rows:
        insufficient_reasons.append(
            {
                "code": "INSUFFICIENT_TOTAL_ROWS",
                "severity": "error",
                "message": f"Недостаточно наблюдений для ML-анализа: {n_total} строк (минимум {cfg.min_total_rows}).",
            }
        )
    if n_base < cfg.min_period_rows:
        insufficient_reasons.append(
            {
                "code": "INSUFFICIENT_BASE_PERIOD_ROWS",
                "severity": "error",
                "message": (
                    f"В базовом периоде '{base_label}' недостаточно наблюдений: "
                    f"{n_base} (минимум {cfg.min_period_rows})."
                ),
            }
        )
    if n_compare < cfg.min_period_rows:
        insufficient_reasons.append(
            {
                "code": "INSUFFICIENT_COMPARE_PERIOD_ROWS",
                "severity": "error",
                "message": (
                    f"В сравниваемом периоде '{compare_label}' недостаточно наблюдений: "
                    f"{n_compare} (минимум {cfg.min_period_rows})."
                ),
            }
        )
    if float(np.std(y_all)) <= 1e-12:
        insufficient_reasons.append(
            {
                "code": "ZERO_TARGET_VARIANCE",
                "severity": "error",
                "message": "Целевая переменная имеет нулевую дисперсию; факторное разложение невозможно.",
            }
        )
    if len(usable_features) == 0:
        insufficient_reasons.append(
            {
                "code": "NO_USABLE_FEATURES",
                "severity": "error",
                "message": "После исключения константных и идентификаторных колонок не осталось пригодных признаков.",
            }
        )

    if insufficient_reasons:
        logger.warning("Данные не прошли порог достаточности: %s", [r["code"] for r in insufficient_reasons])
        entity_bridge_early = (
            _compute_entity_bridge(
                df,
                entity_id_column=entity_id_column,
                target_values=y_all,
                base_mask=base_mask,
                compare_mask=compare_mask,
                shap_values=None,
                feature_names=[],
                top_movers_limit=cfg.top_movers,
            )
            if entity_id_column is not None
            else None
        )
        return _build_insufficient_result(
            period_column=period_column,
            target_column=target_column,
            entity_id_column=entity_id_column,
            base_period=base_label,
            compare_period=compare_label,
            aggregation=aggregation,
            sorted_periods=sorted_periods,
            n_total=n_total,
            n_base=n_base,
            n_compare=n_compare,
            usable_features=usable_features,
            dropped_features=dropped_features,
            column_metadata=metadata,
            base_value=base_value,
            compare_value=compare_value,
            actual_delta=actual_delta,
            reasons=insufficient_reasons,
            entity_bridge=entity_bridge_early,
        )

    # Шаг 2. Предобработка, стратифицированный split, обучение baseline и LightGBM.
    logger.info(
        "Шаг 2/7: предобработка (%d признаков: %d числ., %d лог., %d кат.) и обучение моделей",
        len(usable_features),
        len(numeric_features),
        len(boolean_features),
        len(categorical_features),
    )
    train_idx, test_idx = _stratified_train_test_indices(
        period_array,
        test_size=cfg.test_size,
        random_state=cfg.random_state,
    )
    df_train = df.iloc[train_idx]
    df_test = df.iloc[test_idx]
    y_train = y_all[train_idx]
    y_test = y_all[test_idx]

    x_train_lgb, x_train_ridge, train_cat_levels = _prepare_feature_frames(
        df_train,
        numeric_features=numeric_features,
        boolean_features=boolean_features,
        categorical_features=categorical_features,
    )
    x_test_lgb, x_test_ridge, _ = _prepare_feature_frames(
        df_test,
        numeric_features=numeric_features,
        boolean_features=boolean_features,
        categorical_features=categorical_features,
        category_levels=train_cat_levels,
    )
    x_full_lgb, x_full_ridge, full_cat_levels = _prepare_feature_frames(
        df,
        numeric_features=numeric_features,
        boolean_features=boolean_features,
        categorical_features=categorical_features,
    )

    numeric_and_bool = [*numeric_features, *boolean_features]

    # Baseline: Ridge-пайплайн.
    baseline_eval_model = _build_ridge_pipeline(numeric_and_bool, categorical_features)
    baseline_eval_model.fit(x_train_ridge, y_train)
    base_pred_train = np.asarray(baseline_eval_model.predict(x_train_ridge), dtype=float)
    base_pred_test = np.asarray(baseline_eval_model.predict(x_test_ridge), dtype=float)
    baseline_metrics = {
        "train": _regression_metrics(y_train, base_pred_train),
        "test": _regression_metrics(y_test, base_pred_test),
    }

    baseline_full_model = _build_ridge_pipeline(numeric_and_bool, categorical_features)
    baseline_full_model.fit(x_full_ridge, y_all)
    linear_local_attribution = _compute_linear_local_attribution(
        baseline_full_model,
        x_full_ridge,
        base_mask=base_mask,
        compare_mask=compare_mask,
        numeric_and_bool=numeric_and_bool,
        categorical_features=categorical_features,
        aggregation=aggregation,
    )

    # Нелинейная модель: LGBMRegressor на train (для несмещённой оценки test) и на полной выборке (для SHAP).
    eval_model = _build_lgbm_regressor(cfg, n_samples=len(x_train_lgb))
    eval_model.fit(x_train_lgb, y_train)
    nl_pred_train = np.asarray(eval_model.predict(x_train_lgb), dtype=float)
    nl_pred_test = np.asarray(eval_model.predict(x_test_lgb), dtype=float)
    nonlinear_metrics = {
        "train": _regression_metrics(y_train, nl_pred_train),
        "test": _regression_metrics(y_test, nl_pred_test),
    }

    full_model = _build_lgbm_regressor(cfg, n_samples=len(x_full_lgb))
    full_model.fit(x_full_lgb, y_all)

    logger.info(
        "Таблица метрик train/test:\n"
        "  Модель       | train R2 | test R2  | train MAE  | test MAE   | train RMSE | test RMSE\n"
        "  LightGBM     | %8.4f | %8.4f | %10.4f | %10.4f | %10.4f | %10.4f\n"
        "  Linear Ridge | %8.4f | %8.4f | %10.4f | %10.4f | %10.4f | %10.4f",
        nonlinear_metrics["train"]["r2"],
        nonlinear_metrics["test"]["r2"],
        nonlinear_metrics["train"]["mae"],
        nonlinear_metrics["test"]["mae"],
        nonlinear_metrics["train"]["rmse"],
        nonlinear_metrics["test"]["rmse"],
        baseline_metrics["train"]["r2"],
        baseline_metrics["test"]["r2"],
        baseline_metrics["train"]["mae"],
        baseline_metrics["test"]["mae"],
        baseline_metrics["train"]["rmse"],
        baseline_metrics["test"]["rmse"],
    )

    # Сохранение артефактов (предсказания и гиперпараметры всегда при наличии artifact_dir; модели по флагу).
    saved_artifacts: dict[str, str] = {}
    if artifact_dir is not None:
        artifact_dir.mkdir(parents=True, exist_ok=True)
        hyperparams_payload = _sanitize_json(
            {
                "config": cfg.to_dict(),
                "effective_min_child_samples_eval": eval_model.get_params()["min_child_samples"],
                "effective_min_child_samples_full": full_model.get_params()["min_child_samples"],
                "usable_features": usable_features,
                "numeric_features": numeric_features,
                "boolean_features": boolean_features,
                "categorical_features": categorical_features,
                "category_levels": full_cat_levels,
            }
        )
        (artifact_dir / "hyperparameters.json").write_text(
            json.dumps(hyperparams_payload, ensure_ascii=False, indent=2, allow_nan=False),
            encoding="utf-8",
        )
        saved_artifacts["hyperparameters"] = "hyperparameters.json"

        def _save_predictions_csv(
            filename: str,
            split_idx: np.ndarray,
            y_true_split: np.ndarray,
            pred_nl: np.ndarray,
            pred_base: np.ndarray,
        ) -> None:
            pred_data: dict[str, Any] = {
                "row_index": split_idx,
                "period": period_array[split_idx],
            }
            if entity_id_column is not None:
                pred_data["entity_id"] = df[entity_id_column].iloc[split_idx].astype(str).to_numpy()
            pred_data.update(
                {
                    "y_true": y_true_split,
                    "y_pred_nonlinear": pred_nl,
                    "y_pred_baseline": pred_base,
                    "residual_nonlinear": y_true_split - pred_nl,
                    "residual_baseline": y_true_split - pred_base,
                }
            )
            pd.DataFrame(pred_data).to_csv(artifact_dir / filename, index=False, encoding="utf-8")

        _save_predictions_csv("predictions_train.csv", train_idx, y_train, nl_pred_train, base_pred_train)
        _save_predictions_csv("predictions_test.csv", test_idx, y_test, nl_pred_test, base_pred_test)
        saved_artifacts["predictions_train"] = "predictions_train.csv"
        saved_artifacts["predictions_test"] = "predictions_test.csv"

        if cfg.save_models:
            joblib.dump(full_model, artifact_dir / "model.joblib")
            joblib.dump(baseline_full_model, artifact_dir / "baseline_model.joblib")
            saved_artifacts["model"] = "model.joblib"
            saved_artifacts["baseline_model"] = "baseline_model.joblib"

    # Шаг 3. Глобальная важность (TreeSHAP + permutation importance на test + Pearson/Spearman).
    logger.info("Шаг 3/7: расчёт глобальной важности признаков (TreeSHAP и permutation importance)")
    explainer = shap.TreeExplainer(full_model)
    shap_values = np.asarray(explainer.shap_values(x_full_lgb), dtype=float)
    if shap_values.ndim == 1:
        shap_values = shap_values[:, np.newaxis]
    expected_value = float(np.asarray(explainer.expected_value, dtype=float).reshape(-1)[0])

    mean_abs_shap = np.mean(np.abs(shap_values), axis=0)
    total_mean_abs_shap = float(np.sum(mean_abs_shap))

    perm_result = permutation_importance(
        eval_model,
        x_test_lgb,
        y_test,
        n_repeats=5,
        random_state=cfg.random_state,
        scoring="r2",
    )
    perm_means = np.asarray(perm_result.importances_mean, dtype=float)
    perm_stds = np.asarray(perm_result.importances_std, dtype=float)

    pearson_map: dict[str, float | None] = {}
    spearman_map: dict[str, float | None] = {}
    for feat in usable_features:
        if feat in numeric_and_bool:
            vals = x_full_lgb[feat].to_numpy(dtype=float)
            valid = np.isfinite(vals)
            if (
                int(np.sum(valid)) >= 3
                and float(np.std(vals[valid])) > 1e-12
                and float(np.std(y_all[valid])) > 1e-12
            ):
                p_val = float(stats.pearsonr(vals[valid], y_all[valid]).statistic)
                s_val = float(stats.spearmanr(vals[valid], y_all[valid]).statistic)
                pearson_map[feat] = p_val if math.isfinite(p_val) else None
                spearman_map[feat] = s_val if math.isfinite(s_val) else None
            else:
                pearson_map[feat] = None
                spearman_map[feat] = None
        else:
            pearson_map[feat] = None
            spearman_map[feat] = None

    global_importance: list[dict[str, Any]] = []
    for idx, feat in enumerate(usable_features):
        meta_entry = metadata.get(feat, {})
        label = str(meta_entry.get("label") or feat) if isinstance(meta_entry, dict) else feat
        share = float(mean_abs_shap[idx] / total_mean_abs_shap) if total_mean_abs_shap > 1e-12 else 0.0
        p_mean = float(perm_means[idx]) if math.isfinite(float(perm_means[idx])) else 0.0
        p_std = float(perm_stds[idx]) if math.isfinite(float(perm_stds[idx])) else 0.0
        global_importance.append(
            {
                "feature": feat,
                "label": label,
                "feature_type": feature_type_map[feat],
                "mean_abs_shap": float(mean_abs_shap[idx]),
                "shap_share": share,
                "perm_importance_mean": p_mean,
                "perm_importance_std": p_std,
                "pearson": pearson_map[feat],
                "spearman": spearman_map[feat],
            }
        )
    global_importance.sort(key=lambda item: (-item["mean_abs_shap"], item["feature"]))

    # Шаг 4. Локальная атрибуция между base_period и compare_period с точным аддитивным тождеством.
    logger.info("Шаг 4/7: расчёт локальной атрибуции (%s -> %s)", base_label, compare_label)
    if aggregation == "mean":
        local_contribs = np.mean(shap_values[compare_mask], axis=0) - np.mean(shap_values[base_mask], axis=0)
        volume_base_effect = 0.0
    else:
        local_contribs = np.sum(shap_values[compare_mask], axis=0) - np.sum(shap_values[base_mask], axis=0)
        volume_base_effect = float((n_compare - n_base) * expected_value)

    explained_delta = float(np.sum(local_contribs) + volume_base_effect)
    unexplained_residual = float(actual_delta - explained_delta)
    if abs(actual_delta) > 1e-12:
        explained_share = float(explained_delta / actual_delta)
        residual_share = float(unexplained_residual / actual_delta)
    else:
        explained_share = 0.0
        residual_share = 0.0

    entity_bridge = (
        _compute_entity_bridge(
            df,
            entity_id_column=entity_id_column,
            target_values=y_all,
            base_mask=base_mask,
            compare_mask=compare_mask,
            shap_values=shap_values,
            feature_names=usable_features,
            top_movers_limit=cfg.top_movers,
        )
        if entity_id_column is not None
        else None
    )

    # Шаг 5. Нелинейные паттерны (PDP + SHAP) и попарные взаимодействия TreeSHAP.
    logger.info("Шаг 5/7: анализ нелинейных паттернов и попарных взаимодействий")
    pdp_rng = np.random.default_rng(cfg.random_state + 17)
    top_numeric_ranked = [
        item["feature"]
        for item in global_importance
        if item["feature"] in numeric_features
    ][: cfg.top_nonlinear_features]
    global_by_feature = {item["feature"]: item for item in global_importance}
    feat_to_idx = {feat: idx for idx, feat in enumerate(usable_features)}

    nonlinear_patterns: list[dict[str, Any]] = []
    for feat in top_numeric_ranked:
        f_idx = feat_to_idx[feat]
        grid_x, pdp_y, _ = _compute_pdp_curve(full_model, x_full_lgb, feat, pdp_rng)
        col_vals = x_full_lgb[feat].to_numpy(dtype=float)
        valid_mask = np.isfinite(col_vals)
        pattern = detect_nonlinear_pattern(
            col_vals[valid_mask],
            pdp_y,
            shap_values[valid_mask, f_idx],
            grid_x,
            feature_name=feat,
        )
        g_item = global_by_feature[feat]
        nonlinear_patterns.append(
            {
                "feature": feat,
                "label": g_item["label"],
                "mean_abs_shap": g_item["mean_abs_shap"],
                "shap_share": g_item["shap_share"],
                **pattern,
            }
        )

    interactions: list[dict[str, Any]] = []
    if len(usable_features) >= 2:
        inter_rng = np.random.default_rng(cfg.random_state + 31)
        base_indices = np.where(base_mask)[0]
        compare_indices = np.where(compare_mask)[0]
        if len(base_indices) + len(compare_indices) <= cfg.max_interaction_sample:
            sample_indices = np.sort(np.concatenate([base_indices, compare_indices]))
        else:
            half = cfg.max_interaction_sample // 2
            take_base = min(len(base_indices), half)
            take_compare = min(len(compare_indices), cfg.max_interaction_sample - take_base)
            # Добираем до лимита из более крупного периода, если один период меньше half.
            if take_base + take_compare < cfg.max_interaction_sample:
                extra_base = min(len(base_indices) - take_base, cfg.max_interaction_sample - take_base - take_compare)
                take_base += extra_base
            chosen_base = inter_rng.choice(base_indices, size=take_base, replace=False)
            chosen_compare = inter_rng.choice(compare_indices, size=take_compare, replace=False)
            sample_indices = np.sort(np.concatenate([chosen_base, chosen_compare]))

        siv = _compute_interaction_tensor(
            full_model,
            x_full_lgb,
            y_all,
            sample_indices=sample_indices,
            feature_names=usable_features,
            categorical_features=categorical_features,
            cfg=cfg,
        )
        interactions = quantify_interactions(
            x_full_lgb.iloc[sample_indices],
            siv,
            feature_names=usable_features,
            period_mask_base=base_mask[sample_indices],
            period_mask_compare=compare_mask[sample_indices],
            aggregation=aggregation,
            n_base_total=n_base,
            n_compare_total=n_compare,
            top_k=cfg.top_interactions,
            categorical_features=set(categorical_features),
        )

    # Шаг 6. Проверки устойчивости (bootstrap, чувствительность к глубине, кросс-период) и вердикт надёжности.
    logger.info("Шаг 6/7: проверка устойчивости (%d bootstrap-переобучений)", cfg.n_bootstrap)
    period_to_indices = {p: np.where(period_array == p)[0] for p in sorted_periods}
    boot_global_vectors: list[np.ndarray] = []
    boot_local_matrix = np.zeros((cfg.n_bootstrap, len(usable_features)), dtype=float)

    for b_idx in range(cfg.n_bootstrap):
        b_rng = np.random.default_rng(cfg.random_state + 1000 + b_idx)
        sampled_parts: list[np.ndarray] = []
        boot_base_positions: list[np.ndarray] = []
        boot_compare_positions: list[np.ndarray] = []
        offset = 0
        for p_label in sorted_periods:
            p_indices = period_to_indices[p_label]
            resampled = b_rng.choice(p_indices, size=len(p_indices), replace=True)
            sampled_parts.append(resampled)
            if p_label == base_label:
                boot_base_positions.append(np.arange(offset, offset + len(resampled)))
            elif p_label == compare_label:
                boot_compare_positions.append(np.arange(offset, offset + len(resampled)))
            offset += len(resampled)

        boot_idx_all = np.concatenate(sampled_parts)
        x_boot = x_full_lgb.iloc[boot_idx_all]
        y_boot = y_all[boot_idx_all]

        b_model = _build_lgbm_regressor(cfg, n_samples=len(x_boot), random_state=cfg.random_state + 100 + b_idx)
        b_model.fit(x_boot, y_boot)
        b_explainer = shap.TreeExplainer(b_model)
        b_shap = np.asarray(b_explainer.shap_values(x_boot), dtype=float)
        if b_shap.ndim == 1:
            b_shap = b_shap[:, np.newaxis]

        boot_global_vectors.append(np.mean(np.abs(b_shap), axis=0))
        b_base_pos = np.concatenate(boot_base_positions)
        b_comp_pos = np.concatenate(boot_compare_positions)
        if aggregation == "mean":
            boot_local_matrix[b_idx] = np.mean(b_shap[b_comp_pos], axis=0) - np.mean(b_shap[b_base_pos], axis=0)
        else:
            boot_local_matrix[b_idx] = np.sum(b_shap[b_comp_pos], axis=0) - np.sum(b_shap[b_base_pos], axis=0)

    rank_stability = _mean_pairwise_spearman(boot_global_vectors)

    # Чувствительность к глубине деревьев (мелкие vs более глубокие деревья).
    shallow_model = _build_lgbm_regressor(
        cfg, n_samples=len(x_full_lgb), max_depth_override=3, num_leaves_override=7
    )
    deep_model = _build_lgbm_regressor(
        cfg, n_samples=len(x_full_lgb), max_depth_override=7, num_leaves_override=31
    )
    shallow_model.fit(x_full_lgb, y_all)
    deep_model.fit(x_full_lgb, y_all)
    shallow_imp = np.mean(np.abs(np.asarray(shap.TreeExplainer(shallow_model).shap_values(x_full_lgb), dtype=float)), axis=0)
    deep_imp = np.mean(np.abs(np.asarray(shap.TreeExplainer(deep_model).shap_values(x_full_lgb), dtype=float)), axis=0)
    if shallow_imp.ndim == 0:
        shallow_imp = np.array([float(shallow_imp)])
    if deep_imp.ndim == 0:
        deep_imp = np.array([float(deep_imp)])
    param_rank_stability = _mean_pairwise_spearman([mean_abs_shap, shallow_imp, deep_imp])

    # Кросс-периодная проверка при наличии >= 3 периодов.
    cross_period_r2: float | None = None
    if len(sorted_periods) >= 3:
        other_mask = ~compare_mask
        if int(np.sum(other_mask)) >= cfg.min_period_rows and int(np.sum(compare_mask)) >= 5:
            x_cp_train, _, cp_levels = _prepare_feature_frames(
                df.loc[other_mask],
                numeric_features=numeric_features,
                boolean_features=boolean_features,
                categorical_features=categorical_features,
            )
            x_cp_test, _, _ = _prepare_feature_frames(
                df.loc[compare_mask],
                numeric_features=numeric_features,
                boolean_features=boolean_features,
                categorical_features=categorical_features,
                category_levels=cp_levels,
            )
            cp_model = _build_lgbm_regressor(cfg, n_samples=len(x_cp_train))
            cp_model.fit(x_cp_train, y_all[other_mask])
            cp_pred = np.asarray(cp_model.predict(x_cp_test), dtype=float)
            cross_period_r2 = _regression_metrics(y_all[compare_mask], cp_pred)["r2"]

    # Собираем локальную атрибуцию с доверительными интервалами и устойчивостью знака из bootstrap.
    total_abs_contribs = float(np.sum(np.abs(local_contribs)))
    local_attribution: list[dict[str, Any]] = []
    for idx, feat in enumerate(usable_features):
        contrib = float(local_contribs[idx])
        boot_vals = boot_local_matrix[:, idx]
        ci_low = float(np.percentile(boot_vals, 5))
        ci_high = float(np.percentile(boot_vals, 95))
        if abs(contrib) <= 1e-12:
            sign_stab = float(np.mean(np.abs(boot_vals) <= 1e-12))
        else:
            sign_stab = float(np.mean(np.sign(boot_vals) == np.sign(contrib)))

        if feat in numeric_and_bool:
            base_col = x_full_lgb[feat].to_numpy(dtype=float)[base_mask]
            comp_col = x_full_lgb[feat].to_numpy(dtype=float)[compare_mask]
            base_valid = base_col[np.isfinite(base_col)]
            comp_valid = comp_col[np.isfinite(comp_col)]
            base_mean_val: float | None = float(np.mean(base_valid)) if len(base_valid) > 0 else None
            comp_mean_val: float | None = float(np.mean(comp_valid)) if len(comp_valid) > 0 else None
        else:
            base_mean_val = None
            comp_mean_val = None

        g_item = global_by_feature[feat]
        local_attribution.append(
            {
                "feature": feat,
                "label": g_item["label"],
                "feature_type": feature_type_map[feat],
                "contribution": contrib,
                "contribution_share": float(contrib / actual_delta) if abs(actual_delta) > 1e-12 else 0.0,
                "abs_contribution_share": float(abs(contrib) / total_abs_contribs) if total_abs_contribs > 1e-12 else 0.0,
                "base_mean_shap": float(np.mean(shap_values[base_mask, idx])),
                "compare_mean_shap": float(np.mean(shap_values[compare_mask, idx])),
                "base_mean_value": base_mean_val,
                "compare_mean_value": comp_mean_val,
                "ci_low": ci_low,
                "ci_high": ci_high,
                "sign_stability": sign_stab,
            }
        )
    local_attribution.sort(key=lambda item: (-abs(item["contribution"]), item["feature"]))

    # Вердикт надёжности и явные ограничения.
    test_r2 = nonlinear_metrics["test"]["r2"]
    reasons: list[dict[str, str]] = []
    if test_r2 < cfg.unstable_r2_threshold:
        reasons.append(
            {
                "code": "LOW_TEST_R2",
                "severity": "error",
                "message": (
                    f"Низкое качество модели на отложенной выборке: test R2 = {test_r2:.3f} "
                    f"(ниже порога {cfg.unstable_r2_threshold:.2f})."
                ),
            }
        )
    elif test_r2 < cfg.reliable_r2_threshold:
        reasons.append(
            {
                "code": "MODERATE_TEST_R2",
                "severity": "warning",
                "message": (
                    f"Умеренное качество модели на test: R2 = {test_r2:.3f} "
                    f"(порог высокой надёжности {cfg.reliable_r2_threshold:.2f})."
                ),
            }
        )

    if rank_stability < cfg.unstable_rank_stability:
        reasons.append(
            {
                "code": "LOW_RANK_STABILITY",
                "severity": "error",
                "message": (
                    f"Низкая устойчивость ранжирования факторов при bootstrap: "
                    f"Spearman = {rank_stability:.3f} (порог {cfg.unstable_rank_stability:.2f})."
                ),
            }
        )
    elif rank_stability < cfg.reliable_rank_stability:
        reasons.append(
            {
                "code": "MODERATE_RANK_STABILITY",
                "severity": "warning",
                "message": (
                    f"Умеренная устойчивость ранжирования при bootstrap: "
                    f"Spearman = {rank_stability:.3f} (порог {cfg.reliable_rank_stability:.2f})."
                ),
            }
        )

    if param_rank_stability < cfg.unstable_rank_stability:
        reasons.append(
            {
                "code": "HIGH_PARAM_SENSITIVITY",
                "severity": "warning",
                "message": (
                    f"Ранжирование признаков чувствительно к глубине деревьев: "
                    f"Spearman = {param_rank_stability:.3f}."
                ),
            }
        )

    high_unexplained_residual = abs(actual_delta) > 1e-12 and abs(residual_share) > 0.35
    if high_unexplained_residual:
        reasons.append(
            {
                "code": "HIGH_UNEXPLAINED_RESIDUAL",
                "severity": "warning",
                "message": f"Высокая доля необъяснённого остатка: {abs(residual_share) * 100:.1f}% от фактического изменения.",
            }
        )

    low_cross_period = cross_period_r2 is not None and cross_period_r2 < cfg.unstable_r2_threshold
    if low_cross_period:
        assert cross_period_r2 is not None
        reasons.append(
            {
                "code": "LOW_CROSS_PERIOD_R2",
                "severity": "warning",
                "message": (
                    f"Низкое качество кросс-периодного обобщения на сравниваемый период: "
                    f"cross_period_r2 = {cross_period_r2:.3f} (порог {cfg.unstable_r2_threshold:.2f})."
                ),
            }
        )

    if test_r2 < cfg.unstable_r2_threshold or rank_stability < cfg.unstable_rank_stability:
        reliability_status = "unstable"
    elif (
        test_r2 >= cfg.reliable_r2_threshold
        and rank_stability >= cfg.reliable_rank_stability
        and param_rank_stability >= cfg.unstable_rank_stability
        and not high_unexplained_residual
        and not low_cross_period
    ):
        reliability_status = "reliable"
    else:
        reliability_status = "caution"

    if not reasons:
        reasons.append(
            {
                "code": "GOOD_FIT_AND_STABILITY",
                "severity": "info",
                "message": (
                    f"Модель показывает устойчивое качество на test (R2 = {test_r2:.3f}) "
                    f"и стабильное ранжирование факторов (Spearman = {rank_stability:.3f})."
                ),
            }
        )

    r2_comp = max(0.0, min(1.0, test_r2))
    rank_comp = max(0.0, min(1.0, rank_stability))
    param_comp = max(0.0, min(1.0, param_rank_stability))
    confidence_score = float(0.50 * r2_comp + 0.30 * rank_comp + 0.20 * param_comp)
    if reliability_status == "unstable":
        confidence_score = min(confidence_score, 0.35)

    limitations: list[str] = [
        "Факторный анализ оценивает статистический вклад признаков в прогноз модели и не доказывает причинно-следственную связь без предметной проверки.",
        "Древесные модели (LightGBM) не экстраполируют тренды за пределы диапазона значений, наблюдавшегося в выборке.",
    ]
    collinear_pairs = _detect_collinear_pairs(df, numeric_features)
    if collinear_pairs:
        top_pairs_text = ", ".join(f"{a} и {b} (r={c:.2f})" for a, b, c in collinear_pairs[:3])
        limitations.append(
            f"Обнаружена сильная корреляция между признаками ({top_pairs_text}): TreeSHAP распределяет совместный вклад между коррелированными факторами."
        )

    # Шаг 7. Сравнение с линейным baseline и выявление упущенных линейной моделью эффектов.
    logger.info("Шаг 7/7: сравнение с линейным baseline (Ridge)")
    r2_gain = float(nonlinear_metrics["test"]["r2"] - baseline_metrics["test"]["r2"])
    base_mae = baseline_metrics["test"]["mae"]
    nl_mae = nonlinear_metrics["test"]["mae"]
    mae_reduction_pct = float((base_mae - nl_mae) / base_mae * 100.0) if base_mae > 1e-12 else 0.0

    pattern_by_feature = {item["feature"]: item for item in nonlinear_patterns}
    missed_by_linear: list[dict[str, Any]] = []
    for item in global_importance:
        feat = item["feature"]
        pearson_val = item["pearson"]
        if item["shap_share"] >= 0.08 and pearson_val is not None and abs(pearson_val) < 0.25:
            p_info = pattern_by_feature.get(feat)
            p_type = p_info["pattern_type"] if p_info else "nonlinear_complex"
            missed_by_linear.append(
                {
                    "kind": "feature",
                    "name": feat,
                    "label": item["label"],
                    "shap_share": item["shap_share"],
                    "pearson": pearson_val,
                    "pattern_type": p_type,
                    "reason": (
                        f"Высокий вклад в нелинейной модели ({item['shap_share'] * 100:.1f}% SHAP), "
                        f"но слабая линейная корреляция (r = {pearson_val:.2f}, паттерн: {p_type})."
                    ),
                }
            )

    for inter in interactions[:3]:
        if total_mean_abs_shap > 1e-12 and (inter["mean_abs_interaction"] / total_mean_abs_shap) >= 0.05:
            missed_by_linear.append(
                {
                    "kind": "interaction",
                    "name": f"{inter['feature_a']} x {inter['feature_b']}",
                    "features": [inter["feature_a"], inter["feature_b"]],
                    "mean_abs_interaction": inter["mean_abs_interaction"],
                    "interaction_share": inter["interaction_share"],
                    "reason": (
                        f"Попарное взаимодействие '{inter['feature_a']}' и '{inter['feature_b']}' "
                        f"недоступно аддитивной линейной модели."
                    ),
                }
            )

    result: dict[str, Any] = {
        "meta": {
            "method": "lightgbm_treeshap",
            "period_column": period_column,
            "target_column": target_column,
            "entity_id_column": entity_id_column,
            "base_period": base_label,
            "compare_period": compare_label,
            "aggregation": aggregation,
            "n_total": n_total,
            "n_base": n_base,
            "n_compare": n_compare,
            "n_train": int(len(train_idx)),
            "n_test": int(len(test_idx)),
            "periods": sorted_periods,
            "usable_features": usable_features,
            "numeric_features": numeric_features,
            "boolean_features": boolean_features,
            "categorical_features": categorical_features,
            "dropped_features": dropped_features,
            "column_metadata": metadata,
        },
        "summary": {
            "base_value": base_value,
            "compare_value": compare_value,
            "actual_delta": actual_delta,
            "explained_delta": explained_delta,
            "volume_base_effect": volume_base_effect,
            "unexplained_residual": unexplained_residual,
            "explained_share": explained_share,
            "residual_share": residual_share,
        },
        "metrics": {
            "nonlinear": nonlinear_metrics,
            "baseline": baseline_metrics,
        },
        "global_importance": global_importance,
        "local_attribution": local_attribution,
        "entity_bridge": entity_bridge,
        "nonlinear_patterns": nonlinear_patterns,
        "interactions": interactions,
        "stability": {
            "n_bootstrap": cfg.n_bootstrap,
            "rank_stability": rank_stability,
            "param_rank_stability": param_rank_stability,
            "cross_period_r2": cross_period_r2,
        },
        "reliability": {
            "status": reliability_status,
            "confidence_score": confidence_score,
            "reasons": reasons,
            "limitations": limitations,
        },
        "baseline_comparison": {
            "nonlinear": nonlinear_metrics,
            "linear_ridge": baseline_metrics,
            "r2_gain": r2_gain,
            "mae_reduction_pct": mae_reduction_pct,
            "linear_local_attribution": linear_local_attribution,
            "missed_by_linear": missed_by_linear,
        },
        "artifacts": saved_artifacts,
    }
    return _sanitize_json(result)
