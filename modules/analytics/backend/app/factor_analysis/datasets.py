from __future__ import annotations

import csv
import io
import math
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import DomainError
from app.domain.valuation import (
    CONTINUOUS_ZERO_ACT365,
    EFFECTIVE_ACT365,
    BoundaryPolicy,
    interpolate_zero_rate,
    value_events,
)
from app.factor_analysis.profiler import profile_dataset
from app.market_data import discount_points
from app.models import (
    AnalyticalDataset,
    CalculationRun,
    CashflowEvent,
    MarketDataSnapshot,
    PortfolioVersion,
    uuid_str,
)


MAX_FACTOR_CSV_BYTES = 50 * 1024 * 1024
TargetMetric = Literal["npv", "pv", "balance"]

# Запрещённые имена признаков для защиты от утечки целевой переменной.
_FORBIDDEN_LEAKAGE_FEATURES = frozenset(
    {"pv", "npv", "present_value", "discounted_cashflow", "discounted_cf_sum"}
)

RISQ_COLUMN_METADATA: dict[str, dict[str, str]] = {
    "period_date": {
        "label": "Дата периода оценки",
        "description": "Дата оценки (или уникальный идентификатор прогона при совпадении дат)",
        "unit": "дата",
    },
    "deal_id": {
        "label": "Идентификатор сделки",
        "description": "Бизнес-идентификатор сделки в портфеле Risq",
        "unit": "текст",
    },
    "npv": {
        "label": "Чистая приведённая стоимость (NPV)",
        "description": "Разница между приведённой стоимостью денежных потоков (PV) и текущим балансом сделки",
        "unit": "RUB",
    },
    "pv": {
        "label": "Приведённая стоимость (PV)",
        "description": "Сумма дисконтированных будущих денежных потоков сделки на дату оценки",
        "unit": "RUB",
    },
    "balance": {
        "label": "Балансовый остаток",
        "description": "Текущий остаток основного долга со знаком (кредиты > 0, депозиты < 0)",
        "unit": "RUB",
    },
    "current_principal_amt": {
        "label": "Текущий остаток основного долга",
        "description": "Текущая сумма основного долга сделки со знаком (кредиты положительные, депозиты отрицательные)",
        "unit": "RUB",
    },
    "interest_rate": {
        "label": "Договорная ставка / спред",
        "description": "Фиксированная годовая ставка сделки или спред плавающей ставки в долях",
        "unit": "доли",
    },
    "discriminator": {
        "label": "Тип графика погашения",
        "description": "Схема погашения сделки: аннуитет (ANN), равномерный (RGM) или простой в конце срока (SIMPLE)",
        "unit": "категория",
    },
    "rate_type_cd": {
        "label": "Тип процентной ставки",
        "description": "Фиксированная (FIXED) или плавающая (FLOAT) процентная ставка",
        "unit": "категория",
    },
    "product": {
        "label": "Продуктовый сегмент",
        "description": "Код банковского продукта или сегмента портфеля",
        "unit": "категория",
    },
    "is_credit": {
        "label": "Признак кредита",
        "description": "Логический флаг: истина для кредитных сделок, ложь для депозитов",
        "unit": "флаг",
    },
    "remaining_term_years": {
        "label": "Остаточный срок до погашения",
        "description": "Количество лет от даты оценки до даты погашения сделки (ACT/365)",
        "unit": "лет",
    },
    "deal_age_years": {
        "label": "Возраст сделки",
        "description": "Количество лет от даты выдачи сделки до даты оценки (ACT/365)",
        "unit": "лет",
    },
    "cap_limit_interest_rate": {
        "label": "Верхнее ограничение ставки (Cap)",
        "description": "Максимально допустимый уровень плавающей ставки по договору",
        "unit": "доли",
    },
    "floor_limit_interest_rate": {
        "label": "Нижнее ограничение ставки (Floor)",
        "description": "Минимально допустимый уровень плавающей ставки по договору",
        "unit": "доли",
    },
    "has_cap": {
        "label": "Наличие Cap",
        "description": "Флаг наличия верхнего ограничения процентной ставки по сделке",
        "unit": "флаг",
    },
    "has_floor": {
        "label": "Наличие Floor",
        "description": "Флаг наличия нижнего ограничения процентной ставки по сделке",
        "unit": "флаг",
    },
    "has_subsidy": {
        "label": "Наличие субсидирования",
        "description": "Флаг наличия субсидируемой составляющей процентной ставки",
        "unit": "флаг",
    },
    "accrued_interest": {
        "label": "Накопленные проценты",
        "description": "Сумма начисленных, но не выплаченных процентов на дату оценки",
        "unit": "RUB",
    },
    "payment_event_count": {
        "label": "Количество будущих платежей",
        "description": "Число будущих событий денежного потока по сделке",
        "unit": "шт.",
    },
    "weighted_avg_life_years": {
        "label": "Средневзвешенный срок жизни (WAL)",
        "description": "Средневзвешенный по недисконтированным потокам срок до погашения в годах",
        "unit": "лет",
    },
    "curve_rate_1y": {
        "label": "Ставка кривой (1 год)",
        "description": "Дисконтная ставка рыночной кривой на сроке 1 год",
        "unit": "доли",
    },
    "curve_rate_3y": {
        "label": "Ставка кривой (3 года)",
        "description": "Дисконтная ставка рыночной кривой на сроке 3 года",
        "unit": "доли",
    },
    "curve_rate_5y": {
        "label": "Ставка кривой (5 лет)",
        "description": "Дисконтная ставка рыночной кривой на сроке 5 лет",
        "unit": "доли",
    },
    "curve_rate_10y": {
        "label": "Ставка кривой (10 лет)",
        "description": "Дисконтная ставка рыночной кривой на сроке 10 лет",
        "unit": "доли",
    },
    "curve_slope_10y_1y": {
        "label": "Наклон кривой (10Y - 1Y)",
        "description": "Разница между 10-летней и 1-летней ставками дисконтной кривой",
        "unit": "доли",
    },
    "curve_curvature": {
        "label": "Кривизна кривой (бабочка)",
        "description": "Показатель кривизны дисконтной кривой: 2 * R(5Y) - R(1Y) - R(10Y)",
        "unit": "доли",
    },
    "curve_mean_rate": {
        "label": "Средний уровень кривой",
        "description": "Среднее арифметическое ставок по всем узловым точкам дисконтной кривой",
        "unit": "доли",
    },
}


