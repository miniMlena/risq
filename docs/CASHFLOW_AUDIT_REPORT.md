# Аудит модуля `cashflow` (`nosnitches-cashflow`)

- **Репозиторий:** `https://github.com/delusssion/nosnitches-cashflow`
- **Первоначально проверенный коммит:** `23bbcb18969c74f45579c2dea962bc70bb56af96` (2026-12-16)
- **Актуальный проверенный коммит:** `4689f297a7c10fa0faa6c59337371d07f8798c26` (обновление статуса: 2026-12-20)
- **Основания проверки:** ТЗ Части 1 (CF-калькулятор IRRBB), межкомандный контракт `docs/CONTRACT.md`, методика `docs/METHODOLOGY.md`, официальный эталонный архив на 60 сделок / 3 069 событий (2026-12-14), эталон `annuity-payment-schedule.xlsx` и интеграционный аудит Risq (`docs/AUDIT_2026-12-15.md`).

> **Примечание о разделении ответственности между командами:**
> В исходном ТЗ Части 1 упоминаются `CurveEngine` (кривые ставок) и `ValuationEngine` (дисконтирование, PV, dNPV). В рамках интеграции Risq они осознанно вынесены в модули `curves` (`QuantumTeam`) и `analytics` (`npv-analytics`), что зафиксировано в `docs/CONTRACT.md:12`. Эти части **не** отнесены к ошибкам команды `cashflow`. Ниже перечислены только реальные баги в коде `nosnitches-cashflow`, расхождения с контрактом и эталонами, а также незакрытые требования ТЗ Части 1 в зоне ответственности движка.

---

## Обновление статуса после коммита `4689f297a7c10fa0faa6c59337371d07f8798c26` (2026-12-20)

- **Закрытые пункты (10 из 17):** `CF-01`, `CF-02`, `CF-03`, `CF-04`, `CF-05`, `CF-07` (парсинг; поле не используется в движке), `CF-08`, `CF-09`, `CF-10`, `CF-11`.
- **Замечание по `CF-04` (`engine/crates/cfcore/src/dates.rs:91`):** реализация `parse_lag` использует `s.split_at(s.len().checked_sub(1)?)`, что может вызвать panic на не-ASCII входной строке (например, если вместо латинских `D`/`M` попадёт многобайтовый символ). На валидных ASCII-лагах (`-<N>D`, `-<N>M`) работает корректно.
- **Открытые пункты (7 из 17):** `CF-06`, `CF-12`, `CF-13`, `CF-14`, `CF-15`, `CF-16`, `CF-17`.

---

## Сводка найденных проблем

