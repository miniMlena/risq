# Реестр функций

Статусы формируются также динамически через `GET /api/capabilities`; таблица фиксирует состояние реализации MVP под ТЗ Части 3 (с оглядкой на ТЗ Части 1).

| Функция | Статус | Доказательство / ограничение |
|---|---|---|
| Шесть разделов и обновлённые аналитические вкладки | Работает | `AnalysisPage` включает вкладки «Сценарии и ЭК», «Профилировщик», «Факторный анализ» и «LLM-интерпретация»; `IntegrationsPage` поддерживает все 4 вкладки |
| Simple/advanced генератор, общее состояние | Работает | `test_generator_*`: отдельный реалистичный спред `FLOAT` (`0.5%-5.0%`), опциональные `cap`/`floor` и бизнес-сегменты (`include_caps_floors`, `include_segments`) |
| Многопериодные версии портфеля | Работает | `POST /api/portfolios/{id}/versions` (`roll_forward` и `generate`), `GET /api/portfolios/{id}/versions` |
| Кредиты/депозиты/mixed, seed, exact weights | Работает | largest-remainder и hash tests |
| CSV import/export и усиленный валидатор | Работает | Строгая проверка дат, числовых полей, `cap >= floor`, пустых/дублирующихся заголовков; ошибки возвращают HTTP 422 |
| Реестр, поиск, фильтры, пагинация, карточка | Работает | `discount_breakdown` поддерживает и UUID `Deal.id`, и `business_deal_id` |
| Реальный `cfgen` | Работает при наличии бинарника | В модульных тестах `analytics` потоки `cfgen` замоканы до исправления багов в `nosnitches-cashflow` (см. `docs/CASHFLOW_AUDIT_REPORT.md` в корне Risq) |
| QuantumTeam live и cached снимки | Работает | Унифицированное годовое дисконтирование `NPV-ANNUAL-EFFECTIVE-ACT365-v1` для live и cached MOEX G-кривых |
| PV / NPV Decimal и границы кривой | Работает | Явные `PV` и `NPV = PV - balance`; политика границ `flat` (по умолчанию, со счётчиками `extrapolated_left_count` / `extrapolated_right_count`) и `strict` |
| Экономический капитал (IRRBB) | Работает | `POST /api/analysis/economic-capital`: 6 базельских сценариев, `min_delta_npv`, `worst_scenario`, `economic_capital = max(0, -min_delta_npv)`, метаданные шоков и `has_float_deals` |
| Сценарный waterfall и историческое сравнение | Работает | Исправлено отображение отрицательных и пересекающих ноль значений NPV в ECharts (`buildWaterfallChartOption`) |
| Универсальные многопериодные датасеты | Работает | `POST /api/factor-datasets/upload` (произвольный CSV) и `POST /api/factor-datasets/from-runs` (сборка `deal x period` из расчётов Risq со строгим anti-leakage) |
| Автоматический Data Profiler | Работает | `POST /api/factor-datasets/{id}/profile`: типы полей, пропуски, выбросы (IQR и модифицированный z-score через MAD), квантили, временная структура, `entity_turnover`, SVD-VIF, Cramer's V (Бергсма) и предупреждения качества |
| Нелинейный факторный анализ (ML + TreeSHAP) | Работает | `POST /api/factor-analysis/run`: LightGBM + TreeSHAP, глобальная важность (SHAP + permutation), локальное разложение `t1 -> t2` с точным `unexplained_residual`, детекция нелинейностей (`threshold`, `saturation`, `u_shape`, `inverted_u`, `regime_shift`), парные взаимодействия (условный эффект low/high A), bootstrap-устойчивость, статус отказа `insufficient_data`/`unstable`, сравнение с Ridge baseline, сохранение моделей и предсказаний `train`/`test` |
| LLM-объяснение, Q&A и факт-чекер | Работает | `POST /api/factor-analysis/runs/{id}/explain`: сменные провайдеры (OpenAI-compatible / DeepSeek / Ollama / Yandex GPT + детерминированный `offline`-провайдер), Q&A drill-down и детерминированный факт-чекер чисел, знаков и предупреждений о ненадёжности с ретраем при галлюцинации |
| Contract-rate scenario (ручной сдвиг) | Ожидает сценарного `cfgen` | API возвращает `FACTOR_REQUIRES_CFGEN`, фиктивный `ΔNPV` не создаётся |
