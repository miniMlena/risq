//! cfgen — CLI калькулятора денежных потоков поверх библиотеки cfcore.

use std::collections::{BTreeMap, BTreeSet};
use std::fs::File;
use std::io::{self, BufRead, BufReader, BufWriter, Read, Write};
use std::path::{Path, PathBuf};
use std::sync::mpsc::sync_channel;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Instant;

use anyhow::{anyhow, bail, Context, Result};
use cfcore::engine::behavior::BehaviorModels;
use cfcore::engine::build_cashflow;
use cfcore::io::{
    format_deal, format_deal_ndjson, parse_deals, read_curves, read_deals, read_rates, DealReader,
    CASHFLOW_HEADER, DEAL_COLUMNS,
};
use cfcore::model::{Discriminator, PaymentType, RateType, Stream};
use cfcore::{generate, Config, Deal, DealError, Event, Severity};
use chrono::NaiveDate;
use clap::{Parser, Subcommand, ValueEnum};
use rayon::prelude::*;
use serde::Serialize;

#[derive(Debug, Clone, Copy, PartialEq, Eq, ValueEnum, Default)]
enum OutputFormat {
    #[default]
    Csv,
    Ndjson,
}

// ANSI-цвета для терминала
const RESET: &str = "\x1b[0m";
const BOLD: &str = "\x1b[1m";
const RED: &str = "\x1b[31m";
const GREEN: &str = "\x1b[32m";
const YELLOW: &str = "\x1b[33m";
const CYAN: &str = "\x1b[36m";
const GRAY: &str = "\x1b[90m";

#[derive(Parser)]
#[command(
    name = "cfgen",
    about = "Калькулятор денежных потоков (движок cfcore)",
    version
)]
struct Cli {
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Посчитать кэшфлоу по файлу сделок и истории ставок
    Run {
        /// Файл сделок, формат 1 контракта (testdata/deals/*.csv), либо «-» для stdin
        #[arg(long, value_name = "FILE")]
        deals: PathBuf,
        /// История индикаторов, формат 2 (testdata/rates/key_rate.csv)
        #[arg(long, value_name = "FILE")]
        rates: PathBuf,
        /// Куда положить cashflow.csv и errors.csv, либо «-» для stdout
        #[arg(long, value_name = "DIR")]
        out_dir: PathBuf,
        /// Ограничение: не более 1 платежа тела в календарный месяц
        #[arg(long)]
        clamp_monthly: bool,
        /// Потоков расчёта (по умолчанию — все ядра)
        #[arg(long)]
        threads: Option<usize>,
        /// Сделок в пачке: столько читается, считается параллельно и пишется за раз
        #[arg(long, default_value_t = 4096)]
        chunk: usize,
        /// Сдвиг сценария к будущим значениям индикатора, б.п. (H3)
        #[arg(long, default_value_t = 0.0)]
        shift_bp: f64,
        /// Дата расчёта для всех сделок (по умолчанию — report_dttm из сделки)
        #[arg(long, value_name = "YYYY-MM-DD")]
        report_date: Option<String>,
        /// Сводка прогона в JSON: сделки, события, время, сделок/сек
        #[arg(long, value_name = "FILE")]
        summary: Option<PathBuf>,
        /// Кривые прогноза индикатора от команды 2 (вместо H3 после даты расчёта)
        #[arg(long, value_name = "FILE")]
        curves: Option<PathBuf>,
        /// Сценарий из файла кривых (колонка scenario): например base или stress
        #[arg(long, value_name = "NAME", requires = "curves")]
        scenario: Option<String>,
        /// Формат вывода cashflow: csv (по умолчанию) или ndjson
        #[arg(long, value_enum, default_value_t = OutputFormat::Csv)]
        format: OutputFormat,
        /// H13: досрочки по поведенческим моделям behavior_model_cd (встроенная таблица долей)
        #[arg(long)]
        behavior: bool,
        /// H13: своя таблица моделей CSV «behavior_model_cd,monthly_rate»; включает --behavior
        #[arg(long, value_name = "FILE")]
        behavior_models: Option<PathBuf>,
        /// Стресс-сценарий довыдачи новых сделок по 12 месячным бакетам (JSON)
        #[arg(long, value_name = "FILE")]
        new_business: Option<PathBuf>,
    },
    /// Сгенерировать CSV сделок (формат 1) из JSON-плана новых выдач по 12 бакетам
    NewBusiness {
        /// JSON-конфиг новых выдач (buckets)
        #[arg(long, value_name = "FILE")]
        config: PathBuf,
        /// Дата расчёта (YYYY-MM-DD)
        #[arg(long, value_name = "YYYY-MM-DD", default_value = "2022-08-31")]
        report_date: String,
        /// Куда записать CSV сделок (формат 1)
        #[arg(long, value_name = "FILE")]
        out: PathBuf,
    },
    /// Сверить результат с эталонами: допуск 0,01 ₽, остаток после последнего платежа 0
    Verify {
        /// Результат прогона (cashflow.csv)
        #[arg(long, value_name = "FILE")]
        result: PathBuf,
        /// Каталог эталонов (testdata/golden/)
        #[arg(long, value_name = "DIR")]
        golden_dir: PathBuf,
        /// Допуск по сумме платежа, ₽
        #[arg(long, default_value_t = 0.01)]
        tolerance: f64,
    },
    /// Вертикальный просмотр сделки без Excel и экспорт в читаемый key-value конфиг
    Inspect {
        /// Файл сделок
        #[arg(long, value_name = "FILE")]
        deals: PathBuf,
        /// Идентификатор сделки
        #[arg(long, value_name = "ID")]
        deal_id: String,
        /// Сохранить сделку в читаемый файл key: value
        #[arg(long, value_name = "FILE")]
        export: Option<PathBuf>,
    },
    /// Конвертация между вертикальным key-value файлом и 48-колоночной строкой CSV
    Convert {
        /// Входной текстовый файл сделки (строки вида «поле: значение»)
        #[arg(long, value_name = "FILE")]
        input: PathBuf,
        /// Выходной CSV файл (по умолчанию печатает в консоль)
        #[arg(long, value_name = "FILE")]
        output: Option<PathBuf>,
    },
    /// Прогноз индикатора из G-кривой MOEX команды 2 (moex.csv QuantumTeam) → кривые формата 2б (H14)
    MoexCurves {
        /// Экспорт QuantumTeam: trade_date,scenario,tenor_years,rate (ставка — годовая эффективная, доли)
        #[arg(long, value_name = "FILE")]
        moex: PathBuf,
        /// Куда записать curves.csv (indicator,date,rate,scenario)
        #[arg(long, value_name = "FILE")]
        out: PathBuf,
        /// Код индикатора в выходе
        #[arg(long, default_value = "CBKEY1M")]
        indicator: String,
        /// Горизонт прогноза, месяцев (по точке на месяц)
        #[arg(long, default_value_t = 360)]
        months: u32,
    },
    /// Сценарный анализ «Что-если» с красивым цветным diff в консоли
    Scenario {
        /// Файл сделок
        #[arg(long, value_name = "FILE")]
        deals: PathBuf,
        /// История индикаторов
        #[arg(long, value_name = "FILE")]
        rates: PathBuf,
        /// Идентификатор сделки
        #[arg(long, value_name = "ID")]
        deal_id: String,
        /// Изменить поле сделки: «поле=значение» (например: --set interest_rate=0.18 --set rate_type_cd=FIXED)
        #[arg(long = "set", value_name = "FIELD=VAL")]
        set_fields: Vec<String>,
        /// Добавить досрочное погашение: «ГГГГ-ММ-ДД:СУММА» (например: --prepay 2022-11-20:250000)
        #[arg(long = "prepay", value_name = "YYYY-MM-DD:AMOUNT")]
        prepayments: Vec<String>,
        /// Ограничение: не более 1 платежа тела в месяц
        #[arg(long)]
        clamp_monthly: bool,
        /// Кривые прогноза индикатора (команда 2)
        #[arg(long, value_name = "FILE")]
        curves: Option<PathBuf>,
        /// Сценарий из файла кривых (колонка scenario): например base или stress
        #[arg(long, value_name = "NAME")]
        scenario: Option<String>,
        /// Дата расчёта для сделки (YYYY-MM-DD)
        #[arg(long, value_name = "YYYY-MM-DD")]
        report_date: Option<String>,
        /// Сдвиг сценария к будущим значениям индикатора, б.п. (H3, например: 200 для +200 б.п.)
        #[arg(long, default_value_t = 0.0)]
        shift_bp: f64,
        /// H13: досрочки по поведенческим моделям behavior_model_cd (встроенная таблица долей)
        #[arg(long)]
        behavior: bool,
        /// H13: своя таблица моделей CSV «behavior_model_cd,monthly_rate»; включает --behavior
        #[arg(long, value_name = "FILE")]
        behavior_models: Option<PathBuf>,
    },
}