| ID | Приоритет | Статус (`4689f29`) | Категория | Проблема | Где в коде (`nosnitches-cashflow`) |
|---|---|---|---|---|---|
| CF-01 | P0 | Закрыт | Баг расчёта | Ошибка знака при отрицательной амортизации (`ANN`) превращает дефицит в погашение тела | `engine/crates/cfcore/src/engine/mod.rs:603-610`, `analytics/reference/cf_reference.py:583` |
| CF-02 | P0 | Закрыт | Баг расчёта | Не работает пересмотр `FIXED` по `repricing_dttm_rate_schedule_fixed` без дублирования в `repricing_dttm_schedule` | `engine/crates/cfcore/src/engine/mod.rs:178-187,371-376` |
| CF-03 | P0 | Закрыт | Баг расчёта | При полном досрочном погашении молча теряется хвост начисленной субсидии | `engine/crates/cfcore/src/engine/mod.rs:493-539`, `engine/crates/cfcore/src/engine/subsidy.rs:216-246`, `analytics/reference/cf_reference.py:518-524` |
| CF-04 | P0 | Закрыт (с оговоркой) | Баг расчёта | Дневной лаг индикатора (`-<N>D`) не парсится в Rust и молча сбрасывается в `0` (в новой `parse_lag` на `dates.rs:91` остаётся риск panic на не-ASCII в `s.split_at(s.len().checked_sub(1)?)`) | `engine/crates/cfcore/src/dates.rs:91`, `engine/crates/cfcore/src/engine/mod.rs:204` |
| CF-05 | P0 | Закрыт | Баг расчёта | `DayConvention::Act365` возвращает отрицательную долю года при `d2 < d1` | `engine/crates/cfcore/src/daycount.rs:17-22` |
| CF-06 | P0 | Открыт | Верификация | Не выполнен регрессионный прогон `cfgen` по официальному 60-сделочному архиву (3 069 событий) | Интеграция с `reference/official_reference.py` и `reference/compare_cashflows.py` |
| CF-07 | P1 | Закрыт (парсинг; поле не используется в движке) | Баг парсинга | `repricing_dttm_rate_schedule` типизировано как `Vec<NaiveDate>` вместо пар `(дата, ставка)` и не используется | `engine/crates/cfcore/src/model.rs:110`, `engine/crates/cfcore/src/io.rs:302-306` |
| CF-08 | P1 | Закрыт | Баг CLI | `cfgen run` молча игнорирует ошибки валидации JSON в `--new-business` | `engine/crates/cfgen/src/main.rs:1461` |
| CF-09 | P1 | Закрыт | Баг CLI | `cfgen convert` склеивает CSV через `row.join(",")` без экранирования запятых | `engine/crates/cfgen/src/main.rs:1118-1125` |
| CF-10 | P1 | Закрыт | Баг CLI / RAM | Все ошибки/предупреждения `errors.csv` накапливаются в RAM до конца прогона | `engine/crates/cfgen/src/main.rs:1494,1507` |
| CF-11 | P1 | Закрыт | Баг CLI | `cfgen scenario` сравнивает с `base` только имя `"stress"` и хардкодит финальный остаток `"0.00 ₽"` | `engine/crates/cfgen/src/main.rs:353-358,652` |
| CF-12 | P1 | Открыт | Контракт / Эталон | 48-полевой контракт не покрывает 6 критичных полей 63-колоночного архива (10 из 60 сделок); `sub_repricing_rule_first_event_flg` не используется | `engine/crates/cfcore/src/io.rs:50-99`, `engine/crates/cfcore/src/model.rs:129`, `engine/crates/cfcore/src/engine/subsidy.rs` |
| CF-13 | P1 | Открыт | Методология | Расхождение формулы аннуитета (H7 против Excel `annuity-payment-schedule.xlsx`), неполный `Config` и 30 открытых вопросов `Q1-Q30` | `engine/crates/cfcore/src/engine/mod.rs:301-312`, `engine/crates/cfcore/src/model.rs:284-296`, `docs/QUESTIONS.md` |
| CF-14 | P1 | Открыт | Методология | `cfgen moex-curves` (H14) подменяет прогноз `CBKEY1M` форвардами G-кривой MOEX без подтверждения | `engine/crates/cfcore/src/moex.rs` |
| CF-15 | P2 | Открыт | ТЗ / I/O и API | Нет JSON-входа сделок и ставок; `Deal`/`Event`/`DealError`/`Config` не реализуют `serde::Serialize`/`Deserialize` | `engine/crates/cfcore/src/model.rs`, `engine/crates/cfcore/src/io.rs` |
| CF-16 | P2 | Открыт | ТЗ / Расширяемость | Только рублёвые кредиты и депозиты, 2 конвенции, нет облигаций/деривативов, нет трейта `Instrument` | `engine/crates/cfcore/src/validate.rs:13`, `engine/crates/cfcore/src/engine/{ann,rgm,simple,mod}.rs` |
| CF-17 | P2 | Открыт | Тесты / Бенчмарки / UI | Неиспользуемый `proptest`, нет многопоточного бенчмарка портфеля, пробелы в golden и дублирование расчёта в `web/` | `engine/crates/cfcore/Cargo.toml:19`, `benches/engine.rs`, `testdata/golden/`, `web/src/stress/newBusiness.ts` |

