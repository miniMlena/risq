from __future__ import annotations

import io
import json
from typing import Any

import httpx
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.errors import DomainError
from app.db import SessionLocal
from app.factor_analysis.config import FactorAnalysisConfig
from app.factor_analysis.engine import run_factor_analysis
from app.factor_analysis.fact_checker import verify_explanation_facts
from app.factor_analysis.llm_explainer import (
    build_llm_context,
    explain_factor_run,
    strip_markdown_formatting,
)
from app.factor_analysis.llm_providers import (
    DeterministicOfflineProvider,
    OpenAICompatibleProvider,
    YandexGPTProvider,
    resolve_llm_provider,
)
from app.models import AnalyticalDataset, FactorAnalysisRun


def _build_nonlinear_interaction_df() -> pd.DataFrame:
    """Сгенерировать синтетический датасет с пороговой нелинейностью и взаимодействием."""
    rng = np.random.default_rng(77)
    n_base, n_compare = 90, 90
    x1 = np.concatenate([rng.uniform(0.0, 8.0, n_base), rng.uniform(2.0, 10.0, n_compare)])
    x2 = np.concatenate([rng.uniform(0.0, 5.0, n_base), rng.uniform(1.0, 6.0, n_compare)])
    segment = rng.choice(["corp", "retail"], size=n_base + n_compare)
    y = (
        25.0 * np.maximum(0.0, x1 - 4.0)
        + 8.0 * x1 * x2
        + np.where(segment == "corp", 30.0, 0.0)
        + rng.normal(0.0, 2.0, n_base + n_compare)
    )
    return pd.DataFrame(
        {
            "period": ["2025-Q1"] * n_base + ["2025-Q2"] * n_compare,
            "deal_id": [f"CR-{i:04d}" for i in range(n_base)]
            + [f"CR-{i:04d}" for i in range(10, 10 + n_compare)],
            "x1": x1,
            "x2": x2,
            "segment": segment,
            "npv": y,
        }
    )


def _build_noise_df() -> pd.DataFrame:
    """Сгенерировать шумный датасет, дающий статус reliability='unstable'."""
    rng = np.random.default_rng(123)
    n_base, n_compare = 45, 45
    return pd.DataFrame(
        {
            "period": ["2025-Q1"] * n_base + ["2025-Q2"] * n_compare,
            "x1": rng.normal(0.0, 1.0, n_base + n_compare),
            "x2": rng.normal(0.0, 1.0, n_base + n_compare),
            "npv": rng.normal(100.0, 50.0, n_base + n_compare),
        }
    )


def _build_tiny_df() -> pd.DataFrame:
    """Сгенерировать слишком маленький датасет (reliability='insufficient_data')."""
    return pd.DataFrame(
        {
            "period": ["2025-Q1"] * 4 + ["2025-Q2"] * 4,
            "x1": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0],
            "npv": [10.0, 12.0, 14.0, 16.0, 18.0, 20.0, 22.0, 24.0],
        }
    )


def _seed_factor_run_in_db(factor_result: dict[str, Any], column_metadata: dict[str, Any] | None = None) -> str:
    """Сохранить AnalyticalDataset и FactorAnalysisRun в БД для unit-тестов explain_factor_run."""
    meta = factor_result["meta"]
    with SessionLocal() as db:
        dataset = AnalyticalDataset(
            name="Тестовый датасет LLM",
            source_type="csv",
            period_column=meta["period_column"],
            target_column=meta["target_column"],
            entity_id_column=meta.get("entity_id_column"),
            feature_columns=meta.get("usable_features") or ["x1", "x2"],
            column_metadata=column_metadata or {},
            row_count=meta["n_total"],
            periods=meta["periods"],
            storage_path="test/dummy.csv",
            profile_json={},
            source_run_ids=[],
        )
        db.add(dataset)
        db.flush()
        run = FactorAnalysisRun(
            dataset_id=dataset.id,
            status="succeeded",
            method="lightgbm_treeshap",
            target_column=meta["target_column"],
            base_period=meta["base_period"],
            compare_period=meta["compare_period"],
            config_json={"aggregation": meta["aggregation"]},
            result_json=factor_result,
        )
        db.add(run)
        db.commit()
        return run.id