fn main() -> Result<()> {
    match Cli::parse().command {
        Command::Run {
            deals,
            rates,
            out_dir,
            clamp_monthly,
            threads,
            chunk,
            shift_bp,
            report_date,
            summary,
            curves,
            scenario,
            format,
            behavior,
            behavior_models,
            new_business,
        } => run(&RunArgs {
            deals,
            rates,
            out_dir,
            clamp_monthly,
            threads,
            chunk: chunk.max(1),
            shift_bp,
            report_date,
            summary,
            curves,
            scenario,
            format,
            behavior: load_behavior(behavior, behavior_models.as_deref())?,
            new_business,
        }),
        Command::NewBusiness {
            config,
            report_date,
            out,
        } => new_business_cmd(&config, &report_date, &out),
        Command::Verify {
            result,
            golden_dir,
            tolerance,
        } => verify(&result, &golden_dir, tolerance),
        Command::Inspect {
            deals,
            deal_id,
            export,
        } => inspect(&deals, &deal_id, export.as_deref()),
        Command::Convert { input, output } => convert(&input, output.as_deref()),
        Command::MoexCurves {
            moex,
            out,
            indicator,
            months,
        } => moex_curves(&moex, &out, &indicator, months),
        Command::Scenario {
            deals,
            rates,
            curves,
            scenario: scen,
            report_date,
            deal_id,
            set_fields,
            prepayments,
            clamp_monthly,
            shift_bp,
            behavior,
            behavior_models,
        } => scenario(
            &deals,
            &rates,
            curves.as_deref(),
            scen.as_deref(),
            report_date.as_deref(),
            &deal_id,
            &set_fields,
            &prepayments,
            clamp_monthly,
            shift_bp,
            load_behavior(behavior, behavior_models.as_deref())?,
        ),
    }
}

/// H14: G-кривая MOEX по сценариям → ступенчатый прогноз индикатора (формат 2б).
fn moex_curves(moex: &Path, out: &Path, indicator: &str, months: u32) -> Result<()> {
    let f = File::open(moex).with_context(|| format!("открытие {}", moex.display()))?;
    let curves =
        cfcore::moex::parse_moex(f).map_err(|e| anyhow!("кривая MOEX {}: {e}", moex.display()))?;
    std::fs::write(out, cfcore::moex::to_curves_csv(&curves, indicator, months))
        .with_context(|| format!("запись {}", out.display()))?;
    for (scenario, c) in &curves {
        let fw = c.monthly_forwards(months.min(12));
        println!(
            "{scenario:<14} дата торгов {} · узлов {:>2} · форвард 1-го месяца {:.4} · через год {:.4}",
            c.trade_date,
            c.points.len(),
            fw.first().map_or(f64::NAN, |p| p.1),
            fw.last().map_or(f64::NAN, |p| p.1),
        );
    }
    println!(
        "Готово: {} ({} сценариев × {months} мес.)",
        out.display(),
        curves.len()
    );
    Ok(())
}

/// H13: реестр моделей досрочек — встроенный, дополненный файлом, или `None`.
fn load_behavior(enabled: bool, file: Option<&Path>) -> Result<Option<Arc<BehaviorModels>>> {
    let models = match file {
        Some(path) => {
            let f = File::open(path).with_context(|| format!("открытие {}", path.display()))?;
            BehaviorModels::from_csv(BehaviorModels::builtin(), f)
                .map_err(|e| anyhow!("модели досрочек {}: {e}", path.display()))?
        }
        None if enabled => BehaviorModels::builtin(),
        None => return Ok(None),
    };
    Ok(Some(Arc::new(models)))
}

// ==============================================================================================
// 1. Сценарный анализ (Scenario Diff)
// ==============================================================================================

