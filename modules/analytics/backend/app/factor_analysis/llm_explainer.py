from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import DomainError
from app.factor_analysis.fact_checker import verify_explanation_facts
from app.factor_analysis.llm_providers import (
    DeterministicOfflineProvider,
    LLMProvider,
    resolve_llm_provider,
)
from app.models import AnalyticalDataset, FactorAnalysisRun, LLMExplanation


_SYSTEM_PROMPT = (
    "Ты старший финансовый аналитик, который объясняет результаты нелинейного факторного анализа "
    "(LightGBM + TreeSHAP) бизнес-пользователям на понятном русском языке.\n"
    "Строгие правила (без исключений):\n"
    "1. НИКОГДА не вычисляй новые числа, проценты, разности или суммы самостоятельно.\n"
    "2. Цитируй ТОЛЬКО числа, которые явно присутствуют в переданном JSON-контексте, "
    "строго сохраняя их знак (+ или -).\n"
    "3. Не выдумывай факты, причины или внешние рыночные события, которых нет в JSON.\n"
    "4. Всегда явно раскрывай уровень надёжности (reliability.status), неопределённость "
    "(доверительные интервалы и устойчивость знака) и ограничения модели.\n"
    "5. Если reliability.status равен 'unstable' или 'insufficient_data', обязательно начни ответ "
    "с заметного предупреждения о неустойчивости или недостаточности данных и не давай категоричных выводов.\n"
    "6. Пиши чётко и структурировано на русском языке. Не используй символ длинного тире.\n"
    "7. Пиши ТОЛЬКО обычным текстом (plain text) без какой-либо Markdown-разметки: "
    "не используй #, ##, ###, **, __, *, ` и Markdown-таблицы. "
    "Для списков используй обычный дефис '-' или нумерацию '1.', '2.'."
)


def strip_markdown_formatting(text: str) -> str:
    """Убрать Markdown-разметку из ответа LLM, сохранив числа, знаки и имена признаков.

    Args:
        text: Исходный текст ответа модели.

    Returns:
        Обычный текст (plain text) без символов заголовков, жирного/курсивного выделения и бэктиков.
    """
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    # Убираем ограждения блоков кода ```lang ... ```
    cleaned = re.sub(r"^[ \t]*```[^\n]*\n?", "", cleaned, flags=re.MULTILINE)
    # Ссылки [текст](url) -> текст
    cleaned = re.sub(r"\[([^\]]+)\]\((?:https?://|/)[^)]+\)", r"\1", cleaned)
    # Инлайн-код `code` -> code
    cleaned = re.sub(r"`([^`\n]+)`", r"\1", cleaned)

    lines: list[str] = []
    for raw_line in cleaned.split("\n"):
        # Пропускаем декоративные горизонтальные линии (---, ***, ___)
        if re.fullmatch(r"[ \t]*(?:-{3,}|\*{3,}|_{3,})[ \t]*", raw_line):
            continue
        # Убираем ведущие маркеры заголовков (#, ##, ###) и цитат (>)
        line = re.sub(r"^[ \t]*#{1,6}[ \t]+", "", raw_line)
        line = re.sub(r"^[ \t]*>[ \t]?", "", line)
        # Заменяем списочные маркеры '* ' и '• ' в начале строки на обычный дефис '- '
        line = re.sub(r"^([ \t]*)(?:\*|\u2022)[ \t]+", r"\1- ", line)
        # Убираем жирный (**...**, __...__) и курсив (*...*), не затрагивая одиночные '_' в именах колонок
        line = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"\1", line)
        line = re.sub(r"__(?=\S)(.+?)(?<=\S)__", r"\1", line)
        line = re.sub(r"(?<!\*)\*(?=\S)([^*\n]+?)(?<=\S)\*(?!\*)", r"\1", line)
        lines.append(line.rstrip())

    result = "\n".join(lines)
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result.strip()


