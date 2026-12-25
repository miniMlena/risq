from __future__ import annotations

import math
import re
from typing import Any


_EXCLUDED_FACT_KEYS = frozenset({"curve_points", "artifacts", "dropped_features", "column_metadata"})

_PERCENT_SCALABLE_KEY_PARTS = (
    "share",
    "rate",
    "r2",
    "score",
    "stability",
    "pearson",
    "spearman",
)

_ALREADY_PERCENT_KEYS = frozenset({"mae_reduction_pct"})

_PERCENT_UNIT_FEATURE_FIELDS = frozenset(
    {
        "base_mean_value",
        "compare_mean_value",
        "threshold_or_turning_point",
        "threshold_a",
    }
)

_PERCENT_UNIT_TARGET_FIELDS = frozenset(
    {
        "base_value",
        "compare_value",
        "actual_delta",
        "explained_delta",
        "volume_base_effect",
        "unexplained_residual",
        "base_target",
        "compare_target",
        "delta_target",
        "existing_entities_delta",
        "new_entities_delta",
        "exited_entities_delta",
    }
)

_UNSTABLE_WARNING_PHRASES = (
    "неустойчив",
    "ненадёжн",
    "ненадежн",
    "нестабильн",
    "высокой неопределённост",
    "высокая неопределённост",
    "высокой неопределенност",
    "высокая неопределенност",
    "ограничения модели",
    "ограничения интерпретации",
    "серьёзные ограничения",
    "серьезные ограничения",
    "нельзя полагаться",
    "не рекомендуется использовать",
    "результат анализа неустойчив",
    "модель неустойчива",
    "оценки вкладов ненадёжны",
    "оценки вкладов ненадежны",
    "низкое качество модели",
    "низкая надёжность",
    "низкая надежность",
    "низкая устойчивость",
    "unstable",
    "unreliable",
    "high uncertainty",
    "low confidence",
    "not reliable",
    "cannot be relied",
    "model limitations",
)

_INSUFFICIENT_DATA_WARNING_PHRASES = (
    "недостаточно данных",
    "недостаточности данных",
    "недостаточность данных",
    "данных недостаточно",
    "мало данных",
    "нехватка данных",
    "недостаточно наблюдений",
    "отказ от обучения",
    "обучение ml-модели и факторное разложение не выполнены",
    "обучение модели не выполнено",
    "вклады факторов не вычислялись",
    "невозможно обучить",
    "insufficient data",
    "not enough data",
    "insufficient observations",
    "refusal to train",
    "model was not trained",
)

_PREFIX_NEGATION_RE = re.compile(
    r"(?<![a-zа-яё])(?:нет|не|отсутствует|отсутствуют|отсутствие|без|"
    r"никаких|никакой|никакого|no|not|without|zero|never)(?![a-zа-яё])"
)
_SUFFIX_NEGATION_RE = re.compile(
    r"(?<![a-zа-яё])(?:нет|отсутствует|отсутствуют|не обнаружено|не выявлено|"
    r"не наблюдается|absent|none)(?![a-zа-яё])"
)

_VERBAL_GROWTH_RE = re.compile(
    r"(?<![a-zа-яё])(?:вырос[а-я]*|рост[а-я]*|увелич[а-я]*|прирост[а-я]*|"
    r"положительн[а-я]*|повысил[а-я]*|повышен[а-я]*|поднял[а-я]*|прибав[а-я]*|"
    r"increased|increase|grew|growth|positive|raised|rose)(?![a-zа-яё])"
)
_VERBAL_DECLINE_RE = re.compile(
    r"(?<![a-zа-яё])(?:снизил[а-я]*|снижен[а-я]*|уменьш[а-я]*|паден[а-я]*|"
    r"упал[а-я]*|сократ[а-я]*|отрицательн[а-я]*|понизил[а-я]*|просадк[а-я]*|"
    r"decreased|decrease|dropped|declined|negative|reduced|fell)(?![a-zа-яё])"
)

_NON_CONTRIBUTION_CONTEXT_CUES = (
    "наклон",
    "slope",
    "left_slope",
    "right_slope",
    "корреляц",
    "pearson",
    "spearman",
    "взаимодейств",
    "interaction",
    "baseline",
    "бейзлайн",
    "ridge",
    "ридж",
    "средн",
    "mean",
    "порог",
    "точка перегиба",
    "точка перелома",
    "threshold",
    "turning_point",
    "pdp",
    "нелинейн",
    "интервал",
    "доверительн",
    "ci_low",
    "ci_high",
    "устойчивост",
    "permutation",
    "mean_abs_shap",
    "shap_share",
)

_SUMMARY_METRIC_ALIASES: dict[str, tuple[str, ...]] = {
    "actual_delta": (
        "actual_delta",
        "фактическое изменение",
        "фактическая дельта",
        "общее изменение",
        "итоговое изменение",
        "изменение цели",
        "изменение метрики",
    ),
    "explained_delta": (
        "explained_delta",
        "объяснённое изменение",
        "объясненное изменение",
        "объяснённый вклад",
        "объясненный вклад",
    ),
    "volume_base_effect": (
        "volume_base_effect",
        "эффект объёма",
        "эффект объема",
        "базовый эффект объёма",
        "базовый эффект объема",
    ),
    "unexplained_residual": (
        "unexplained_residual",
        "необъяснённый остаток",
        "необъясненный остаток",
        "остаток модели",
    ),
}