class _ScriptedExternalProvider:
    """Мок внешнего LLM-провайдера с заранее заданной последовательностью ответов."""

    provider_name = "mock_external"
    model_name = "mock-gpt-1"
    is_external = True

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        context: dict[str, Any],
        question: str | None = None,
    ) -> str:
        idx = min(len(self.calls), len(self._responses) - 1)
        self.calls.append(
            {
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                "question": question,
            }
        )
        return self._responses[idx]


def test_openai_compatible_provider_http_contract_and_error_handling() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["method"] = request.method
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"role": "assistant", "content": "Готовый ответ от OpenAI-совместимого API."}}
                ]
            },
        )

    provider = OpenAICompatibleProvider(
        base_url="https://api.example.test/v1",
        model="test-model-mini",
        api_key="sk-test-token",
        transport=httpx.MockTransport(handler),
    )

    text = provider.generate("Системная инструкция", "Запрос пользователя", {"summary": {}})

    assert text == "Готовый ответ от OpenAI-совместимого API."
    assert captured["method"] == "POST"
    assert captured["url"] == "https://api.example.test/v1/chat/completions"
    assert captured["auth"] == "Bearer sk-test-token"
    assert captured["body"]["model"] == "test-model-mini"
    assert captured["body"]["messages"][0] == {"role": "system", "content": "Системная инструкция"}
    assert captured["body"]["messages"][1] == {"role": "user", "content": "Запрос пользователя"}

    def error_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": {"message": "Internal failure"}})

    failing_provider = OpenAICompatibleProvider(
        base_url="https://api.example.test/v1",
        model="test-model-mini",
        api_key="sk-test-token",
        transport=httpx.MockTransport(error_handler),
    )
    with pytest.raises(DomainError) as exc_info:
        failing_provider.generate("sys", "usr", {})
    assert exc_info.value.code == "LLM_PROVIDER_HTTP_ERROR"
    assert exc_info.value.status_code == 502


def test_yandex_gpt_provider_http_contract_and_error_handling() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["folder"] = request.headers.get("x-folder-id")
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "result": {
                    "alternatives": [
                        {"message": {"role": "assistant", "text": "Ответ YandexGPT."}}
                    ]
                }
            },
        )

    provider = YandexGPTProvider(
        api_key="ya-secret-key",
        folder_id="b1g-folder-123",
        model="aliceai-llm-flash",
        transport=httpx.MockTransport(handler),
    )

    text = provider.generate("Системная роль", "Вопрос", {"summary": {}})

    assert text == "Ответ YandexGPT."
    assert captured["url"] == "https://llm.api.cloud.yandex.net/foundationModels/v1/completion"
    assert captured["auth"] == "Api-Key ya-secret-key"
    assert captured["folder"] == "b1g-folder-123"
    assert captured["body"]["modelUri"] == "gpt://b1g-folder-123/aliceai-llm-flash"
    assert captured["body"]["messages"][0] == {"role": "system", "text": "Системная роль"}
    assert captured["body"]["messages"][1] == {"role": "user", "text": "Вопрос"}

    def error_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"message": "Forbidden"})

    failing_provider = YandexGPTProvider(
        api_key="ya-secret-key",
        folder_id="b1g-folder-123",
        transport=httpx.MockTransport(error_handler),
    )
    with pytest.raises(DomainError) as exc_info:
        failing_provider.generate("sys", "usr", {})
    assert exc_info.value.code == "LLM_PROVIDER_HTTP_ERROR"
    assert exc_info.value.status_code == 502