#[allow(clippy::too_many_arguments)]
fn scenario(
    deals_path: &Path,
    rates_path: &Path,
    curves_path: Option<&Path>,
    scenario_name: Option<&str>,
    report_date: Option<&str>,
    deal_id: &str,
    set_fields: &[String],
    prepayments: &[String],
    clamp_monthly: bool,
    shift_bp: f64,
    behavior: Option<Arc<BehaviorModels>>,
) -> Result<()> {
    let deals = load_deals(deals_path)?;
    let mut base_book = read_rates(rates_path)
        .with_context(|| format!("чтение ставок {}", rates_path.display()))?;
    let mut mod_book = base_book.clone();

    if let Some(cp) = curves_path {
        if let Some(scen) = scenario_name {
            if !scen.eq_ignore_ascii_case("base") {
                // любой сценарий, кроме base, сравниваем с base из того же файла (если он там есть)
                if let Ok(base_map) = read_curves(cp, Some("base")) {
                    base_book.set_forecasts(base_map);
                }
            }
            let mod_map = read_curves(cp, Some(scen))
                .with_context(|| format!("чтение кривых {}", cp.display()))?;
            mod_book.set_forecasts(mod_map);
        } else {
            let curves_map =
                read_curves(cp, None).with_context(|| format!("чтение кривых {}", cp.display()))?;
            base_book.set_forecasts(curves_map.clone());
            mod_book.set_forecasts(curves_map);
        }
    }

    let mut base_deal = deals
        .iter()
        .find(|d| d.deal_id == deal_id)
        .cloned()
        .with_context(|| format!("сделка «{deal_id}» не найдена в {}", deals_path.display()))?;

    if let Some(rep_d_str) = report_date {
        let rep_d = parse_report_date(rep_d_str)?;
        base_deal.report_dttm = rep_d;
    }

    let mut mod_deal = base_deal.clone();

    // Применение изменений полей
    for s in set_fields {
        let (k, v) = s.split_once('=').with_context(|| {
            format!("неверный формат аргумента «{s}», ожидается «поле=значение»")
        })?;
        apply_deal_override(&mut mod_deal, k.trim(), v.trim())?;
    }

    // Применение досрочных погашений
    for p in prepayments {
        let (d_str, a_str) = p.split_once(':').with_context(|| {
            format!("неверный формат prepayment «{p}», ожидается «YYYY-MM-DD:СУММА»")
        })?;
        let d = NaiveDate::parse_from_str(d_str.trim(), "%Y-%m-%d")
            .with_context(|| format!("неверная дата «{d_str}»"))?;
        let a = a_str
            .trim()
            .parse::<f64>()
            .with_context(|| format!("неверная сумма «{a_str}»"))?;
        mod_deal.prepayment_schedule.push((d, a));
    }

    let base_cfg = Config::default();
    let with_behavior = behavior.is_some();
    let mod_cfg = Config {
        scenario_shift: shift_bp / 10_000.0,
        clamp_principal_monthly: clamp_monthly,
        behavior,
        ..Default::default()
    };

    let (base_events, base_errs) = build_cashflow(&base_deal, &base_book, &base_cfg);
    let (mod_events, mod_errs) = build_cashflow(&mod_deal, &mod_book, &mod_cfg);

    if base_errs.iter().any(|e| e.severity == Severity::Error) {
        bail!("Ошибки в базовой сделке: {:?}", base_errs);
    }
    if mod_errs.iter().any(|e| e.severity == Severity::Error) {
        bail!("Ошибки в сценарии сделки: {:?}", mod_errs);
    }

    // Печать заголовка
    println!();
    println!("{BOLD}{CYAN}========================================================================================================================{RESET}");
    println!(
        "{BOLD}{CYAN}  СЦЕНАРНЫЙ АНАЛИЗ СДЕЛКИ: deal_id = {YELLOW}{deal_id}{CYAN} (Дискриминатор: {YELLOW}{}{CYAN}, Ставка: {YELLOW}{}{CYAN}){RESET}",
        base_deal.discriminator.as_str(),
        match base_deal.rate_type_cd {
            RateType::Fixed => format!("FIXED {:.2}%", base_deal.interest_rate * 100.0),
            RateType::Float => format!(
                "FLOAT {} + {:.2}%",
                base_deal.base_indicator.as_deref().unwrap_or("?"),
                base_deal.interest_rate * 100.0
            ),
        }
    );
    if !set_fields.is_empty()
        || !prepayments.is_empty()
        || clamp_monthly
        || shift_bp != 0.0
        || with_behavior
    {
        print!("  {BOLD}Модификаторы:{RESET} ");
        for sf in set_fields {
            print!("{YELLOW}[set {sf}]{RESET} ");
        }
        for pp in prepayments {
            print!("{GREEN}[prepayment {pp}]{RESET} ");
        }
        if shift_bp != 0.0 {
            print!("{YELLOW}[shift_bp={shift_bp:+.0} б.п.]{RESET} ");
        }
        if with_behavior {
            print!(
                "{GREEN}[behavior {}]{RESET} ",
                mod_deal.behavior_model_cd.as_deref().unwrap_or("—")
            );
        }
        if clamp_monthly {
            print!("{CYAN}[clamp_monthly=true]{RESET} ");
        }
        println!();
    }
    println!("{BOLD}{CYAN}========================================================================================================================{RESET}");

    // Собираем все ключи событий: (дата, ранг приоритета, тип_события, поток)
    type EvKey = (NaiveDate, u8, &'static str, &'static str);
    let mut all_keys: BTreeSet<EvKey> = BTreeSet::new();

    let mut base_map: BTreeMap<EvKey, &Event> = BTreeMap::new();
    for e in &base_events {
        let k = (
            e.payment_dttm,
            e.payment_type.order_rank(),
            e.payment_type.as_str(),
            e.stream.as_str(),
        );
        base_map.insert(k, e);
        all_keys.insert(k);
    }

    let mut mod_map: BTreeMap<EvKey, &Event> = BTreeMap::new();
    for e in &mod_events {
        let k = (
            e.payment_dttm,
            e.payment_type.order_rank(),
            e.payment_type.as_str(),
            e.stream.as_str(),
        );
        mod_map.insert(k, e);
        all_keys.insert(k);
    }

    println!(
        " {BOLD}{:<4} {:<10} {:<18} {:<8} {:>16} {:>16} {:>18} {:>18}{RESET}",
        "#",
        "Дата",
        "Событие",
        "Поток",
        "Базовый (₽)",
        "Сценарий (₽)",
        "Дельта (Δ ₽)",
        "Остаток долга (₽)"
    );
    println!("{GRAY}------------------------------------------------------------------------------------------------------------------------{RESET}");

    for (row_idx, k) in all_keys.into_iter().enumerate() {
        let (d, _rank, ptype, stream) = k;
        let b_ev = base_map.get(&k).copied();
        let m_ev = mod_map.get(&k).copied();

        let b_amt = b_ev.map(|e| e.amount).unwrap_or(0.0);
        let m_amt = m_ev.map(|e| e.amount).unwrap_or(0.0);
        let delta = m_amt - b_amt;

        let after = m_ev
            .map(|e| e.principal_after)
            .or_else(|| b_ev.map(|e| e.principal_after))
            .unwrap_or(0.0);

        let delta_str = if delta.abs() < 0.005 {
            format!("{GRAY}         0.00 ₽{RESET}")
        } else if delta > 0.0 {
            format!("{RED}+{:>11.2} ₽{RESET}", delta)
        } else {
            format!("{GREEN}{:>12.2} ₽{RESET}", delta)
        };

        let b_str = if b_ev.is_some() {
            format!("{:>14.2} ₽", b_amt)
        } else {
            format!("{GRAY}             —  {RESET}")
        };

        let m_str = if m_ev.is_some() {
            if b_ev.is_none() {
                format!("{GREEN}{:>14.2} ₽{RESET}", m_amt)
            } else if delta.abs() > 0.005 {
                format!("{YELLOW}{:>14.2} ₽{RESET}", m_amt)
            } else {
                format!("{:>14.2} ₽", m_amt)
            }
        } else {
            format!("{RED}   (отменён) —  {RESET}")
        };

        let ptype_colored = match ptype {
            "interest_payment" => format!("{CYAN}{ptype:<18}{RESET}"),
            "principal_payment" => format!("{BOLD}{ptype:<18}{RESET}"),
            "close_payment" => format!("{GREEN}{BOLD}{ptype:<18}{RESET}"),
            "prepayment" => format!("{GREEN}{BOLD}{ptype:<18}{RESET}"),
            "repricing" => format!("{YELLOW}{ptype:<18}{RESET}"),
            _ => format!("{ptype:<18}"),
        };

        println!(
            " {:<4} {:<10} {} {:<8} {} {} {} {:>16.2} ₽",
            row_idx + 1,
            d,
            ptype_colored,
            stream,
            b_str,
            m_str,
            delta_str,
            after
        );
    }

    println!("{GRAY}------------------------------------------------------------------------------------------------------------------------{RESET}");

    // Подсчет итогов
    let b_int: f64 = base_events
        .iter()
        .filter(|e| e.payment_type == PaymentType::InterestPayment)
        .map(|e| e.amount)
        .sum();
    let m_int: f64 = mod_events
        .iter()
        .filter(|e| e.payment_type == PaymentType::InterestPayment)
        .map(|e| e.amount)
        .sum();
    let int_delta = m_int - b_int;

    let b_body: f64 = base_events
        .iter()
        .filter(|e| {
            matches!(
                e.payment_type,
                PaymentType::PrincipalPayment | PaymentType::ClosePayment | PaymentType::Prepayment
            )
        })
        .map(|e| e.amount)
        .sum();
    let m_body: f64 = mod_events
        .iter()
        .filter(|e| {
            matches!(
                e.payment_type,
                PaymentType::PrincipalPayment | PaymentType::ClosePayment | PaymentType::Prepayment
            )
        })
        .map(|e| e.amount)
        .sum();

    let b_last_date = base_events.last().map(|e| e.payment_dttm);
    let m_last_date = mod_events.last().map(|e| e.payment_dttm);

    let int_diff_label = if int_delta < -0.01 {
        format!(
            "{GREEN}{BOLD}ЭКОНОМИЯ: -{:.2} ₽ ({:.1}%){RESET}",
            int_delta.abs(),
            (int_delta.abs() / b_int) * 100.0
        )
    } else if int_delta > 0.01 {
        format!(
            "{RED}{BOLD}ПЕРЕПЛАТА: +{:.2} ₽ (+{:.1}%){RESET}",
            int_delta,
            (int_delta / b_int) * 100.0
        )
    } else {
        format!("{GRAY}без изменений{RESET}")
    };

    println!("{BOLD}ИТОГОВЫЕ МЕТРИКИ СЦЕНАРИЯ:{RESET}");
    println!(
        "  • Переплата по процентам (Interest): {:>12.2} ₽  ──►  {:>12.2} ₽   [{}]",
        b_int, m_int, int_diff_label
    );
    println!(
        "  • Выплачено основного долга (Body):  {:>12.2} ₽  ──►  {:>12.2} ₽   [{}]",
        b_body,
        m_body,
        if (m_body - b_body).abs() < 0.01 {
            format!("{GREEN}100% совпадение{RESET}")
        } else {
            format!("{YELLOW}дельта {:.2} ₽{RESET}", m_body - b_body)
        }
    );
    println!(
        "  • Дата закрытия сделки (Close):      {:>12}    ──►  {:>12}   [{}]",
        b_last_date.map(|d| d.to_string()).unwrap_or_default(),
        m_last_date.map(|d| d.to_string()).unwrap_or_default(),
        if b_last_date == m_last_date {
            format!("{GRAY}срок прежний{RESET}")
        } else {
            format!("{GREEN}{BOLD}ДОСРОЧНОЕ ЗАКРЫТИЕ!{RESET}")
        }
    );
    let final_balance = |evs: &[Event]| {
        evs.iter()
            .rev()
            .find(|e| e.stream == Stream::Client)
            .map(|e| e.principal_after)
            .unwrap_or(0.0)
    };
    let (b_fin, m_fin) = (final_balance(&base_events), final_balance(&mod_events));
    println!(
        "  • Финальный остаток долга:           {:>12.2} ₽  ──►  {:>12.2} ₽   [{}]",
        b_fin,
        m_fin,
        if b_fin.abs() < 0.005 && m_fin.abs() < 0.005 {
            format!("{GREEN}OK: долг полностью закрыт{RESET}")
        } else {
            format!("{RED}{BOLD}остаток не закрыт{RESET}")
        }
    );
    println!("{BOLD}{CYAN}========================================================================================================================{RESET}");
    println!();
    Ok(())
}

