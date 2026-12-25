from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import DomainError
from app.factor_analysis.config import FactorAnalysisConfig
from app.factor_analysis.datasets import load_dataset_dataframe
from app.factor_analysis.engine import run_factor_analysis
from app.models import AnalyticalDataset, FactorAnalysisRun, utcnow, uuid_str
from app.schemas import FactorAnalysisRunRequest


def factor_run_summary_payload(run: FactorAnalysisRun) -> dict[str, Any]:
    result = run.result_json or {}
    summary = result.get("summary") or {}
    reliability = result.get("reliability") or {}
    metrics = result.get("metrics") or {}
    nl_test = (metrics.get("nonlinear") or {}).get("test") or {}
    config_json = run.config_json or {}
    return {
        "id": run.id,
        "dataset_id": run.dataset_id,
        "status": run.status,
        "method": run.method,
        "target_column": run.target_column,
        "base_period": run.base_period,
        "compare_period": run.compare_period,
        "aggregation": config_json.get("aggregation", "sum"),
        "reliability_status": reliability.get("status"),
        "confidence_score": reliability.get("confidence_score"),
        "actual_delta": summary.get("actual_delta"),
        "test_r2": nl_test.get("r2"),
        "artifact_dir": run.artifact_dir,
        "error_message": run.error_message,
        "created_at": run.created_at,
        "completed_at": run.completed_at,
    }


def factor_run_detail_payload(run: FactorAnalysisRun) -> dict[str, Any]:
    result = run.result_json or {}
    artifacts_map = result.get("artifacts") or {}
    artifact_paths = {
        key: str(Path(run.artifact_dir) / filename)
        for key, filename in artifacts_map.items()
    } if run.artifact_dir else {}
    return {
        **factor_run_summary_payload(run),
        "config": run.config_json,
        "result": run.result_json,
        "artifacts": artifact_paths,
    }


def execute_factor_analysis_run(
    db: Session,
    payload: FactorAnalysisRunRequest,
) -> dict[str, Any]:
    """Запустить нелинейный факторный анализ для аналитического датасета и сохранить результат в БД.

    Args:
        db: Сессия базы данных.
        payload: Параметры запуска факторного анализа.

    Returns:
        Полное представление сохранённого запуска `FactorAnalysisRun`.

    Raises:
        DomainError: Если датасет не найден (404) или выбраны невалидные периоды/признаки (422).
    """
    dataset = db.get(AnalyticalDataset, payload.dataset_id)
    if dataset is None:
        raise DomainError("DATASET_NOT_FOUND", "Аналитический датасет не найден", status_code=404)

    base_period = payload.base_period.strip()
    compare_period = payload.compare_period.strip()
    if base_period == compare_period:
        raise DomainError(
            "INVALID_PERIOD_SELECTION",
            "Базовый и сравниваемый периоды должны различаться",
            status_code=422,
        )

    available_periods = [str(p) for p in (dataset.periods or [])]
    if base_period not in available_periods:
        raise DomainError(
            "PERIOD_NOT_FOUND",
            f"Базовый период '{base_period}' отсутствует в датасете",
            status_code=422,
        )
    if compare_period not in available_periods:
        raise DomainError(
            "PERIOD_NOT_FOUND",
            f"Сравниваемый период '{compare_period}' отсутствует в датасете",
            status_code=422,
        )

    df = load_dataset_dataframe(dataset)

    cfg_kwargs: dict[str, Any] = {"save_models": payload.save_models}
    if payload.n_bootstrap is not None:
        cfg_kwargs["n_bootstrap"] = payload.n_bootstrap
    config = FactorAnalysisConfig(**cfg_kwargs)

    selected_features = (
        list(payload.feature_columns)
        if payload.feature_columns is not None
        else list(dataset.feature_columns)
    )

    run_id = uuid_str()
    rel_artifact_dir = str(Path("factor_analysis") / run_id)
    abs_artifact_dir = get_settings().artifacts_dir.resolve() / rel_artifact_dir

    run_record = FactorAnalysisRun(
        id=run_id,
        dataset_id=dataset.id,
        status="running",
        method="lightgbm_treeshap",
        target_column=dataset.target_column,
        base_period=base_period,
        compare_period=compare_period,
        config_json={
            **config.to_dict(),
            "aggregation": payload.aggregation,
            "feature_columns": selected_features,
        },
        artifact_dir=None,
    )
    db.add(run_record)
    db.flush()

    try:
        result = run_factor_analysis(
            df,
            period_column=dataset.period_column,
            target_column=dataset.target_column,
            base_period=base_period,
            compare_period=compare_period,
            entity_id_column=dataset.entity_id_column,
            feature_columns=selected_features,
            column_metadata=dataset.column_metadata,
            aggregation=payload.aggregation,
            config=config,
            artifact_dir=abs_artifact_dir,
        )
    except ValueError as exc:
        db.rollback()
        raise DomainError("FACTOR_ANALYSIS_INVALID_INPUT", str(exc), status_code=422) from exc
    except Exception as exc:
        run_record.status = "failed"
        run_record.error_message = str(exc)
        run_record.completed_at = utcnow()
        db.commit()
        raise

    run_record.status = "succeeded"
    run_record.result_json = result
    run_record.artifact_dir = rel_artifact_dir if result.get("artifacts") else None
    run_record.completed_at = utcnow()
    db.commit()
    db.refresh(run_record)
    return factor_run_detail_payload(run_record)


def list_factor_analysis_runs(
    db: Session,
    dataset_id: str | None = None,
) -> list[dict[str, Any]]:
    """Вернуть список запусков факторного анализа (опционально с фильтром по dataset_id)."""
    statement = select(FactorAnalysisRun).order_by(FactorAnalysisRun.created_at.desc())
    if dataset_id is not None:
        statement = statement.where(FactorAnalysisRun.dataset_id == dataset_id)
    runs = db.scalars(statement).all()
    return [factor_run_summary_payload(item) for item in runs]


def get_factor_analysis_run(db: Session, run_id: str) -> dict[str, Any]:
    """Вернуть подробный результат запуска факторного анализа по идентификатору."""
    run = db.get(FactorAnalysisRun, run_id)
    if run is None:
        raise DomainError("FACTOR_RUN_NOT_FOUND", "Запуск факторного анализа не найден", status_code=404)
    return factor_run_detail_payload(run)
