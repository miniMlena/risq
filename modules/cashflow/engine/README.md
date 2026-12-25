# engine — движок калькулятора денежных потоков (Rust)

По портфелю сделок (формат 1 [`docs/CONTRACT.md`](../docs/CONTRACT.md)) и истории ключевой ставки (формат 2) строит расписание всех будущих платежей (формат 3): проценты, тело, досрочные погашения, пересмотры ставки, субсидия. Алгоритмы — [`docs/METHODOLOGY.md`](../docs/METHODOLOGY.md), гипотезы H1–H9 — поля `cfcore::Config`.

```
crates/cfcore   библиотека: даты, конвенции, ставки, движок, чтение и запись CSV
crates/cfgen    CLI поверх cfcore
```

## Сборка и проверки

```bash
cd engine
cargo build --release
cargo fmt --all --check && cargo clippy --all-targets -- -D warnings && cargo test --all
cargo bench -p cfcore          # criterion: одна сделка каждого типа
```

## CLI `cfgen`

```bash
# расчёт: out/cashflow.csv и out/errors.csv
cfgen run --deals ../testdata/deals/test_deals.csv --rates ../testdata/rates/key_rate.csv --out-dir out

# сверка с эталонами аналитика (допуск 0,01 ₽)
cfgen verify --result out/cashflow.csv --golden-dir ../testdata/golden

# сделка вертикально, сценарий «что если» с цветным diff
cfgen inspect  --deals ../testdata/deals/test_deals.csv --deal-id 22
cfgen scenario --deals ../testdata/deals/test_deals.csv --rates ../testdata/rates/key_rate.csv --deal-id 22 --prepay 2022-11-20:250000
```

Флаги `run`:

| Флаг | По умолчанию | |
|---|---|---|
| `--threads` | все ядра | потоков расчёта |
| `--chunk` | 4096 | сделок в пачке: столько читается, считается и пишется за раз — память ограничена пачкой |
| `--shift-bp` | 0 | сдвиг будущих значений индикатора, б.п. (H3, стресс-сценарий) |
| `--report-date` | из сделки | дата расчёта для всех сделок |
| `--clamp-monthly` | выкл. | не больше одного планового платежа тела в месяц (H11); без флага — warning `DUPLICATE_PRINCIPAL_IN_MONTH` |
| `--behavior` | выкл. | досрочки по поведенческим моделям `behavior_model_cd` (H13): встроенные доли, потолок 2 %/мес |
| `--behavior-models FILE` | — | своя таблица моделей `behavior_model_cd,monthly_rate` поверх встроенной; включает `--behavior` |
| `--summary FILE` | — | сводка прогона в JSON: сделки, события, время, сделок/с |
| `--format` | `csv` | формат вывода cashflow: `csv` или `ndjson` (по одной JSON-строке на событие) |
| `--curves FILE` | — | кривые прогноза индикатора от команды 2: после даты расчёта вместо H3 |
| `--scenario NAME` | — | сценарий из файла кривых (колонка `scenario`): `base`, `stress`, … |

Кривые команды 2: колонки `indicator,date,rate` (формат 2 контракта) или `indicator_code,rate_date,rate_value`, необязательная `scenario`. Значение кривой действует с даты до следующей точки; до первой точки кривой — H3. Сдвиг `--shift-bp` прибавляется и к кривой. Если в файле несколько сценариев, `--scenario` обязателен.

```bash
cfgen run --deals deals.csv --rates key_rate.csv --curves curves.csv --scenario stress --out-dir out_stress
```

Досрочные погашения — необязательная колонка `prepayment_schedule` в файле сделок (`дата,сумма` через пробел). В дату планового тела досрочка идёт после него (H12).

Поведенческие модели (`--behavior`, H13): у сделки без `prepayment_schedule` в каждую будущую дату процентов до погашения — досрочка `остаток × (1 − (1 − s)^m)`, `s` — доля модели в месяц (не больше 2 %), `m` — месяцев с прошлой такой даты. Встроенные доли: `PREPAYMENT_CONSUMER` 1,5 %, `_MORTGAGE` 1,0 %, `_AUTO` 1,2 %, `_MR8_CRED` 0,5 %, `_MR8_DEP` 0,8 % — гипотеза до ответа экспертов (Q29). Новая модель в коде — тип с трейтом `cfcore::engine::behavior::BehaviorModel`, зарегистрированный под своим кодом.