def _detect_delimiter(text: str) -> str:
    """Определить разделитель CSV (поддерживаются запятая и точка с запятой)."""
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return ","
    header = lines[0]
    sample = "\n".join(lines[:10])
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;")
        if dialect.delimiter in (",", ";"):
            return dialect.delimiter
    except csv.Error:
        pass
    return ";" if header.count(";") > header.count(",") else ","


def _normalize_column_metadata(
    raw_metadata: dict[str, Any] | None,
) -> dict[str, dict[str, str]]:
    if not raw_metadata:
        return {}
    normalized: dict[str, dict[str, str]] = {}
    for col, entry in raw_metadata.items():
        if not isinstance(entry, dict):
            raise DomainError(
                "INVALID_COLUMN_METADATA",
                f"Метаданные для колонки '{col}' должны быть объектом",
                status_code=422,
            )
        normalized[str(col)] = {
            "label": str(entry.get("label") or col),
            "description": str(entry.get("description") or ""),
            "unit": str(entry.get("unit") or ""),
        }
    return normalized


def _resolve_dataset_path(storage_path: str) -> Path:
    """Разрешить путь к файлу датасета строго внутри каталога артефактов."""
    root = get_settings().artifacts_dir.resolve()
    candidate = Path(storage_path)
    resolved = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    if root not in resolved.parents:
        raise DomainError(
            "INVALID_DATASET_PATH",
            "Недопустимый путь к файлу датасета вне каталога артефактов",
            status_code=400,
        )
    return resolved