def test_resolve_llm_provider_priority_and_fail_fast_errors() -> None:
    # Без ключей auto выбирает offline.
    offline_settings = Settings(
        _env_file=None,
        llm_provider="auto",
        llm_api_key="",
        deepseek_api_key="",
        yandex_api_key="",
        yandex_folder_id="",
    )
    resolved_offline = resolve_llm_provider(offline_settings)
    assert isinstance(resolved_offline, DeterministicOfflineProvider)
    assert resolved_offline.is_external is False

    # Приоритет 1: llm_api_key.
    openai_settings = Settings(
        _env_file=None,
        llm_provider="auto",
        llm_api_key="sk-1",
        deepseek_api_key="ds-1",
        yandex_api_key="ya-1",
        yandex_folder_id="f-1",
    )
    resolved_openai = resolve_llm_provider(openai_settings)
    assert isinstance(resolved_openai, OpenAICompatibleProvider)
    assert resolved_openai.provider_name == "openai_compatible"

    # Приоритет 2: deepseek_api_key.
    deepseek_settings = Settings(
        _env_file=None,
        llm_provider="auto",
        llm_api_key="",
        deepseek_api_key="ds-1",
        yandex_api_key="ya-1",
        yandex_folder_id="f-1",
    )
    resolved_deepseek = resolve_llm_provider(deepseek_settings)
    assert isinstance(resolved_deepseek, OpenAICompatibleProvider)
    assert resolved_deepseek.provider_name == "deepseek"

    # Приоритет 3: yandex_api_key + yandex_folder_id.
    yandex_settings = Settings(
        _env_file=None,
        llm_provider="auto",
        llm_api_key="",
        deepseek_api_key="",
        yandex_api_key="ya-1",
        yandex_folder_id="f-1",
    )
    resolved_yandex = resolve_llm_provider(yandex_settings)
    assert isinstance(resolved_yandex, YandexGPTProvider)
    assert resolved_yandex.provider_name == "yandex"

    # Явный внешний провайдер без учётных данных должен падать с 422.
    with pytest.raises(DomainError) as exc_not_cfg:
        resolve_llm_provider(offline_settings, override_provider="deepseek")
    assert exc_not_cfg.value.code == "LLM_PROVIDER_NOT_CONFIGURED"
    assert exc_not_cfg.value.status_code == 422

    # Неизвестный провайдер должен падать с 422.
    with pytest.raises(DomainError) as exc_unknown:
        resolve_llm_provider(offline_settings, override_provider="magic_ai")
    assert exc_unknown.value.code == "UNSUPPORTED_LLM_PROVIDER"
    assert exc_unknown.value.status_code == 422


