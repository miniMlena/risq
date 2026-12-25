from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from api.deps import get_db
from api.schemas.assistant import AssistantAnswer, AssistantQuestion
from services.curve_assistant import AssistantError, answer_question

router = APIRouter(prefix="/assistant", tags=["curve-assistant"])


@router.post("/ask", response_model=AssistantAnswer)
def ask(request: AssistantQuestion, db: Session = Depends(get_db)):
    try:
        return answer_question(db, request)
    except AssistantError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None