---

## 1. Подтверждённые баги в расчётном ядре (`cfcore` и Python-эталон)

### CF-01 [P0]: Ошибка знака при отрицательной амортизации (`ANN`)
- **Где:**
  - `engine/crates/cfcore/src/engine/mod.rs:599-610`
  - `analytics/reference/cf_reference.py:576-583`
- **Текущий код (Rust):**
  ```rust
  Discriminator::Ann => ann_payment - interest_paid,
  ...
  // не гасим больше остатка и не «выдаём» тело обратно
  let amount =
      f64::max(0.0, f64::min(raw.abs(), balance.abs())) * (1.0_f64.copysign(balance));
  ```
- **Суть ошибки:**
  Комментарий верно описывает намерение («не выдаём тело обратно»), но `raw.abs()` берётся **до** проверки знака `raw`.
  Пусть кредит (`balance = +1 000 000`), аннуитетный платёж `ann_payment = +20 000`, а начисленные проценты за период составили `interest_paid = +25 000` (возможная ситуация при резком стресс-росте плавающей ставки до пересчёта аннуитета, длинном первом периоде или большом `accrued_interest`).
  Тогда `raw = -5 000`. Вместо обнуления погашения тела (`amount = 0.0`) выражение `raw.abs()` даёт `+5 000`, и движок **списывает +5 000 из тела долга** при том, что платёж не покрыл даже проценты.
  Та же ошибка скопирована в Python-эталон (`max(0.0, min(abs(amount), abs(balance)))`).
  Дополнительное расхождение: в Python строка 584 (`if is_last or amount != 0:`) не создаёт нулевой `principal_payment`, а Rust (строки 628-645) эмитит событие `PrincipalPayment` с `amount = 0.0`.
- **Как исправить:**
  Проверять совпадение знака `raw` со знаком `balance`:
  ```rust
  let sign = 1.0_f64.copysign(balance);
  let raw_directed = raw * sign; // > 0 только если raw направлен на гашение balance
  let amount = raw_directed.clamp(0.0, balance.abs()) * sign;
  ```
  Исправить аналогично в `cf_reference.py`, согласовать пропуск нулевого `PrincipalPayment` при `!is_last` и добавить юнит-тест на стресс-сценарий с `interest_paid > ann_payment`.

---

### CF-02 [P0]: Не работает пересмотр ставки `FIXED` по `repricing_dttm_rate_schedule_fixed`
- **Где:** `engine/crates/cfcore/src/engine/mod.rs:178-187, 371-376` (сравнить с `analytics/reference/cf_reference.py:402-403`).
- **Суть ошибки:**
  Функция `client_repricing_all()` собирает даты пересмотра только из `deal.repricing_dttm_schedule` и `deal.repricing_rule`. Даты из `deal.repricing_dttm_rate_schedule_fixed` в список не попадают, а для `FIXED`-сделок `repricing_rule` не отфильтровывается.
  Последствия:
  1. Если у `FIXED`-сделки задан график фиксированных ставок в `repricing_dttm_rate_schedule_fixed` без дублирования тех же дат в `repricing_dttm_schedule`, Rust **не пересмотрит ставку** (в отличие от Python-эталона). Даже юнит-тест `mod.rs:951-952` обходит этот баг, искусственно заполняя оба поля.
  2. Если у `FIXED`-сделки во входном CSV присутствует заполненный `repricing_rule`, Rust сгенерирует лишние события `repricing`.
- **Как исправить:**
  Привести `client_repricing_all` в соответствие с `cf_reference.py:402-403` и `docs/DECISIONS.md:32`:
  - для `RateType::Fixed` брать даты из `repricing_dttm_rate_schedule_fixed` (и при необходимости `repricing_dttm_schedule`), не подмешивая `repricing_rule`;
  - для `RateType::Float` брать `repricing_dttm_schedule` и `repricing_rule`;
  - добавить тест, где у `FIXED`-сделки заполнено только `repricing_dttm_rate_schedule_fixed`, а `repricing_dttm_schedule` пуст.