def test_deterministic_offline_provider_passes_fact_check_across_all_scenarios() -> None:
    cfg = FactorAnalysisConfig(n_bootstrap=4, save_models=False)
    provider = DeterministicOfflineProvider()
    col_meta = {
        "x1": {"label": "Ставка привлечения", "unit": "%"},
        "x2": {"label": "Объём портфеля", "unit": "млн руб."},
        "npv": {"label": "Чистая приведённая стоимость", "unit": "руб."},
    }

    # 1. Надёжный нелинейный запуск с взаимодействиями и entity_bridge.
    reliable_result = run_factor_analysis(
        _build_nonlinear_interaction_df(),
        period_column="period",
        target_column="npv",
        base_period="2025-Q1",
        compare_period="2025-Q2",
        entity_id_column="deal_id",
        column_metadata=col_meta,
        config=cfg,
    )
    assert reliable_result["reliability"]["status"] in {"reliable", "caution"}
    context = build_llm_context(reliable_result, column_metadata=col_meta)
    summary_text = provider.generate("sys", "usr", context)
    summary_check = verify_explanation_facts(summary_text, reliable_result)
    assert summary_check["status"] == "passed", f"{summary_check}\nTEXT:\n{summary_text}"
    assert "Ставка привлечения" in summary_text

    # Интерактивные вопросы Q&A по всем направлениям.
    qa_questions = [
        "Объясни подробно влияние фактора x1 (Ставка привлечения)",
        "Какие попарные взаимодействия факторов обнаружены?",
        "Какие нелинейные эффекты и пороги выявлены?",
        "Насколько устойчива модель и каков необъяснённый остаток?",
        "Сравни нелинейную модель с линейным baseline Ridge",
        "Какие сделки (top movers) дали наибольший вклад?",
    ]
    for question in qa_questions:
        answer = provider.generate("sys", "usr", context, question=question)
        qa_check = verify_explanation_facts(answer, reliable_result)
        assert qa_check["status"] == "passed", f"Q={question}\n{qa_check}\nTEXT:\n{answer}"
        assert len(answer.strip()) > 30

    # 2. Неустойчивый (шумный) запуск.
    unstable_result = run_factor_analysis(
        _build_noise_df(),
        period_column="period",
        target_column="npv",
        base_period="2025-Q1",
        compare_period="2025-Q2",
        config=cfg,
    )
    assert unstable_result["reliability"]["status"] == "unstable"
    unstable_ctx = build_llm_context(unstable_result)
    unstable_text = provider.generate("sys", "usr", unstable_ctx)
    unstable_check = verify_explanation_facts(unstable_text, unstable_result)
    assert unstable_check["status"] == "passed", f"{unstable_check}\nTEXT:\n{unstable_text}"
    assert unstable_check["reliability_warning_present"] is True

    # 3. Недостаточно данных.
    insuff_result = run_factor_analysis(
        _build_tiny_df(),
        period_column="period",
        target_column="npv",
        base_period="2025-Q1",
        compare_period="2025-Q2",
        config=cfg,
    )
    assert insuff_result["reliability"]["status"] == "insufficient_data"
    insuff_ctx = build_llm_context(insuff_result)
    insuff_text = provider.generate("sys", "usr", insuff_ctx)
    insuff_check = verify_explanation_facts(insuff_text, insuff_result)
    assert insuff_check["status"] == "passed", f"{insuff_check}\nTEXT:\n{insuff_text}"
    assert insuff_check["reliability_warning_present"] is True


def test_explain_factor_run_retries_on_hallucination_and_recovers() -> None:
    cfg = FactorAnalysisConfig(n_bootstrap=4, save_models=False)
    result = run_factor_analysis(
        _build_nonlinear_interaction_df(),
        period_column="period",
        target_column="npv",
        base_period="2025-Q1",
        compare_period="2025-Q2",
        config=cfg,
    )
    run_id = _seed_factor_run_in_db(result)

    actual_delta = result["summary"]["actual_delta"]
    r2_test = result["metrics"]["nonlinear"]["test"]["r2"]
    bad_first_reply = f"Изменение составило {actual_delta:+.2f}, при этом выдуманный эффект равен 99999.42."
    clean_second_reply = (
        f"Фактическое изменение цели составило {actual_delta:+.2f}, качество модели на тесте R2 = {r2_test:.3f}. "
        f"Учитывайте ограничения статистической оценки вкладов."
    )
    mock_provider = _ScriptedExternalProvider([bad_first_reply, clean_second_reply])

    with SessionLocal() as db:
        explained = explain_factor_run(
            db,
            run_id,
            provider_override=mock_provider,
        )

    assert explained["fact_check_status"] == "passed"
    assert explained["retry_count"] == 1
    assert explained["fallback_used"] is False
    assert explained["provider"] == "mock_external"
    assert len(mock_provider.calls) == 2
    assert "99999.42" in mock_provider.calls[1]["user_prompt"]


