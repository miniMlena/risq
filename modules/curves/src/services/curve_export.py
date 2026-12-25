import csv
import io
from decimal import Decimal

from sqlalchemy.orm import Session

from db.repositories import curve_repo, scenario_repo


def _csv_text(header: list[str], rows: list[list]) -> str:
    """Сформировать CSV в UTF-8."""
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return output.getvalue()


def _get_snapshot(session: Session, snapshot_id: int):
    snapshot = curve_repo.get_snapshot(session, snapshot_id)

    if snapshot is None:
        raise ValueError("Snapshot not found")

    if snapshot.status != "built":
        raise ValueError(
            "Snapshot is not built yet"
        )

    return snapshot


def _get_curves(session: Session, snapshot_id: int):
    """Получить базовую кривую и рассчитанные сценарии."""
    snapshot = _get_snapshot(session, snapshot_id)

    base = curve_repo.get_base_points(session, snapshot_id)
    if not base:
        raise ValueError("Base curve has no points")

    scenarios = {}

    for scenario in scenario_repo.list_scenarios(
        session, only_active=True
    ):
        points = curve_repo.get_shifted_points(
            session, snapshot_id, scenario.id
        )
        if points:
            scenarios[scenario.code] = points

    return snapshot, base, scenarios


def export_bucket_curves(
    session: Session, snapshot_id: int
) -> str:
    """
    Экспорт реальных точек MOEX.

    Ставки переводятся из процентов в доли единицы.
    Ось X остаётся tenor_years: это НЕ прогноз CBKEY1M.
    """
    snapshot, base, scenarios = _get_curves(
        session, snapshot_id
    )

    rows = []

    for point in base:
        rows.append([
            snapshot.trade_date.isoformat(),
            "base",
            point.bucket_code,
            point.tenor_years,
            point.rate / Decimal("100"),
        ])

    for code, points in sorted(scenarios.items()):
        for point in points:
            rows.append([
                snapshot.trade_date.isoformat(),
                code,
                point.bucket_code,
                point.tenor_years,
                point.shifted_rate / Decimal("100"),
            ])

    return _csv_text(
        [
            "trade_date",
            "scenario",
            "bucket_code",
            "tenor_years",
            "rate",
        ],
        rows,
    )


def export_moex_curves(session: Session, snapshot_id: int) -> str:
    """Сохранённые кривые на фактических сроках до 30 лет, ставки в долях."""
    snapshot = _get_snapshot(session, snapshot_id)
    codes = curve_repo.get_term_scenario_codes(session, snapshot_id)
    if "base" not in codes:
        raise ValueError("No saved term curve; calculate a new snapshot")
    rows = []
    for code in codes:
        for point in curve_repo.get_term_points(session, snapshot_id, code):
            rows.append([
                snapshot.trade_date.isoformat(), code,
                point.tenor_years, point.rate / Decimal("100"),
            ])
    return _csv_text(["trade_date", "scenario", "tenor_years", "rate"], rows)






