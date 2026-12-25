# Отчёт о реализации MVP модуля `analytics`

Дата обновления: 15.12.2026.

## Результат

Модуль `analytics` доведён до рабочего MVP под требования ТЗ Части 3 (универсальный метод факторного анализа изменений `Economic Capital` / `NPV` с учётом нелинейных зависимостей, взаимодействий признаков, проверок устойчивости и проверяемых LLM-объяснений) с устранением дефектов фундамента Спринта 3.

## Что выполнено по этапам

### Этап 1. Фундамент оценки, генератор, валидация и баги UI
- Реализован расчёт Экономического капитала IRRBB (`compute_economic_capital`, `POST /api/analysis/economic-capital`) по 6 базельским сценариям с явным разделением `PV`, `NPV = PV - balance`, `min_delta_npv`, `worst_scenario`, `economic_capital` и метаданными шоков.
- Унифицировано дисконтирование live и cached снимков QuantumTeam (`NPV-ANNUAL-EFFECTIVE-ACT365-v1`) и добавлена явная политика границ кривой (`flat` со счётчиками `extrapolated_left_count` / `extrapolated_right_count` и `strict`).
- Исправлен баг генератора `FLOAT` (отдельный диапазон спреда `0.5%-5.0%`), добавлены опциональные `cap`/`floor` и бизнес-сегменты, эндпоинты многопериодных версий портфеля (`POST`/`GET /api/portfolios/{id}/versions`) и строгая валидация CSV-импорта (HTTP 422 вместо 500).
- Исправлены `discount_breakdown` (поддержка UUID и `business_deal_id`), `WaterfallChart` для отрицательных и пересекающих ноль значений NPV и доступность всех 4 вкладок `IntegrationsPage`.

### Этап 2. Универсальный слой данных и Data Profiler
- Добавлены модели `AnalyticalDataset`, `FactorAnalysisRun`, `LLMExplanation` и миграция Alembic `0003_factor_analysis`.
- Реализован универсальный приём многопериодных датасетов: загрузка произвольного CSV (`POST /api/factor-datasets/upload`) и автосборка `deal x period` из успешных запусков Risq (`POST /api/factor-datasets/from-runs`) с защитой от утечки целевой переменной и path traversal.
- Реализован `profile_dataset` (`POST /api/factor-datasets/{id}/profile`): типы полей, пропуски, выбросы (IQR и модифицированный z-score через MAD), распределения, временная структура и `entity_turnover`, устойчивый SVD-VIF (`>= 1.0`), поправка Бергсмы для Cramer's V и предупреждения качества.

### Этап 3. Универсальный нелинейный факторный ML-движок
- Реализован модульный движок `backend/app/factor_analysis/` (`config.py`, `nonlinearity.py`, `engine.py`, `service.py`) и API `POST /api/factor-analysis/run`, `GET /api/factor-analysis/runs`, `GET /api/factor-analysis/runs/{id}`.
- Поддержаны числовые, булевы и категориальные признаки разного масштаба, сравнение `LightGBM` с `Ridge` baseline и корреляциями (`train`/`test` метрики), сохранение моделей, `hyperparameters.json` и предсказаний `train`/`test` в `artifacts/factor_analysis/<run_id>/`.
- Реализованы глобальная важность (SHAP + permutation), точная аддитивная локальная декомпозиция `t1 -> t2` с явным `unexplained_residual`, `entity_bridge` и `top_movers`, детекция нелинейностей (`threshold`, `saturation`, `u_shape`, `inverted_u`, `regime_shift`), парные взаимодействия TreeSHAP с условными эффектами low/high A, проверки устойчивости (bootstrap, чувствительность, `cross_period_r2`) и отказ `insufficient_data`/`unstable`.
- Подтверждено на синтетических ground-truth бенчмарках (`threshold`, `saturation`, `u_shape`, `interaction`, шум, малые выборки) и сквозном прогоне Risq.

### Этап 4. Сменный LLM-слой интерпретации и детерминированный факт-чекер
- Реализованы `llm_providers.py` (`OpenAICompatibleProvider`, `YandexGPTProvider`, `DeterministicOfflineProvider`), `fact_checker.py` и `llm_explainer.py`, а также API `POST /api/factor-analysis/runs/{id}/explain` и `GET /api/factor-analysis/runs/{id}/explanations`.
- Факт-чекер проверяет все числовые утверждения (адаптивный допуск, строгая типизация процентов/счётчиков, исключение `curve_points`), явные и словесные знаки, а также обязательное раскрытие предупреждения о ненадёжности с защитой от отрицаний; поддержаны ретрай и опциональный безопасный fallback.

### Этап 5. Интеграция в React UI
- Создан типизированный клиент и генераторы графиков `frontend/src/lib/factorAnalysis.ts` (покрыт Vitest-тестами `factorAnalysis.test.ts`).
- Созданы модульные панели `FactorDatasetPanel.tsx`, `FactorResultsPanel.tsx`, `FactorLlmPanel.tsx` и интегрированы вместе с карточкой «Экономический капитал (IRRBB)» в `AnalysisPage.tsx`.

## Заметки по совместимости с `cashflow`

Репозиторий `modules/cashflow` не изменялся. До исправления багов и расширения контракта на стороне `cashflow` (подробности в корневом `docs/CASHFLOW_AUDIT_REPORT.md`):
- в тестах `analytics` потоки `cfgen` замоканы корректными тестовыми событиями;
- при расчёте ЭК с переиспользованием базовых потоков по портфелю с `FLOAT`-сделками API и UI явно предупреждают, что стресс применён только к дисконтной кривой (пересчёт плавающих купонов требует сценарного `cfgen`).