def _save_normalized_csv(df: pd.DataFrame, dataset_id: str) -> str:
    root = get_settings().artifacts_dir.resolve()
    target_dir = root / "factor_datasets"
    target_dir.mkdir(parents=True, exist_ok=True)
    target_file = target_dir / f"{dataset_id}.csv"
    df.to_csv(target_file, index=False, encoding="utf-8")
    return str(Path("factor_datasets") / f"{dataset_id}.csv")


def dataset_summary_payload(dataset: AnalyticalDataset) -> dict[str, Any]:
    return {
        "id": dataset.id,
        "name": dataset.name,
        "source_type": dataset.source_type,
        "period_column": dataset.period_column,
        "target_column": dataset.target_column,
        "entity_id_column": dataset.entity_id_column,
        "feature_columns": dataset.feature_columns,
        "row_count": dataset.row_count,
        "periods": dataset.periods,
        "source_run_ids": dataset.source_run_ids,
        "created_at": dataset.created_at,
    }


def dataset_detail_payload(dataset: AnalyticalDataset) -> dict[str, Any]:
    return {
        **dataset_summary_payload(dataset),
        "column_metadata": dataset.column_metadata,
        "storage_path": dataset.storage_path,
        "profile": dataset.profile_json,
    }


def load_dataset_dataframe(dataset: AnalyticalDataset) -> pd.DataFrame:
    """Загрузить нормализованный CSV аналитического датасета с диска."""
    path = _resolve_dataset_path(dataset.storage_path)
    if not path.is_file():
        raise DomainError(
            "DATASET_FILE_MISSING",
            f"Файл аналитического датасета '{dataset.id}' не найден на диске",
            status_code=404,
        )
    dtype_overrides: dict[str, Any] = {dataset.period_column: str}
    if dataset.entity_id_column:
        dtype_overrides[dataset.entity_id_column] = str
    return pd.read_csv(path, dtype=dtype_overrides)


