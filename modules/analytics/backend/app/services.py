from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from pydantic import ValidationError
from redis import Redis
from rq import Queue
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import DomainError
from app.db import SessionLocal
from app.domain.generator import GeneratorRequest, config_hash, deals_hash, generate_deals, normalize_deal_row
from app.domain.valuation import EFFECTIVE_ACT365
from app.market_data import QUANTUM_TERM_CURVE
from app.models import (
    AuditEvent,
    CalculationRun,
    CurvePoint,
    Deal,
    MarketDataSnapshot,
    Portfolio,
    PortfolioVersion,
    StoredArtifact,
    utcnow,
)
from app.schemas import CurveImportRequest, PortfolioVersionCreateRequest


def stable_hash(value: object) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def log_event(
    db: Session,
    module: str,
    code: str,
    message: str,
    *,
    level: str = "info",
    details: dict | None = None,
) -> None:
    db.add(AuditEvent(module=module, code=code, message=message, level=level, details=details))


def create_generation_run(db: Session, config: GeneratorRequest) -> CalculationRun:
    args_hash = stable_hash({"type": "generation", **config.model_dump(mode="json")})
    if config.idempotency_key:
        args_hash = stable_hash({"idempotency_key": config.idempotency_key, "args": args_hash})
        existing = db.scalar(
            select(CalculationRun).where(
                CalculationRun.run_type == "generation",
                CalculationRun.args_hash == args_hash,
            )
        )
        if existing:
            return existing
    run = CalculationRun(run_type="generation", valuation_date=config.valuation_date, args_hash=args_hash)
    db.add(run)
    db.commit()
    db.refresh(run)
    if get_settings().task_mode == "rq":
        Queue("npv", connection=Redis.from_url(get_settings().redis_url)).enqueue(
            execute_generation_job, run.id, config.model_dump(mode="json"), job_timeout="30m",
        )
        return run
    return _execute_generation(db, run, config)


def _add_deals_to_version(db: Session, version_id: str, deals: list[dict]) -> None:
    for raw_row in deals:
        row = normalize_deal_row(raw_row)
        principal = Decimal(str(row["current_principal_amt"]))
        db.add(
            Deal(
                portfolio_version_id=version_id,
                business_deal_id=str(row["deal_id"]),
                kind="credit" if principal > 0 else "deposit",
                discriminator=str(row["discriminator"]),
                rate_type=str(row["rate_type_cd"]),
                principal=principal,
                interest_rate=Decimal(str(row["interest_rate"])),
                deal_date=date.fromisoformat(str(row["deal_dttm"])),
                maturity_date=date.fromisoformat(str(row["maturity_dttm"])),
                raw_fields=row,
            )
        )


def _execute_generation(db: Session, run: CalculationRun, config: GeneratorRequest) -> CalculationRun:
    try:
        run.status, run.stage, run.started_at = "running", "generation", utcnow()
        deals, stats = generate_deals(config)
        portfolio = Portfolio(name=config.name, portfolio_type=config.portfolio_type)
        db.add(portfolio)
        db.flush()
        version = PortfolioVersion(
            portfolio_id=portfolio.id,
            version_no=1,
            valuation_date=config.valuation_date,
            config_hash=config_hash(config),
            seed=config.seed,
            generator_version=get_settings().generator_version,
            config=config.model_dump(mode="json"),
        )
        db.add(version)
        db.flush()
        _add_deals_to_version(db, version.id, deals)
        run.portfolio_version_id = version.id
        run.status, run.stage, run.finished_at = "succeeded", "completed", utcnow()
        run.result = {"portfolio_id": portfolio.id, "version_id": version.id, **stats}
        log_event(db, "generator", "PORTFOLIO_GENERATED", f"Создан портфель {portfolio.name}", details=stats)
        db.commit()
    except Exception as exc:
        db.rollback()
        run = db.get(CalculationRun, run.id)
        if run is not None:
            run.status, run.stage, run.finished_at = "failed", "generation", utcnow()
            run.error_summary = str(exc)
        log_event(db, "generator", "GENERATION_FAILED", str(exc), level="error")
        db.commit()
    return run


def execute_generation_job(run_id: str, payload: dict) -> None:
    """Точка входа RQ для фоновой генерации портфеля."""
    with SessionLocal() as db:
        run = db.get(CalculationRun, run_id)
        if run is not None:
            _execute_generation(db, run, GeneratorRequest.model_validate(payload))