fn apply_deal_override(deal: &mut Deal, field: &str, val: &str) -> Result<()> {
    match field {
        "interest_rate" => {
            deal.interest_rate = val.parse().context("число interest_rate")?;
        }
        "rate_type_cd" => {
            deal.rate_type_cd = if val.eq_ignore_ascii_case("FLOAT") {
                RateType::Float
            } else {
                RateType::Fixed
            };
        }
        "discriminator" => {
            deal.discriminator = match val.to_uppercase().as_str() {
                "ANN" => Discriminator::Ann,
                "RGM" => Discriminator::Rgm,
                _ => Discriminator::Simple,
            };
        }
        "current_principal_amt" => {
            deal.current_principal_amt = val.parse().context("число current_principal_amt")?;
        }
        "maturity_dttm" => {
            deal.maturity_dttm = NaiveDate::parse_from_str(val, "%Y-%m-%d")
                .context("дата maturity_dttm (YYYY-MM-DD)")?;
        }
        "base_indicator" => {
            deal.base_indicator = Some(val.to_string());
        }
        "cap_limit_interest_rate" => {
            deal.cap_limit_interest_rate = if val.is_empty() {
                None
            } else {
                Some(val.parse()?)
            };
        }
        "floor_limit_interest_rate" => {
            deal.floor_limit_interest_rate = if val.is_empty() {
                None
            } else {
                Some(val.parse()?)
            };
        }
        "sub_interest_rate" => {
            deal.sub_interest_rate = if val.is_empty() {
                None
            } else {
                Some(val.parse()?)
            };
        }
        "deal_dttm" => {
            deal.deal_dttm = if val.is_empty() {
                None
            } else {
                Some(NaiveDate::parse_from_str(val, "%Y-%m-%d").context("дата deal_dttm")?)
            };
        }
        "day_convention_cd" => {
            deal.day_convention_cd = match val.to_uppercase().as_str() {
                "ACT/365" => cfcore::model::DayConvention::Act365,
                _ => cfcore::model::DayConvention::ActActIsda,
            };
        }
        "indicator_lag_cd" => {
            deal.indicator_lag_cd = if val.is_empty() {
                None
            } else {
                Some(val.to_string())
            };
        }
        "accrued_interest" => {
            deal.accrued_interest = if val.is_empty() {
                None
            } else {
                Some(val.parse().context("число accrued_interest")?)
            };
        }
        "sub_rate_type_cd" => {
            deal.sub_rate_type_cd = if val.is_empty() {
                None
            } else {
                Some(val.to_string())
            };
        }
        "sub_float_indicator" => {
            deal.sub_float_indicator = if val.is_empty() {
                None
            } else {
                Some(val.to_string())
            };
        }
        "sub_coeff_index" => {
            deal.sub_coeff_index = if val.is_empty() {
                None
            } else {
                Some(val.parse().context("число sub_coeff_index")?)
            };
        }
        _ => bail!("Поле «{field}» пока не поддерживается для прямого override в CLI"),
    }
    Ok(())
}

// ==============================================================================================
// 2. Инспекция сделки (Inspect) и Конвертер (Convert)
// ==============================================================================================