def _merge_column_metadata(
    factor_result: dict[str, Any],
    column_metadata: dict[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    """Объединить метаданные колонок из результата анализа и записи датасета."""
    merged: dict[str, dict[str, Any]] = {}
    result_meta = (factor_result.get("meta") or {}).get("column_metadata") or {}
    if isinstance(result_meta, dict):
        for col, entry in result_meta.items():
            if isinstance(entry, dict):
                merged[str(col)] = dict(entry)
    if isinstance(column_metadata, dict):
        for col, entry in column_metadata.items():
            if isinstance(entry, dict):
                existing = merged.get(str(col), {})
                merged[str(col)] = {**existing, **entry}
    return merged


def _meta_label_unit(
    col_name: str,
    col_meta: dict[str, dict[str, Any]],
    fallback_label: str | None = None,
) -> tuple[str, str | None, str | None]:
    entry = col_meta.get(col_name) or {}
    label = str(entry.get("label") or fallback_label or col_name)
    unit = str(entry["unit"]) if entry.get("unit") else None
    description = str(entry["description"]) if entry.get("description") else None
    return label, unit, description


def build_llm_context(
    factor_result: dict[str, Any],
    column_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Сформировать компактный трассируемый JSON-контекст для LLM с бизнес-метками и source_ref.

    Args:
        factor_result: Полный результат `run_factor_analysis`.
        column_metadata: Необязательные бизнес-описания колонок из `AnalyticalDataset`.

    Returns:
        Компактный словарь без тяжёлых массивов `curve_points`, пригодный для промпта и offline-режима.
    """
    col_meta = _merge_column_metadata(factor_result, column_metadata)
    meta = factor_result.get("meta") or {}
    target_col = str(meta.get("target_column") or "")
    target_label, target_unit, target_desc = _meta_label_unit(target_col, col_meta)

    local_items: list[dict[str, Any]] = []
    for idx, item in enumerate((factor_result.get("local_attribution") or [])[:15]):
        feat = str(item["feature"])
        label, unit, desc = _meta_label_unit(feat, col_meta, item.get("label"))
        local_items.append(
            {
                "source_ref": f"local_attribution[{idx}]",
                "feature": feat,
                "label": label,
                "unit": unit,
                "description": desc,
                "feature_type": item.get("feature_type"),
                "contribution": item.get("contribution"),
                "contribution_share": item.get("contribution_share"),
                "abs_contribution_share": item.get("abs_contribution_share"),
                "base_mean_value": item.get("base_mean_value"),
                "compare_mean_value": item.get("compare_mean_value"),
                "ci_low": item.get("ci_low"),
                "ci_high": item.get("ci_high"),
                "sign_stability": item.get("sign_stability"),
            }
        )

    global_items: list[dict[str, Any]] = []
    for idx, item in enumerate((factor_result.get("global_importance") or [])[:15]):
        feat = str(item["feature"])
        label, unit, _ = _meta_label_unit(feat, col_meta, item.get("label"))
        global_items.append(
            {
                "source_ref": f"global_importance[{idx}]",
                "feature": feat,
                "label": label,
                "unit": unit,
                "mean_abs_shap": item.get("mean_abs_shap"),
                "shap_share": item.get("shap_share"),
                "perm_importance_mean": item.get("perm_importance_mean"),
                "pearson": item.get("pearson"),
                "spearman": item.get("spearman"),
            }
        )

    nonlinear_items: list[dict[str, Any]] = []
    for idx, pat in enumerate((factor_result.get("nonlinear_patterns") or [])[:10]):
        feat = str(pat["feature"])
        label, unit, _ = _meta_label_unit(feat, col_meta, pat.get("label"))
        nonlinear_items.append(
            {
                "source_ref": f"nonlinear_patterns[{idx}]",
                "feature": feat,
                "label": label,
                "unit": unit,
                "pattern_type": pat.get("pattern_type"),
                "nonlinearity_score": pat.get("nonlinearity_score"),
                "linear_r2": pat.get("linear_r2"),
                "best_fit_r2": pat.get("best_fit_r2"),
                "threshold_or_turning_point": pat.get("threshold_or_turning_point"),
                "left_slope": pat.get("left_slope"),
                "right_slope": pat.get("right_slope"),
            }
        )

    interaction_items: list[dict[str, Any]] = []
    for idx, inter in enumerate((factor_result.get("interactions") or [])[:10]):
        feat_a = str(inter["feature_a"])
        feat_b = str(inter["feature_b"])
        label_a, _, _ = _meta_label_unit(feat_a, col_meta)
        label_b, _, _ = _meta_label_unit(feat_b, col_meta)
        interaction_items.append(
            {
                "source_ref": f"interactions[{idx}]",
                "feature_a": feat_a,
                "label_a": label_a,
                "feature_b": feat_b,
                "label_b": label_b,
                "mean_abs_interaction": inter.get("mean_abs_interaction"),
                "interaction_share": inter.get("interaction_share"),
                "local_interaction_delta": inter.get("local_interaction_delta"),
                "threshold_a": inter.get("threshold_a"),
                "effect_at_low_a": inter.get("effect_at_low_a"),
                "effect_at_high_a": inter.get("effect_at_high_a"),
                "category_effects": inter.get("category_effects"),
            }
        )

    bridge = factor_result.get("entity_bridge")
    compact_bridge: dict[str, Any] | None = None
    if isinstance(bridge, dict):
        compact_bridge = {
            "source_ref": "entity_bridge",
            "existing_count": bridge.get("existing_count"),
            "new_count": bridge.get("new_count"),
            "exited_count": bridge.get("exited_count"),
            "existing_entities_delta": bridge.get("existing_entities_delta"),
            "new_entities_delta": bridge.get("new_entities_delta"),
            "exited_entities_delta": bridge.get("exited_entities_delta"),
            "top_movers": (bridge.get("top_movers") or [])[:10],
        }

    baseline = factor_result.get("baseline_comparison")
    compact_baseline: dict[str, Any] | None = None
    if isinstance(baseline, dict):
        compact_baseline = {
            "source_ref": "baseline_comparison",
            "nonlinear": baseline.get("nonlinear"),
            "linear_ridge": baseline.get("linear_ridge"),
            "r2_gain": baseline.get("r2_gain"),
            "mae_reduction_pct": baseline.get("mae_reduction_pct"),
            "linear_local_attribution": (baseline.get("linear_local_attribution") or [])[:10],
            "missed_by_linear": baseline.get("missed_by_linear") or [],
        }

    return {
        "meta": {
            "source_ref": "meta",
            "method": meta.get("method"),
            "period_column": meta.get("period_column"),
            "target_column": target_col,
            "target_label": target_label,
            "target_unit": target_unit,
            "target_description": target_desc,
            "base_period": meta.get("base_period"),
            "compare_period": meta.get("compare_period"),
            "aggregation": meta.get("aggregation"),
            "n_total": meta.get("n_total"),
            "n_base": meta.get("n_base"),
            "n_compare": meta.get("n_compare"),
            "n_train": meta.get("n_train"),
            "n_test": meta.get("n_test"),
            "periods": meta.get("periods") or [],
            "usable_features": meta.get("usable_features") or [],
        },
        "summary": {
            "source_ref": "summary",
            **(factor_result.get("summary") or {}),
        },
        "metrics": factor_result.get("metrics"),
        "reliability": {
            "source_ref": "reliability",
            **(factor_result.get("reliability") or {}),
        },
        "stability": {
            "source_ref": "stability",
            **(factor_result.get("stability") or {}),
        },
        "local_attribution": local_items,
        "global_importance": global_items,
        "entity_bridge": compact_bridge,
        "nonlinear_patterns": nonlinear_items,
        "interactions": interaction_items,
        "baseline_comparison": compact_baseline,
    }


def _compact_json_value(value: Any, *, key: str | None = None) -> Any:
    """Подготовить компактную копию контекста для промпта LLM с округлением длинных дробей."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, float):
        if abs(value) >= 1.0:
            return round(value, 4)
        return round(value, 6)
    if isinstance(value, list):
        limits = {
            "local_attribution": 8,
            "global_importance": 8,
            "nonlinear_patterns": 6,
            "interactions": 6,
            "top_movers": 5,
            "linear_local_attribution": 6,
        }
        limit = limits.get(key or "")
        trimmed = value[:limit] if limit is not None else value
        return [_compact_json_value(item) for item in trimmed]
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for k, v in value.items():
            if v is None or k == "description":
                continue
            result[k] = _compact_json_value(v, key=k)
        return result
    return value


def _build_user_prompt(context: dict[str, Any], question: str | None) -> str:
    compact_context = _compact_json_value(context)
    context_json = json.dumps(compact_context, ensure_ascii=False, separators=(",", ":"))
    if question is not None:
        return (
            f"Вопрос пользователя:\n{question}\n\n"
            "Ответь кратко и строго на основе следующего JSON-контекста. "
            "Используй только числа из этого JSON, не делай собственных расчётов.\n\n"
            f"JSON-контекст:\n{context_json}"
        )
    return (
        "Подготовь краткое структурированное бизнес-объяснение результатов факторного анализа "
        "(до 15-20 лаконичных строк) строго на основе следующего JSON-контекста: динамика цели, "
        "надёжность, ключевые локальные вклады с ДИ и устойчивостью, остаток, нелинейные паттерны, "
        "попарные взаимодействия, сравнение с Ridge и ограничения.\n\n"
        f"JSON-контекст:\n{context_json}"
    )


def _build_correction_prompt(
    context: dict[str, Any],
    question: str | None,
    previous_text: str,
    fact_check: dict[str, Any],
) -> str:
    """Построить корректирующий промпт с точным списком расхождений факт-чекера."""
    error_lines: list[str] = []
    for item in fact_check.get("unverified_claims") or []:
        error_lines.append(
            f"- Неподтверждённое число: '{item['text_token']}' ({item['reason']})"
        )
    for item in fact_check.get("sign_mismatches") or []:
        error_lines.append(
            f"- Ошибка знака: '{item['text_token']}' для '{item['metric_or_feature']}' "
            f"(ожидается {item['expected_value']:+.4g}, источник: {item['source_path']})"
        )
    if not fact_check.get("reliability_warning_present", True):
        error_lines.append(
            "- Отсутствует обязательное предупреждение о неустойчивости или недостаточности данных."
        )

    errors_block = "\n".join(error_lines) if error_lines else "- Обнаружены расхождения с фактами JSON."
    base_prompt = _build_user_prompt(context, question)
    return (
        "Предыдущий ответ не прошёл автоматическую проверку фактов:\n"
        f"{errors_block}\n\n"
        "Перепиши ответ заново, устранив ВСЕ указанные ошибки. "
        "Запрещено придумывать или вычислять числа, отсутствующие в JSON. "
        "Пиши обычным текстом без Markdown-разметки.\n\n"
        f"Предыдущий ответ:\n{previous_text}\n\n"
        f"{base_prompt}"
    )


def _collect_source_refs(fact_check: dict[str, Any]) -> list[str]:
    seen: set[str] = set()
    refs: list[str] = []
    for claim in fact_check.get("verified_claims") or []:
        path = claim.get("matched_source_path")
        if isinstance(path, str) and path and path not in seen:
            seen.add(path)
            refs.append(path)
    return refs


def explanation_payload(record: LLMExplanation) -> dict[str, Any]:
    """Сериализовать запись `LLMExplanation` в структурированный ответ API."""
    stored_json = dict(record.fact_check_json or {})
    retry_count = int(stored_json.get("retry_count", 0))
    fallback_used = bool(stored_json.get("fallback_used", False))
    source_refs = list(stored_json.get("source_refs") or _collect_source_refs(stored_json))
    return {
        "id": record.id,
        "factor_run_id": record.factor_run_id,
        "provider": record.provider,
        "model": record.model,
        "question": record.question,
        "response_text": record.response_text,
        "fact_check_status": record.fact_check_status,
        "fact_check": stored_json,
        "retry_count": retry_count,
        "fallback_used": fallback_used,
        "source_refs": source_refs,
        "created_at": record.created_at,
    }


def explain_factor_run(
    db: Session,
    run_id: str,
    *,
    question: str | None = None,
    provider_name: str | None = None,
    model_name: str | None = None,
    fallback_on_fact_error: bool = False,
    provider_override: LLMProvider | None = None,
) -> dict[str, Any]:
    """Сформировать, проверить факт-чекером и сохранить LLM-объяснение для запуска факторного анализа.

    Args:
        db: Сессия базы данных.
        run_id: Идентификатор запуска `FactorAnalysisRun`.
        question: Необязательный уточняющий вопрос (Q&A / drill-down).
        provider_name: Необязательное явное имя LLM-провайдера.
        model_name: Необязательное явное имя модели.
        fallback_on_fact_error: Заменять ли ответ на офлайн-интерпретацию при неисправленной ошибке факт-чекера.
        provider_override: Прямая подстановка провайдера (для модульных тестов).

    Returns:
        Структурированный словарь с текстом объяснения, результатами факт-чекера и метаданными.

    Raises:
        DomainError: Если запуск не найден (404), не завершён успешно (422) или провайдер не настроен (422).
    """
    run = db.get(FactorAnalysisRun, run_id)
    if run is None:
        raise DomainError("FACTOR_RUN_NOT_FOUND", "Запуск факторного анализа не найден", status_code=404)
    if run.status != "succeeded" or not isinstance(run.result_json, dict):
        raise DomainError(
            "FACTOR_RUN_NOT_READY",
            f"Невозможно сформировать объяснение для запуска в статусе '{run.status}'",
            status_code=422,
        )

    settings = get_settings()
    provider = (
        provider_override
        if provider_override is not None
        else resolve_llm_provider(
            settings,
            override_provider=provider_name,
            override_model=model_name,
        )
    )

    dataset = db.get(AnalyticalDataset, run.dataset_id)
    col_metadata = dataset.column_metadata if dataset is not None else None
    merged_col_metadata = _merge_column_metadata(run.result_json, col_metadata)
    clean_question = question.strip() if question and question.strip() else None

    context = build_llm_context(run.result_json, column_metadata=merged_col_metadata)
    user_prompt = _build_user_prompt(context, clean_question)

    response_text = strip_markdown_formatting(
        provider.generate(
            _SYSTEM_PROMPT,
            user_prompt,
            context,
            question=clean_question,
        )
    )
    fact_check = verify_explanation_facts(
        response_text,
        run.result_json,
        column_metadata=merged_col_metadata,
    )

    max_retries = max(0, settings.llm_max_retries_on_fact_error) if provider.is_external else 0
    retry_count = 0
    while fact_check["status"] == "failed" and retry_count < max_retries:
        retry_count += 1
        correction_prompt = _build_correction_prompt(
            context,
            clean_question,
            response_text,
            fact_check,
        )
        response_text = strip_markdown_formatting(
            provider.generate(
                _SYSTEM_PROMPT,
                correction_prompt,
                context,
                question=clean_question,
            )
        )
        fact_check = verify_explanation_facts(
            response_text,
            run.result_json,
            column_metadata=merged_col_metadata,
        )

    final_provider = provider.provider_name
    final_model = provider.model_name
    fallback_used = False
    stored_fact_check: dict[str, Any] = dict(fact_check)

    if fact_check["status"] == "failed" and fallback_on_fact_error and provider.is_external:
        offline_provider = DeterministicOfflineProvider()
        response_text = offline_provider.generate(
            _SYSTEM_PROMPT,
            user_prompt,
            context,
            question=clean_question,
        )
        fallback_check = verify_explanation_facts(
            response_text,
            run.result_json,
            column_metadata=merged_col_metadata,
        )
        fallback_used = True
        final_provider = offline_provider.provider_name
        final_model = offline_provider.model_name
        stored_fact_check = {
            **fallback_check,
            "original_provider": provider.provider_name,
            "original_model": provider.model_name,
            "original_fact_check": fact_check,
        }

    source_refs = _collect_source_refs(stored_fact_check)
    stored_fact_check["retry_count"] = retry_count
    stored_fact_check["fallback_used"] = fallback_used
    stored_fact_check["source_refs"] = source_refs

    record = LLMExplanation(
        factor_run_id=run.id,
        provider=final_provider,
        model=final_model,
        question=clean_question,
        response_text=response_text,
        fact_check_status=str(stored_fact_check["status"]),
        fact_check_json=stored_fact_check,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return explanation_payload(record)


def list_factor_explanations(db: Session, run_id: str) -> list[dict[str, Any]]:
    """Вернуть историю сохранённых LLM-объяснений и Q&A для запуска факторного анализа."""
    run = db.get(FactorAnalysisRun, run_id)
    if run is None:
        raise DomainError("FACTOR_RUN_NOT_FOUND", "Запуск факторного анализа не найден", status_code=404)
    records = db.scalars(
        select(LLMExplanation)
        .where(LLMExplanation.factor_run_id == run_id)
        .order_by(LLMExplanation.created_at.desc())
    ).all()
    return [explanation_payload(item) for item in records]
