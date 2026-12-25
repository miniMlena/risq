from __future__ import annotations

from app.factor_analysis.config import FactorAnalysisConfig
from app.factor_analysis.datasets import (
    create_dataset_from_csv,
    create_dataset_from_risq_runs,
    load_dataset_dataframe,
    recompute_dataset_profile,
)
from app.factor_analysis.engine import run_factor_analysis
from app.factor_analysis.fact_checker import extract_allowed_facts, verify_explanation_facts
from app.factor_analysis.llm_explainer import (
    build_llm_context,
    explain_factor_run,
    explanation_payload,
    list_factor_explanations,
)
from app.factor_analysis.llm_providers import (
    DeterministicOfflineProvider,
    LLMProvider,
    OpenAICompatibleProvider,
    YandexGPTProvider,
    describe_llm_capability,
    llm_capability_status,
    resolve_llm_provider,
)
from app.factor_analysis.nonlinearity import detect_nonlinear_pattern, quantify_interactions
from app.factor_analysis.profiler import profile_dataset
from app.factor_analysis.service import (
    execute_factor_analysis_run,
    get_factor_analysis_run,
    list_factor_analysis_runs,
)

__all__ = [
    "DeterministicOfflineProvider",
    "FactorAnalysisConfig",
    "LLMProvider",
    "OpenAICompatibleProvider",
    "YandexGPTProvider",
    "build_llm_context",
    "create_dataset_from_csv",
    "create_dataset_from_risq_runs",
    "describe_llm_capability",
    "detect_nonlinear_pattern",
    "execute_factor_analysis_run",
    "explain_factor_run",
    "explanation_payload",
    "extract_allowed_facts",
    "get_factor_analysis_run",
    "list_factor_analysis_runs",
    "list_factor_explanations",
    "llm_capability_status",
    "load_dataset_dataframe",
    "profile_dataset",
    "quantify_interactions",
    "recompute_dataset_profile",
    "resolve_llm_provider",
    "run_factor_analysis",
    "verify_explanation_facts",
]