fn deal_to_kv(deal: &Deal) -> Vec<(&'static str, String)> {
    vec![
        ("report_dttm", deal.report_dttm.to_string()),
        ("discriminator", deal.discriminator.as_str().to_string()),
        ("deal_id", deal.deal_id.clone()),
        ("currency_id", deal.currency_id.clone()),
        (
            "start_principal_amt",
            deal.start_principal_amt
                .map(|v| format!("{v:.2}"))
                .unwrap_or_default(),
        ),
        (
            "current_principal_amt",
            format!("{:.2}", deal.current_principal_amt),
        ),
        (
            "deal_dttm",
            deal.deal_dttm.map(|d| d.to_string()).unwrap_or_default(),
        ),
        ("maturity_dttm", deal.maturity_dttm.to_string()),
        (
            "rate_type_cd",
            match deal.rate_type_cd {
                RateType::Fixed => "FIXED",
                RateType::Float => "FLOAT",
            }
            .to_string(),
        ),
        ("interest_rate", format!("{:.6}", deal.interest_rate)),
        (
            "base_indicator_rate",
            deal.base_indicator_rate
                .map(|v| format!("{v:.6}"))
                .unwrap_or_default(),
        ),
        (
            "base_indicator",
            deal.base_indicator.clone().unwrap_or_default(),
        ),
        (
            "interest_payment_rule_start_dttm",
            deal.interest_payment_rule
                .start_dttm
                .map(|d| d.to_string())
                .unwrap_or_default(),
        ),
        (
            "interest_payment_rule_period_cd",
            deal.interest_payment_rule
                .period_cd
                .map(period_str)
                .unwrap_or_default(),
        ),
        (
            "interest_payment_rule_day_num",
            deal.interest_payment_rule
                .day_num
                .map(|n| n.to_string())
                .unwrap_or_default(),
        ),
        (
            "day_convention_cd",
            match deal.day_convention_cd {
                cfcore::model::DayConvention::Act365 => "ACT/365",
                cfcore::model::DayConvention::ActActIsda => "ACT/ACT ISDA",
            }
            .to_string(),
        ),
        (
            "regular_payment_rule_start_dttm",
            deal.regular_payment_rule
                .start_dttm
                .map(|d| d.to_string())
                .unwrap_or_default(),
        ),
        (
            "regular_payment_rule_period_cd",
            deal.regular_payment_rule
                .period_cd
                .map(period_str)
                .unwrap_or_default(),
        ),
        (
            "regular_payment_rule_day_num",
            deal.regular_payment_rule
                .day_num
                .map(|n| n.to_string())
                .unwrap_or_default(),
        ),
        (
            "repricing_rule_start_dttm",
            deal.repricing_rule
                .start_dttm
                .map(|d| d.to_string())
                .unwrap_or_default(),
        ),
        (
            "repricing_rule_period_cd",
            deal.repricing_rule
                .period_cd
                .map(period_str)
                .unwrap_or_default(),
        ),
        (
            "repricing_rule_day_num",
            deal.repricing_rule
                .day_num
                .map(|n| n.to_string())
                .unwrap_or_default(),
        ),
        (
            "accrued_interest",
            deal.accrued_interest
                .map(|v| format!("{v:.2}"))
                .unwrap_or_default(),
        ),
        ("product", deal.product.clone().unwrap_or_default()),
        (
            "behavior_model_cd",
            deal.behavior_model_cd.clone().unwrap_or_default(),
        ),
        (
            "interest_payment",
            deal.interest_payment
                .iter()
                .map(|d| d.to_string())
                .collect::<Vec<_>>()
                .join(" "),
        ),
        (
            "principal_payment",
            deal.principal_payment
                .iter()
                .map(|(d, a)| format!("{d},{a}"))
                .collect::<Vec<_>>()
                .join(" "),
        ),
        (
            "repricing_dttm_schedule",
            deal.repricing_dttm_schedule
                .iter()
                .map(|d| d.to_string())
                .collect::<Vec<_>>()
                .join(" "),
        ),
        (
            "repricing_dttm_rate_schedule",
            deal.repricing_dttm_rate_schedule
                .iter()
                .map(|(d, r)| format!("{d},{r}"))
                .collect::<Vec<_>>()
                .join(" "),
        ),
        (
            "repricing_dttm_rate_schedule_fixed",
            deal.repricing_dttm_rate_schedule_fixed
                .iter()
                .map(|(d, r)| format!("{d},{r}"))
                .collect::<Vec<_>>()
                .join(" "),
        ),
        (
            "cap_limit_interest_rate",
            deal.cap_limit_interest_rate
                .map(|v| format!("{v:.6}"))
                .unwrap_or_default(),
        ),
        (
            "floor_limit_interest_rate",
            deal.floor_limit_interest_rate
                .map(|v| format!("{v:.6}"))
                .unwrap_or_default(),
        ),
        (
            "sub_rate_type_cd",
            deal.sub_rate_type_cd.clone().unwrap_or_default(),
        ),
        (
            "sub_interest_rate",
            deal.sub_interest_rate
                .map(|v| format!("{v:.6}"))
                .unwrap_or_default(),
        ),
        (
            "sub_float_indicator",
            deal.sub_float_indicator.clone().unwrap_or_default(),
        ),
        (
            "sub_payment_rule_period_cd",
            deal.sub_payment_rule
                .period_cd
                .map(period_str)
                .unwrap_or_default(),
        ),
        (
            "sub_payment_rule_day_num",
            deal.sub_payment_rule
                .day_num
                .map(|n| n.to_string())
                .unwrap_or_default(),
        ),
        (
            "sub_payment_rule_start_dttm",
            deal.sub_payment_rule
                .start_dttm
                .map(|d| d.to_string())
                .unwrap_or_default(),
        ),
        (
            "sub_repricing_rule_start_dttm",
            deal.sub_repricing_rule
                .start_dttm
                .map(|d| d.to_string())
                .unwrap_or_default(),
        ),
        (
            "sub_repricing_rule_period_cd",
            deal.sub_repricing_rule
                .period_cd
                .map(period_str)
                .unwrap_or_default(),
        ),
        (
            "sub_repricing_rule_day_num",
            deal.sub_repricing_rule
                .day_num
                .map(|n| n.to_string())
                .unwrap_or_default(),
        ),
        (
            "sub_cap_limit_interest_rate",
            deal.sub_cap_limit_interest_rate
                .map(|v| format!("{v:.6}"))
                .unwrap_or_default(),
        ),
        (
            "sub_floor_limit_interest_rate",
            deal.sub_floor_limit_interest_rate
                .map(|v| format!("{v:.6}"))
                .unwrap_or_default(),
        ),
        (
            "sub_coeff_index",
            deal.sub_coeff_index
                .map(|v| format!("{v:.6}"))
                .unwrap_or_default(),
        ),
        (
            "deal_report_dttm",
            deal.deal_report_dttm
                .map(|d| d.to_string())
                .unwrap_or_default(),
        ),
        (
            "sub_repricing_rule_first_event_flg",
            deal.sub_repricing_rule_first_event_flg
                .map(|b| if b { "1" } else { "0" })
                .unwrap_or_default()
                .to_string(),
        ),
        (
            "indicator_lag_cd",
            deal.indicator_lag_cd.clone().unwrap_or_default(),
        ),
        (
            "sub_indicator_lag_cd",
            deal.sub_indicator_lag_cd.clone().unwrap_or_default(),
        ),
        (
            "prepayment",
            deal.prepayment_schedule
                .iter()
                .map(|(d, a)| format!("{d},{a}"))
                .collect::<Vec<_>>()
                .join(" "),
        ),
    ]
}