_R2_GAIN_ALIASES = (
    "r2_gain",
    "прирост r2",
    "прирост r^2",
    "прирост r²",
    "выигрыш r2",
)

_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_PERIOD_LABEL_RE = re.compile(r"\b\d{4}-[QqMm]\d{1,2}\b")
_RU_DATE_RE = re.compile(r"\b\d{2}\.\d{2}\.\d{4}\b")
_LIST_PREFIX_RE = re.compile(r"(?m)^[ \t]*(?:#{1,6}[ \t]+)?\d{1,2}[.)][ \t]+")
_R2_TOKEN_RE = re.compile(r"(?<![A-Za-zА-Яа-яЁё])R(?:\^2|2|²)(?![A-Za-z0-9_])")
_TENOR_TOKEN_RE = re.compile(r"(?<![A-Za-zА-Яа-яЁё0-9_])\d+[YyMmDdWw](?![A-Za-zА-Яа-яЁё0-9_])")
_STRICT_SHORT_CODE_RE = re.compile(
    r"(?<![A-Za-zА-Яа-яЁё0-9_])(?:[A-Za-z]\d{1,2}|[Qq]\d|[Vv]\d+(?:\.\d+)?)(?![A-Za-zА-Яа-яЁё0-9_])"
)
_STRICT_UNDERSCORE_CODE_RE = re.compile(
    r"(?<![A-Za-zА-Яа-яЁё0-9_])[A-Za-z][A-Za-z0-9_]*_\d+[A-Za-z0-9_]*(?![A-Za-zА-Яа-яЁё0-9_])"
)
_STRICT_ZERO_PADDED_CODE_RE = re.compile(
    r"(?<![A-Za-zА-Яа-яЁё0-9_])[A-Z]{1,4}-0\d{2,}(?![A-Za-zА-Яа-яЁё0-9_])"
)

_NUMBER_TOKEN_RE = re.compile(
    r"(?<!\d)(?P<sign>[+\-\u2212])?"
    r"(?P<body>"
    r"[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?(?!\d)"
    r"|\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d+)?(?!\d)"
    r"|\d+(?:[.,]\d+)?"
    r")"
    r"(?P<exp>[eE][+\-]?\d+)?"
    r"(?P<pct>[ \u00a0\u202f]?%)?"
)
_DIAGNOSTIC_NUMBER_RE = re.compile(r"(?<!\d)[+\-\u2212]?\d+(?:[.,]\d+)?(?P<pct>%)?")


