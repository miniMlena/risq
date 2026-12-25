from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from api.deps import get_db
from api.schemas.curve import SnapshotOut
from db.repositories import curve_repo
from services.curve_pipeline import build_curves

router = APIRouter(prefix='/curve-ui', tags=['curve-ui'])
PARAMS = ('b1','b2','b3','t1', *(f'g{i}' for i in range(1,10)))

def snapshot_or_404(db, snapshot_id):
    snap = curve_repo.get_snapshot(db, snapshot_id)
    if snap is None:
        raise HTTPException(404, 'Snapshot not found')
    return snap

@router.get('/{snapshot_id}/parameters')
def parameters(snapshot_id: int, db: Session = Depends(get_db)):
    s = snapshot_or_404(db, snapshot_id)
    return {'id': s.id, 'trade_date': s.trade_date, 'source': s.source,
            'parameters': {k: getattr(s,k) for k in PARAMS}}

@router.post('/{snapshot_id}/recalculate', response_model=SnapshotOut)
def recalculate(snapshot_id: int, db: Session = Depends(get_db)):
    s = snapshot_or_404(db, snapshot_id)
    new = curve_repo.copy_snapshot(db,s)
    build_curves(db,new)
    return new