fn period_str(p: cfcore::model::PeriodCd) -> String {
    match p {
        cfcore::model::PeriodCd::Months(m) => format!("{m}M"),
        cfcore::model::PeriodCd::Days(d) => format!("{d}D"),
        cfcore::model::PeriodCd::EndDate => "ENDDATE".to_string(),
    }
}

fn inspect(deals_path: &Path, deal_id: &str, export_path: Option<&Path>) -> Result<()> {
    let deals = load_deals(deals_path)?;
    let deal = deals
        .iter()
        .find(|d| d.deal_id == deal_id)
        .with_context(|| format!("сделка «{deal_id}» не найдена"))?;

    let kv = deal_to_kv(deal);

    println!();
    println!(
        "{BOLD}{CYAN}=== ИНСПЕКЦИЯ СДЕЛКИ: deal_id = {deal_id} (все {} полей формата 1) ==={RESET}",
        kv.len()
    );
    for (i, (k, v)) in kv.iter().enumerate() {
        let val_disp = if v.is_empty() {
            format!("{GRAY}(пусто){RESET}")
        } else {
            format!("{BOLD}{v}{RESET}")
        };
        println!(" [{:2}] {:<35} : {}", i + 1, k, val_disp);
    }
    println!("{BOLD}{CYAN}========================================================================{RESET}");

    if let Some(exp) = export_path {
        let mut f = BufWriter::new(File::create(exp)?);
        writeln!(f, "# Сделка {deal_id}")?;
        for (k, v) in &kv {
            writeln!(f, "{}: {}", k, v)?;
        }
        println!("Экспортировано в читаемый key-value: {}", exp.display());
    }

    Ok(())
}

fn convert(input_path: &Path, output_path: Option<&Path>) -> Result<()> {
    let file =
        File::open(input_path).with_context(|| format!("открытие {}", input_path.display()))?;
    let mut map: BTreeMap<String, String> = BTreeMap::new();
    for line in BufReader::new(file).lines() {
        let l = line?;
        let trimmed = l.trim();
        if trimmed.is_empty() || trimmed.starts_with('#') {
            continue;
        }
        if let Some((k, v)) = trimmed.split_once(':') {
            map.insert(k.trim().to_string(), v.trim().to_string());
        }
    }

    // Собираем поля в строгом порядке DEAL_COLUMNS + prepayment при наличии
    let mut row: Vec<String> = Vec::with_capacity(DEAL_COLUMNS.len() + 1);
    for col in &DEAL_COLUMNS {
        let val = map.get(*col).cloned().unwrap_or_default();
        row.push(val);
    }

    let prepay = map
        .get("prepayment")
        .or_else(|| map.get("prepayment_schedule"))
        .cloned()
        .unwrap_or_default();

    let mut cols = DEAL_COLUMNS.to_vec();
    if !prepay.is_empty() {
        cols.push("prepayment_schedule");
        row.push(prepay);
    }

    // поля вида `дата,сумма` содержат запятые — пишем через csv с кавычками
    if let Some(out) = output_path {
        let mut w = csv::Writer::from_writer(BufWriter::new(File::create(out)?));
        w.write_record(&cols)?;
        w.write_record(&row)?;
        w.flush()?;
        println!("Сохранено в CSV: {}", out.display());
    } else {
        let mut w = csv::WriterBuilder::new().from_writer(io::stdout());
        w.write_record(&row)?;
        w.flush()?;
    }
    Ok(())
}

// ==============================================================================================
// 3. Запуск и стриминг (Run & Verify)
// ==============================================================================================

fn load_deals(path: &Path) -> Result<Vec<Deal>> {
    if path == Path::new("-") {
        let stdin = io::stdin();
        let content = io::read_to_string(stdin.lock()).context("чтение stdin")?;
        parse_deals(io::Cursor::new(content)).map_err(|e| anyhow::anyhow!("{e:?}"))
    } else {
        read_deals(path).with_context(|| format!("чтение сделок {}", path.display()))
    }
}

fn verify(result_path: &Path, golden_dir: &Path, tolerance: f64) -> Result<()> {
    let result = read_cashflow(result_path)?;
    let mut failures: Vec<String> = Vec::new();
    let mut checked = 0usize;

    let entries = std::fs::read_dir(golden_dir)
        .with_context(|| format!("каталог эталонов {}", golden_dir.display()))?;
    let mut golden_paths: Vec<PathBuf> = entries
        .filter_map(|e| e.ok().map(|e| e.path()))
        .filter(|p| p.extension().is_some_and(|ext| ext == "csv"))
        .collect();
    golden_paths.sort();

    for path in &golden_paths {
        let deal_id = path
            .file_stem()
            .and_then(|s| s.to_str())
            .unwrap_or("")
            .trim_start_matches("deal_")
            .to_string();
        let golden = read_cashflow(path)?;
        let got: Vec<_> = result.iter().filter(|r| r.deal_id == deal_id).collect();
        if got.len() != golden.len() {
            failures.push(format!(
                "сделка {deal_id}: строк {} против эталона {}",
                got.len(),
                golden.len()
            ));
            continue;
        }
        let mut diffs: Vec<String> = Vec::new();
        for (g, w) in got.iter().zip(golden.iter()) {
            if g.key != w.key {
                diffs.push(format!(
                    "  строка {}: ключ {} ≠ эталону {}",
                    g.event_order, g.key, w.key
                ));
                continue;
            }
            if (g.amount - w.amount).abs() > tolerance {
                diffs.push(format!(
                    "  {}: amount {:.2} ≠ эталону {:.2}",
                    g.key, g.amount, w.amount
                ));
            }
            if (g.principal_after - w.principal_after).abs() > tolerance {
                diffs.push(format!(
                    "  {}: principal_after {:.2} ≠ эталону {:.2}",
                    g.key, g.principal_after, w.principal_after
                ));
            }
        }
        checked += 1;
        if diffs.is_empty() {
            println!("сделка {deal_id}: OK ({} строк)", golden.len());
        } else {
            failures.push(format!("сделка {deal_id}:\n{}", diffs.join("\n")));
        }
    }

    if failures.is_empty() {
        println!("Сверка пройдена: {checked} эталон(ов), допуск {tolerance:.2} ₽");
        Ok(())
    } else {
        for f in &failures {
            eprintln!("{f}");
        }
        bail!("расхождения с эталонами в {} сделках", failures.len());
    }
}

struct CashRow {
    deal_id: String,
    event_order: String,
    key: String,
    amount: f64,
    principal_after: f64,
}

