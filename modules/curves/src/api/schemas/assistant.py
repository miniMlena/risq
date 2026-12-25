from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class AssistantQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=3, max_length=2000)
    snapshot_id: int = Field(gt=0)
    scenario_code: str | None = Field(default=None, min_length=1, max_length=50)


class CurveEvidence(BaseModel):
    reference: str
    scenario_code: str
    tenor_years: Decimal
    base_rate_pct: Decimal
    scenario_rate_pct: Decimal
    shift_bp: Decimal
    delta_pp: Decimal


class AssistantAnswer(BaseModel):
    status: Literal["answered", "out_of_scope", "insufficient_data"]
    answer: str
    snapshot_id: int
    trade_date: date | None = None
    evidence: list[CurveEvidence] = Field(default_factory=list)