def test_explain_factor_run_persistent_hallucination_and_fallback() -> None:
    cfg = FactorAnalysisConfig(n_bootstrap=4, save_models=False)
    result = run_factor_analysis(
        _build_nonlinear_interaction_df(),
        period_column="period",
        target_column="npv",
        base_period="2025-Q1",
        compare_period="2025-Q2",
        config=cfg,
    )
    run_id = _seed_factor_run_in_db(result)

    always_bad = _ScriptedExternalProvider(
        [
            "Выдуманный показатель равен 77777.88.",
            "Повторная выдуманная цифра 88888.99.",
        ]
    )
    with SessionLocal() as db:
        failed = explain_factor_run(
            db,
            run_id,
            fallback_on_fact_error=False,
            provider_override=always_bad,
        )
    assert failed["fact_check_status"] == "failed"
    assert failed["retry_count"] == 1
    assert failed["fallback_used"] is False
    assert failed["fact_check"]["unverified_claims"]

    always_bad_for_fallback = _ScriptedExternalProvider(
        [
            "Выдуманный показатель равен 77777.88.",
            "Повторная выдуманная цифра 88888.99.",
        ]
    )
    with SessionLocal() as db:
        recovered = explain_factor_run(
            db,
            run_id,
            fallback_on_fact_error=True,
            provider_override=always_bad_for_fallback,
        )
    assert recovered["fact_check_status"] == "passed"
    assert recovered["fallback_used"] is True
    assert recovered["provider"] == "offline"
    assert recovered["fact_check"]["original_fact_check"]["status"] == "failed"