---

### CF-03 [P0]: Потеря хвоста субсидии при полном досрочном погашении
- **Где:**
  - `engine/crates/cfcore/src/engine/mod.rs:493-539`
  - `engine/crates/cfcore/src/engine/subsidy.rs:216-246`
  - `analytics/reference/cf_reference.py:518-524`
- **Суть ошибки:**
  1. При полном досрочном погашении в `prepay_step!` (`engine/mod.rs:495-539`) эмитится `PaymentType::Prepayment` с `principal_after = 0.0`, затем цикл завершается по `break`. Событие `PaymentType::ClosePayment` при этом не создаётся (при том что `docs/CONTRACT.md:149` требует `close_payment` на закрытии).
  2. В `subsidy.rs:223-246` доначисление хвоста субсидии при закрытии тела в дату без плановой субсидии ищет исключительно `PaymentType::ClosePayment`:
     ```rust
     if let Some(close_ev) = client
         .iter()
         .rev()
         .find(|e| e.payment_type == PaymentType::ClosePayment)
     ```
     Если кредит с субсидией полностью закрывается досрочным погашением в не-субсидийную дату, `close_ev` не находится, и накопленный `accrued` по субсидии **молча теряется**.
- **Как исправить:**
  - В `subsidy.rs` искать последнее событие, обнулившее остаток (`e.principal_after == 0.0 && e.principal_before != 0.0`), а не только `ClosePayment`.
  - Явно зафиксировать в `CONTRACT.md`, должно ли полное досрочное погашение иметь тип `prepayment` или сопровождаться `close_payment`, и синхронизировать Rust и Python-эталон.
  - Добавить тест на полное досрочное погашение субсидируемой сделки между датами выплаты субсидии.

---

### CF-04 [P0]: Дневной лаг индикатора (`-<N>D`) не поддерживается в Rust
- **Где:**
  - `engine/crates/cfcore/src/dates.rs:73-78`
  - `engine/crates/cfcore/src/engine/mod.rs:204`
- **Суть ошибки:**
  В `docs/METHODOLOGY.md:60` и `analytics/reference/cf_reference.py:155-160` лаг индикатора поддерживает и месяцы (`-<N>M`), и дни (`-<N>D`). В Rust существует только `parse_lag_months`, которая отсекает суффикс `'M'`. Значение вроде `-5D` или `-10D` молча даёт `None -> 0`, и фиксинг берётся без сдвига.
- **Как исправить:**
  Заменить `parse_lag_months` на общий тип `IndicatorLag { Months(i32), Days(i32) }`, поддержать сдвиг в днях в `RateSeries::fixing` (`rates.rs`) и добавить тест на дневной лаг.

---

### CF-05 [P0]: `Act365` возвращает отрицательную долю года на инвертированном интервале
- **Где:** `engine/crates/cfcore/src/daycount.rs:17-22`.
- **Суть ошибки:**
  `act_act_isda` защищена проверкой `if d2 <= d1 { return 0.0; }`, а ветка `DayConvention::Act365` вычисляет `f64::from(days_between(d1, d2) as i32) / 365.0` без защиты и вернёт отрицательное число при `d2 < d1` (причём тест в `daycount.rs:103` проверяет инверсию только для `ActActIsda`).
- **Как исправить:**
  Добавить `if d2 <= d1 { return 0.0; }` в начало `year_fraction` (или в ветку `Act365`) и расширить тест в `daycount.rs` на обе конвенции.

---

