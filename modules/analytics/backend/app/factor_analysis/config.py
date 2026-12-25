from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, model_validator


class FactorAnalysisConfig(BaseModel):
    """Конфигурация гиперпараметров и порогов надёжности нелинейного факторного анализа."""

    random_state: int = 42
    test_size: float = Field(default=0.25, gt=0.05, lt=0.60)
    n_estimators: int = Field(default=120, ge=10, le=2000)
    learning_rate: float = Field(default=0.06, gt=0.0, le=1.0)
    max_depth: int = Field(default=5, ge=2, le=20)
    num_leaves: int = Field(default=23, ge=4, le=255)
    min_child_samples: int = Field(default=10, ge=2, le=500)
    n_bootstrap: int = Field(default=6, ge=2, le=100)
    max_interaction_sample: int = Field(default=300, ge=20, le=5000)
    top_nonlinear_features: int = Field(default=10, ge=1, le=50)
    top_interactions: int = Field(default=10, ge=1, le=50)
    top_movers: int = Field(default=10, ge=1, le=100)
    min_total_rows: int = Field(default=30, ge=10)
    min_period_rows: int = Field(default=10, ge=5)
    reliable_r2_threshold: float = Field(default=0.60, ge=0.0, le=1.0)
    unstable_r2_threshold: float = Field(default=0.25, ge=-1.0, le=1.0)
    reliable_rank_stability: float = Field(default=0.70, ge=0.0, le=1.0)
    unstable_rank_stability: float = Field(default=0.45, ge=-1.0, le=1.0)
    save_models: bool = True

    @model_validator(mode="after")
    def validate_thresholds(self) -> FactorAnalysisConfig:
        if self.unstable_r2_threshold >= self.reliable_r2_threshold:
            raise ValueError("unstable_r2_threshold должен быть меньше reliable_r2_threshold")
        if self.unstable_rank_stability >= self.reliable_rank_stability:
            raise ValueError("unstable_rank_stability должен быть меньше reliable_rank_stability")
        return self

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump()