fn read_cashflow(path: &Path) -> Result<Vec<CashRow>> {
    let file = File::open(path).with_context(|| format!("чтение {}", path.display()))?;
    let mut rdr = csv::Reader::from_reader(BufReader::new(file));
    let header: Vec<String> = rdr
        .headers()
        .with_context(|| format!("заголовок {}", path.display()))?
        .iter()
        .map(String::from)
        .collect();
    let idx = |name: &str| {
        header
            .iter()
            .position(|h| h == name)
            .with_context(|| format!("в {} нет колонки {name}", path.display()))
    };
    let (i_deal, i_ord, i_day, i_type, i_stream) = (
        idx("deal_id")?,
        idx("event_order")?,
        idx("payment_dttm")?,
        idx("payment_type")?,
        idx("stream")?,
    );
    let (i_amount, i_after) = (idx("amount")?, idx("principal_after")?);

    let mut rows = Vec::new();
    for rec in rdr.records() {
        let r = rec.with_context(|| format!("строка {}", path.display()))?;
        rows.push(CashRow {
            deal_id: r.get(i_deal).unwrap_or("").to_string(),
            event_order: r.get(i_ord).unwrap_or("").to_string(),
            key: format!(
                "{}|{}|{}",
                r.get(i_day).unwrap_or(""),
                r.get(i_type).unwrap_or(""),
                r.get(i_stream).unwrap_or("")
            ),
            amount: r.get(i_amount).unwrap_or("").parse().unwrap_or(f64::NAN),
            principal_after: r.get(i_after).unwrap_or("").parse().unwrap_or(f64::NAN),
        });
    }
    Ok(rows)
}

struct RunArgs {
    deals: PathBuf,
    rates: PathBuf,
    out_dir: PathBuf,
    clamp_monthly: bool,
    threads: Option<usize>,
    chunk: usize,
    shift_bp: f64,
    report_date: Option<String>,
    summary: Option<PathBuf>,
    curves: Option<PathBuf>,
    scenario: Option<String>,
    format: OutputFormat,
    behavior: Option<Arc<BehaviorModels>>,
    new_business: Option<PathBuf>,
}

fn new_business_cmd(config: &Path, report_date: &str, out: &Path) -> Result<()> {
    let report = parse_report_date(report_date)?;
    let f = File::open(config).with_context(|| format!("открытие {}", config.display()))?;
    let specs = cfcore::stress::parse_new_business(f).map_err(|e| anyhow!("{e}"))?;
    let deals = cfcore::stress::expand_new_business(report, &specs).map_err(|e| anyhow!("{e}"))?;
    let csv = cfcore::stress::deals_to_csv(&deals).map_err(|e| anyhow!("{e}"))?;
    if let Some(parent) = out.parent() {
        if !parent.as_os_str().is_empty() {
            std::fs::create_dir_all(parent)?;
        }
    }
    std::fs::write(out, csv).with_context(|| format!("запись {}", out.display()))?;
    println!(
        "Сгенерировано {} новых сделок (12 бакетов) → {}",
        deals.len(),
        out.display()
    );
    Ok(())
}

/// Сводка прогона (`--summary`).
#[derive(Serialize, Default)]
struct Summary {
    deals_read: usize,
    deals_calculated: usize,
    deals_with_errors: usize,
    warnings: usize,
    events: usize,
    threads: usize,
    chunk: usize,
    seconds: f64,
    deals_per_sec: f64,
    /// Сценарий ставок: кривая команды 2 или H3 со сдвигом.
    rates_scenario: String,
    /// H13: включены ли поведенческие модели досрочек.
    behavior_models: bool,
}

/// Сделок в одном куске пачки, который целиком считает один поток.
const PIECE: usize = 64;

/// Пул буферов кусков: поток записи возвращает записанные буферы, расчёт берёт
/// их снова — без переаллокаций и возврата памяти системе на каждом куске.
#[derive(Clone, Default)]
struct BufferPool(Arc<Mutex<Vec<Vec<u8>>>>);

impl BufferPool {
    fn take(&self) -> Vec<u8> {
        let recycled = self.0.lock().ok().and_then(|mut p| p.pop());
        let mut buf = recycled.unwrap_or_else(|| Vec::with_capacity(1 << 21));
        buf.clear();
        buf
    }

    fn give(&self, buf: Vec<u8>) {
        if let Ok(mut p) = self.0.lock() {
            if p.len() < 1024 {
                p.push(buf);
            }
        }
    }
}

/// Результат пачки: куски CSV (по `PIECE` сделок) и замечания, в порядке входа.
#[derive(Default)]
struct ChunkOut {
    pieces: Vec<Vec<u8>>,
    errors: Vec<DealError>,
    deals: usize,
    calculated: usize,
    failed: usize,
    warnings: usize,
    events: usize,
}