def test_explain_api_endpoints_summary_qa_errors_and_capabilities(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import get_settings

    monkeypatch.setenv("LLM_PROVIDER", "auto")
    monkeypatch.setenv("YANDEX_API_KEY", "")
    monkeypatch.setenv("YANDEX_FOLDER_ID", "")
    get_settings.cache_clear()
    try:
        _run_explain_api_endpoints_assertions(client)
    finally:
        monkeypatch.delenv("LLM_PROVIDER", raising=False)
        monkeypatch.delenv("YANDEX_API_KEY", raising=False)
        monkeypatch.delenv("YANDEX_FOLDER_ID", raising=False)
        get_settings.cache_clear()


def _run_explain_api_endpoints_assertions(client: TestClient) -> None:
    df = _build_nonlinear_interaction_df()
    buf = io.StringIO()
    df.to_csv(buf, index=False)

    upload = client.post(
        "/api/factor-datasets/upload",
        data={
            "name": "API LLM тест",
            "period_column": "period",
            "target_column": "npv",
            "entity_id_column": "deal_id",
            "column_metadata": json.dumps({"x1": {"label": "Фактор X1", "unit": "п.п."}}, ensure_ascii=False),
        },
        files={"file": ("llm_test.csv", buf.getvalue().encode("utf-8"), "text/csv")},
    )
    assert upload.status_code == 201, upload.json()
    dataset_id = upload.json()["id"]

    run_resp = client.post(
        "/api/factor-analysis/run",
        json={
            "dataset_id": dataset_id,
            "base_period": "2025-Q1",
            "compare_period": "2025-Q2",
            "n_bootstrap": 4,
            "save_models": False,
        },
    )
    assert run_resp.status_code == 201, run_resp.json()
    run_id = run_resp.json()["id"]

    # 1. Полное объяснение через POST /explain.
    summary_resp = client.post(
        f"/api/factor-analysis/runs/{run_id}/explain",
        json={"provider": "offline"},
    )
    assert summary_resp.status_code == 201, summary_resp.json()
    summary_body = summary_resp.json()
    assert summary_body["factor_run_id"] == run_id
    assert summary_body["provider"] == "offline"
    assert summary_body["fact_check_status"] == "passed"
    assert summary_body["retry_count"] == 0
    assert summary_body["fallback_used"] is False
    assert isinstance(summary_body["source_refs"], list)
    assert len(summary_body["source_refs"]) > 0
    assert "Фактор X1" in summary_body["response_text"]

    # 2. Q&A drill-down вопрос.
    qa_resp = client.post(
        f"/api/factor-analysis/runs/{run_id}/explain",
        json={"provider": "offline", "question": "Какие взаимодействия обнаружены между факторами?"},
    )
    assert qa_resp.status_code == 201, qa_resp.json()
    qa_body = qa_resp.json()
    assert qa_body["question"] == "Какие взаимодействия обнаружены между факторами?"
    assert qa_body["fact_check_status"] == "passed"

    # 3. История сохранённых объяснений через GET /explanations.
    history_resp = client.get(f"/api/factor-analysis/runs/{run_id}/explanations")
    assert history_resp.status_code == 200
    history = history_resp.json()
    assert len(history) == 2
    assert {item["id"] for item in history} == {summary_body["id"], qa_body["id"]}

    # 4. Ошибки 404 и 422.
    not_found_post = client.post("/api/factor-analysis/runs/nonexistent-id/explain", json={})
    assert not_found_post.status_code == 404
    assert not_found_post.json()["code"] == "FACTOR_RUN_NOT_FOUND"

    not_found_get = client.get("/api/factor-analysis/runs/nonexistent-id/explanations")
    assert not_found_get.status_code == 404
    assert not_found_get.json()["code"] == "FACTOR_RUN_NOT_FOUND"

    unconfigured = client.post(
        f"/api/factor-analysis/runs/{run_id}/explain",
        json={"provider": "yandex"},
    )
    assert unconfigured.status_code == 422
    assert unconfigured.json()["code"] == "LLM_PROVIDER_NOT_CONFIGURED"

    unsupported = client.post(
        f"/api/factor-analysis/runs/{run_id}/explain",
        json={"provider": "unsupported_vendor"},
    )
    assert unsupported.status_code == 422
    assert unsupported.json()["code"] == "UNSUPPORTED_LLM_PROVIDER"

    # 5. Обновлённый статус llm_chat в /api/capabilities.
    caps_resp = client.get("/api/capabilities")
    assert caps_resp.status_code == 200
    caps = {item["code"]: item for item in caps_resp.json()["capabilities"]}
    assert caps["llm_chat"]["status"] == "Работает"
    assert "Запланировано" not in caps["llm_chat"]["status"]


def test_external_provider_timeout_bad_json_and_api_key_redaction() -> None:
    secret_token = "sk-super-secret-value-999"

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"Timeout calling {request.url} with {secret_token}", request=request)

    timeout_provider = OpenAICompatibleProvider(
        base_url="https://api.example.test/v1",
        model="test-model",
        api_key=secret_token,
        transport=httpx.MockTransport(timeout_handler),
    )
    with pytest.raises(DomainError) as exc_timeout:
        timeout_provider.generate("sys", "usr", {})
    assert exc_timeout.value.code == "LLM_PROVIDER_HTTP_ERROR"
    assert exc_timeout.value.status_code == 502
    assert secret_token not in exc_timeout.value.message

    def bad_json_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not-valid-json", headers={"Content-Type": "application/json"})

    bad_json_provider = OpenAICompatibleProvider(
        base_url="https://api.example.test/v1",
        model="test-model",
        api_key=secret_token,
        transport=httpx.MockTransport(bad_json_handler),
    )
    with pytest.raises(DomainError) as exc_json:
        bad_json_provider.generate("sys", "usr", {})
    assert exc_json.value.code == "LLM_INVALID_RESPONSE"
    assert exc_json.value.status_code == 502

    def leaky_error_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=f"Invalid key: {secret_token}")

    yandex_leaky = YandexGPTProvider(
        api_key=secret_token,
        folder_id="folder-1",
        transport=httpx.MockTransport(leaky_error_handler),
    )
    with pytest.raises(DomainError) as exc_leaky:
        yandex_leaky.generate("sys", "usr", {})
    assert exc_leaky.value.status_code == 502
    assert secret_token not in exc_leaky.value.message
    assert "***" in exc_leaky.value.message


