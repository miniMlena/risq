from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./npv_analytics.sqlite3"
    redis_url: str = "redis://localhost:6379/0"
    task_mode: str = "inline"
    cfgen_bin: str = "/opt/cfgen/cfgen"
    cfgen_timeout_seconds: int = 180
    quantum_base_url: str = "http://localhost:8001"
    quantum_timeout_seconds: int = 15
    quantum_calculation_timeout_seconds: int = 90
    artifacts_dir: Path = Path("artifacts")
    cors_origins: str = "http://localhost:3000"

    nosnitches_sha: str = "4689f297a7c10fa0faa6c59337371d07f8798c26"
    quantum_sha: str = "b2ba2d72308e2e12385041ad3582c22c6cd1eef9"
    generator_version: str = "npv-generator/1.0.0"
    valuation_method: str = "NPV-CONTINUOUS-ZERO-ACT365-v1"

    # Настройки сменяемого LLM-слоя интерпретации (без захардкоженных секретов).
    llm_provider: str = "auto"
    llm_api_key: str = ""
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    deepseek_model: str = "deepseek-chat"
    yandex_api_key: str = ""
    yandex_folder_id: str = ""
    yandex_model: str = "aliceai-llm-flash"
    ollama_base_url: str = "http://localhost:11434/v1"
    ollama_model: str = "qwen2.5:7b"
    llm_timeout_seconds: float = 90.0
    llm_max_retries_on_fact_error: int = 1

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
