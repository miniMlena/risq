from datetime import date
from os import getenv

from fastapi import APIRouter, Depends, HTTPException, Query
import httpx
from redis import Redis
from rq import Queue
from sqlalchemy.orm import Session
from api.deps import get_db
from api.schemas.curve import CurvePointOut, ShiftedPointOut, SnapshotOut, TermPointOut
from db.repositories import curve_repo, scenario_repo
from services.curve_pipeline import build_curves, load_curve
from worker.tasks import rebuild_snapshot

router = APIRouter(prefix="/curves", tags=["curves"])


@router.post("/calculate", response_model=SnapshotOut)
def calculate(
    trade_date: date | None = None,
    force_refresh: bool = False,
    db: Session = Depends(get_db),
):
    """
    Вернуть готовый снимок за указанную дату
    или построить новый при его отсутствии.

    force_refresh=True принудительно загружает
    параметры с MOEX и создаёт новый снимок.
    """

    if trade_date is not None and not force_refresh:
        existing = curve_repo.get_snapshot_by_date(
            db, trade_date
        )

        if existing is not None and curve_repo.get_term_points(
            db, existing.id, "base"
        ):
            return existing

    try:
        snap = load_curve(
            db,
            trade_date,
            force_refresh=force_refresh,
        )
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(
            status_code=502,
            detail=(
                "Не удалось получить данные MOEX. "
                "Попробуйте позже или выберите "
                "ранее загруженную дату."
            ),
        ) from exc

    build_curves(db, snap)
    return snap


@router.get("/latest", response_model=SnapshotOut)
def get_latest(db: Session = Depends(get_db)):
    snap = curve_repo.get_latest_snapshot(db)
    if snap is None:
        raise HTTPException(status_code=404, detail="No snapshots yet")
    return snap


@router.get("/history", response_model=list[SnapshotOut])
def get_history(limit: int = Query(100, ge=1, le=1000),
                offset: int = Query(0, ge=0), db: Session = Depends(get_db)):
    return curve_repo.list_snapshots(db, limit, offset)


@router.get("/{snapshot_id}/term-structure", response_model=list[TermPointOut])
def get_term_structure(snapshot_id: int, scenario: str = "base", db: Session = Depends(get_db)):
    snap = curve_repo.get_snapshot(db, snapshot_id)
    if snap is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    points = curve_repo.get_term_points(db, snapshot_id, scenario)
    if not points:
        raise HTTPException(status_code=404, detail="No saved term curve; calculate a new snapshot")
    return points


@router.get("/{snapshot_id}/base", response_model=list[CurvePointOut])
def get_base(snapshot_id: int, db: Session = Depends(get_db)):
    if curve_repo.get_snapshot(db, snapshot_id) is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    return curve_repo.get_base_points(db, snapshot_id)


@router.get(
    "/{snapshot_id}/scenarios/{scenario_id}",
    response_model=list[ShiftedPointOut],
)
def get_shifted(
    snapshot_id: int, scenario_id: int, db: Session = Depends(get_db)
):
    if curve_repo.get_snapshot(db, snapshot_id) is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    if scenario_repo.get_scenario(db, scenario_id) is None:
        raise HTTPException(status_code=404, detail="Scenario not found")
    return curve_repo.get_shifted_points(db, snapshot_id, scenario_id)


@router.post("/{snapshot_id}/rebuild", status_code=202)
def trigger_rebuild(snapshot_id: int, db: Session = Depends(get_db)):
    """Поставить пересчёт снимка в очередь RQ."""
    if curve_repo.get_snapshot(db, snapshot_id) is None:
        raise HTTPException(status_code=404, detail="Snapshot not found")
    redis_conn = Redis(
        host=getenv("REDIS_HOST", "localhost"),
        port=int(getenv("REDIS_PORT", "6379")),
    )
    job = Queue("curves", connection=redis_conn).enqueue(
        rebuild_snapshot, snapshot_id, job_timeout="10m"
    )
    return {"task_id": job.id, "status": "queued"}