def execute_calculation_job(run_id: str, version_id: str) -> None:
    # Старые задания RQ содержат путь к этой функции.
    from app.calculations import execute_calculation_job as calculate

    calculate(run_id, version_id)


def latest_version(db: Session, portfolio_id: str) -> PortfolioVersion:
    version = db.scalar(
        select(PortfolioVersion)
        .where(PortfolioVersion.portfolio_id == portfolio_id)
        .order_by(PortfolioVersion.version_no.desc())
        .limit(1)
    )
    if not version:
        raise DomainError("PORTFOLIO_NOT_FOUND", "Портфель не найден", status_code=404)
    return version


def _build_version_generator_config(
    portfolio: Portfolio,
    prev_version: PortfolioVersion,
    payload: PortfolioVersionCreateRequest,
) -> GeneratorRequest:
    if payload.credit_share is not None:
        if portfolio.portfolio_type == "credit" and payload.credit_share != 100:
            raise DomainError(
                "PORTFOLIO_TYPE_CONFLICT",
                "Для кредитного портфеля доля кредитов должна быть равна 100%",
                status_code=422,
            )
        if portfolio.portfolio_type == "deposit" and payload.credit_share != 0:
            raise DomainError(
                "PORTFOLIO_TYPE_CONFLICT",
                "Для депозитного портфеля доля кредитов должна быть равна 0%",
                status_code=422,
            )
    base_data: dict = {}
    if isinstance(prev_version.config, dict) and "count" in prev_version.config:
        base_data = dict(prev_version.config)
    base_data.pop("idempotency_key", None)
    base_data["name"] = portfolio.name
    base_data["portfolio_type"] = portfolio.portfolio_type
    base_data["valuation_date"] = payload.valuation_date
    base_data["seed"] = payload.seed if payload.seed is not None else prev_version.seed + 1
    if payload.count is not None:
        base_data["count"] = payload.count
    elif "count" not in base_data:
        base_data["count"] = max(1, len(prev_version.deals))
    for field in (
        "credit_share",
        "fixed_share",
        "min_rate_percent",
        "max_rate_percent",
        "min_float_spread_percent",
        "max_float_spread_percent",
        "include_caps_floors",
        "include_segments",
    ):
        override = getattr(payload, field)
        if override is not None:
            base_data[field] = override
    try:
        return GeneratorRequest.model_validate(base_data)
    except ValidationError as exc:
        raise DomainError(
            "INVALID_VERSION_CONFIG",
            f"Некорректные параметры генерации версии портфеля: {exc}",
            status_code=422,
        ) from exc


def create_portfolio_version(
    db: Session,
    portfolio_id: str,
    payload: PortfolioVersionCreateRequest,
) -> dict:
    """Создать новую версию существующего портфеля на новую дату оценки.

    Args:
        db: Сессия базы данных.
        portfolio_id: Идентификатор портфеля.
        payload: Параметры создания версии (режим roll_forward или generate).

    Returns:
        Словарь с метаданными созданной версии портфеля.

    Raises:
        DomainError: Если портфель не найден или в режиме roll_forward нет действующих сделок.
    """
    portfolio = db.get(Portfolio, portfolio_id)
    if portfolio is None:
        raise DomainError("PORTFOLIO_NOT_FOUND", "Портфель не найден", status_code=404)
    prev_version = latest_version(db, portfolio_id)
    next_version_no = prev_version.version_no + 1

    if payload.mode == "generate":
        gen_config = _build_version_generator_config(portfolio, prev_version, payload)
        deals, stats = generate_deals(gen_config)
        version = PortfolioVersion(
            portfolio_id=portfolio.id,
            version_no=next_version_no,
            valuation_date=payload.valuation_date,
            config_hash=stats["config_hash"],
            seed=gen_config.seed,
            generator_version=get_settings().generator_version,
            config=gen_config.model_dump(mode="json"),
        )
    else:
        # Перенос действующих сделок предыдущей версии на новую дату оценки.
        deals = []
        for deal in prev_version.deals:
            if deal.maturity_date <= payload.valuation_date:
                continue
            updated = dict(deal.raw_fields)
            updated["report_dttm"] = payload.valuation_date.isoformat()
            updated["deal_report_dttm"] = payload.valuation_date.isoformat()
            deals.append(updated)
        if not deals:
            raise DomainError(
                "NO_ACTIVE_DEALS_FOR_DATE",
                "На выбранную дату оценки в портфеле не осталось действующих сделок",
                status_code=422,
            )
        version = PortfolioVersion(
            portfolio_id=portfolio.id,
            version_no=next_version_no,
            valuation_date=payload.valuation_date,
            config_hash=deals_hash(deals),
            seed=prev_version.seed,
            generator_version=prev_version.generator_version,
            config={
                "mode": "roll_forward",
                "source_version_id": prev_version.id,
                "source_version_no": prev_version.version_no,
                "valuation_date": payload.valuation_date.isoformat(),
            },
        )

    db.add(version)
    db.flush()
    _add_deals_to_version(db, version.id, deals)

    credit_count = sum(1 for row in deals if Decimal(row["current_principal_amt"]) > 0)
    deposit_count = len(deals) - credit_count
    log_event(
        db,
        "portfolio",
        "PORTFOLIO_VERSION_CREATED",
        f"Создана версия v{version.version_no} портфеля {portfolio.name} на {version.valuation_date}",
        details={
            "portfolio_id": portfolio.id,
            "version_id": version.id,
            "version_no": version.version_no,
            "mode": payload.mode,
            "deal_count": len(deals),
        },
    )
    db.commit()
    return {
        "portfolio_id": portfolio.id,
        "version_id": version.id,
        "version_no": version.version_no,
        "valuation_date": version.valuation_date,
        "mode": payload.mode,
        "deal_count": len(deals),
        "credit_count": credit_count,
        "deposit_count": deposit_count,
        "config_hash": version.config_hash,
        "generator_version": version.generator_version,
    }


