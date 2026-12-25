from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ScenarioShiftIn(BaseModel):
    tenor_years: Decimal = Field(max_digits=8, decimal_places=4)
    shift_bp: Decimal


class ScenarioCreate(BaseModel):
    code: str
    name: str
    scenario_type: str
    is_regulatory: bool = False
    description: str | None = None
    shifts: list[ScenarioShiftIn]

    @model_validator(mode="after")
    def validate_unique_tenors(self):
        tenors = {shift.tenor_years for shift in self.shifts}
        if len(tenors) != len(self.shifts):
            raise ValueError("Scenario shift tenors must be unique")
        return self


class ScenarioOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    code: str
    name: str
    scenario_type: str
    is_regulatory: bool
    is_active: bool