def test_explain_failed_run_returns_422_and_insufficient_data_run_passes(client: TestClient) -> None:
    # 1. Запускаем insufficient_data через API и проверяем /explain -> 201 + passed.
    tiny_df = _build_tiny_df()
    buf = io.StringIO()
    tiny_df.to_csv(buf, index=False)
    upload = client.post(
        "/api/factor-datasets/upload",
        data={
            "name": "Малый датасет",
            "period_column": "period",
            "target_column": "npv",
        },
        files={"file": ("tiny.csv", buf.getvalue().encode("utf-8"), "text/csv")},
    )
    assert upload.status_code == 201, upload.json()
    dataset_id = upload.json()["id"]

    run_resp = client.post(
        "/api/factor-analysis/run",
        json={
            "dataset_id": dataset_id,
            "base_period": "2025-Q1",
            "compare_period": "2025-Q2",
            "save_models": False,
        },
    )
    assert run_resp.status_code == 201, run_resp.json()
    insuff_run_id = run_resp.json()["id"]
    assert run_resp.json()["reliability_status"] == "insufficient_data"

    explain_resp = client.post(
        f"/api/factor-analysis/runs/{insuff_run_id}/explain",
        json={"provider": "offline"},
    )
    assert explain_resp.status_code == 201, explain_resp.json()
    explain_body = explain_resp.json()
    assert explain_body["fact_check_status"] == "passed"
    assert explain_body["fact_check"]["reliability_warning_present"] is True

    # 2. Failed run должен возвращать 422 FACTOR_RUN_NOT_READY.
    with SessionLocal() as db:
        failed_run = FactorAnalysisRun(
            dataset_id=dataset_id,
            status="failed",
            method="lightgbm_treeshap",
            target_column="npv",
            base_period="2025-Q1",
            compare_period="2025-Q2",
            config_json={},
            result_json=None,
            error_message="Тестовый сбой",
        )
        db.add(failed_run)
        db.commit()
        failed_run_id = failed_run.id

    failed_explain = client.post(
        f"/api/factor-analysis/runs/{failed_run_id}/explain",
        json={"provider": "offline"},
    )
    assert failed_explain.status_code == 422
    assert failed_explain.json()["code"] == "FACTOR_RUN_NOT_READY"


def test_offline_provider_with_numeric_period_and_entity_id_passes_fact_check() -> None:
    df = _build_nonlinear_interaction_df().copy()
    df["period"] = np.where(df["period"] == "2025-Q1", "202501", "202502")
    df["deal_id"] = [str(10000 + i) for i in range(len(df))]

    result = run_factor_analysis(
        df,
        period_column="period",
        target_column="npv",
        base_period="202501",
        compare_period="202502",
        entity_id_column="deal_id",
        config=FactorAnalysisConfig(n_bootstrap=4, save_models=False),
    )
    context = build_llm_context(result)
    text = DeterministicOfflineProvider().generate("sys", "usr", context)
    report = verify_explanation_facts(text, result)
    assert report["status"] == "passed", f"{report}\nTEXT:\n{text}"


