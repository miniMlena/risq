from __future__ import annotations

import math
import re
from typing import Any, Protocol, runtime_checkable

import httpx

from app.core.config import Settings
from app.core.errors import DomainError


_SUPPORTED_PROVIDERS = frozenset(
    {"auto", "openai_compatible", "deepseek", "yandex", "ollama", "offline"}
)

_PATTERN_LABELS_RU: dict[str, str] = {
    "linear": "близкий к линейному",
    "threshold": "пороговый эффект",
    "saturation": "эффект насыщения",
    "u_shape": "U-образная зависимость",
    "inverted_u": "перевёрнутая U-образная зависимость",
    "regime_shift": "смена режима",
    "nonlinear_complex": "сложная нелинейная зависимость",
}

_RELIABILITY_LABELS_RU: dict[str, str] = {
    "reliable": "надёжный",
    "caution": "требует осторожности",
    "unstable": "неустойчивый",
    "insufficient_data": "недостаточно данных",
}


@runtime_checkable
class LLMProvider(Protocol):
    """Интерфейс сменяемого LLM-провайдера для интерпретации факторного анализа."""

    provider_name: str
    model_name: str
    is_external: bool

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        context: dict[str, Any],
        question: str | None = None,
    ) -> str:
        """Сформировать текстовую интерпретацию по системному и пользовательскому промптам."""
        ...


def _redact_secret(text: str, secret: str) -> str:
    """Скрыть значение API-ключа в тексте диагностических сообщений об ошибках."""
    if secret and secret in text:
        return text.replace(secret, "***")
    return text


def _format_num(value: Any, *, signed: bool = False) -> str:
    """Отформатировать число с пробелами в тысячах без потери точности для факт-чекера."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "н/д"
    num = float(value)
    if not math.isfinite(num):
        return "н/д"
    if abs(num) < 1e-6:
        return "0.00"

    abs_num = abs(num)
    if abs_num >= 100.0:
        formatted = f"{abs_num:,.2f}".replace(",", " ")
    elif abs_num >= 2.0:
        formatted = f"{abs_num:.2f}"
    elif abs_num >= 0.01:
        formatted = f"{abs_num:.3f}"
    else:
        formatted = f"{abs_num:.4f}"

    if num < 0.0:
        return f"-{formatted}"
    if signed:
        return f"+{formatted}"
    return formatted


def _format_pct(value: Any, *, signed: bool = False, already_percent: bool = False) -> str:
    """Отформатировать долю (0..1) или готовый процент как строку с символом `%`."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "н/д"
    num = float(value) if already_percent else float(value) * 100.0
    if not math.isfinite(num):
        return "н/д"
    if abs(num) < 1e-6:
        return "0.0%"
    sign_prefix = "-" if num < 0.0 else ("+" if signed else "")
    return f"{sign_prefix}{abs(num):.1f}%"


def _display_feature(feature: str, label: str | None, unit: str | None = None) -> str:
    """Сформировать читаемое имя фактора с бизнес-меткой и единицей измерения."""
    base = f"{label} ({feature})" if label and label != feature else feature
    if unit:
        return f"{base}, {unit}"
    return base