### CF-07 [P1]: Поле `repricing_dttm_rate_schedule` неверно типизировано и не используется
- **Где:** `engine/crates/cfcore/src/model.rs:110`, `engine/crates/cfcore/src/io.rs:302-306`.
- **Суть ошибки:**
  Согласно `docs/METHODOLOGY.md:42`, это поле хранит пары `(дата, ставка)` (график ставок пересмотра). В Rust оно объявлено как `Vec<NaiveDate>` и парсится через `dates::parse_date_list(g(28))?`. На реальных данных вида `2023-01-15,0.12` парсер упадёт с ошибкой чтения строки, при этом само поле вообще не читается расчётным движком.
- **Как исправить:**
  Изменить тип на `Vec<(NaiveDate, f64)>`, парсить через `dates::parse_pairs` и явно определить/реализовать его семантику в `engine/mod.rs` (или документировать отличия от `repricing_dttm_rate_schedule_fixed`).

---

## 2. Баги и дефекты в CLI (`cfgen`)

Все пункты ниже относятся к `engine/crates/cfgen/src/main.rs`:

1. **CF-08 [P1] Проглатывание ошибок `--new-business` (строка 1461):**
   `if let Ok(nb_deals) = cfcore::stress::expand_new_business(rep, &specs)` тихо игнорирует ошибку валидации/разбора стресс-спецификации. Пользователь получает код возврата `0` и расчёт без новых сделок вместо диагностики ошибки. Нужно валидировать и разворачивать `new_business` до запуска потоков либо пробрасывать `Result` из потока чтения.
2. **CF-09 [P1] Некорректная генерация CSV в `cfgen convert` (строки 1118-1125):**
   Строка результата собирается через `row.join(",")` без CSV-экранирования. Если внутри полей (`principal_payment`, `prepayment_schedule`, `repricing_dttm_rate_schedule_fixed`) есть запятые, итоговый CSV получается битым и сдвигает колонки. Нужно использовать `csv::Writer`.
3. **CF-10 [P1] Накопление всех ошибок/предупреждений в RAM (строки 1494, 1507):**
   Все `DealError` копятся в `let mut errors = Vec::new()` и пишутся в `errors.csv` только после завершения всего прогона. На портфеле 1.5 млн сделок с массовыми предупреждениями (например, `DUPLICATE_PRINCIPAL_IN_MONTH` без `--clamp-monthly`, ~390 тыс. записей) это создаёт неконтролируемый рост памяти. Нужно писать `errors.csv` потоково в `write_thread` по мере прихода чанков.
4. **CF-11 [P1] Ограничения и хардкод в `cfgen scenario` (строки 353-358, 652):**
   - Строки 353-358 подставляют `base` как базу для сравнения только если имя сценария буквально равно `"stress"`. Для сценариев QuantumTeam (`parallel_up`, `parallel_down`, `steepener`, `flattener`, `short_up`, `short_down`) сравнение с `base` не срабатывает.
   - Строка 652 выводит захардкоженную строку `0.00 ₽ [OK: долг полностью закрыт]` без фактической проверки `principal_after` последнего события.

---

## 3. Расхождения с официальным 60-сделочным эталоном (2026-12-14) и контрактом

По итогам аудита официального архива от экспертов (60 сделок, 63 входных колонки, 3 069 выходных событий, см. `docs/AUDIT_2026-12-15.md` и `reference/official_reference.py` в репозитории `risq`):

1. **CF-06 [P0] Отсутствует фактический регрессионный прогон `cfgen` по всем 60 сделкам:**
   На текущий момент сверка скомпилированного `cfgen` против 2 712 сопоставимых событий официального эталона не проведена и не заведена в CI/регрессионные тесты.
   - При прогоне нужно отдельно проверить 50 поддерживаемых сделок (`--exclude-unsupported`) и 10 сделок с расширенными полями, используя подтверждённую экспертами историю `CBKEY1M` за 2022 год (в архиве 36 `FLOAT`-сделок, а `testdata/rates/key_rate.csv` не гарантированно идентичен экспертному источнику).