```bash
cfgen run --deals deals.csv --rates key_rate.csv --behavior --out-dir out_behavior
cfgen scenario --deals ../testdata/deals/test_deals.csv --rates ../testdata/rates/key_rate.csv --deal-id 47 --behavior
```

## Как подключить (команда 2, QuantumTeam)

QuantumTeam отдаёт бескупонную G-кривую MOEX по сценариям (`moex.csv`, формат 2в контракта). `cfgen moex-curves` переводит её в прогноз CBKEY1M формата 2б: точка на каждый месяц от даты торгов, значение — простая форвардная ставка на месяц (H14). Сценарии сохраняют их коды.

```bash
curl -o moex.csv http://<quantum>/api/v1/exports/curves/<id>/moex.csv
cfgen moex-curves --moex moex.csv --out curves.csv            # 7 сценариев × 360 мес.
cfgen run --deals deals.csv --rates key_rate.csv --curves curves.csv --scenario base        --out-dir out_base
cfgen run --deals deals.csv --rates key_rate.csv --curves curves.csv --scenario parallel_up --out-dir out_up
```

Если у команды 2 появится своя модель КС, её файл формата 2б подаётся в `--curves` напрямую, конвертер не нужен. Сквозной тест на их выгрузке — `crates/cfcore/tests/moex.rs`.

## Как подключить (команда 3)

NPV Analytics собирает `cfgen` в Docker из закреплённого коммита на `rust:1.85` с `cargo build --locked`. Минимальная версия Rust закреплена в `Cargo.toml` (`rust-version = "1.85"`), CI проверяет сборку на 1.85 с `--locked` (job `msrv`).

Что изменилось после коммита `77ca457`, закреплённого у NPV Analytics. Интерфейс `run` и форматы файлов прежние, флаги по умолчанию результат не меняют, кроме двух пунктов ниже.

- `errors.csv`: новые строки `warning` `DUPLICATE_PRINCIPAL_IN_MONTH` (H11). Расчёт сделки не меняется, статус `partial` они не дают: он только для `error`.
- Сделки с `prepayment_schedule`: досрочка в дату планового тела идёт после него (H12), суммы таких сделок изменились.
- Новое по флагам: `--behavior` / `--behavior-models` (модели досрочек H13), `cfgen moex-curves` (кривая QuantumTeam → прогноз КС, H14), `--format ndjson`.

**Потоком, без промежуточных файлов.** `-` вместо пути: сделки из stdin, кэшфлоу в stdout, `errors.csv` и сводка — в stderr.

```bash
cat deals.csv | cfgen run --deals - --rates key_rate.csv --out-dir - > cashflow.csv 2> errors.csv
# либо стриминг NDJSON построчно прямо в ClickHouse / Python:
cat deals.csv | cfgen run --deals - --rates key_rate.csv --out-dir - --format ndjson 2> errors.csv
```

**Как библиотека Rust.**

```toml
[dependencies]
cfcore = { path = "../nosnitches-cashflow/engine/crates/cfcore" }
```

```rust
use cfcore::{generate, generate_portfolio, io::{read_deals, read_rates}, Config};

let deals = read_deals("deals.csv".as_ref())?;
let rates = read_rates("key_rate.csv".as_ref())?;
let (events, issues) = generate(&deals[0], &rates, &Config::default());   // одна сделка
let all = generate_portfolio(&deals, &rates, &Config::default());          // параллельно, порядок как во входе
```

`generate` — чистая функция без состояния, её можно вызывать из любого числа потоков. Для файлов, которые не помещаются в память, — `cfcore::io::DealReader` (чтение по одной сделке) и `cfcore::io::format_deal` (строки формата 3 в буфер).

## Производительность

1 000 000 синтетических сделок (187 млн событий, 22,7 ГБ CSV) на Apple M4, 10 потоков: ~30 с с записью на диск, 330–414 МБ памяти; без записи — 11–25 с. Портфель банка на 1,5 млн сделок (`gen-portfolio --profile bank`): 58,7 с с записью 23 ГБ, 33,5 с потоком в stdout; с `--behavior` — 83,5 и 56,2 с; память ≤ 0,5 ГБ. Подробности и замеры до/после — [`docs/DECISIONS.md`](../docs/DECISIONS.md).