def test_capabilities_reports_requires_setup_when_external_provider_missing_credentials(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import get_settings

    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    get_settings.cache_clear()
    try:
        resp = client.get("/api/capabilities")
        assert resp.status_code == 200
        caps = {item["code"]: item for item in resp.json()["capabilities"]}
        assert caps["llm_chat"]["status"] == "Требует настройки"
    finally:
        monkeypatch.delenv("LLM_PROVIDER", raising=False)
        monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
        get_settings.cache_clear()


def test_explain_no_self_fallback_for_non_external_and_merges_dataset_column_metadata() -> None:
    cfg = FactorAnalysisConfig(n_bootstrap=4, save_models=False)
    result = run_factor_analysis(
        _build_nonlinear_interaction_df(),
        period_column="period",
        target_column="npv",
        base_period="2025-Q1",
        compare_period="2025-Q2",
        config=cfg,
    )
    # Храним единицу измерения '%' только в AnalyticalDataset.column_metadata (вне result_json).
    run_id = _seed_factor_run_in_db(
        result,
        column_metadata={"x1": {"label": "Ставка X1", "unit": "%"}},
    )

    class _BadLocalProvider:
        provider_name = "offline_custom"
        model_name = "local-bad"
        is_external = False

        def generate(
            self,
            system_prompt: str,
            user_prompt: str,
            context: dict[str, Any],
            question: str | None = None,
        ) -> str:
            _ = (system_prompt, user_prompt, context, question)
            return "Выдуманная цифра 55555.12."

    with SessionLocal() as db:
        res = explain_factor_run(
            db,
            run_id,
            fallback_on_fact_error=True,
            provider_override=_BadLocalProvider(),
        )
    # Для не-внешнего провайдера fallback_on_fact_error не должен подменять ответ на самого себя.
    assert res["fallback_used"] is False
    assert res["fact_check_status"] == "failed"

    # А внешний провайдер, цитирующий среднее значение x1 с '%', проходит факт-чек благодаря dataset.column_metadata.
    x1_item = next(item for item in result["local_attribution"] if item["feature"] == "x1")
    clean_pct_provider = _ScriptedExternalProvider(
        [
            f"Средняя Ставка X1 изменилась с {x1_item['base_mean_value']:.2f}% до {x1_item['compare_mean_value']:.2f}%."
        ]
    )
    with SessionLocal() as db:
        pct_res = explain_factor_run(
            db,
            run_id,
            provider_override=clean_pct_provider,
        )
    assert pct_res["fact_check_status"] == "passed", pct_res["fact_check"]


def test_strip_markdown_formatting_and_plain_text_enforcement() -> None:
    raw = (
        "## Общая картина изменений\n\n"
        "**Важные ограничения:**\n"
        "* Корреляция между `deal_age_years` и `curve_rate_10y`.\n"
        "* Доля остатка *37,6%* при дельте **-224 419,30** руб.\n\n"
        "---\n\n"
        "1. **Средневзвешенный срок жизни (WAL)** (-100 207,04 руб.)\n"
    )
    cleaned = strip_markdown_formatting(raw)
    assert "##" not in cleaned
    assert "**" not in cleaned
    assert "`" not in cleaned
    assert "\n* " not in cleaned
    assert "---" not in cleaned
    assert "deal_age_years" in cleaned
    assert "curve_rate_10y" in cleaned
    assert "-224 419,30" in cleaned
    assert "-100 207,04" in cleaned
    assert "- Корреляция между deal_age_years и curve_rate_10y." in cleaned
    assert "1. Средневзвешенный срок жизни (WAL) (-100 207,04 руб.)" in cleaned

    cfg = FactorAnalysisConfig(n_bootstrap=4, save_models=False)
    result = run_factor_analysis(
        _build_nonlinear_interaction_df(),
        period_column="period",
        target_column="npv",
        base_period="2025-Q1",
        compare_period="2025-Q2",
        config=cfg,
    )
    run_id = _seed_factor_run_in_db(result)
    delta = result["summary"]["actual_delta"]
    markdown_provider = _ScriptedExternalProvider(
        [
            f"## Итоги\n\n* **Фактическое изменение** показателя `npv`: **{delta:+.2f}**.\n"
        ]
    )
    with SessionLocal() as db:
        res = explain_factor_run(db, run_id, provider_override=markdown_provider)

    assert "Markdown" in markdown_provider.calls[0]["system_prompt"]
    assert "##" not in res["response_text"]
    assert "**" not in res["response_text"]
    assert "`" not in res["response_text"]
    assert not res["response_text"].startswith("##")
    assert res["fact_check_status"] == "passed", res["fact_check"]