def create_dataset_from_csv(
    db: Session,
    *,
    content: bytes,
    name: str,
    period_column: str,
    target_column: str,
    entity_id_column: str | None = None,
    feature_columns: list[str] | None = None,
    column_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Импортировать пользовательский многопериодный CSV, провалидировать и спрофилировать его.

    Args:
        db: Сессия базы данных.
        content: Сырые байты CSV-файла (UTF-8 или UTF-8-SIG, разделитель ',' или ';').
        name: Название датасета.
        period_column: Колонка с периодом.
        target_column: Числовая целевая колонка.
        entity_id_column: Необязательная колонка идентификатора сущности.
        feature_columns: Необязательный явный список признаков.
        column_metadata: Необязательный словарь бизнес-описаний колонок.

    Returns:
        Сериализованный словарь созданного датасета вместе с профилем.

    Raises:
        DomainError: При превышении размера, ошибке декодирования/парсинга или невалидных колонках.
    """
    if len(content) > MAX_FACTOR_CSV_BYTES:
        raise DomainError("FILE_TOO_LARGE", "Максимальный размер CSV - 50 МБ", status_code=413)
    if not name.strip():
        raise DomainError("INVALID_NAME", "Укажите непустое название датасета", status_code=422)

    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DomainError("BAD_CSV", "Не удалось декодировать CSV в UTF-8", status_code=422) from exc

    stripped_text = text.lstrip("\r\n")
    if not stripped_text.strip():
        raise DomainError("EMPTY_CSV", "CSV-файл пуст", status_code=422)

    delimiter = _detect_delimiter(stripped_text)

    # Сначала читаем сырой заголовок через csv.reader, чтобы не позволить pandas переименовать дубликаты.
    try:
        raw_header = next(csv.reader(io.StringIO(stripped_text), delimiter=delimiter), None)
    except csv.Error as exc:
        raise DomainError("BAD_CSV", f"Не удалось прочитать заголовок CSV: {exc}", status_code=422) from exc

    if not raw_header:
        raise DomainError("EMPTY_CSV", "CSV-файл не содержит заголовка", status_code=422)

    cleaned_columns = [col.strip() for col in raw_header]
    if any(not col for col in cleaned_columns):
        raise DomainError("INVALID_CSV_HEADER", "Заголовок CSV содержит пустое имя колонки", status_code=422)
    if len(cleaned_columns) != len(set(cleaned_columns)):
        raise DomainError("DUPLICATE_COLUMNS", "CSV содержит повторяющиеся названия колонок", status_code=422)

    dtype_overrides: dict[str, Any] = {period_column: str}
    if entity_id_column:
        dtype_overrides[entity_id_column] = str

    try:
        df = pd.read_csv(
            io.StringIO(stripped_text),
            sep=delimiter,
            names=cleaned_columns,
            header=0,
            dtype=dtype_overrides,
        )
    except Exception as exc:
        raise DomainError(
            "BAD_CSV", f"Не удалось разобрать CSV: {exc}", status_code=422,
        ) from exc

    if df.empty:
        raise DomainError("EMPTY_CSV", "CSV-файл не содержит строк с данными", status_code=422)

    if entity_id_column is not None and entity_id_column in df.columns:
        non_null_entity = df[entity_id_column].notna()
        df.loc[non_null_entity, entity_id_column] = (
            df.loc[non_null_entity, entity_id_column].astype(str).str.strip()
        )

    try:
        profile = profile_dataset(
            df,
            period_column=period_column,
            target_column=target_column,
            entity_id_column=entity_id_column,
            feature_columns=feature_columns,
        )
    except ValueError as exc:
        raise DomainError("DATASET_VALIDATION_FAILED", str(exc), status_code=422) from exc

    # Нормализуем метки периодов перед сохранением CSV, чтобы они точно совпадали с dataset.periods.
    df[period_column] = df[period_column].astype(str).str.strip()

    reserved = {period_column, target_column} | ({entity_id_column} if entity_id_column else set())
    resolved_features = (
        list(feature_columns)
        if feature_columns is not None
        else [col for col in df.columns if col not in reserved]
    )
    normalized_metadata = _normalize_column_metadata(column_metadata)

    dataset_id = uuid_str()
    storage_path = _save_normalized_csv(df, dataset_id)

    dataset = AnalyticalDataset(
        id=dataset_id,
        name=name.strip(),
        source_type="uploaded_csv",
        period_column=period_column,
        target_column=target_column,
        entity_id_column=entity_id_column,
        feature_columns=resolved_features,
        column_metadata=normalized_metadata,
        row_count=int(profile["overview"]["row_count"]),
        periods=list(profile["overview"]["periods"]),
        storage_path=storage_path,
        profile_json=profile,
        source_run_ids=[],
    )
    db.add(dataset)
    db.commit()
    db.refresh(dataset)
    return dataset_detail_payload(dataset)


def _parse_optional_float(raw: Any) -> float | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        value = float(Decimal(text))
    except (InvalidOperation, ValueError):
        return None
    return value if math.isfinite(value) else None


def _compute_weighted_avg_life(
    events: list[CashflowEvent],
    valuation_date: date,
    fallback_years: float,
) -> float:
    """Рассчитать недисконтированный средневзвешенный срок жизни (WAL) сделки в годах."""
    principal_events = [
        ev for ev in events if ev.stream == "principal" and ev.payment_date > valuation_date and ev.amount != 0
    ]
    candidates = principal_events or [
        ev for ev in events if ev.payment_date > valuation_date and ev.amount != 0
    ]
    if not candidates:
        return fallback_years
    weighted_sum = 0.0
    total_weight = 0.0
    for ev in candidates:
        weight = abs(float(ev.amount))
        tenor_years = (ev.payment_date - valuation_date).days / 365.0
        weighted_sum += weight * tenor_years
        total_weight += weight
    if total_weight <= 0.0:
        return fallback_years
    return weighted_sum / total_weight


def _extract_curve_features(snapshot: MarketDataSnapshot, scenario: str) -> dict[str, float]:
    points = discount_points(snapshot, scenario)
    if not points:
        raise DomainError("CURVE_EMPTY", "Снимок кривой не содержит точек", status_code=422)
    r_1y = float(interpolate_zero_rate(points, Decimal("1"), boundary_policy="flat"))
    r_3y = float(interpolate_zero_rate(points, Decimal("3"), boundary_policy="flat"))
    r_5y = float(interpolate_zero_rate(points, Decimal("5"), boundary_policy="flat"))
    r_10y = float(interpolate_zero_rate(points, Decimal("10"), boundary_policy="flat"))
    mean_rate = float(sum((p.rate_decimal for p in points), Decimal(0)) / Decimal(len(points)))
    return {
        "curve_rate_1y": r_1y,
        "curve_rate_3y": r_3y,
        "curve_rate_5y": r_5y,
        "curve_rate_10y": r_10y,
        "curve_slope_10y_1y": r_10y - r_1y,
        "curve_curvature": 2.0 * r_5y - r_1y - r_10y,
        "curve_mean_rate": mean_rate,
    }


def create_dataset_from_risq_runs(
    db: Session,
    *,
    run_ids: list[str],
    target_metric: TargetMetric = "npv",
    name: str | None = None,
) -> dict[str, Any]:
    """Собрать многопериодный аналитический датасет сделок из сохранённых запусков Risq.

    Если несколько запусков имеют одинаковую `valuation_date`, метка `period_date`
    автоматически дополняется коротким суффиксом `run_id` для избежания коллизии периодов.

    Args:
        db: Сессия базы данных.
        run_ids: Список идентификаторов запусков `CalculationRun`.
        target_metric: Целевая метрика на уровне сделки ("npv", "pv" или "balance").
        name: Необязательное пользовательское название датасета.

    Returns:
        Сериализованный словарь созданного датасета вместе с профилем.

    Raises:
        DomainError: Если запуск не найден (404), отсутствуют потоки, сделки или снимок кривой (422).
    """
    if not run_ids:
        raise DomainError("RUN_IDS_REQUIRED", "Укажите хотя бы один идентификатор запуска", status_code=422)
    if len(run_ids) != len(set(run_ids)):
        raise DomainError("DUPLICATE_RUN_IDS", "Список запусков содержит повторяющиеся идентификаторы", status_code=422)
    if target_metric not in ("npv", "pv", "balance"):
        raise DomainError("INVALID_TARGET_METRIC", f"Неподдерживаемая целевая метрика: {target_metric}", status_code=422)

    loaded_runs: list[tuple[CalculationRun, PortfolioVersion, MarketDataSnapshot, list[CashflowEvent]]] = []
    for run_id in run_ids:
        run = db.get(CalculationRun, run_id)
        if run is None:
            raise DomainError("RUN_NOT_FOUND", f"Запуск {run_id} не найден", status_code=404)
        if run.status != "succeeded":
            raise DomainError(
                "RUN_NOT_SUCCEEDED",
                f"Запуск {run_id} не завершён успешно (статус: {run.status})",
                status_code=422,
            )
        if not run.portfolio_version_id or not run.valuation_date or not run.market_snapshot_id:
            raise DomainError(
                "RUN_INCOMPLETE",
                f"Запуск {run_id} не содержит версии портфеля, даты оценки или снимка кривой",
                status_code=422,
            )
        version = db.get(PortfolioVersion, run.portfolio_version_id)
        if version is None or not version.deals:
            raise DomainError(
                "PORTFOLIO_EMPTY",
                f"У запуска {run_id} отсутствуют сделки портфеля",
                status_code=422,
            )
        snapshot = db.get(MarketDataSnapshot, run.market_snapshot_id)
        if snapshot is None or not snapshot.points:
            raise DomainError(
                "SNAPSHOT_MISSING",
                f"У запуска {run_id} отсутствует корректный снимок дисконтной кривой",
                status_code=422,
            )
        events = list(
            db.scalars(
                select(CashflowEvent)
                .where(CashflowEvent.run_id == run.id)
                .order_by(CashflowEvent.id)
            ).all()
        )
        if not events:
            raise DomainError(
                "CASHFLOW_EVENTS_MISSING",
                f"У запуска {run_id} отсутствуют сохранённые денежные потоки",
                status_code=422,
            )
        loaded_runs.append((run, version, snapshot, events))

    date_counts = Counter(run.valuation_date for run, _, _, _ in loaded_runs)

    feature_columns: list[str] = []
    if target_metric != "balance":
        feature_columns.append("current_principal_amt")
    feature_columns.extend(
        [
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
        ]
    )

    # Жёсткая проверка отсутствия утечки целевых величин в список признаков.
    forbidden = set(_FORBIDDEN_LEAKAGE_FEATURES) | {target_metric}
    if target_metric == "balance":
        forbidden.add("current_principal_amt")
    leaked = forbidden.intersection(feature_columns)
    if leaked:
        raise DomainError(
            "TARGET_LEAKAGE_DETECTED",
            f"Обнаружена утечка целевой переменной в признаки: {', '.join(sorted(leaked))}",
            status_code=500,
        )

    rows: list[dict[str, Any]] = []
    for run, version, snapshot, events in loaded_runs:
        val_date = run.valuation_date
        assert val_date is not None
        period_label = (
            val_date.isoformat()
            if date_counts[val_date] == 1
            else f"{val_date.isoformat()} ({run.id[:8]})"
        )
        discount_scenario = (run.inputs or {}).get("discount_scenario") or snapshot.scenario or "base"
        points = discount_points(snapshot, discount_scenario)
        method = run.method_version or (
            CONTINUOUS_ZERO_ACT365 if snapshot.curve_type == "zero_rate" else EFFECTIVE_ACT365
        )
        event_dicts = [
            {
                "deal_id": ev.business_deal_id,
                "payment_date": ev.payment_date,
                "amount": ev.amount,
            }
            for ev in events
        ]
        raw_policy = (run.inputs or {}).get("boundary_policy", "flat")
        if raw_policy not in ("flat", "strict"):
            raise DomainError(
                "INVALID_BOUNDARY_POLICY",
                f"Неизвестная политика границ кривой у запуска {run.id}: {raw_policy}",
                status_code=422,
            )
        boundary_policy: BoundaryPolicy = "strict" if raw_policy == "strict" else "flat"
        try:
            valued, _ = value_events(
                event_dicts,
                val_date,
                points,
                method=method,
                boundary_policy=boundary_policy,
            )
        except ValueError as exc:
            raise DomainError("VALUATION_FAILED", str(exc), status_code=422) from exc

        pv_by_deal: dict[str, Decimal] = defaultdict(Decimal)
        for valued_event in valued:
            pv_by_deal[valued_event.deal_id] += valued_event.present_value

        events_by_deal: dict[str, list[CashflowEvent]] = defaultdict(list)
        for ev in events:
            events_by_deal[ev.business_deal_id].append(ev)

        curve_features = _extract_curve_features(snapshot, discount_scenario)

        for deal in sorted(version.deals, key=lambda item: item.business_deal_id):
            deal_events = events_by_deal.get(deal.business_deal_id, [])
            pv_val = pv_by_deal.get(deal.business_deal_id, Decimal(0))
            balance_val = deal.principal
            npv_val = pv_val - balance_val

            if target_metric == "npv":
                target_val = float(npv_val)
            elif target_metric == "pv":
                target_val = float(pv_val)
            else:
                target_val = float(balance_val)

            raw = deal.raw_fields or {}
            remaining_term_years = max(0.0, (deal.maturity_date - val_date).days / 365.0)
            deal_age_years = max(0.0, (val_date - deal.deal_date).days / 365.0)
            cap_rate = _parse_optional_float(raw.get("cap_limit_interest_rate"))
            floor_rate = _parse_optional_float(raw.get("floor_limit_interest_rate"))
            accrued_interest = _parse_optional_float(raw.get("accrued_interest"))
            has_subsidy = bool(
                str(raw.get("sub_rate_type_cd") or "").strip()
                or str(raw.get("sub_interest_rate") or "").strip()
            )
            product = str(
                raw.get("product")
                or ("SYNTHETIC_CREDIT" if deal.kind == "credit" else "SYNTHETIC_DEPOSIT")
            )
            future_nonzero_events = [
                ev for ev in deal_events if ev.payment_date > val_date and ev.amount != 0
            ]
            wal_years = _compute_weighted_avg_life(future_nonzero_events, val_date, remaining_term_years)

            row: dict[str, Any] = {
                "period_date": period_label,
                "deal_id": deal.business_deal_id,
                target_metric: target_val,
            }
            if target_metric != "balance":
                row["current_principal_amt"] = float(deal.principal)
            row.update(
                {
                    "interest_rate": float(deal.interest_rate),
                    "discriminator": str(deal.discriminator),
                    "rate_type_cd": str(deal.rate_type),
                    "product": product,
                    "is_credit": deal.kind == "credit",
                    "remaining_term_years": remaining_term_years,
                    "deal_age_years": deal_age_years,
                    "cap_limit_interest_rate": cap_rate,
                    "floor_limit_interest_rate": floor_rate,
                    "has_cap": cap_rate is not None,
                    "has_floor": floor_rate is not None,
                    "has_subsidy": has_subsidy,
                    "accrued_interest": accrued_interest if accrued_interest is not None else 0.0,
                    "payment_event_count": len(future_nonzero_events),
                    "weighted_avg_life_years": wal_years,
                    **curve_features,
                }
            )
            rows.append(row)

    ordered_columns = ["period_date", "deal_id", target_metric, *feature_columns]
    df = pd.DataFrame(rows, columns=ordered_columns)

    try:
        profile = profile_dataset(
            df,
            period_column="period_date",
            target_column=target_metric,
            entity_id_column="deal_id",
            feature_columns=feature_columns,
        )
    except ValueError as exc:
        raise DomainError("DATASET_VALIDATION_FAILED", str(exc), status_code=422) from exc

    column_metadata = {
        col: dict(RISQ_COLUMN_METADATA[col])
        for col in ordered_columns
        if col in RISQ_COLUMN_METADATA
    }

    dataset_id = uuid_str()
    storage_path = _save_normalized_csv(df, dataset_id)
    periods_list = list(profile["overview"]["periods"])
    resolved_name = (
        name.strip()
        if name and name.strip()
        else f"Risq {target_metric.upper()} ({periods_list[0]} .. {periods_list[-1]})"
        if len(periods_list) >= 2
        else f"Risq {target_metric.upper()} ({periods_list[0]})"
    )

    dataset = AnalyticalDataset(
        id=dataset_id,
        name=resolved_name[:200],
        source_type="risq_runs",
        period_column="period_date",
        target_column=target_metric,
        entity_id_column="deal_id",
        feature_columns=feature_columns,
        column_metadata=column_metadata,
        row_count=int(profile["overview"]["row_count"]),
        periods=periods_list,
        storage_path=storage_path,
        profile_json=profile,
        source_run_ids=list(run_ids),
    )
    db.add(dataset)
    db.commit()
    db.refresh(dataset)
    return dataset_detail_payload(dataset)


def recompute_dataset_profile(db: Session, dataset_id: str) -> dict[str, Any]:
    """Пересчитать и сохранить профиль аналитического датасета из его CSV на диске."""
    dataset = db.get(AnalyticalDataset, dataset_id)
    if dataset is None:
        raise DomainError("DATASET_NOT_FOUND", "Аналитический датасет не найден", status_code=404)
    df = load_dataset_dataframe(dataset)
    try:
        profile = profile_dataset(
            df,
            period_column=dataset.period_column,
            target_column=dataset.target_column,
            entity_id_column=dataset.entity_id_column,
            feature_columns=dataset.feature_columns,
        )
    except ValueError as exc:
        raise DomainError("DATASET_VALIDATION_FAILED", str(exc), status_code=422) from exc
    dataset.profile_json = profile
    dataset.row_count = int(profile["overview"]["row_count"])
    dataset.periods = list(profile["overview"]["periods"])
    db.commit()
    db.refresh(dataset)
    return {"dataset_id": dataset.id, "profile": profile}