def _resolve_curve_type_and_convention(payload: CurveImportRequest) -> tuple[str, str]:
    # Для снимков QuantumTeam / MOEX всегда сохраняем срочный тип кривой и годовую эффективную конвенцию.
    if payload.curve_type is not None:
        curve_type = payload.curve_type
    elif (
        payload.source.startswith("quantum")
        or "quantum" in payload.convention.lower()
        or "moex" in payload.convention.lower()
        or payload.convention == EFFECTIVE_ACT365
    ):
        curve_type = QUANTUM_TERM_CURVE
    else:
        curve_type = "zero_rate"

    convention = EFFECTIVE_ACT365 if curve_type == QUANTUM_TERM_CURVE else payload.convention
    return curve_type, convention


def import_curve(db: Session, payload: CurveImportRequest) -> MarketDataSnapshot:
    """Импортировать и сохранить снимок дисконтной кривой с явным типом и конвенцией.

    Args:
        db: Сессия базы данных.
        payload: Данные импортируемой кривой (точки со ставками в процентах).

    Returns:
        Сохранённый снимок рыночных данных MarketDataSnapshot.
    """
    curve_type, convention = _resolve_curve_type_and_convention(payload)
    raw = payload.model_dump(mode="json")
    digest = stable_hash({**raw, "resolved_curve_type": curve_type, "resolved_convention": convention})
    snapshot = MarketDataSnapshot(
        source=payload.source,
        external_id=payload.external_id,
        trade_date=payload.trade_date,
        curve_type=curve_type,
        convention=convention,
        rate_unit_source="percent",
        data_hash=digest,
        source_sha=payload.source_sha,
        raw_response=raw,
    )
    db.add(snapshot)
    db.flush()
    for point in payload.points:
        db.add(
            CurvePoint(
                snapshot_id=snapshot.id,
                bucket_code=point.bucket_code,
                tenor_years=point.tenor_years,
                rate_decimal=point.rate_percent / Decimal(100),
            )
        )
    log_event(
        db,
        "curves",
        "CURVE_IMPORTED",
        f"Импортирован снимок {snapshot.id}",
        details={"source": payload.source, "curve_type": curve_type, "convention": convention, "hash": digest},
    )
    db.commit()
    db.refresh(snapshot)
    return snapshot


def register_artifact(db: Session, run_id: str | None, artifact_type: str, path: Path, root: Path) -> StoredArtifact:
    resolved = path.resolve()
    if root.resolve() not in resolved.parents:
        raise DomainError("UNSAFE_ARTIFACT_PATH", "Недопустимый путь артефакта", status_code=400)
    with resolved.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    artifact = StoredArtifact(
        run_id=run_id,
        artifact_type=artifact_type,
        filename=resolved.name,
        relative_path=str(resolved.relative_to(root.resolve())),
        sha256=digest,
        size_bytes=resolved.stat().st_size,
    )
    db.add(artifact)
    db.flush()
    return artifact