class OpenAICompatibleProvider:
    """Клиент для OpenAI-совместимого Chat Completions API (OpenAI, DeepSeek, Ollama, vLLM)."""

    is_external: bool = True

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str = "",
        provider_name: str = "openai_compatible",
        timeout_seconds: float = 90.0,
        temperature: float = 0.1,
        transport: httpx.BaseTransport | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.provider_name = provider_name
        self.model_name = model
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.temperature = temperature
        self._transport = transport
        self._client = client

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        context: dict[str, Any],
        question: str | None = None,
    ) -> str:
        """Отправить запрос к `POST {base_url}/chat/completions` и вернуть текст ответа."""
        _ = (context, question)
        url = f"{self.base_url}/chat/completions"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model_name,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }

        try:
            if self._client is not None:
                response = self._client.post(url, headers=headers, json=payload)
            else:
                with httpx.Client(
                    timeout=self.timeout_seconds,
                    transport=self._transport,
                ) as http_client:
                    response = http_client.post(url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise DomainError(
                "LLM_PROVIDER_HTTP_ERROR",
                f"Ошибка сети при обращении к LLM-провайдеру '{self.provider_name}': "
                f"{_redact_secret(str(exc), self.api_key)}",
                status_code=502,
                retryable=True,
            ) from exc

        if response.status_code >= 400:
            snippet = _redact_secret(response.text[:300], self.api_key)
            raise DomainError(
                "LLM_PROVIDER_HTTP_ERROR",
                f"LLM-провайдер '{self.provider_name}' вернул HTTP {response.status_code}: {snippet}",
                status_code=502,
                retryable=response.status_code >= 500 or response.status_code == 429,
            )

        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise DomainError(
                "LLM_INVALID_RESPONSE",
                f"Некорректный формат ответа от LLM-провайдера '{self.provider_name}': {exc}",
                status_code=502,
            ) from exc

        if not isinstance(content, str) or not content.strip():
            raise DomainError(
                "LLM_INVALID_RESPONSE",
                f"LLM-провайдер '{self.provider_name}' вернул пустой ответ",
                status_code=502,
            )
        return content.strip()


class YandexGPTProvider:
    """Клиент для Yandex Cloud Foundation Models API (`completion`)."""

    provider_name: str = "yandex"
    is_external: bool = True

    def __init__(
        self,
        *,
        api_key: str,
        folder_id: str,
        model: str = "aliceai-llm-flash",
        base_url: str = "https://llm.api.cloud.yandex.net/foundationModels/v1/completion",
        timeout_seconds: float = 90.0,
        temperature: float = 0.1,
        transport: httpx.BaseTransport | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.api_key = api_key
        self.folder_id = folder_id
        self.model_name = model
        self.base_url = base_url
        self.timeout_seconds = timeout_seconds
        self.temperature = temperature
        self._transport = transport
        self._client = client

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        context: dict[str, Any],
        question: str | None = None,
    ) -> str:
        """Отправить запрос к YandexGPT API с заголовками `Api-Key` и `x-folder-id`."""
        _ = (context, question)
        model_uri = (
            self.model_name
            if self.model_name.startswith("gpt://")
            else f"gpt://{self.folder_id}/{self.model_name}"
        )
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Api-Key {self.api_key}",
            "x-folder-id": self.folder_id,
        }
        payload = {
            "modelUri": model_uri,
            "completionOptions": {
                "stream": False,
                "temperature": self.temperature,
                "maxTokens": "1000",
            },
            "messages": [
                {"role": "system", "text": system_prompt},
                {"role": "user", "text": user_prompt},
            ],
        }

        try:
            if self._client is not None:
                response = self._client.post(self.base_url, headers=headers, json=payload)
            else:
                with httpx.Client(
                    timeout=self.timeout_seconds,
                    transport=self._transport,
                ) as http_client:
                    response = http_client.post(self.base_url, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise DomainError(
                "LLM_PROVIDER_HTTP_ERROR",
                f"Ошибка сети при обращении к YandexGPT: {_redact_secret(str(exc), self.api_key)}",
                status_code=502,
                retryable=True,
            ) from exc

        if response.status_code >= 400:
            snippet = _redact_secret(response.text[:300], self.api_key)
            raise DomainError(
                "LLM_PROVIDER_HTTP_ERROR",
                f"YandexGPT вернул HTTP {response.status_code}: {snippet}",
                status_code=502,
                retryable=response.status_code >= 500 or response.status_code == 429,
            )

        try:
            data = response.json()
            text = data["result"]["alternatives"][0]["message"]["text"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise DomainError(
                "LLM_INVALID_RESPONSE",
                f"Некорректный формат ответа YandexGPT: {exc}",
                status_code=502,
            ) from exc

        if not isinstance(text, str) or not text.strip():
            raise DomainError(
                "LLM_INVALID_RESPONSE",
                "YandexGPT вернул пустой ответ",
                status_code=502,
            )
        return text.strip()


class DeterministicOfflineProvider:
    """Детерминированный офлайн-интерпретатор: строит русскоязычные выводы строго по JSON-контексту."""

    provider_name: str = "offline"
    model_name: str = "deterministic-template-v1"
    is_external: bool = False

    def generate(
        self,
        system_prompt: str,
        user_prompt: str,
        context: dict[str, Any],
        question: str | None = None,
    ) -> str:
        """Сформировать структурированное резюме или ответ на уточняющий вопрос без сетевых вызовов."""
        _ = (system_prompt, user_prompt)
        clean_question = question.strip() if question and question.strip() else None
        if clean_question is not None:
            return self._answer_question(context, clean_question)
        return self._build_full_summary(context)

    def _reliability_banner(self, context: dict[str, Any]) -> list[str]:
        """Сформировать блок статуса надёжности и обязательное предупреждение при проблемах."""
        reliability = context.get("reliability") or {}
        rel_status = str(reliability.get("status") or "unknown")
        rel_label = _RELIABILITY_LABELS_RU.get(rel_status, rel_status)
        confidence = reliability.get("confidence_score")
        reasons = reliability.get("reasons") or []
        metrics = context.get("metrics") or {}
        nl_test = (metrics.get("nonlinear") or {}).get("test") or {}
        stability = context.get("stability") or {}

        lines: list[str] = []
        if rel_status == "insufficient_data":
            lines.append(
                "ПРЕДУПРЕЖДЕНИЕ О НЕДОСТАТОЧНОСТИ ДАННЫХ И ОГРАНИЧЕНИЯХ: "
                f"статус надёжности '{rel_label}' (индекс доверия {_format_pct(confidence)}). "
                "Обучение ML-модели и факторное разложение не выполнены во избежание ложных выводов."
            )
            for reason in reasons:
                msg = reason.get("message") if isinstance(reason, dict) else None
                if msg:
                    lines.append(f"- Причина: {msg}")
            return lines

        if rel_status == "unstable":
            lines.append(
                "ПРЕДУПРЕЖДЕНИЕ О НЕУСТОЙЧИВОСТИ И ВЫСОКОЙ НЕОПРЕДЕЛЁННОСТИ МОДЕЛИ: "
                f"статус надёжности '{rel_label}' (индекс доверия {_format_pct(confidence)}, "
                f"test R2 = {_format_num(nl_test.get('r2'))}, "
                f"устойчивость ранжирования Spearman = {_format_num(stability.get('rank_stability'))}). "
                "Приведённые оценки вкладов ненадёжны; на них нельзя полагаться без сбора дополнительных данных."
            )
            for reason in reasons:
                msg = reason.get("message") if isinstance(reason, dict) else None
                if msg:
                    lines.append(f"- Причина: {msg}")
            return lines

        lines.append(
            f"Надёжность модели: статус '{rel_label}', индекс доверия {_format_pct(confidence)}, "
            f"качество на тесте R2 = {_format_num(nl_test.get('r2'))}, "
            f"устойчивость ранжирования (bootstrap Spearman) = {_format_num(stability.get('rank_stability'))}."
        )
        if rel_status == "caution":
            for reason in reasons:
                msg = reason.get("message") if isinstance(reason, dict) else None
                if msg:
                    lines.append(f"- Замечание: {msg}")
        return lines

    def _summary_lines(self, context: dict[str, Any]) -> list[str]:
        meta = context.get("meta") or {}
        summary = context.get("summary") or {}
        target_label = meta.get("target_label") or meta.get("target_column") or "целевая метрика"
        target_unit = meta.get("target_unit")
        unit_suffix = f" ({target_unit})" if target_unit else ""

        lines = [
            (
                f"Динамика показателя '{target_label}'{unit_suffix} "
                f"с {meta.get('base_period')} по {meta.get('compare_period')} "
                f"(агрегация: {meta.get('aggregation')}, строк: база {meta.get('n_base')}, "
                f"сравнение {meta.get('n_compare')}):"
            ),
            (
                f"- Базовое значение: {_format_num(summary.get('base_value'))}; "
                f"сравниваемое значение: {_format_num(summary.get('compare_value'))}; "
                f"фактическое изменение: {_format_num(summary.get('actual_delta'), signed=True)}."
            ),
        ]
        reliability = context.get("reliability") or {}
        if reliability.get("status") != "insufficient_data":
            vol_eff = float(summary.get("volume_base_effect") or 0.0)
            vol_part = (
                f"; базовый эффект объёма: {_format_num(vol_eff, signed=True)}"
                if abs(vol_eff) > 1e-9
                else ""
            )
            lines.append(
                f"- Объяснённое изменение: {_format_num(summary.get('explained_delta'), signed=True)} "
                f"({_format_pct(summary.get('explained_share'))}){vol_part}; "
                f"необъяснённый остаток: {_format_num(summary.get('unexplained_residual'), signed=True)} "
                f"({_format_pct(summary.get('residual_share'))})."
            )
        return lines

    def _local_attribution_lines(self, context: dict[str, Any], limit: int = 5) -> list[str]:
        items = context.get("local_attribution") or []
        if not items:
            return []
        lines = ["Ключевые локальные вклады факторов:"]
        for item in items[:limit]:
            name = _display_feature(item["feature"], item.get("label"), item.get("unit"))
            contrib = _format_num(item.get("contribution"), signed=True)
            abs_share = _format_pct(item.get("abs_contribution_share"))
            ci_low = _format_num(item.get("ci_low"), signed=True)
            ci_high = _format_num(item.get("ci_high"), signed=True)
            sign_stab = _format_pct(item.get("sign_stability"))
            mean_part = ""
            if item.get("base_mean_value") is not None and item.get("compare_mean_value") is not None:
                mean_part = (
                    f"; среднее значение: {_format_num(item['base_mean_value'])} -> "
                    f"{_format_num(item['compare_mean_value'])}"
                )
            lines.append(
                f"- {name}: вклад {contrib} (доля по модулю {abs_share}), "
                f"доверительный интервал (bootstrap) [{ci_low}; {ci_high}], "
                f"устойчивость знака {sign_stab}{mean_part}."
            )
        return lines

    def _nonlinear_lines(self, context: dict[str, Any], limit: int = 4) -> list[str]:
        patterns = context.get("nonlinear_patterns") or []
        if not patterns:
            return []
        lines = ["Нелинейные эффекты признаков:"]
        for pat in patterns[:limit]:
            name = _display_feature(pat["feature"], pat.get("label"), pat.get("unit"))
            p_type = _PATTERN_LABELS_RU.get(str(pat.get("pattern_type")), str(pat.get("pattern_type")))
            nl_score = _format_num(pat.get("nonlinearity_score"))
            lin_r2 = _format_num(pat.get("linear_r2"))
            knot = pat.get("threshold_or_turning_point")
            knot_part = f", точка перелома около {_format_num(knot)}" if knot is not None else ""
            slopes_part = (
                f", наклон слева {_format_num(pat.get('left_slope'))}, "
                f"справа {_format_num(pat.get('right_slope'))}"
            )
            lines.append(
                f"- {name}: {p_type} (индекс нелинейности {nl_score}, линейный R2 = {lin_r2}"
                f"{knot_part}{slopes_part})."
            )
        return lines

    def _interaction_lines(self, context: dict[str, Any], limit: int = 4) -> list[str]:
        interactions = context.get("interactions") or []
        if not interactions:
            return []
        lines = ["Попарные взаимодействия факторов (TreeSHAP):"]
        for inter in interactions[:limit]:
            name_a = _display_feature(inter["feature_a"], inter.get("label_a"))
            name_b = _display_feature(inter["feature_b"], inter.get("label_b"))
            strength = _format_num(inter.get("mean_abs_interaction"))
            share = _format_pct(inter.get("interaction_share"))
            local_d = _format_num(inter.get("local_interaction_delta"), signed=True)
            thr = inter.get("threshold_a")
            eff_low = _format_num(inter.get("effect_at_low_a"))
            eff_high = _format_num(inter.get("effect_at_high_a"))
            if thr is not None:
                regime_part = (
                    f"при низком '{inter['feature_a']}' (<= {_format_num(thr)}) эффект '{inter['feature_b']}' "
                    f"равен {eff_low}, при высоком (> {_format_num(thr)}) изменяется до {eff_high}"
                )
            else:
                regime_part = (
                    f"эффект '{inter['feature_b']}' меняется между категориями '{inter['feature_a']}' "
                    f"от {eff_low} до {eff_high}"
                )
            lines.append(
                f"- {name_a} x {name_b}: средняя сила {strength} (доля {share}), "
                f"локальный вклад взаимодействия {local_d}; {regime_part}."
            )
        return lines

    def _baseline_lines(self, context: dict[str, Any]) -> list[str]:
        baseline = context.get("baseline_comparison")
        if not isinstance(baseline, dict):
            return []
        nl_test = (baseline.get("nonlinear") or {}).get("test") or {}
        lin_test = (baseline.get("linear_ridge") or {}).get("test") or {}
        lines = [
            "Сравнение с линейным baseline (Ridge):",
            (
                f"- Нелинейная модель (LightGBM): test R2 = {_format_num(nl_test.get('r2'))}, "
                f"test MAE = {_format_num(nl_test.get('mae'))}; "
                f"линейная модель (Ridge): test R2 = {_format_num(lin_test.get('r2'))}, "
                f"test MAE = {_format_num(lin_test.get('mae'))}."
            ),
            (
                f"- Прирост R2: {_format_num(baseline.get('r2_gain'), signed=True)}; "
                f"снижение MAE: {_format_pct(baseline.get('mae_reduction_pct'), signed=True, already_percent=True)}."
            ),
        ]
        missed = baseline.get("missed_by_linear") or []
        if missed:
            names = [str(item.get("label") or item.get("name")) for item in missed[:4]]
            lines.append(f"- Эффекты, недооценённые линейной моделью: {', '.join(names)}.")
        return lines

    def _entity_bridge_lines(self, context: dict[str, Any], limit: int = 5) -> list[str]:
        bridge = context.get("entity_bridge")
        if not isinstance(bridge, dict):
            return []
        lines = [
            "Разложение по сущностям / сделкам:",
            (
                f"- Существующие ({bridge.get('existing_count')}): "
                f"{_format_num(bridge.get('existing_entities_delta'), signed=True)}; "
                f"новые ({bridge.get('new_count')}): "
                f"{_format_num(bridge.get('new_entities_delta'), signed=True)}; "
                f"выбывшие ({bridge.get('exited_count')}): "
                f"{_format_num(bridge.get('exited_entities_delta'), signed=True)}."
            ),
        ]
        movers = bridge.get("top_movers") or []
        for mover in movers[:limit]:
            drivers = mover.get("top_drivers") or []
            driver_text = ""
            if drivers:
                d_parts = [
                    f"{d['feature']}: {_format_num(d.get('delta_shap'), signed=True)}"
                    for d in drivers[:2]
                ]
                driver_text = f" (главные факторы: {', '.join(d_parts)})"
            lines.append(
                f"- {mover['entity_id']} ({mover['status']}): "
                f"{_format_num(mover.get('base_target'))} -> {_format_num(mover.get('compare_target'))}, "
                f"дельта {_format_num(mover.get('delta_target'), signed=True)}{driver_text}."
            )
        return lines

    def _limitations_lines(self, context: dict[str, Any]) -> list[str]:
        limitations = (context.get("reliability") or {}).get("limitations") or []
        if not limitations:
            return []
        lines = ["Ограничения интерпретации:"]
        for item in limitations:
            lines.append(f"- {item}")
        return lines

    def _build_full_summary(self, context: dict[str, Any]) -> str:
        sections: list[list[str]] = [
            self._reliability_banner(context),
            self._summary_lines(context),
        ]
        reliability_status = (context.get("reliability") or {}).get("status")
        if reliability_status == "insufficient_data":
            sections.append(self._entity_bridge_lines(context, limit=3))
            sections.append(self._limitations_lines(context))
        else:
            sections.extend(
                [
                    self._local_attribution_lines(context, limit=5),
                    self._entity_bridge_lines(context, limit=3),
                    self._nonlinear_lines(context, limit=3),
                    self._interaction_lines(context, limit=3),
                    self._baseline_lines(context),
                    self._limitations_lines(context),
                ]
            )
        return "\n\n".join("\n".join(sec) for sec in sections if sec)

    def _match_feature_in_question(self, context: dict[str, Any], question: str) -> str | None:
        lowered = question.lower()
        # Проверяем сначала более длинные названия и бизнес-метки.
        seen: set[tuple[str, str]] = set()
        for item in sorted(
            context.get("local_attribution") or [],
            key=lambda x: -max(len(str(x.get("label") or "")), len(str(x.get("feature") or ""))),
        ):
            feat = str(item.get("feature") or "")
            label = str(item.get("label") or "")
            for needle in (label, feat):
                needle_low = needle.lower().strip()
                if not needle_low or (needle_low, feat) in seen:
                    continue
                seen.add((needle_low, feat))
                pattern = re.compile(
                    rf"(?<![A-Za-zА-Яа-яЁё0-9_]){re.escape(needle_low)}(?![A-Za-zА-Яа-яЁё0-9_])"
                )
                if pattern.search(lowered):
                    return feat
        return None

    def _answer_feature_drilldown(self, context: dict[str, Any], feature_name: str) -> list[str]:
        local_item = next(
            (x for x in (context.get("local_attribution") or []) if x.get("feature") == feature_name),
            None,
        )
        global_item = next(
            (x for x in (context.get("global_importance") or []) if x.get("feature") == feature_name),
            None,
        )
        pattern_item = next(
            (x for x in (context.get("nonlinear_patterns") or []) if x.get("feature") == feature_name),
            None,
        )
        related_interactions = [
            x
            for x in (context.get("interactions") or [])
            if x.get("feature_a") == feature_name or x.get("feature_b") == feature_name
        ]
        linear_list = (context.get("baseline_comparison") or {}).get("linear_local_attribution") or []
        linear_item = next((x for x in linear_list if x.get("feature") == feature_name), None)

        label = (local_item or global_item or {}).get("label")
        unit = (local_item or global_item or {}).get("unit")
        lines = [f"Детальный разбор фактора {_display_feature(feature_name, label, unit)}:"]

        if local_item is not None:
            lines.append(
                f"- Локальный вклад в изменение цели: {_format_num(local_item.get('contribution'), signed=True)} "
                f"(доля по модулю {_format_pct(local_item.get('abs_contribution_share'))}), "
                f"доверительный интервал (bootstrap) [{_format_num(local_item.get('ci_low'), signed=True)}; "
                f"{_format_num(local_item.get('ci_high'), signed=True)}], "
                f"устойчивость знака {_format_pct(local_item.get('sign_stability'))}."
            )
            if local_item.get("base_mean_value") is not None and local_item.get("compare_mean_value") is not None:
                lines.append(
                    f"- Среднее значение фактора: база {_format_num(local_item['base_mean_value'])}, "
                    f"сравнение {_format_num(local_item['compare_mean_value'])}."
                )

        if global_item is not None:
            corr_parts: list[str] = []
            if global_item.get("pearson") is not None:
                corr_parts.append(f"Pearson = {_format_num(global_item['pearson'])}")
            if global_item.get("spearman") is not None:
                corr_parts.append(f"Spearman = {_format_num(global_item['spearman'])}")
            corr_text = f"; корреляции: {', '.join(corr_parts)}" if corr_parts else ""
            lines.append(
                f"- Глобальная важность: mean |SHAP| = {_format_num(global_item.get('mean_abs_shap'))} "
                f"(доля {_format_pct(global_item.get('shap_share'))}), "
                f"permutation importance = {_format_num(global_item.get('perm_importance_mean'))}{corr_text}."
            )

        if pattern_item is not None:
            p_type = _PATTERN_LABELS_RU.get(str(pattern_item.get("pattern_type")), str(pattern_item.get("pattern_type")))
            knot = pattern_item.get("threshold_or_turning_point")
            knot_part = f", точка перелома около {_format_num(knot)}" if knot is not None else ""
            lines.append(
                f"- Характер зависимости: {p_type} (индекс нелинейности "
                f"{_format_num(pattern_item.get('nonlinearity_score'))}, "
                f"линейный R2 = {_format_num(pattern_item.get('linear_r2'))}{knot_part})."
            )

        if linear_item is not None:
            lines.append(
                f"- В линейном baseline (Ridge) вклад данного фактора оценён в "
                f"{_format_num(linear_item.get('contribution'), signed=True)}."
            )

        if related_interactions:
            for inter in related_interactions[:3]:
                lines.append(
                    f"- Взаимодействие {inter['feature_a']} x {inter['feature_b']}: "
                    f"сила {_format_num(inter.get('mean_abs_interaction'))}, "
                    f"локальный вклад {_format_num(inter.get('local_interaction_delta'), signed=True)}."
                )
        return lines

    def _answer_question(self, context: dict[str, Any], question: str) -> str:
        lowered = question.lower()
        reliability_status = (context.get("reliability") or {}).get("status")
        sections: list[list[str]] = []

        if reliability_status in {"insufficient_data", "unstable"}:
            sections.append(self._reliability_banner(context))

        if reliability_status == "insufficient_data":
            sections.append(self._summary_lines(context))
            if context.get("entity_bridge"):
                sections.append(self._entity_bridge_lines(context, limit=5))
            sections.append(self._limitations_lines(context))
            return "\n\n".join("\n".join(sec) for sec in sections if sec)

        matched_feature = self._match_feature_in_question(context, question)
        answered_specific = False

        if matched_feature is not None:
            sections.append(self._answer_feature_drilldown(context, matched_feature))
            answered_specific = True

        if any(k in lowered for k in ("взаимодейств", "синерг", "совместн", "парн", "interaction", "pair")):
            inter_lines = self._interaction_lines(context, limit=6)
            if inter_lines:
                sections.append(inter_lines)
            else:
                sections.append(["Значимых попарных взаимодействий факторов в данном запуске не выявлено."])
            answered_specific = True

        if any(k in lowered for k in ("нелинейн", "порог", "насыщен", "перелом", "крив", "u-образ", "pdp", "nonlinear", "threshold", "saturation")):
            nl_lines = self._nonlinear_lines(context, limit=6)
            if nl_lines:
                sections.append(nl_lines)
            else:
                sections.append(["Выраженных нелинейных паттернов по числовым признакам не обнаружено."])
            answered_specific = True

        if any(k in lowered for k in ("остат", "необъясн", "устойчив", "надёжн", "надежн", "довери", "bootstrap", "бутстр", "огранич", "объём", "объем", "residual", "stability", "reliability", "confidence", "volume")):
            if reliability_status not in {"insufficient_data", "unstable"}:
                sections.append(self._reliability_banner(context))
            sections.append(self._summary_lines(context))
            stability = context.get("stability") or {}
            stab_lines = [
                "Метрики устойчивости:",
                (
                    f"- Bootstrap-итераций: {stability.get('n_bootstrap')}; "
                    f"ранговая устойчивость (Spearman) = {_format_num(stability.get('rank_stability'))}; "
                    f"чувствительность к глубине деревьев (Spearman) = {_format_num(stability.get('param_rank_stability'))}."
                ),
            ]
            if stability.get("cross_period_r2") is not None:
                stab_lines.append(
                    f"- Кросс-периодное качество: cross_period_r2 = {_format_num(stability['cross_period_r2'])}."
                )
            sections.append(stab_lines)
            sections.append(self._limitations_lines(context))
            answered_specific = True

        if any(k in lowered for k in ("линейн", "baseline", "бейзлайн", "ridge", "ридж", "сравнен", "прирост", "упущен", "linear")):
            base_lines = self._baseline_lines(context)
            if base_lines:
                sections.append(base_lines)
                linear_local = (context.get("baseline_comparison") or {}).get("linear_local_attribution") or []
                if linear_local:
                    ll_lines = ["Топ локальных вкладов в линейной модели (Ridge):"]
                    for item in linear_local[:5]:
                        ll_lines.append(
                            f"- {item['feature']}: {_format_num(item.get('contribution'), signed=True)}."
                        )
                    sections.append(ll_lines)
            answered_specific = True

        if any(k in lowered for k in ("сделк", "сущност", "выбыв", "новых", "новы", "mover", "deal", "entity", "портфел", "топ")):
            bridge_lines = self._entity_bridge_lines(context, limit=8)
            if bridge_lines:
                sections.append(bridge_lines)
            else:
                sections.append(
                    ["Разложение по отдельным сущностям недоступно, так как для датасета не задан идентификатор сущности."]
                )
                sections.append(self._local_attribution_lines(context, limit=5))
            answered_specific = True

        if not answered_specific:
            return self._build_full_summary(context)

        if not any(sec and sec[0].startswith("Ограничения") for sec in sections):
            sections.append(self._limitations_lines(context))

        return "\n\n".join("\n".join(sec) for sec in sections if sec)


def resolve_llm_provider(
    settings: Settings,
    override_provider: str | None = None,
    override_model: str | None = None,
) -> LLMProvider:
    """Выбрать и проинициализировать LLM-провайдер по настройкам и опциональному переопределению.

    Args:
        settings: Текущие настройки приложения.
        override_provider: Явно запрошенный код провайдера.
        override_model: Явно запрошенное имя модели.

    Returns:
        Готовый экземпляр `LLMProvider`.

    Raises:
        DomainError: Если передан неизвестный провайдер (422) или внешний провайдер не настроен (422).
    """
    selected = (override_provider or settings.llm_provider or "auto").strip().lower()
    if selected not in _SUPPORTED_PROVIDERS:
        raise DomainError(
            "UNSUPPORTED_LLM_PROVIDER",
            f"Неподдерживаемый LLM-провайдер: '{selected}'. "
            f"Допустимые значения: {', '.join(sorted(_SUPPORTED_PROVIDERS))}.",
            status_code=422,
        )

    if selected == "offline":
        return DeterministicOfflineProvider()

    if selected == "auto":
        if settings.llm_api_key.strip():
            return OpenAICompatibleProvider(
                base_url=settings.llm_base_url,
                model=override_model or settings.llm_model,
                api_key=settings.llm_api_key.strip(),
                provider_name="openai_compatible",
                timeout_seconds=settings.llm_timeout_seconds,
            )
        if settings.deepseek_api_key.strip():
            return OpenAICompatibleProvider(
                base_url=settings.deepseek_base_url,
                model=override_model or settings.deepseek_model,
                api_key=settings.deepseek_api_key.strip(),
                provider_name="deepseek",
                timeout_seconds=settings.llm_timeout_seconds,
            )
        if settings.yandex_api_key.strip() and settings.yandex_folder_id.strip():
            return YandexGPTProvider(
                api_key=settings.yandex_api_key.strip(),
                folder_id=settings.yandex_folder_id.strip(),
                model=override_model or settings.yandex_model,
                timeout_seconds=settings.llm_timeout_seconds,
            )
        return DeterministicOfflineProvider()

    if selected == "openai_compatible":
        if not settings.llm_api_key.strip():
            raise DomainError(
                "LLM_PROVIDER_NOT_CONFIGURED",
                "Провайдер 'openai_compatible' не настроен: требуется переменная окружения LLM_API_KEY.",
                status_code=422,
            )
        return OpenAICompatibleProvider(
            base_url=settings.llm_base_url,
            model=override_model or settings.llm_model,
            api_key=settings.llm_api_key.strip(),
            provider_name="openai_compatible",
            timeout_seconds=settings.llm_timeout_seconds,
        )

    if selected == "deepseek":
        if not settings.deepseek_api_key.strip():
            raise DomainError(
                "LLM_PROVIDER_NOT_CONFIGURED",
                "Провайдер 'deepseek' не настроен: требуется переменная окружения DEEPSEEK_API_KEY.",
                status_code=422,
            )
        return OpenAICompatibleProvider(
            base_url=settings.deepseek_base_url,
            model=override_model or settings.deepseek_model,
            api_key=settings.deepseek_api_key.strip(),
            provider_name="deepseek",
            timeout_seconds=settings.llm_timeout_seconds,
        )

    if selected == "yandex":
        if not settings.yandex_api_key.strip() or not settings.yandex_folder_id.strip():
            raise DomainError(
                "LLM_PROVIDER_NOT_CONFIGURED",
                "Провайдер 'yandex' не настроен: требуются переменные окружения YANDEX_API_KEY и YANDEX_FOLDER_ID.",
                status_code=422,
            )
        return YandexGPTProvider(
            api_key=settings.yandex_api_key.strip(),
            folder_id=settings.yandex_folder_id.strip(),
            model=override_model or settings.yandex_model,
            timeout_seconds=settings.llm_timeout_seconds,
        )

    # selected == "ollama"
    if not settings.ollama_base_url.strip():
        raise DomainError(
            "LLM_PROVIDER_NOT_CONFIGURED",
            "Провайдер 'ollama' не настроен: требуется переменная окружения OLLAMA_BASE_URL.",
            status_code=422,
        )
    return OpenAICompatibleProvider(
        base_url=settings.ollama_base_url,
        model=override_model or settings.ollama_model,
        api_key="",
        provider_name="ollama",
        timeout_seconds=settings.llm_timeout_seconds,
    )


def llm_capability_status(settings: Settings) -> tuple[str, str]:
    """Вернуть кортеж `(status, reason)` для записи `llm_chat` в `/api/capabilities`."""
    try:
        active = resolve_llm_provider(settings)
    except DomainError as exc:
        return "Требует настройки", exc.message
    reason = (
        "Сменяемый LLM-слой (OpenAI-compatible, DeepSeek, YandexGPT, Ollama, детерминированный offline) "
        f"с Q&A и детерминированным факт-чекером чисел и знаков; активный провайдер: "
        f"{active.provider_name} ({active.model_name})"
    )
    return "Работает", reason


def describe_llm_capability(settings: Settings) -> str:
    """Сформировать описание активного режима LLM-интерпретации и факт-чекера для `/api/capabilities`."""
    _, reason = llm_capability_status(settings)
    return reason
