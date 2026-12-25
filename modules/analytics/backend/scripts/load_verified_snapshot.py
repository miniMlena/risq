import json
from pathlib import Path

from app.db import Base, SessionLocal, engine
from app.domain.valuation import EFFECTIVE_ACT365
from app.market_data import QUANTUM_TERM_CURVE
from app.schemas import CurveImportRequest
from app.services import import_curve


def main() -> None:
    path = Path(__file__).resolve().parents[1] / "fixtures" / "quantum_snapshot_2026-11-20.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    request = CurveImportRequest.model_validate({
        "source": payload["source"],
        "external_id": payload["external_id"],
        "trade_date": payload["trade_date"],
        "source_sha": payload["source_sha"],
        "curve_type": QUANTUM_TERM_CURVE,
        "convention": EFFECTIVE_ACT365,
        "points": payload["points"],
    })
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as session:
        snapshot = import_curve(session, request)
        print(f"Loaded verified QuantumTeam snapshot {snapshot.id} ({snapshot.trade_date}, {snapshot.curve_type})")


if __name__ == "__main__":
    main()