/// Конвейер B9: поток чтения отдаёт пачки по `chunk` сделок → пачка
/// считается и форматируется параллельно (rayon) → поток записи пишет её по
/// порядку. Очереди на одну пачку: в памяти не больше трёх пачек, сколько бы
/// сделок ни было в файле. Вывод не зависит от числа потоков.
fn run(args: &RunArgs) -> Result<()> {
    let started = Instant::now();
    let mut book = read_rates(&args.rates)
        .with_context(|| format!("чтение ставок {}", args.rates.display()))?;
    if let Some(path) = &args.curves {
        let curves = read_curves(path, args.scenario.as_deref())
            .with_context(|| format!("чтение кривых {}", path.display()))?;
        book.set_forecasts(curves);
    }
    let report_override = args
        .report_date
        .as_deref()
        .map(parse_report_date)
        .transpose()?;
    let cfg = Config {
        scenario_shift: args.shift_bp / 10_000.0,
        clamp_principal_monthly: args.clamp_monthly,
        behavior: args.behavior.clone(),
        ..Config::default()
    };
    let pool = rayon::ThreadPoolBuilder::new()
        .num_threads(args.threads.unwrap_or(0))
        .build()
        .context("пул потоков")?;
    // «-» вместо файла: сделки из stdin, кэшфлоу в stdout (errors.csv и сводка — в stderr),
    // чтобы оркестратор команды 3 гонял движок потоком без промежуточных файлов.
    let to_stdout = args.out_dir == Path::new("-");
    if !to_stdout {
        std::fs::create_dir_all(&args.out_dir)
            .with_context(|| format!("создание каталога {}", args.out_dir.display()))?;
    }
    let is_ndjson = args.format == OutputFormat::Ndjson;
    let cashflow_path = if is_ndjson {
        args.out_dir.join("cashflow.ndjson")
    } else {
        args.out_dir.join("cashflow.csv")
    };
    let errors_path = args.out_dir.join("errors.csv");

    // Чтение.
    let input: Box<dyn Read + Send> = if args.deals == Path::new("-") {
        Box::new(io::stdin())
    } else {
        Box::new(
            File::open(&args.deals)
                .with_context(|| format!("чтение сделок {}", args.deals.display()))?,
        )
    };
    let new_business_specs = match &args.new_business {
        Some(path) => {
            let f = File::open(path).with_context(|| format!("открытие {}", path.display()))?;
            let specs = cfcore::stress::parse_new_business(f).map_err(|e| anyhow!("{e}"))?;
            // проверка спецификаций до старта потоков: ошибка не должна теряться в потоке чтения
            let probe = report_override.unwrap_or_else(|| {
                NaiveDate::from_ymd_opt(2022, 8, 31).expect("валидная дата по умолчанию")
            });
            cfcore::stress::expand_new_business(probe, &specs)
                .map_err(|e| anyhow!("{}: {e}", path.display()))?;
            Some(specs)
        }
        None => None,
    };
    let mut reader = DealReader::new(BufReader::with_capacity(1 << 20, input))
        .map_err(|e| anyhow!("{}: {e:?}", args.deals.display()))?;
    let (in_tx, in_rx) = sync_channel::<Vec<Result<Deal, DealError>>>(1);
    let chunk = args.chunk;
    let read_thread = thread::spawn(move || {
        let mut inferred_report = report_override;
        loop {
            let mut batch = Vec::with_capacity(chunk);
            while batch.len() < chunk {
                match reader.next_deal() {
                    Some(mut item) => {
                        if let Ok(deal) = &mut item {
                            if let Some(d) = report_override {
                                deal.report_dttm = d;
                            }
                            if inferred_report.is_none() {
                                inferred_report = Some(deal.report_dttm);
                            }
                        }
                        batch.push(item);
                    }
                    None => break,
                }
            }
            let last = batch.len() < chunk;
            if !batch.is_empty() && in_tx.send(batch).is_err() {
                return;
            }
            if last {
                break;
            }
        }
        if let Some(specs) = new_business_specs {
            let rep = inferred_report.unwrap_or_else(|| {
                NaiveDate::from_ymd_opt(2022, 8, 31).expect("валидная дата по умолчанию")
            });
            let nb_deals = cfcore::stress::expand_new_business(rep, &specs)
                .expect("спецификации проверены до запуска");
            for nb_chunk in nb_deals.chunks(chunk) {
                let batch: Vec<Result<Deal, DealError>> =
                    nb_chunk.iter().cloned().map(Ok).collect();
                if in_tx.send(batch).is_err() {
                    break;
                }
            }
        }
    });

    // Запись.
    let (out_tx, out_rx) = sync_channel::<ChunkOut>(1);
    let buffers = BufferPool::default();
    let writer_buffers = buffers.clone();
    let cf_path = cashflow_path.clone();
    let err_path = errors_path.clone();
    let write_thread = thread::spawn(move || -> Result<Summary> {
        // Куски по ~1–2 МБ пишем в файл напрямую: лишняя копия через BufWriter
        // на десятках гигабайт стоит секунды.
        let mut out: Box<dyn Write + Send> = if to_stdout {
            Box::new(io::stdout())
        } else {
            Box::new(
                File::create(&cf_path)
                    .with_context(|| format!("создание {}", cf_path.display()))?,
            )
        };
        if !is_ndjson {
            out.write_all(CASHFLOW_HEADER.join(",").as_bytes())?;
            out.write_all(b"\n")?;
        }
        let err_out: Box<dyn Write + Send> = if to_stdout {
            Box::new(io::stderr())
        } else {
            Box::new(BufWriter::new(
                File::create(&err_path)
                    .with_context(|| format!("создание {}", err_path.display()))?,
            ))
        };
        let mut errors = csv::Writer::from_writer(err_out);
        errors.write_record(["deal_id", "severity", "code", "field", "message"])?;
        let mut sum = Summary::default();
        for c in out_rx {
            for piece in c.pieces {
                out.write_all(&piece)
                    .with_context(|| format!("запись {}", cf_path.display()))?;
                writer_buffers.give(piece);
            }
            sum.deals_read += c.deals;
            sum.deals_calculated += c.calculated;
            sum.deals_with_errors += c.failed;
            sum.warnings += c.warnings;
            sum.events += c.events;
            for e in &c.errors {
                errors
                    .write_record([&e.deal_id, e.severity.as_str(), e.code, e.field, &e.message])
                    .with_context(|| format!("запись {}", err_path.display()))?;
            }
        }
        out.flush().context("закрытие файла cashflow")?;
        errors
            .flush()
            .with_context(|| format!("запись {}", err_path.display()))?;
        Ok(sum)
    });

    // Расчёт: пачка режется на куски по PIECE сделок, каждый кусок считается и
    // форматируется в одном потоке пула в свой буфер.
    for batch in in_rx {
        let pieces: Vec<ChunkOut> = pool.install(|| {
            batch
                .par_chunks(PIECE)
                .map(|part| {
                    let mut c = ChunkOut::default();
                    let mut bytes = buffers.take();
                    for item in part {
                        c.deals += 1;
                        match item {
                            Ok(deal) => {
                                let (events, errors) = generate(deal, &book, &cfg);
                                if errors.iter().any(|e| e.severity == Severity::Error) {
                                    c.failed += 1;
                                } else {
                                    c.calculated += 1;
                                }
                                c.warnings += errors
                                    .iter()
                                    .filter(|e| e.severity == Severity::Warning)
                                    .count();
                                c.events += events.len();
                                if is_ndjson {
                                    format_deal_ndjson(&mut bytes, deal, &events);
                                } else {
                                    format_deal(&mut bytes, deal, &events);
                                }
                                c.errors.extend(errors);
                            }
                            Err(e) => {
                                c.failed += 1;
                                c.errors.push(e.clone());
                            }
                        }
                    }
                    c.pieces.push(bytes);
                    c
                })
                .collect()
        });
        let mut c = ChunkOut::default();
        for p in pieces {
            c.pieces.extend(p.pieces);
            c.errors.extend(p.errors);
            c.deals += p.deals;
            c.calculated += p.calculated;
            c.failed += p.failed;
            c.warnings += p.warnings;
            c.events += p.events;
        }
        if out_tx.send(c).is_err() {
            break;
        }
    }
    drop(out_tx);
    read_thread
        .join()
        .map_err(|_| anyhow!("поток чтения упал"))?;
    let mut sum = write_thread
        .join()
        .map_err(|_| anyhow!("поток записи упал"))??;

    sum.threads = pool.current_num_threads();
    sum.chunk = args.chunk;
    sum.seconds = started.elapsed().as_secs_f64();
    sum.deals_per_sec = sum.deals_read as f64 / sum.seconds.max(1e-9);
    sum.rates_scenario = match (&args.curves, &args.scenario) {
        (Some(p), Some(s)) => format!("кривая {} · {s}", p.display()),
        (Some(p), None) => format!("кривая {}", p.display()),
        _ => "H3: значение на дату расчёта".into(),
    };
    if args.shift_bp != 0.0 {
        sum.rates_scenario += &format!(" {:+} б.п.", args.shift_bp);
    }
    sum.behavior_models = args.behavior.is_some();
    let line = format!(
        "сделок: {} | посчитано: {} | с ошибками: {} | предупреждений: {} | событий: {} | потоков: {} | {:.2} с | {:.0} сделок/с",
        sum.deals_read,
        sum.deals_calculated,
        sum.deals_with_errors,
        sum.warnings,
        sum.events,
        sum.threads,
        sum.seconds,
        sum.deals_per_sec
    );
    if to_stdout {
        eprintln!("{line}");
    } else {
        println!("{line}");
        println!(
            "Готово: {} и {}",
            cashflow_path.display(),
            errors_path.display()
        );
    }
    if let Some(path) = &args.summary {
        let f = File::create(path).with_context(|| format!("создание {}", path.display()))?;
        serde_json::to_writer_pretty(f, &sum).context("запись сводки")?;
    }
    Ok(())
}

/// `--report-date` в формате YYYY-MM-DD.
fn parse_report_date(s: &str) -> Result<NaiveDate> {
    NaiveDate::parse_from_str(s.trim(), "%Y-%m-%d")
        .map_err(|_| anyhow!("--report-date: «{s}» не дата YYYY-MM-DD"))
}