2. **CF-12 [P1] Недостающие поля 63-колоночного контракта (влияют на 10 из 60 сделок):**
   В `cfcore::Deal` и `DEAL_COLUMNS` (`io.rs:50-99`) отсутствуют 6 критичных полей, заполненных в официальном архиве:
   - `capitalization_flg` (капитализация процентов),
   - `current_period_interest_rate`,
   - `current_period_base_indicator_rate`,
   - `coeff_index` (для клиентской ноги, сейчас есть только `sub_coeff_index`),
   - `behavior_model_params`,
   - `repricing_rule_first_event_flg`.
   Кроме того, поле `sub_repricing_rule_first_event_flg` уже парсится в `model.rs:129`, но в `engine/subsidy.rs` нигде не используется.
   Также официальный архив использует разделитель `;` и даты `DD.MM.YYYY`, тогда как `cfcore` принимает только `,` и `YYYY-MM-DD` (сейчас требуется внешний конвертер `reference/official_reference.py`).

---

## 4. Методологические расхождения и неподтверждённые гипотезы

1. **CF-13 [P1] Методика расчёта аннуитета (H7 vs `annuity-payment-schedule.xlsx`):**
   `cfcore` (`engine/mod.rs:301-312`) рассчитывает аннуитетный платёж по номинальной ставке периода `i = annual_rate * months / 12` (совпадает с `experts_calc.xlsx`).
   Однако в эталонной книге `annuity-payment-schedule.xlsx` (см. `reference/annuity.py` и `docs/REFERENCE_AUDIT.md` в `risq`) фиксированный платёж вычисляется по фактическим датам платежей: `payment = principal / sum(discount_i)`, где `discount_i = discount_{i-1} / (1 + r * d_i / 365)`.
   Эти две формулы дают разные суммы платежей. Необходимо проверить, какая методика заложена в новом 60-сделочном архиве, и при необходимости вынести выбор метода аннуитета в `cfcore::Config`.
2. **CF-13 [P1] Неполная конфигурируемость гипотез и открытые вопросы:**
   В `docs/CONTRACT.md:162` заявлено, что спорные гипотезы вынесены в конфиг, но в `cfcore::Config` (`model.rs:284-296`) реально управляются только H3, H6, H9, H11, H13. Гипотезы H1, H2, H4, H5, H7, H8, H12 (`pub const H12_PREPAYMENT_AFTER_SCHEDULED`), Q13, Q14 зашиты в коде. Большинство вопросов в `docs/QUESTIONS.md` (`Q1-Q30`) остаются без подтверждения экспертов.
3. **CF-14 [P1] Экспериментальный прокси прогноза КС в `cfgen moex-curves` (H14):**
   Команда `cfgen moex-curves` (`engine/crates/cfcore/src/moex.rs`) конвертирует бескупонную G-кривую MOEX в месячные форварды и использует их как прогноз ключевой ставки `CBKEY1M`. Дисконтная кривая ОФЗ не эквивалентна прогнозу ключевой ставки ЦБ; этот режим должен быть явно промаркирован как экспериментальный прокси и не использоваться как утверждённый финансовый прогноз без валидации.

---

## 5. Пробелы относительно требований ТЗ Части 1

1. **CF-15 [P2] Форматы ввода/вывода и Rust API:**
   - По ТЗ требуется понятный ввод/вывод в форматах JSON и CSV и чистый API Rust-библиотеки.
   - Сейчас CSV поддерживается на вход и выход, NDJSON только на выход, а JSON на вход есть лишь для `--new-business`. В `cfcore::model` структуры `Deal`, `Event`, `DealError`, `Config` не имеют `#[derive(Serialize, Deserialize)]`, хотя крейт `serde` уже подключён в `cfcore/Cargo.toml`.
