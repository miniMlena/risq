# Финансовая и аналитическая методика (PV / NPV / ЭК / Факторный анализ)

## 1. Знаки, PV, NPV и Экономический капитал (IRRBB)

Для сделки `j` остаток `B_j` берётся со знаком контракта: кредит `> 0`, депозит `< 0`. Все будущие события `CF_j,i` берутся из `cashflow.csv` со знаком; технические нулевые repricing-события сохраняются, но PV не меняют.

```text
PV_j = sum(CF_j,i * DF(t_i))
NPV_j = PV_j - B_j
NPV_portfolio = sum(NPV_j)
delta_NPV_s = NPV_scenario_s - NPV_base
min_delta_NPV = min_s(delta_NPV_s)
EC_irrbb = max(0, -min_delta_NPV)
```

- В API и UI явно разделены `pv` (сумма дисконтированных потоков, EVE-подход) и `npv` (`PV - balance`), а также возвращается `sign_convention`.
- Экономический капитал (`POST /api/analysis/economic-capital`) рассчитывается по 6 базельским стресс-сценариям (`parallel_up`, `parallel_down`, `steepener`, `flattener`, `short_up`, `short_down`). Если кривые сценариев отсутствуют в рыночном снимке, формируются стандартные синтетические шоки BCBS d368 с явным флагом `synthetic_basel_shocks = true` и параметрами шоков `basel_shock_parameters`. При переиспользовании базовых потоков явно выставляются `cashflows_reused = true` и `has_float_deals`.

## 2. Дисконтирование и политика границ кривой

```text
t = (payment_date - valuation_date) / 365
DF(t) = (1 + r(t))^(-t)   # MOEX / QuantumTeam live и cached (curve_type = quantum_term)
DF(t) = exp(-r(t) * t)    # явные continuous zero-rate кривые (curve_type = zero_rate)
PV_i = CF_i * DF(t_i)
```

- Живые (`quantum_live`) и кэшированные (`quantum_cached`) снимки MOEX G-кривой QuantumTeam оцениваются единообразно по годовой эффективной методике `NPV-ANNUAL-EFFECTIVE-ACT365-v1`.
- Между узлами кривой ставка интерполируется линейно.
- На границах кривой (например, 1-дневный платёж `1/365 < 0.0028` или 30-летняя високосная сделка `30.0219 > 30.0`) действует явная управляемая политика `boundary_policy`:
  - `"flat"` (по умолчанию): фиксируется крайняя ставка кривой, при этом в результат и аудит записываются точные счётчики `extrapolated_left_count` и `extrapolated_right_count` (скрытая экстраполяция исключена);
  - `"strict"`: выход за крайний узел блокирует оценку с кодом `VALUATION_COVERAGE` (HTTP 409).
- Деньги и ставки аккумулируются в `Decimal` с precision 34.

## 3. Универсальный нелинейный факторный анализ (ТЗ Части 3)

Модуль `app/factor_analysis/` реализует переносимый пайплайн, не привязанный к жёсткому списку факторов или единственной метрике:

1. **Источники данных**: произвольный многопериодный CSV (`POST /api/factor-datasets/upload`) либо автосборка таблицы `сделка x период` из успешных расчётов Risq (`POST /api/factor-datasets/from-runs`) с жёсткой защитой от утечки целевой переменной (`pv`/`npv`/`balance` никогда не попадают в признаки).
2. **Data Profiler**: автоматический вывод типов (`numeric`, `categorical`, `boolean`, `datetime`, `id_like`, `constant`), пропуски, выбросы (IQR и модифицированный z-score через MAD), квантили, временная структура и `entity_turnover`, устойчивый SVD-VIF (`>= 1.0`), поправка Бергсмы для Cramer's V и предупреждения качества данных.
3. **Нелинейная модель и локальное разложение**:
   - Препроцессинг числовых, булевых и категориальных признаков с разным масштабом, стратифицированный split `train`/`test` по периодам.
   - Основная модель `LightGBM` (с сохранением модели, `hyperparameters.json` и предсказаний `train`/`test` в `artifacts/factor_analysis/<run_id>/`) и линейный baseline (`Ridge` + корреляции Пирсона/Спирмена).
   - Глобальная важность (`mean_abs_shap` + `permutation_importance` на `test`).
   - Локальная атрибуция перехода `base_period -> compare_period` по строгому аддитивному тождеству:
     ```text
     actual_delta = sum(factor_contributions) + volume_base_effect + unexplained_residual
     ```
     где `volume_base_effect = 0` в режиме `mean` или при равном числе наблюдений в периодах, а `unexplained_residual` явно показывает необъяснённую часть изменения.
4. **Нелинейности и взаимодействия**:
   - Автоклассификация 1D PDP/SHAP-профилей: `linear`, `threshold`, `saturation`, `u_shape`, `inverted_u`, `regime_shift`, `nonlinear_complex` с оценкой точек перегиба и наклонов (в масштабно-инвариантных стандартизованных координатах).
   - Парные взаимодействия через TreeSHAP `shap_interaction_values` (`2 * off_diag`) с локальным вкладом в переход периодов и условным сравнением эффекта фактора B при низких и высоких значениях фактора A.
5. **Устойчивость и честный отказ**:
   - Стратифицированный bootstrap (`ci_low`, `ci_high`, `sign_stability`, `rank_stability`), проверка чувствительности к глубине дерева и кросс-периодная проверка `cross_period_r2` при `>= 3` периодах.
   - Вердикт `reliability.status` (`reliable` / `caution` / `unstable` / `insufficient_data`): при нехватке данных обучение не запускается и фиктивные вклады не выдаются.
6. **LLM-интерпретация и детерминированный факт-чекер**:
   - LLM получает только компактный структурированный JSON и не выполняет расчётов; провайдер сменный (`OpenAICompatible`, `DeepSeek`, `Ollama`, `YandexGPT`, `DeterministicOffline`).
   - Факт-чекер проверяет все числа (с адаптивным допуском и раздельной типизацией процентов/счётчиков), явные и словесные знаки, а также обязательное раскрытие предупреждения о ненадёжности с защитой от отрицаний; при провале внешнего LLM выполняется повторный запрос и опциональный безопасный fallback.

## 4. Зависимости от модуля `cashflow`

Модуль `cashflow` (`nosnitches-cashflow`) в рамках данной итерации не изменялся. В модульных и интеграционных тестах `analytics` потоки `cfgen` моделируются фикстурами до исправления выявленных в `cashflow` дефектов (знак при отрицательной амортизации `ANN`, пересмотр `FIXED` по `repricing_dttm_rate_schedule_fixed`, потеря хвоста субсидии, дневной лаг `-<N>D`, прогон 60-сделочного эталона; подробный отчёт передан команде `cashflow` в `docs/CASHFLOW_AUDIT_REPORT.md` корневого репозитория).