def _merge_column_metadata(
    factor_result: dict[str, Any],
    column_metadata: dict[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    """Объединить метаданные колонок из результата анализа и внешнего словаря датасета."""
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


def _percent_unit_columns(col_meta: dict[str, dict[str, Any]]) -> set[str]:
    """Определить колонки, у которых единица измерения в column_metadata содержит `%`."""
    cols: set[str] = set()
    for col, entry in col_meta.items():
        unit = entry.get("unit")
        if isinstance(unit, str) and "%" in unit:
            cols.add(col)
    return cols


def _should_add_percent_form(key_name: str, value: float) -> bool:
    """Определить, может ли числовое поле также приводиться в процентах (value * 100)."""
    lowered = key_name.lower()
    if lowered in _ALREADY_PERCENT_KEYS or lowered.endswith("_pct"):
        return False
    if not any(part in lowered for part in _PERCENT_SCALABLE_KEY_PARTS):
        return False
    return abs(value) <= 10.0


def _is_count_field(path: str, key_name: str) -> bool:
    """Определить, является ли поле целочисленным счётчиком (строк, сущностей, bootstrap)."""
    lowered = key_name.lower()
    return (
        path.startswith("meta.n_")
        or lowered.endswith("_count")
        or lowered in {"count", "n_bootstrap"}
    )


def _extract_diagnostic_numbers(text: str) -> list[tuple[float, bool, bool]]:
    """Извлечь числа из официальных диагностических сообщений движка (reasons/limitations)."""
    cleaned = _ISO_DATE_RE.sub(" ", text)
    cleaned = _PERIOD_LABEL_RE.sub(" ", cleaned)
    cleaned = _RU_DATE_RE.sub(" ", cleaned)
    cleaned = _R2_TOKEN_RE.sub(" ", cleaned)
    cleaned = _STRICT_UNDERSCORE_CODE_RE.sub(" ", cleaned)
    cleaned = _STRICT_SHORT_CODE_RE.sub(" ", cleaned)
    values: list[tuple[float, bool, bool]] = []
    for match in _DIAGNOSTIC_NUMBER_RE.finditer(cleaned):
        raw_full = match.group(0)
        is_pct = bool(match.group("pct"))
        raw_num = raw_full[:-1] if is_pct else raw_full
        has_decimal = "." in raw_num or "," in raw_num
        try:
            num = float(raw_num.replace("\u2212", "-").replace(",", "."))
        except ValueError:
            continue
        if math.isfinite(num):
            values.append((num, is_pct, not has_decimal and num.is_integer()))
    return values


def extract_allowed_facts(
    factor_result: dict[str, Any],
    *,
    column_metadata: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Рекурсивно извлечь все допустимые числовые факты из результата факторного анализа.

    Args:
        factor_result: JSON-результат `run_factor_analysis`.
        column_metadata: Необязательные метаданные колонок (например, из `AnalyticalDataset`).

    Returns:
        Список словарей с ключами `source_path`, `value`, `is_percent_scaled`,
        `is_percent_eligible`, `is_count` и `is_context_only`.
    """
    merged_meta = _merge_column_metadata(factor_result, column_metadata)
    pct_unit_cols = _percent_unit_columns(merged_meta)
    target_column = str((factor_result.get("meta") or {}).get("target_column") or "")
    target_is_pct_unit = target_column in pct_unit_cols

    facts: list[dict[str, Any]] = []

    def _walk(node: Any, path: str, key_name: str, active_feature: str | None) -> None:
        if isinstance(node, dict):
            current_feat = active_feature
            if isinstance(node.get("feature"), str):
                current_feat = node["feature"]
            elif isinstance(node.get("feature_a"), str):
                current_feat = node["feature_a"]
            for k, v in node.items():
                if str(k) in _EXCLUDED_FACT_KEYS:
                    continue
                child_path = f"{path}.{k}" if path else str(k)
                _walk(v, child_path, str(k), current_feat)
            return
        if isinstance(node, list):
            for idx, item in enumerate(node):
                child_path = f"{path}[{idx}]"
                _walk(item, child_path, key_name, active_feature)
            return
        if isinstance(node, bool) or node is None:
            return
        if isinstance(node, (int, float)):
            val = float(node)
            if not math.isfinite(val):
                return
            lowered_key = key_name.lower()
            is_count = _is_count_field(path, key_name)
            is_already_pct = lowered_key in _ALREADY_PERCENT_KEYS or lowered_key.endswith("_pct")
            is_unit_pct = (
                (active_feature is not None and active_feature in pct_unit_cols and lowered_key in _PERCENT_UNIT_FEATURE_FIELDS)
                or (target_is_pct_unit and lowered_key in _PERCENT_UNIT_TARGET_FIELDS)
            )
            facts.append(
                {
                    "source_path": path,
                    "value": val,
                    "is_percent_scaled": False,
                    "is_percent_eligible": (is_already_pct or is_unit_pct) and not is_count,
                    "is_count": is_count,
                    "is_context_only": False,
                }
            )
            if not is_count and _should_add_percent_form(key_name, val):
                facts.append(
                    {
                        "source_path": path,
                        "value": val * 100.0,
                        "is_percent_scaled": True,
                        "is_percent_eligible": True,
                        "is_count": False,
                        "is_context_only": False,
                    }
                )
            return
        if isinstance(node, str):
            if (
                (path.startswith("reliability.reasons[") and path.endswith(".message"))
                or path.startswith("reliability.limitations[")
            ):
                for num, is_pct, is_int_count in _extract_diagnostic_numbers(node):
                    facts.append(
                        {
                            "source_path": path,
                            "value": num,
                            "is_percent_scaled": False,
                            "is_percent_eligible": is_pct,
                            "is_count": is_int_count and not is_pct,
                            "is_context_only": True,
                        }
                    )

    _walk(factor_result, "", "", None)
    return facts


def _collect_identifier_literals(
    factor_result: dict[str, Any],
    merged_meta: dict[str, dict[str, Any]],
) -> tuple[list[str], list[str], list[str]]:
    """Собрать строковые идентификаторы, чисто числовые периоды и чисто числовые entity_id."""
    alnum_literals: set[str] = set()
    numeric_periods: set[str] = set()
    numeric_entities: set[str] = set()

    meta = factor_result.get("meta") or {}
    for key in ("base_period", "compare_period"):
        val = meta.get(key)
        if isinstance(val, str) and val.strip():
            clean = val.strip()
            if clean.isdigit():
                numeric_periods.add(clean)
            elif any(ch.isdigit() for ch in clean):
                alnum_literals.add(clean)
    for period in meta.get("periods") or []:
        if isinstance(period, str) and period.strip():
            clean = period.strip()
            if clean.isdigit():
                numeric_periods.add(clean)
            elif any(ch.isdigit() for ch in clean):
                alnum_literals.add(clean)

    for key in ("target_column", "period_column"):
        val = meta.get(key)
        if isinstance(val, str) and any(ch.isdigit() for ch in val) and not val.isdigit():
            alnum_literals.add(val)

    for feat in meta.get("usable_features") or []:
        if isinstance(feat, str) and any(ch.isdigit() for ch in feat) and not feat.isdigit():
            alnum_literals.add(feat)

    for col, entry in merged_meta.items():
        for cand in (col, entry.get("label")):
            if isinstance(cand, str) and any(ch.isdigit() for ch in cand) and not cand.isdigit():
                alnum_literals.add(cand)

    for item in factor_result.get("local_attribution") or []:
        if isinstance(item, dict):
            for k in ("feature", "label"):
                v = item.get(k)
                if isinstance(v, str) and any(ch.isdigit() for ch in v) and not v.isdigit():
                    alnum_literals.add(v)

    bridge = factor_result.get("entity_bridge") or {}
    for mover in bridge.get("top_movers") or []:
        if isinstance(mover, dict):
            eid = mover.get("entity_id")
            if isinstance(eid, str) and eid.strip():
                clean = eid.strip()
                if clean.isdigit():
                    numeric_entities.add(clean)
                elif any(ch.isdigit() for ch in clean):
                    alnum_literals.add(clean)

    return (
        sorted(alnum_literals, key=len, reverse=True),
        sorted(numeric_periods, key=len, reverse=True),
        sorted(numeric_entities, key=len, reverse=True),
    )


def _mask_non_claim_tokens(
    text: str,
    factor_result: dict[str, Any],
    merged_meta: dict[str, dict[str, Any]],
) -> str:
    """Заменить даты, префиксы списков/заголовков и допустимые идентификаторы пробелами той же длины."""
    chars = list(text)

    def _blank_span(start: int, end: int) -> None:
        for idx in range(start, end):
            if chars[idx] != "\n":
                chars[idx] = " "

    for pattern in (
        _ISO_DATE_RE,
        _PERIOD_LABEL_RE,
        _RU_DATE_RE,
        _LIST_PREFIX_RE,
        _R2_TOKEN_RE,
        _TENOR_TOKEN_RE,
    ):
        for match in pattern.finditer("".join(chars)):
            _blank_span(match.start(), match.end())

    alnum_literals, numeric_periods, numeric_entities = _collect_identifier_literals(
        factor_result,
        merged_meta,
    )

    for literal in alnum_literals:
        escaped = re.escape(literal)
        lit_re = re.compile(rf"(?<![A-Za-zА-Яа-яЁё0-9_]){escaped}(?![A-Za-zА-Яа-яЁё0-9_])")
        for match in lit_re.finditer("".join(chars)):
            _blank_span(match.start(), match.end())

    # Маскируем чисто числовые метки периодов только в явном контексте периода.
    for period in numeric_periods:
        esc = re.escape(period)
        period_patterns = (
            re.compile(
                rf"(?<![A-Za-zА-Яа-яЁё])(?:период[а-я]*|с|по|за|от|до|из|в|между|"
                rf"base_period|compare_period|period|from|to)\s+['\"«]?(?P<val>{esc})['\"»]?(?!\d)",
                re.IGNORECASE,
            ),
            re.compile(rf"['\"«](?P<val>{esc})['\"»]"),
            re.compile(rf"(?<!\d)(?P<val>{esc})(?=\s*(?:->|→)\s*\d)"),
            re.compile(rf"(?:->|→)\s*(?P<val>{esc})(?!\d)"),
        )
        for pat in period_patterns:
            for match in pat.finditer("".join(chars)):
                _blank_span(match.start("val"), match.end("val"))

    # Маскируем чисто числовые entity_id только в явном контексте сущности/сделки.
    for eid in numeric_entities:
        esc = re.escape(eid)
        entity_patterns = (
            re.compile(
                rf"(?m)^[ \t]*[-*•][ \t]+['\"«]?(?P<val>{esc})['\"»]?"
                rf"(?=[ \t]*\((?:existing|new|exited|существующ|нов|выбыв))",
                re.IGNORECASE,
            ),
            re.compile(
                rf"(?<![A-Za-zА-Яа-яЁё])(?:сделк[а-я]*|сущност[а-я]*|объект[а-я]*|договор[а-я]*|"
                rf"клиент[а-я]*|позици[а-я]*|инструмент[а-я]*|entity_id|entity|deal_id|deal|mover|id|№|#)"
                rf"\s*[:=#]?\s*['\"«]?(?P<val>{esc})['\"»]?(?!\d)",
                re.IGNORECASE,
            ),
            re.compile(rf"['\"«](?P<val>{esc})['\"»]"),
        )
        for pat in entity_patterns:
            for match in pat.finditer("".join(chars)):
                _blank_span(match.start("val"), match.end("val"))

    for pattern in (_STRICT_ZERO_PADDED_CODE_RE, _STRICT_UNDERSCORE_CODE_RE, _STRICT_SHORT_CODE_RE):
        for match in pattern.finditer("".join(chars)):
            _blank_span(match.start(), match.end())

    return "".join(chars)


def _parse_number_body(body: str) -> tuple[float, bool]:
    """Преобразовать строковое тело числа (RU/EN форматы) в float и флаг наличия дробной части."""
    compact = re.sub(r"[ \u00a0\u202f]", "", body)
    if "," in compact and "." in compact:
        # Английский формат с разделителем тысяч ',' и десятичной точкой '.' (1,250.50).
        return float(compact.replace(",", "")), True
    if compact.count(",") >= 2:
        # Английский формат с несколькими запятыми тысяч (1,000,000).
        return float(compact.replace(",", "")), False
    if "," in compact:
        if re.fullmatch(r"[1-9]\d{1,2},\d{3}", compact) or re.fullmatch(r"[1-9],000", compact):
            # Английский разделитель тысяч (10,000 / 250,000 / 1,000).
            return float(compact.replace(",", "")), False
        return float(compact.replace(",", ".")), True
    return float(compact), ("." in compact)


def _extract_numeric_tokens(
    text: str,
    factor_result: dict[str, Any],
    merged_meta: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Извлечь числовые токены из текста с учётом знака, разделителей тысяч и процентов."""
    masked = _mask_non_claim_tokens(text, factor_result, merged_meta)
    tokens: list[dict[str, Any]] = []

    for match in _NUMBER_TOKEN_RE.finditer(masked):
        sign_char = match.group("sign") or ""
        body = match.group("body")
        exp = match.group("exp") or ""
        pct = match.group("pct") or ""

        start = match.start()
        end = match.end()

        # Если знак '-' стоит сразу после буквы/цифры (например, дефис NPV-999), не считаем его минусом.
        if sign_char and start > 0 and masked[start - 1].isalnum():
            sign_char = ""
            start = match.start("body")

        normalized_sign = "-" if sign_char in {"-", "\u2212"} else ("+" if sign_char == "+" else "")
        try:
            base_val, has_decimal_sep = _parse_number_body(body)
            if exp:
                parsed = float(f"{normalized_sign}{base_val}{exp}")
                has_decimal_sep = True
            else:
                parsed = -base_val if normalized_sign == "-" else base_val
        except ValueError:
            continue
        if not math.isfinite(parsed):
            continue

        tokens.append(
            {
                "text_token": text[start:end].strip(),
                "parsed_value": parsed,
                "has_explicit_sign": bool(normalized_sign),
                "has_decimal_sep": has_decimal_sep,
                "is_percent": bool(pct),
                "start": start,
                "end": end,
            }
        )
    return tokens


def _effective_abs_tol(expected: float, abs_tol: float, *, is_percent: bool) -> float:
    """Рассчитать адаптивный абсолютный допуск с защитой малых величин и нуля."""
    abs_exp = abs(expected)
    if is_percent:
        if abs_exp <= 1e-12:
            return min(abs_tol, 0.005)
        return abs_tol
    if abs_exp <= 1e-12:
        return 1e-6
    if abs_exp < 2.0:
        return min(abs_tol, 0.005)
    return abs_tol


def _within_tolerance(
    actual: float,
    expected: float,
    rel_tol: float,
    abs_tol: float,
    *,
    is_percent: bool = False,
) -> bool:
    eff_abs = _effective_abs_tol(expected, abs_tol, is_percent=is_percent)
    return abs(actual - expected) <= max(eff_abs, rel_tol * abs(expected))


def _match_fact(
    token: dict[str, Any],
    allowed_facts: list[dict[str, Any]],
    *,
    rel_tol: float,
    abs_tol: float,
    preferred_prefixes: tuple[str, ...] = (),
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Найти наилучшее совпадение для числового токена и (опционально) совпадение с обратным знаком."""
    parsed = float(token["parsed_value"])
    is_percent = bool(token["is_percent"])
    has_sign = bool(token["has_explicit_sign"])
    has_decimal_sep = bool(token["has_decimal_sep"])
    is_strict_integer = (not has_decimal_sep) and parsed.is_integer()

    best_exact: tuple[tuple[int, float], dict[str, Any]] | None = None
    best_opposite: tuple[tuple[int, float], dict[str, Any]] | None = None

    for fact in allowed_facts:
        f_val = float(fact["value"])
        f_pct_scaled = bool(fact["is_percent_scaled"])
        f_pct_eligible = bool(fact["is_percent_eligible"])
        f_count = bool(fact["is_count"])
        f_ctx = bool(fact["is_context_only"])
        f_path = str(fact["source_path"])

        if is_percent and not f_pct_eligible:
            continue
        if not is_percent and f_pct_scaled:
            continue
        if f_count and (has_sign or not is_strict_integer):
            continue
        if f_ctx and has_sign:
            continue
        if f_ctx and not is_percent and f_val.is_integer() and not is_strict_integer:
            continue

        priority = 0
        if preferred_prefixes and not any(f_path.startswith(pref) for pref in preferred_prefixes):
            priority += 2
        if (has_sign or has_decimal_sep) and f_path.startswith("meta."):
            priority += 3
        if is_percent and not f_pct_scaled:
            priority += 1
        if f_ctx:
            priority += 4

        if _within_tolerance(parsed, f_val, rel_tol, abs_tol, is_percent=is_percent):
            diff = abs(parsed - f_val)
            candidate = ((priority, diff), fact)
            if best_exact is None or candidate[0] < best_exact[0]:
                best_exact = candidate
            continue

        # Без явного знака в прозе часто пишут модуль отрицательной величины ("снизился на 15.0").
        if (
            not has_sign
            and not f_count
            and f_val < 0.0
            and _within_tolerance(parsed, abs(f_val), rel_tol, abs_tol, is_percent=is_percent)
        ):
            diff = abs(parsed - abs(f_val))
            candidate = ((priority + 1, diff), fact)
            if best_exact is None or candidate[0] < best_exact[0]:
                best_exact = candidate
            continue

        # При явном знаке фиксируем точное совпадение по модулю с противоположным знаком.
        sign_tol = _effective_abs_tol(f_val, abs_tol, is_percent=is_percent)
        if has_sign and not f_count and not f_ctx and abs(f_val) > sign_tol and (parsed * f_val < 0.0):
            if _within_tolerance(abs(parsed), abs(f_val), rel_tol, abs_tol, is_percent=is_percent):
                diff = abs(abs(parsed) - abs(f_val))
                candidate = ((priority, diff), fact)
                if best_opposite is None or candidate[0] < best_opposite[0]:
                    best_opposite = candidate

    return (
        best_exact[1] if best_exact is not None else None,
        best_opposite[1] if best_opposite is not None else None,
    )


def _build_signed_metric_specs(
    factor_result: dict[str, Any],
    merged_meta: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Собрать список именованных метрик и факторов со знаковыми значениями для проверки знака."""
    specs: list[dict[str, Any]] = []
    summary = factor_result.get("summary") or {}
    for key, aliases in _SUMMARY_METRIC_ALIASES.items():
        val = summary.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val)):
            specs.append(
                {
                    "name": key,
                    "kind": "summary",
                    "aliases": list(aliases),
                    "source_path": f"summary.{key}",
                    "expected_value": float(val),
                    "ci_values": [],
                    "share_pct": None,
                }
            )

    baseline = factor_result.get("baseline_comparison") or {}
    r2_gain = baseline.get("r2_gain") if isinstance(baseline, dict) else None
    if isinstance(r2_gain, (int, float)) and not isinstance(r2_gain, bool) and math.isfinite(float(r2_gain)):
        specs.append(
            {
                "name": "r2_gain",
                "kind": "baseline",
                "aliases": list(_R2_GAIN_ALIASES),
                "source_path": "baseline_comparison.r2_gain",
                "expected_value": float(r2_gain),
                "ci_values": [],
                "share_pct": float(r2_gain) * 100.0,
            }
        )

    for idx, item in enumerate(factor_result.get("local_attribution") or []):
        if not isinstance(item, dict):
            continue
        contrib = item.get("contribution")
        if not isinstance(contrib, (int, float)) or isinstance(contrib, bool) or not math.isfinite(float(contrib)):
            continue
        feat = str(item.get("feature") or "")
        label = str(item.get("label") or "")
        meta_entry = merged_meta.get(feat)
        meta_label = str(meta_entry.get("label") or "") if isinstance(meta_entry, dict) else ""
        aliases = [a for a in dict.fromkeys([feat, label, meta_label]) if a]
        ci_vals: list[float] = []
        for ci_key in ("ci_low", "ci_high"):
            ci_v = item.get(ci_key)
            if isinstance(ci_v, (int, float)) and not isinstance(ci_v, bool) and math.isfinite(float(ci_v)):
                ci_vals.append(float(ci_v))
        share = item.get("contribution_share")
        share_pct = (
            float(share) * 100.0
            if isinstance(share, (int, float)) and not isinstance(share, bool) and math.isfinite(float(share))
            else None
        )
        specs.append(
            {
                "name": feat or label,
                "kind": "factor",
                "aliases": aliases,
                "source_path": f"local_attribution[{idx}].contribution",
                "expected_value": float(contrib),
                "ci_values": ci_vals,
                "share_pct": share_pct,
            }
        )
    return specs


def _is_inside_ci_brackets(text: str, start: int, end: int) -> bool:
    """Проверить, находится ли числовой токен внутри скобок доверительного интервала `[a; b]`."""
    left_bracket = text.rfind("[", max(0, start - 40), start)
    if left_bracket == -1:
        return False
    between = text[left_bracket:start]
    if "]" in between or "\n" in between:
        return False
    right_bracket = text.find("]", end, min(len(text), end + 40))
    return right_bracket != -1 and "\n" not in text[end:right_bracket]


def _extract_clause_prefix(text: str, token_start: int) -> str:
    """Выделить фрагмент текущего предложения слева от числового токена."""
    window_start = max(0, token_start - 180)
    prefix = text[window_start:token_start]
    cut_positions = [prefix.rfind("\n"), prefix.rfind(";")]
    for match in re.finditer(r"[.!?][ \t]+", prefix):
        cut_positions.append(match.end())
    last_cut = max(cut_positions)
    if last_cut >= 0:
        prefix = prefix[last_cut:]
    return prefix


def _find_nearest_named_spec(
    clause_prefix: str,
    specs: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, int]:
    """Найти ближайшее упоминание именованной метрики или фактора перед числом и позицию его конца."""
    lowered = clause_prefix.lower()
    best_pos = -1
    best_spec: dict[str, Any] | None = None
    for spec in specs:
        for alias in spec["aliases"]:
            alias_low = alias.lower().strip()
            if not alias_low:
                continue
            pattern = re.compile(
                rf"(?<![A-Za-zА-Яа-яЁё0-9_]){re.escape(alias_low)}(?![A-Za-zА-Яа-яЁё0-9_])"
            )
            for match in pattern.finditer(lowered):
                if match.end() > best_pos:
                    best_pos = match.end()
                    best_spec = spec
    return best_spec, best_pos


def _has_non_contribution_context(clause_prefix: str, alias_end_pos: int) -> bool:
    """Проверить, описывает ли фраза наклон, корреляцию, порог, взаимодействие или baseline вместо локального вклада."""
    lowered_full = clause_prefix.lower()
    lowered_after = lowered_full[max(0, alias_end_pos):]
    if any(cue in lowered_after for cue in _NON_CONTRIBUTION_CONTEXT_CUES):
        return True
    # Также учитываем префикс строки вида "В линейном baseline (Ridge) вклад фактора x1..."
    for global_cue in ("baseline", "бейзлайн", "ridge", "ридж", "взаимодейств", "interaction"):
        if global_cue in lowered_full:
            return True
    return False


def _detect_verbal_direction(clause_prefix: str, alias_end_pos: int) -> int | None:
    """Определить словесное направление изменения (+1 рост / -1 снижение) рядом с числом."""
    # Предпочитаем глагол между названием метрики и числом; если его нет, смотрим всю фразу слева.
    segments = [clause_prefix[max(0, alias_end_pos):], clause_prefix]
    for seg in segments:
        low = seg.lower()
        best_pos = -1
        best_dir: int | None = None
        for match in _VERBAL_GROWTH_RE.finditer(low):
            if match.end() > best_pos:
                best_pos = match.end()
                best_dir = 1
        for match in _VERBAL_DECLINE_RE.finditer(low):
            if match.end() > best_pos:
                best_pos = match.end()
                best_dir = -1
        if best_dir is not None:
            # Проверяем отсутствие прямого отрицания ("не снизил" / "не вырос") перед глаголом.
            before = low[max(0, best_pos - 25):best_pos]
            if re.search(r"(?<![a-zа-яё])(?:не|not)\s+\S+$", before):
                return None
            return best_dir
    return None


def _is_phrase_negated(lowered_text: str, start: int, end: int) -> bool:
    """Проверить, отрицается ли фраза предупреждения в рамках того же фрагмента предложения."""
    prefix_raw = lowered_text[max(0, start - 45):start]
    cut_positions = [prefix_raw.rfind(sep) for sep in ("\n", ".", ";", ":", ",")]
    last_cut = max(cut_positions)
    prefix = prefix_raw[last_cut + 1:] if last_cut >= 0 else prefix_raw
    if _PREFIX_NEGATION_RE.search(prefix):
        return True

    suffix_raw = lowered_text[end:min(len(lowered_text), end + 30)]
    stop_positions = [pos for sep in ("\n", ".", ";", ",") if (pos := suffix_raw.find(sep)) >= 0]
    suffix = suffix_raw[:min(stop_positions)] if stop_positions else suffix_raw
    if _SUFFIX_NEGATION_RE.search(suffix):
        return True
    return False


def _has_reliability_warning(text: str, reliability_status: str) -> bool:
    """Проверить наличие явного (не отрицаемого) предупреждения для `unstable` или `insufficient_data`."""
    lowered = text.lower()
    phrases = (
        _INSUFFICIENT_DATA_WARNING_PHRASES
        if reliability_status == "insufficient_data"
        else _UNSTABLE_WARNING_PHRASES
    )
    for phrase in phrases:
        search_from = 0
        while True:
            idx = lowered.find(phrase, search_from)
            if idx == -1:
                break
            if not _is_phrase_negated(lowered, idx, idx + len(phrase)):
                return True
            search_from = idx + len(phrase)
    return False


def verify_explanation_facts(
    text: str,
    factor_result: dict[str, Any],
    *,
    column_metadata: dict[str, Any] | None = None,
    rel_tol: float = 0.015,
    abs_tol: float = 0.05,
) -> dict[str, Any]:
    """Проверить текстовое объяснение на соответствие числовым фактам из результата анализа.

    Args:
        text: Текст объяснения на русском или английском языке.
        factor_result: Исходный JSON-результат `run_factor_analysis`.
        column_metadata: Необязательные метаданные колонок из `AnalyticalDataset`.
        rel_tol: Относительный допуск совпадения чисел (по умолчанию 1.5%).
        abs_tol: Абсолютный допуск совпадения чисел (по умолчанию 0.05 для крупных величин и процентов).

    Returns:
        JSON-совместимый отчёт с полями `status`, `checked_numbers_count`, `verified_count`,
        `verified_claims`, `unverified_claims`, `sign_mismatches`, `reliability_warning_present`, `issues`.
    """
    merged_meta = _merge_column_metadata(factor_result, column_metadata)
    allowed_facts = extract_allowed_facts(factor_result, column_metadata=merged_meta)
    tokens = _extract_numeric_tokens(text, factor_result, merged_meta)
    signed_specs = _build_signed_metric_specs(factor_result, merged_meta)

    verified_claims: list[dict[str, Any]] = []
    unverified_claims: list[dict[str, Any]] = []
    sign_mismatches: list[dict[str, Any]] = []
    issues: list[str] = []

    for token in tokens:
        raw_tok = str(token["text_token"])
        parsed = float(token["parsed_value"])
        has_sign = bool(token["has_explicit_sign"])
        is_pct = bool(token["is_percent"])
        start = int(token["start"])
        end = int(token["end"])

        clause_prefix = _extract_clause_prefix(text, start)
        nearest, alias_end_pos = _find_nearest_named_spec(clause_prefix, signed_specs)
        inside_ci = _is_inside_ci_brackets(text, start, end)
        non_contrib_ctx = (
            nearest is not None
            and nearest["kind"] == "factor"
            and _has_non_contribution_context(clause_prefix, alias_end_pos)
        )

        # Шаг 1. Проверяем знаковое соответствие (явный знак или словесное направление) рядом с метрикой/фактором.
        paired_sign_mismatch: dict[str, Any] | None = None
        if nearest is not None and not inside_ci and not non_contrib_ctx:
            expected_val = (
                nearest["share_pct"]
                if (is_pct and nearest["share_pct"] is not None)
                else nearest["expected_value"]
            )
            sign_tol = _effective_abs_tol(expected_val, abs_tol, is_percent=is_pct)
            matches_ci_same_sign = any(
                _within_tolerance(parsed, ci_v, rel_tol, abs_tol, is_percent=is_pct)
                for ci_v in nearest["ci_values"]
            )
            magnitude_matches = _within_tolerance(
                abs(parsed),
                abs(expected_val),
                rel_tol,
                abs_tol,
                is_percent=is_pct,
            )

            if has_sign:
                if (
                    not matches_ci_same_sign
                    and abs(expected_val) > sign_tol
                    and (parsed * expected_val < 0.0)
                    and magnitude_matches
                ):
                    paired_sign_mismatch = {
                        "text_token": raw_tok,
                        "parsed_value": parsed,
                        "source_path": nearest["source_path"],
                        "expected_value": expected_val,
                        "metric_or_feature": nearest["name"],
                        "reason": (
                            f"Неверный знак для '{nearest['name']}': в тексте указано {raw_tok}, "
                            f"тогда как фактическое значение равно {expected_val:+.4g}."
                        ),
                    }
            else:
                verbal_dir = _detect_verbal_direction(clause_prefix, alias_end_pos)
                if (
                    verbal_dir is not None
                    and abs(expected_val) > sign_tol
                    and (verbal_dir * expected_val < 0.0)
                    and magnitude_matches
                ):
                    dir_label = "рост/увеличение" if verbal_dir > 0 else "снижение/уменьшение"
                    paired_sign_mismatch = {
                        "text_token": raw_tok,
                        "parsed_value": parsed,
                        "source_path": nearest["source_path"],
                        "expected_value": expected_val,
                        "metric_or_feature": nearest["name"],
                        "reason": (
                            f"Словесное направление ({dir_label}) для '{nearest['name']}' "
                            f"противоречит фактическому знаку ({expected_val:+.4g})."
                        ),
                    }

        if paired_sign_mismatch is not None:
            sign_mismatches.append(paired_sign_mismatch)
            issues.append(paired_sign_mismatch["reason"])
            continue

        preferred_prefixes: tuple[str, ...] = ()
        if nearest is not None and not non_contrib_ctx:
            nearest_path = str(nearest["source_path"])
            prefix_root = nearest_path.rsplit(".", 1)[0]
            preferred_prefixes = (nearest_path, prefix_root)

        # Шаг 2. Ищем совпадение среди всех допустимых числовых фактов.
        matched_fact, opposite_fact = _match_fact(
            token,
            allowed_facts,
            rel_tol=rel_tol,
            abs_tol=abs_tol,
            preferred_prefixes=preferred_prefixes,
        )
        if matched_fact is not None:
            verified_claims.append(
                {
                    "text_token": raw_tok,
                    "parsed_value": parsed,
                    "matched_source_path": matched_fact["source_path"],
                    "expected_value": float(matched_fact["value"]),
                }
            )
        elif opposite_fact is not None:
            mismatch_item = {
                "text_token": raw_tok,
                "parsed_value": parsed,
                "source_path": opposite_fact["source_path"],
                "expected_value": float(opposite_fact["value"]),
                "metric_or_feature": opposite_fact["source_path"],
                "reason": (
                    f"Обнаружен противоположный знак для значения {raw_tok}: "
                    f"по источнику '{opposite_fact['source_path']}' ожидается {float(opposite_fact['value']):+.4g}."
                ),
            }
            sign_mismatches.append(mismatch_item)
            issues.append(mismatch_item["reason"])
        else:
            unverified_item = {
                "text_token": raw_tok,
                "parsed_value": parsed,
                "reason": f"Число '{raw_tok}' не найдено в результатах факторного анализа.",
            }
            unverified_claims.append(unverified_item)
            issues.append(unverified_item["reason"])

    reliability = factor_result.get("reliability") or {}
    rel_status = str(reliability.get("status") or "")
    requires_warning = rel_status in {"insufficient_data", "unstable"}
    reliability_warning_present = _has_reliability_warning(text, rel_status) if requires_warning else True
    if requires_warning and not reliability_warning_present:
        issues.append(
            f"Отсутствует обязательное предупреждение о надёжности/ограничениях "
            f"(текущий статус модели: '{rel_status}')."
        )

    passed = (
        len(unverified_claims) == 0
        and len(sign_mismatches) == 0
        and reliability_warning_present
    )

    return {
        "status": "passed" if passed else "failed",
        "checked_numbers_count": len(tokens),
        "verified_count": len(verified_claims),
        "verified_claims": verified_claims,
        "unverified_claims": unverified_claims,
        "sign_mismatches": sign_mismatches,
        "reliability_warning_present": reliability_warning_present,
        "issues": issues,
    }