2. **CF-16 [P2] Типы инструментов, валюты, конвенции и расширяемость:**
   - ТЗ требует поддержку базовых типов инструментов с возможностью простого расширения (кредиты/депозиты, облигации, деривативы).
   - Сейчас поддерживаются только кредиты и депозиты в `RUB` (`validate.rs:13` жёстко отклоняет любую другую валюту). Нет облигаций (купонные/амортизируемые/флоатеры) и деривативов (хотя бы базовый IRS).
   - Поддерживаются только 2 конвенции (`ACT/365`, `ACT/ACT ISDA`); отсутствуют `30/360`, `ACT/360`, `ACT/365F` и календарь рабочих дней (перенос с выходных/праздников, H8).
   - Архитектура не полиморфна: файлы `engine/{ann,rgm,simple}.rs` содержат по 12-16 строк обёрток над единым монолитным циклом `run_timeline` (`engine/mod.rs:347-665`). Для добавления новых классов инструментов стоит выделить трейт `Instrument`.
3. **CF-17 [P2] Тестирование, бенчмарки и дублирование логики в `web/`:**
   - `proptest` указан в `[dev-dependencies]` (`engine/crates/cfcore/Cargo.toml:19`), но property-based тесты не написаны (инварианты: сумма погашений тела == остаток, `principal_after == 0` на закрытии, монотонность остатка, знаки, детерминизм при многопоточности).
   - `engine/crates/cfcore/benches/engine.rs` замеряет только 5 одиночных сделок и батч из 55 сделок в 1 поток; нет автоматизированного бенчмарка многопоточного портфеля (10k-100k сделок) и контроля RSS.
   - В `testdata/golden/` покрыты 13 из 55 тестовых сделок; `docs/TEST_MATRIX.md:26` фиксирует отсутствие golden-эталонов для сделки 51 (лаг индикатора), сделок 20 и 54 (H9), сделок 36-40 (`FLOAT` + `accrued_interest`).
   - В `web/src/stress/newBusiness.ts` логика расчёта потоков продублирована на TypeScript (третья реализация рядом с Rust и Python), что создаёт риск расхождения результатов.

---

## Рекомендуемый план исправлений

### Этап 1 (P0, блокирует интеграцию и приёмку)
1. Исправить баги расчётного ядра: **CF-01** (знак отрицательной амортизации `ANN` в Rust и Python), **CF-02** (`repricing_dttm_rate_schedule_fixed` для `FIXED`), **CF-03** (потеря хвоста субсидии при полном досрочном погашении), **CF-04** (дневной лаг `-<N>D`), **CF-05** (защита `d2 <= d1` в `Act365`).
2. Провести регрессионный прогон `cfgen` на 60-сделочном официальном архиве (**CF-06**), зафиксировать список расхождений и подтвердить формулу аннуитета (**CF-13**).

### Этап 2 (P1, надёжность CLI и контракт)
3. Устранить дефекты CLI **CF-08..CF-11** (`expand_new_business`, CSV-экранирование в `convert`, потоковая запись `errors.csv`, сценарии и остаток в `scenario`).
4. Починить тип и обработку `repricing_dttm_rate_schedule` (**CF-07**), согласовать с экспертами и реализовать 6 недостающих полей 63-колоночного контракта и `sub_repricing_rule_first_event_flg` (**CF-12**).
5. Дополнить `testdata/golden/` (лаг индикатора, `FLOAT` + `accrued_interest`, 60-сделочный архив) и перенести оставшиеся гипотезы в `Config` (**CF-13**).

### Этап 3 (P2, полнота по ТЗ Части 1)
6. Добавить `serde::Serialize`/`Deserialize` на структуры `cfcore::model` и JSON-вход сделок/ставок (**CF-15**).
7. Ввести трейт `Instrument`, снять блокировку мультивалютности, добавить базовые облигации/IRS и конвенции `30/360`, `ACT/360` (**CF-16**).
8. Написать `proptest`-инварианты, добавить многопоточный бенчмарк в `benches/engine.rs` и убрать дублирование расчётной логики в `web/` (**CF-17**).
