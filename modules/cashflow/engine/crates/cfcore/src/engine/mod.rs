//! Движки расписаний: ANN, RGM, SIMPLE + плавающая ставка и субсидия.
//!
//! Реализация следует docs/METHODOLOGY.md (ссылки § — по нему); эталон —
//! analytics/reference/cf_reference.py. Ядро — [`build_cashflow`]: чистая
//! функция без состояния, одинаковые входы дают одинаковый выход, поэтому
//! её можно звать из любого числа потоков.
//!
//! Модель начисления (§4–§5): по объединённым будущим датам событий идёт
//! курсор `cursor`; на отрезке `[cursor, p)` проценты копятся в `accrued`
//! по текущим остатку и ставке; в дату процентов `accrued` выплачивается и
//! обнуляется; репрайсинг с даты `p` меняет ставку; тело гасится по
//! алгоритму дискриминатора; последнее событие тела — `close_payment`.

pub mod ann;
pub mod behavior;
pub mod float;
pub mod rgm;
pub mod simple;
pub mod subsidy;

use std::collections::BTreeMap;

use chrono::NaiveDate;

use crate::dates;
use crate::daycount::year_fraction;
use crate::model::{
    Config, DayConvention, Deal, DealError, Discriminator, Event, PaymentType, PeriodCd, RateType,
    Severity, Stream, H12_PREPAYMENT_AFTER_SCHEDULED,
};
use crate::rates::RateBook;
use crate::validate;

/// Расчёт кэшфлоу одной сделки: клиентский поток + субсидия (§7), сортировка
/// по дате и рангу события в дату, сквозная нумерация `event_order`.
pub fn build_cashflow(deal: &Deal, rates: &RateBook, cfg: &Config) -> (Vec<Event>, Vec<DealError>) {
    let mut errors = validate::validate(deal);
    if errors.iter().any(|e| e.severity == Severity::Error) {
        return (Vec::new(), errors);
    }
    let mut events = run_timeline(deal, rates, cfg);
    if let Some(w) = duplicate_principal_warning(deal, &events) {
        errors.push(w);
    }
    events.extend(subsidy::build(deal, rates, cfg, &events));
    events.sort_by(|a, b| {
        a.payment_dttm.cmp(&b.payment_dttm).then(
            a.payment_type
                .order_rank()
                .cmp(&b.payment_type.order_rank()),
        )
    });
    for (i, e) in events.iter_mut().enumerate() {
        e.event_order = i as u32 + 1;
    }
    (events, errors)
}

/// §5.5: больше одного планового платежа тела (principal/close) в календарном
/// месяце. Досрочки не считаются — их инициирует клиент, а не график.
fn duplicate_principal_warning(deal: &Deal, events: &[Event]) -> Option<DealError> {
    use chrono::Datelike;
    let months: Vec<(i32, u32)> = events
        .iter()
        .filter(|e| {
            matches!(
                e.payment_type,
                PaymentType::PrincipalPayment | PaymentType::ClosePayment
            )
        })
        .map(|e| (e.payment_dttm.year(), e.payment_dttm.month()))
        .collect();
    let dup: Vec<(i32, u32)> = months
        .windows(2)
        .filter(|w| w[0] == w[1])
        .map(|w| w[0])
        .collect();
    let &(y, m) = dup.first()?;
    let mut uniq = dup.clone();
    uniq.dedup();
    Some(DealError {
        deal_id: deal.deal_id.clone(),
        severity: Severity::Warning,
        code: crate::model::codes::DUPLICATE_PRINCIPAL_IN_MONTH,
        field: if deal.discriminator == Discriminator::Simple {
            "principal_payment"
        } else {
            "regular_payment_rule_period_cd"
        },
        message: format!(
            "несколько платежей тела в месяце {y:04}-{m:02} (месяцев с повтором: {}); схлопывает --clamp-monthly (H11)",
            uniq.len()
        ),
    })
}

/// H11: в каждом календарном месяце остаётся одна — последняя — дата тела.
/// Вход отсортирован; дата погашения как последняя в своём месяце сохраняется.
fn keep_last_in_month(dates: Vec<NaiveDate>) -> Vec<NaiveDate> {
    use chrono::Datelike;
    let ym = |d: &NaiveDate| (d.year(), d.month());
    let mut out: Vec<NaiveDate> = Vec::with_capacity(dates.len());
    for d in dates {
        if out.last().is_some_and(|l| ym(l) == ym(&d)) {
            out.pop();
        }
        out.push(d);
    }
    out
}

// ---------- даты (§2) ----------------------------------------------------------------------

/// H6: событие ровно в дату расчёта — прошлое.
fn is_future(d: NaiveDate, deal: &Deal, cfg: &Config) -> bool {
    if cfg.event_on_report_date_is_past {
        d > deal.report_dttm
    } else {
        d >= deal.report_dttm
    }
}

/// Отсортированный список дат без дублей. Вместо `BTreeSet`: одна аллокация
/// на список — на миллионе сделок узлы дерева упирались в блокировку
/// системного аллокатора и не давали потокам работать параллельно (B10).
pub(crate) fn sorted_unique(mut v: Vec<NaiveDate>) -> Vec<NaiveDate> {
    v.sort_unstable();
    v.dedup();
    v
}

/// Все даты процентов, прошлые и будущие (§2.1): явный список → правило
/// процентов → правило тела (не ENDDATE) → даты явного графика тела;
/// всегда плюс дата погашения. Даты позже Tm отбрасываются.
fn interest_dates_all(deal: &Deal) -> Vec<NaiveDate> {
    let mut dates: Vec<NaiveDate> = if !deal.interest_payment.is_empty() {
        deal.interest_payment.clone()
    } else if deal.interest_payment_rule.period_cd.is_some() {
        dates::rule_schedule(&deal.interest_payment_rule, deal.maturity_dttm)
    } else if matches!(
        deal.regular_payment_rule.period_cd,
        Some(PeriodCd::Months(_)) | Some(PeriodCd::Days(_))
    ) {
        dates::rule_schedule(&deal.regular_payment_rule, deal.maturity_dttm)
    } else if !deal.principal_payment.is_empty() {
        deal.principal_payment.iter().map(|(d, _)| *d).collect()
    } else {
        Vec::new()
    };
    dates.push(deal.maturity_dttm);
    dates.retain(|d| *d <= deal.maturity_dttm);
    sorted_unique(dates)
}

/// Все даты тела ANN/RGM (§2.1): правило тела (ENDDATE — пусто), иначе даты
/// процентов; всегда плюс дата погашения. Явный график тела у ANN/RGM не
/// используется (словарь §1: поле только для SIMPLE).
fn principal_dates_all(deal: &Deal, interest_all: &[NaiveDate], cfg: &Config) -> Vec<NaiveDate> {
    let mut dates: Vec<NaiveDate> = match deal.regular_payment_rule.period_cd {
        Some(PeriodCd::Months(_)) | Some(PeriodCd::Days(_)) => {
            dates::rule_schedule(&deal.regular_payment_rule, deal.maturity_dttm)
        }
        Some(PeriodCd::EndDate) => Vec::new(),
        None => interest_all.to_vec(),
    };
    dates.push(deal.maturity_dttm);
    dates.retain(|d| *d <= deal.maturity_dttm);
    let dates = sorted_unique(dates);
    if cfg.clamp_principal_monthly {
        keep_last_in_month(dates)
    } else {
        dates
    }
}

/// Все даты пересмотра ставки клиента (§2.1): явный список ∪ правило.
/// Прошлые даты нужны для даты фиксинга (§6.2).
pub(crate) fn client_repricing_all(deal: &Deal) -> Vec<NaiveDate> {
    // FIXED пересматривается только по графику фиксированной ставки, как в эталоне
    if deal.rate_type_cd == RateType::Fixed {
        return sorted_unique(
            deal.repricing_dttm_rate_schedule_fixed
                .iter()
                .map(|(d, _)| *d)
                .collect(),
        );
    }
    let mut out = deal.repricing_dttm_schedule.clone();
    if deal.repricing_rule.period_cd.is_some() {
        out.extend(dates::rule_schedule(
            &deal.repricing_rule,
            deal.maturity_dttm,
        ));
    }
    sorted_unique(out)
}

// ---------- ставки (§6) --------------------------------------------------------------------

/// Значение индикатора на дату фиксинга (§6.3): история со сдвигом на лаг;
/// для дат позже даты расчёта — последнее известное на T0 + сдвиг сценария
/// (H3). Если истории для кода нет вовсе — `base_indicator_rate` из сделки
/// (Q2 открыт).
fn indicator_value(
    rates: &RateBook,
    cfg: &Config,
    report: NaiveDate,
    fixing: NaiveDate,
    code: Option<&str>,
    lag: Option<&str>,
    fallback: Option<f64>,
) -> f64 {
    let look = match lag.and_then(dates::parse_lag) {
        Some(l) => l.apply(fixing),
        None => fixing,
    };
    match code.and_then(|c| rates.get(c)) {
        Some(series) => series.fixing(look, 0, report, cfg.scenario_shift),
        None => fallback.unwrap_or(0.0),
    }
}

/// Ставка клиентского потока в момент `t` (§6): FIXED — график фиксированной
/// части или `interest_rate` (без floor/cap, как в эталоне); FLOAT —
/// индикатор на дате фиксинга (последний пересмотр ≤ t, но не раньше даты
/// сделки) плюс маржа, затем floor/cap. Возвращает (ставка, индикатор).
fn client_leg_at(
    deal: &Deal,
    rates: &RateBook,
    cfg: &Config,
    repricing_all: &[NaiveDate],
    t: NaiveDate,
) -> (f64, Option<f64>) {
    let deal_date = deal.deal_dttm.unwrap_or(deal.report_dttm);
    let spread_at = |t: NaiveDate| {
        deal.repricing_dttm_rate_schedule_fixed
            .iter()
            .rev()
            .find(|(d, _)| *d <= t)
            .map(|(_, r)| *r)
            .unwrap_or(deal.interest_rate)
    };
    match deal.rate_type_cd {
        RateType::Fixed => (spread_at(t), None),
        RateType::Float => {
            let fixing = repricing_all
                .iter()
                .rev()
                .find(|d| **d <= t)
                .copied()
                .unwrap_or(deal_date)
                .max(deal_date);
            let base = indicator_value(
                rates,
                cfg,
                deal.report_dttm,
                fixing,
                deal.base_indicator.as_deref(),
                deal.indicator_lag_cd.as_deref(),
                deal.base_indicator_rate,
            );
            (
                float::clamp_rate(
                    base + spread_at(t),
                    deal.floor_limit_interest_rate,
                    deal.cap_limit_interest_rate,
                ),
                Some(base),
            )
        }
    }
}

/// Проценты с начала периода до даты расчёта (§4.2): отрезки режутся
/// пересмотрами ставки внутри периода, ставка каждого — фиксинг на его начало.
fn accrue_past(
    deal: &Deal,
    repricing_all: &[NaiveDate],
    leg_at: &dyn Fn(NaiveDate) -> (f64, Option<f64>),
    start: NaiveDate,
    balance: f64,
) -> f64 {
    let report = deal.report_dttm;
    let mut points: Vec<NaiveDate> = vec![start, report];
    points.extend(
        repricing_all
            .iter()
            .copied()
            .filter(|d| *d > start && *d < report),
    );
    points.sort();
    points.dedup();
    let mut total = 0.0;
    for w in 0..points.len().saturating_sub(1) {
        total += balance
            * leg_at(points[w]).0
            * year_fraction(points[w], points[w + 1], deal.day_convention_cd);
    }
    total
}

// ---------- аннуитет (§5.1, H7) ------------------------------------------------------------

/// Длина периода тела в месяцах для ставки периода аннуитета.
fn period_months(deal: &Deal) -> f64 {
    match deal.regular_payment_rule.period_cd {
        Some(PeriodCd::Months(m)) => f64::from(m),
        Some(PeriodCd::Days(d)) => f64::from(d) * 12.0 / 365.0,
        _ => 1.0,
    }
}

/// `A = B · i / (1 − (1+i)^(−n))`, ставка периода `i = r · m / 12` (H7).
fn annuity(balance: f64, annual_rate: f64, months: f64, n: usize) -> f64 {
    let i = annual_rate * months / 12.0;
    if n == 0 {
        return balance;
    }
    if i == 0.0 {
        return balance / f64::from(u32::try_from(n).unwrap_or(u32::MAX));
    }
    let n = n as f64;
    balance * i / (1.0 - (1.0 + i).powf(-n))
}

// ---------- проход по сделке (§5) ----------------------------------------------------------

#[allow(clippy::too_many_arguments)] // конструктор события, зеркалит emit эталона
fn mk_event(
    day: NaiveDate,
    ptype: PaymentType,
    stream: Stream,
    amount: f64,
    before: f64,
    after: f64,
    rate: f64,
    base: Option<f64>,
    acc: Option<(NaiveDate, NaiveDate)>,
    conv: DayConvention,
) -> Event {
    Event {
        event_order: 0,
        payment_dttm: day,
        payment_type: ptype,
        stream,
        amount,
        principal_before: before,
        principal_after: after,
        rate: Some(rate),
        base_rate: base,
        accrual_start_dttm: acc.map(|(a, _)| a),
        accrual_end_dttm: acc.map(|(_, b)| b),
        accrual_days: acc.map(|(a, b)| (b - a).num_days()),
        year_frac: acc.map(|(a, b)| year_fraction(a, b, conv)),
    }
}

/// Клиентский поток сделки — общий цикл для ANN/RGM/SIMPLE (§5).
fn run_timeline(deal: &Deal, rates: &RateBook, cfg: &Config) -> Vec<Event> {
    let report = deal.report_dttm;
    let maturity = deal.maturity_dttm;
    let deal_date = deal.deal_dttm.unwrap_or(report);
    let conv = deal.day_convention_cd;
    let tau = |a: NaiveDate, b: NaiveDate| year_fraction(a, b, conv);
    let mut balance = deal.current_principal_amt; // со знаком сделки
    if balance == 0.0 {
        return Vec::new(); // §5: нулевой остаток — событий нет
    }

    // 1. Даты.
    let interest_all = interest_dates_all(deal);
    let interest_future: Vec<NaiveDate> = interest_all
        .iter()
        .copied()
        .filter(|d| is_future(*d, deal, cfg))
        .collect();
    let accrual_start = interest_all
        .iter()
        .copied()
        .rfind(|d| !is_future(*d, deal, cfg))
        .unwrap_or(deal_date);

    let repricing_all = client_repricing_all(deal);
    let repricing_future: Vec<NaiveDate> = repricing_all
        .iter()
        .copied()
        .filter(|d| is_future(*d, deal, cfg) && *d < maturity)
        .collect();

    let mut planned: BTreeMap<NaiveDate, f64> = BTreeMap::new();
    let principal_future: Vec<NaiveDate> = match deal.discriminator {
        Discriminator::Simple => {
            for (d, a) in &deal.principal_payment {
                if is_future(*d, deal, cfg) {
                    *planned.entry(*d).or_insert(0.0) += a;
                }
            }
            let mut dates: Vec<NaiveDate> =
                planned.keys().copied().filter(|d| *d <= maturity).collect();
            dates.push(maturity);
            let dates = sorted_unique(dates);
            if cfg.clamp_principal_monthly {
                // H11: суммы дат, выпавших из месяца, переходят на оставшуюся дату
                let kept = keep_last_in_month(dates);
                let mut merged: BTreeMap<NaiveDate, f64> = BTreeMap::new();
                for (d, a) in std::mem::take(&mut planned) {
                    let to = kept[kept.partition_point(|k| *k < d).min(kept.len() - 1)];
                    *merged.entry(to).or_insert(0.0) += a;
                }
                planned = merged;
                kept
            } else {
                dates
            }
        }
        _ => principal_dates_all(deal, &interest_all, cfg)
            .into_iter()
            .filter(|d| is_future(*d, deal, cfg))
            .collect(),
    };
    if principal_future.is_empty() {
        return Vec::new();
    }

    let mut prepay_map: BTreeMap<NaiveDate, f64> = BTreeMap::new();
    for (d, a) in &deal.prepayment_schedule {
        if is_future(*d, deal, cfg) && *a > 0.0 {
            *prepay_map.entry(*d).or_insert(0.0) += a;
        }
    }
    // H13: модель досрочек — только если явного графика досрочек нет
    let behavior_smm = match &cfg.behavior {
        Some(models)
            if deal.discriminator != Discriminator::Simple
                && deal.prepayment_schedule.is_empty() =>
        {
            models.monthly_rate(deal)
        }
        _ => None,
    };
    let mut behavior_prev = report.max(deal_date);

    // 2. Состояние на дату расчёта (§4.2, §6.2).
    let (mut rate, mut base) = client_leg_at(deal, rates, cfg, &repricing_all, report);
    let leg_at = |t: NaiveDate| client_leg_at(deal, rates, cfg, &repricing_all, t);

    let mut accrued = 0.0;
    let mut cursor = match deal.accrued_interest {
        Some(v) => {
            // Q13: поле задано — это накопленные проценты на T0 (со знаком)
            accrued = v.abs() * 1.0_f64.copysign(balance);
            report.max(accrual_start)
        }
        None => accrual_start, // досчитаем с начала периода по ставкам того времени
    };
    if cursor < report {
        accrued += accrue_past(deal, &repricing_all, &leg_at, cursor, balance);
        cursor = report;
    }
    let mut last_interest = accrual_start;

    let months = period_months(deal);
    let n_left = principal_future.len();
    let mut ann_payment = if deal.discriminator == Discriminator::Ann {
        annuity(balance, rate, months, n_left)
    } else {
        0.0
    };
    let mut rgm_share = if deal.discriminator == Discriminator::Rgm && n_left > 0 {
        balance / n_left as f64
    } else {
        0.0
    };

    // 3. Проход по объединённым будущим датам событий.
    let points = sorted_unique(
        interest_future
            .iter()
            .chain(principal_future.iter())
            .chain(repricing_future.iter())
            .chain(prepay_map.keys())
            .copied()
            .collect(),
    );
    let mut events: Vec<Event> = Vec::with_capacity(points.len() * 2 + 2);
    let mut rate_used: f64;
    let mut base_used: Option<f64>;

    // Досрочка в дату p (H10). Её место относительно планового тела того же
    // дня задаёт H12, поэтому шаг вызывается из двух точек цикла.
    macro_rules! prepay_step {
        ($p:ident) => {
            let model_raw = match behavior_smm {
                Some(smm) if $p < maturity && interest_future.binary_search(&$p).is_ok() => {
                    let months = (($p - behavior_prev).num_days() as f64) * 12.0 / 365.0;
                    behavior_prev = $p;
                    Some(balance.abs() * behavior::period_share(smm, months))
                }
                _ => None,
            };
            if let Some(prepay_raw) = prepay_map.get(&$p).copied().or(model_raw) {
                let amount = f64::max(0.0, f64::min(prepay_raw.abs(), balance.abs()))
                    * (1.0_f64.copysign(balance));
                if amount.abs() > 1e-9 {
                    let closes = (balance - amount).abs() < 1e-9;
                    let after = if closes { 0.0 } else { balance - amount };
                    events.push(mk_event(
                        $p,
                        PaymentType::Prepayment,
                        Stream::Client,
                        amount,
                        balance,
                        after,
                        rate_used,
                        base_used,
                        None,
                        conv,
                    ));
                    balance = after;

                    if closes && accrued != 0.0 {
                        events.push(mk_event(
                            $p,
                            PaymentType::InterestPayment,
                            Stream::Client,
                            accrued,
                            balance,
                            balance,
                            rate_used,
                            base_used,
                            Some((last_interest, $p)),
                            conv,
                        ));
                        accrued = 0.0;
                    }

                    // оставшиеся даты тела: плановая дата p входит в них, только
                    // если её платёж ещё впереди (досрочка раньше тела, !H12)
                    let n_rem = principal_future
                        .iter()
                        .filter(|d| **d > $p || (!H12_PREPAYMENT_AFTER_SCHEDULED && **d == $p))
                        .count();
                    if deal.discriminator == Discriminator::Ann && n_rem > 0 {
                        ann_payment = annuity(balance, rate, months, n_rem);
                    } else if deal.discriminator == Discriminator::Rgm && n_rem > 0 {
                        rgm_share = balance / n_rem as f64;
                    }

                    if balance == 0.0 {
                        break;
                    }
                }
            }
        };
    }

    for p in points {
        // 3.1 начисление на отрезке [cursor, p)
        accrued += balance * rate * tau(cursor, p);
        rate_used = rate;
        base_used = base;
        cursor = p;

        // 3.2 пересмотр: новая ставка действует с даты p
        let mut repriced = false;
        if repricing_future.binary_search(&p).is_ok() {
            (rate, base) = client_leg_at(deal, rates, cfg, &repricing_all, p);
            events.push(mk_event(
                p,
                PaymentType::Repricing,
                Stream::Client,
                0.0,
                balance,
                balance,
                rate,
                base,
                None,
                conv,
            ));
            repriced = true;
        }

        // 3.3 проценты за период (last_interest, p]
        let mut interest_paid = 0.0;
        if interest_future.binary_search(&p).is_ok() {
            interest_paid = accrued;
            events.push(mk_event(
                p,
                PaymentType::InterestPayment,
                Stream::Client,
                accrued,
                balance,
                balance,
                rate_used,
                base_used,
                Some((last_interest, p)),
                conv,
            ));
            accrued = 0.0;
            last_interest = p;
        }

        // 3.4 досрочное погашение до планового тела (H12 выключена)
        if !H12_PREPAYMENT_AFTER_SCHEDULED {
            prepay_step!(p);
        }

        // 3.5 погашение тела
        if principal_future.binary_search(&p).is_ok() {
            let is_last = p == *principal_future.last().expect("список тела непустой");
            let raw = if is_last {
                balance
            } else {
                match deal.discriminator {
                    // платёж не покрыл проценты — тело не гасится (знак против остатка)
                    Discriminator::Ann => {
                        let a = ann_payment - interest_paid;
                        if a * balance < 0.0 {
                            0.0
                        } else {
                            a
                        }
                    }
                    Discriminator::Rgm => rgm_share,
                    Discriminator::Simple => planned.get(&p).copied().unwrap_or(0.0),
                }
            };
            // не гасим больше остатка и не «выдаём» тело обратно
            let amount =
                f64::max(0.0, f64::min(raw.abs(), balance.abs())) * (1.0_f64.copysign(balance));
            let closes = is_last || (balance - amount).abs() < 1e-9;
            // нулевое плановое тело (ANN не покрыл проценты) не выводим, как в эталоне
            if closes || amount != 0.0 {
                // тело гасится в дату без процентов — хвост периода платим здесь (§4.3)
                if closes && !interest_future.contains(&p) && accrued != 0.0 {
                    events.push(mk_event(
                        p,
                        PaymentType::InterestPayment,
                        Stream::Client,
                        accrued,
                        balance,
                        balance,
                        rate_used,
                        base_used,
                        Some((last_interest, p)),
                        conv,
                    ));
                    accrued = 0.0;
                }
                let ptype = if closes {
                    PaymentType::ClosePayment
                } else {
                    PaymentType::PrincipalPayment
                };
                let after = if closes { 0.0 } else { balance - amount };
                events.push(mk_event(
                    p,
                    ptype,
                    Stream::Client,
                    amount,
                    balance,
                    after,
                    rate,
                    base,
                    None,
                    conv,
                ));
                balance = if closes { 0.0 } else { balance - amount };
                if balance == 0.0 {
                    break;
                }
            }
        }

        // 3.5а досрочное погашение после планового тела (H12)
        if H12_PREPAYMENT_AFTER_SCHEDULED {
            prepay_step!(p);
        }

        // 3.6 ANN: пересчёт платежа после пересмотра ставки (H7)
        if deal.discriminator == Discriminator::Ann && repriced {
            let n = principal_future.iter().filter(|d| **d > p).count();
            ann_payment = annuity(balance, rate, months, n);
        }
    }

    events
}

/// Общие хелперы тестов движков (base_deal меняется в каждом тесте).
#[cfg(test)]
pub(crate) mod testing {
    use super::*;
    use crate::model::PaymentRule;

    pub(crate) fn d(s: &str) -> NaiveDate {
        NaiveDate::parse_from_str(s, "%Y-%m-%d").unwrap()
    }

    /// Минимальная корректная рублёвая FIXED-сделка; тесты меняют поля.
    pub(crate) fn base_deal() -> Deal {
        Deal {
            report_dttm: d("2022-08-31"),
            discriminator: Discriminator::Simple,
            deal_id: "T".into(),
            currency_id: "RUB".into(),
            start_principal_amt: None,
            current_principal_amt: 1_000_000.0,
            deal_dttm: None,
            maturity_dttm: d("2022-12-31"),
            rate_type_cd: RateType::Fixed,
            interest_rate: 0.12,
            base_indicator_rate: None,
            base_indicator: None,
            day_convention_cd: DayConvention::Act365,
            accrued_interest: None,
            cap_limit_interest_rate: None,
            floor_limit_interest_rate: None,
            interest_payment_rule: PaymentRule::default(),
            regular_payment_rule: PaymentRule::default(),
            repricing_rule: PaymentRule::default(),
            interest_payment: Vec::new(),
            principal_payment: Vec::new(),
            repricing_dttm_schedule: Vec::new(),
            repricing_dttm_rate_schedule: Vec::new(),
            repricing_dttm_rate_schedule_fixed: Vec::new(),
            product: None,
            behavior_model_cd: None,
            sub_rate_type_cd: None,
            sub_interest_rate: None,
            sub_float_indicator: None,
            sub_payment_rule: PaymentRule::default(),
            sub_repricing_rule: PaymentRule::default(),
            sub_cap_limit_interest_rate: None,
            sub_floor_limit_interest_rate: None,
            sub_coeff_index: None,
            sub_repricing_rule_first_event_flg: None,
            deal_report_dttm: None,
            indicator_lag_cd: None,
            sub_indicator_lag_cd: None,
            prepayment_schedule: Vec::new(),
        }
    }

    pub(crate) fn cfg() -> Config {
        Config::default()
    }
}

#[cfg(test)]
mod tests {
    use super::testing::{base_deal as deal, cfg, d};
    use super::*;
    use crate::model::PaymentRule;

    #[test]
    fn simple_segments_gap_close_and_accrued() {
        let mut dl = deal();
        dl.accrued_interest = Some(1000.0);
        dl.interest_payment = vec![d("2022-09-30"), d("2022-10-31"), d("2022-11-30")];
        // график покрывает 400 тыс. из 1 млн — добор 600 тыс. в close (H9)
        dl.principal_payment = vec![(d("2022-11-15"), 400_000.0)];

        let (events, errs) = build_cashflow(&dl, &RateBook::new(), &cfg());
        assert!(errs
            .iter()
            .any(|e| e.code == crate::model::codes::SCHEDULE_SUM_MISMATCH));

        let close = |days: f64, bal: f64| bal * 0.12 * days / 365.0;
        // 1: 30.09 — накопленные + начисление на 1 млн за 30 дней
        assert_eq!(events[0].payment_dttm, d("2022-09-30"));
        assert!((events[0].amount - (close(30.0, 1_000_000.0) + 1000.0)).abs() < 1e-6);
        // 2: 31.10 — 31 день на 1 млн
        assert!((events[1].amount - close(31.0, 1_000_000.0)).abs() < 1e-6);
        // 3: 15.11 — тело 400 тыс.
        assert_eq!(events[2].payment_type, PaymentType::PrincipalPayment);
        assert!((events[2].amount - 400_000.0).abs() < 1e-9);
        // 4: 30.11 — секции: 15 дней на 1 млн + 15 дней на 600 тыс.
        assert!(
            (events[3].amount - (close(15.0, 1_000_000.0) + close(15.0, 600_000.0))).abs() < 1e-6
        );
        assert_eq!(events[3].accrual_start_dttm, Some(d("2022-10-31")));
        assert_eq!(events[3].principal_before, 600_000.0);
        // 5–6: Tm — проценты за хвост (31 день на 600 тыс.) и close
        assert_eq!(events[4].payment_type, PaymentType::InterestPayment);
        assert!((events[4].amount - close(31.0, 600_000.0)).abs() < 1e-6);
        assert_eq!(events[5].payment_type, PaymentType::ClosePayment);
        assert!((events[5].amount - 600_000.0).abs() < 1e-9);
        assert_eq!(events[5].principal_after, 0.0);
        let body: f64 = events
            .iter()
            .filter(|e| e.payment_type != PaymentType::InterestPayment)
            .map(|e| e.amount)
            .sum();
        assert!((body - 1_000_000.0).abs() < 1e-6);
    }

    #[test]
    fn rgm_equal_shares_with_close() {
        let mut dl = deal();
        dl.discriminator = Discriminator::Rgm;
        dl.current_principal_amt = 900_000.0;
        dl.interest_rate = 0.0365;
        dl.maturity_dttm = d("2022-11-30");
        let grid = crate::model::PaymentRule {
            start_dttm: Some(d("2022-07-30")),
            period_cd: dates::parse_period_cd("1M"),
            day_num: Some(30),
        };
        dl.regular_payment_rule = grid.clone();
        dl.interest_payment_rule = grid;

        let (events, errs) = build_cashflow(&dl, &RateBook::new(), &cfg());
        assert!(errs.is_empty(), "{errs:?}");
        // сетка от якоря: 30.09, 30.10, 30.11 = 3 равные доли по 300 тыс.
        let shares: Vec<&Event> = events
            .iter()
            .filter(|e| e.payment_type != PaymentType::InterestPayment)
            .collect();
        assert_eq!(shares.len(), 3);
        for s in &shares {
            assert!((s.amount - 300_000.0).abs() < 1e-9);
        }
        let ints: Vec<&Event> = events
            .iter()
            .filter(|e| e.payment_type == PaymentType::InterestPayment)
            .collect();
        assert!(
            (ints[0].amount - 900_000.0 * 0.0365 * 31.0 / 365.0).abs() < 1e-6,
            "период с 30.08 (последняя прошлая дата процентов) — 31 день"
        );
        assert!((ints[1].amount - 600_000.0 * 0.0365 * 30.0 / 365.0).abs() < 1e-6);
        assert!((ints[2].amount - 300_000.0 * 0.0365 * 31.0 / 365.0).abs() < 1e-6);
        assert_eq!(
            events.last().unwrap().payment_type,
            PaymentType::ClosePayment
        );
        assert_eq!(events.last().unwrap().principal_after, 0.0);
    }

    #[test]
    fn deposit_negative_amounts() {
        let mut dl = deal();
        dl.current_principal_amt = -500_000.0;
        dl.interest_rate = 0.1;
        dl.maturity_dttm = d("2022-10-31");

        let (events, _) = build_cashflow(&dl, &RateBook::new(), &cfg());
        assert_eq!(events.len(), 2);
        assert!(
            events.iter().all(|e| e.amount < 0.0),
            "депозит: суммы со знаком минус"
        );
        assert_eq!(events[0].payment_type, PaymentType::InterestPayment);
        assert!((events[0].amount + 500_000.0 * 0.1 * 61.0 / 365.0).abs() < 1e-6);
        assert_eq!(events[1].payment_type, PaymentType::ClosePayment);
        assert!((events[1].amount + 500_000.0).abs() < 1e-9);
        assert_eq!(events[1].principal_after, 0.0);
    }

    #[test]
    fn event_on_report_date_is_past() {
        let mut dl = deal();
        dl.maturity_dttm = d("2022-10-31");
        dl.interest_payment = vec![d("2022-08-31")]; // ровно в дату расчёта (H6)

        let (events, _) = build_cashflow(&dl, &RateBook::new(), &cfg());
        assert!(events.iter().all(|e| e.payment_dttm > dl.report_dttm));
        assert_eq!(events.len(), 2); // проценты за хвост + close
    }

    #[test]
    fn overpaid_schedule_is_capped_and_closes_early() {
        let mut dl = deal();
        dl.maturity_dttm = d("2022-12-31");
        // график больше остатка (кейс сделки 20): платим сколько осталось,
        // остаток исчерпывается — close раньше Tm, остальные даты отбрасываются
        dl.principal_payment = vec![(d("2022-10-31"), 600_000.0), (d("2022-12-31"), 600_000.0)];

        let (events, _) = build_cashflow(&dl, &RateBook::new(), &cfg());
        let body: f64 = events
            .iter()
            .filter(|e| e.payment_type != PaymentType::InterestPayment)
            .map(|e| e.amount)
            .sum();
        assert!((body - 1_000_000.0).abs() < 1e-6, "собрано ровно остаток");
        let last = events.last().unwrap();
        assert_eq!(last.payment_type, PaymentType::ClosePayment);
        assert!((last.amount - 400_000.0).abs() < 1e-6);
        assert_eq!(last.principal_after, 0.0);
    }

    #[test]
    fn float_repricing_via_lag_uses_real_history() {
        let mut dl = deal();
        dl.rate_type_cd = RateType::Float;
        dl.interest_rate = 0.02; // маржа
        dl.base_indicator = Some("CBKEY1M".into());
        dl.indicator_lag_cd = Some("-2M".into());
        dl.maturity_dttm = d("2022-12-31");
        dl.interest_payment = vec![d("2022-09-30"), d("2022-10-31")];
        dl.repricing_dttm_schedule = vec![d("2022-09-15")];
        // история: до 01.06 — 0.095, с 10.07 — 0.11. Лаг -2M: стартовый
        // фиксинг (31.08) смотрит на 30.06 -> 0.095; репрайсинг 15.09
        // смотрит на 15.07 -> уже 0.11
        let mut book = RateBook::new();
        book.insert(crate::rates::RateSeries::new(
            "CBKEY1M",
            vec![(d("2022-06-01"), 0.095), (d("2022-07-10"), 0.11)],
        ));

        let (events, _) = build_cashflow(&dl, &book, &cfg());
        let repr: Vec<&Event> = events
            .iter()
            .filter(|e| e.payment_type == PaymentType::Repricing)
            .collect();
        assert_eq!(repr.len(), 1);
        assert_eq!(repr[0].payment_dttm, d("2022-09-15"));
        assert_eq!(repr[0].amount, 0.0);
        assert_eq!(repr[0].rate, Some(0.13)); // 0.11 + 0.02
        assert_eq!(repr[0].base_rate, Some(0.11));

        let ints: Vec<&Event> = events
            .iter()
            .filter(|e| e.payment_type == PaymentType::InterestPayment)
            .collect();
        assert_eq!(ints.len(), 3, "30.09, 31.10 и Tm 31.12");
        let want0 = 1_000_000.0 * (0.115 * 15.0 / 365.0 + 0.13 * 15.0 / 365.0);
        assert!((ints[0].amount - want0).abs() < 1e-6);
        assert_eq!(ints[0].rate, Some(0.13)); // ставка последнего отрезка периода
        assert_eq!(ints[0].base_rate, Some(0.11));
        assert!((ints[1].amount - 1_000_000.0 * 0.13 * 31.0 / 365.0).abs() < 1e-6);
    }

    #[test]
    fn float_margin_schedule_overrides_margin() {
        let mut dl = deal();
        dl.rate_type_cd = RateType::Float;
        dl.interest_rate = 0.02;
        dl.base_indicator = Some("CBKEY1M".into());
        dl.base_indicator_rate = Some(0.08); // истории нет — значение из сделки
        dl.maturity_dttm = d("2022-12-31");
        dl.interest_payment = vec![d("2022-10-31"), d("2022-11-30")];
        dl.repricing_dttm_rate_schedule_fixed = vec![(d("2022-11-01"), 0.05)];
        dl.repricing_dttm_schedule = vec![d("2022-11-01")];

        let (events, _) = build_cashflow(&dl, &RateBook::new(), &cfg());
        let repr: Vec<&Event> = events
            .iter()
            .filter(|e| e.payment_type == PaymentType::Repricing)
            .collect();
        assert_eq!(repr.len(), 1);
        assert_eq!(repr[0].rate, Some(0.13)); // 0.08 + 0.05

        let ints: Vec<&Event> = events
            .iter()
            .filter(|e| e.payment_type == PaymentType::InterestPayment)
            .collect();
        assert!((ints[0].amount - 1_000_000.0 * 0.10 * 61.0 / 365.0).abs() < 1e-6);
        assert_eq!(ints[0].rate, Some(0.10));
        // 30.11: 1 день по 0.10 + 29 дней по 0.13
        let want1 = 1_000_000.0 * (0.10 * 1.0 / 365.0 + 0.13 * 29.0 / 365.0);
        assert!((ints[1].amount - want1).abs() < 1e-6);
        assert_eq!(ints[1].rate, Some(0.13));
    }

    #[test]
    fn fixed_rate_schedule_changes_fixed_rate() {
        let mut dl = deal();
        dl.interest_rate = 0.09;
        dl.maturity_dttm = d("2022-12-31");
        dl.interest_payment = vec![d("2022-10-31"), d("2022-11-30")];
        // FIXED-сделка с графиком ставки (кейс сделки 44): с 15.10 ставка 0.12
        dl.repricing_dttm_rate_schedule_fixed = vec![(d("2022-10-15"), 0.12)];
        dl.repricing_dttm_schedule = vec![d("2022-10-15")];

        let (events, _) = build_cashflow(&dl, &RateBook::new(), &cfg());
        let repr: Vec<&Event> = events
            .iter()
            .filter(|e| e.payment_type == PaymentType::Repricing)
            .collect();
        assert_eq!(repr.len(), 1);
        assert_eq!(repr[0].rate, Some(0.12));
        assert_eq!(repr[0].base_rate, None, "у FIXED нет индикатора");

        let ints: Vec<&Event> = events
            .iter()
            .filter(|e| e.payment_type == PaymentType::InterestPayment)
            .collect();
        // 31.10: 45 дней по 0.09 + 16 дней по 0.12
        let want = 1_000_000.0 * (0.09 * 45.0 / 365.0 + 0.12 * 16.0 / 365.0);
        assert!((ints[0].amount - want).abs() < 1e-6);
        assert!((ints[1].amount - 1_000_000.0 * 0.12 * 30.0 / 365.0).abs() < 1e-6);
    }

    #[test]
    fn prepayment_reduces_balance_and_recalculates_annuity() {
        let mut dl = deal();
        dl.discriminator = Discriminator::Ann;
        dl.interest_rate = 0.12;
        dl.maturity_dttm = d("2023-08-31");
        dl.regular_payment_rule = PaymentRule {
            start_dttm: Some(d("2022-08-31")),
            period_cd: Some(PeriodCd::Months(1)),
            day_num: Some(-1),
        };
        dl.prepayment_schedule = vec![(d("2022-11-15"), 300_000.0)];

        let (events, _) = build_cashflow(&dl, &RateBook::new(), &cfg());
        let prepay: Vec<&Event> = events
            .iter()
            .filter(|e| e.payment_type == PaymentType::Prepayment)
            .collect();
        assert_eq!(prepay.len(), 1);
        assert_eq!(prepay[0].payment_dttm, d("2022-11-15"));
        assert_eq!(prepay[0].amount, 300_000.0);
        assert!(
            (prepay[0].principal_after - (prepay[0].principal_before - 300_000.0)).abs() < 1e-6
        );

        let last = events.last().unwrap();
        assert_eq!(last.principal_after, 0.0);
    }

    #[test]
    fn prepayment_on_principal_date_keeps_maturity_close() {
        // Досрочка в плановую дату тела (20-е): RGM и ANN должны закрыться в дату
        // погашения, а не на период раньше (баг: доля делилась на даты строго после p).
        for disc in [Discriminator::Rgm, Discriminator::Ann] {
            let mut dl = deal();
            dl.discriminator = disc;
            dl.interest_rate = 0.12;
            dl.maturity_dttm = d("2023-04-30");
            dl.regular_payment_rule = PaymentRule {
                start_dttm: Some(d("2022-01-20")),
                period_cd: Some(PeriodCd::Months(1)),
                day_num: Some(20),
            };
            dl.prepayment_schedule = vec![(d("2022-11-20"), 250_000.0)];

            let (events, _) = build_cashflow(&dl, &RateBook::new(), &cfg());
            let close: Vec<&Event> = events
                .iter()
                .filter(|e| e.payment_type == PaymentType::ClosePayment)
                .collect();
            assert_eq!(close.len(), 1, "{disc:?}");
            assert_eq!(close[0].payment_dttm, d("2023-04-30"), "{disc:?}");
            let body: Vec<&Event> = events
                .iter()
                .filter(|e| e.payment_type == PaymentType::PrincipalPayment)
                .collect();
            assert!(
                body.iter().all(|e| e.amount > 0.0),
                "{disc:?}: нулевые платежи тела"
            );
            let total: f64 = events
                .iter()
                .filter(|e| {
                    matches!(
                        e.payment_type,
                        PaymentType::PrincipalPayment
                            | PaymentType::Prepayment
                            | PaymentType::ClosePayment
                    )
                })
                .map(|e| e.amount)
                .sum();
            assert!((total - dl.current_principal_amt).abs() < 1e-6, "{disc:?}");
        }
    }

    #[test]
    fn clamp_principal_monthly_removes_duplicate_in_maturity_month() {
        use chrono::Datelike;
        let mut dl = deal();
        dl.discriminator = Discriminator::Rgm;
        dl.maturity_dttm = d("2023-04-30");
        dl.regular_payment_rule = PaymentRule {
            start_dttm: Some(d("2022-08-20")),
            period_cd: Some(PeriodCd::Months(1)),
            day_num: Some(20),
        };

        let (ev_unclamped, _) = build_cashflow(&dl, &RateBook::new(), &cfg());
        let april_unclamped: Vec<_> = ev_unclamped
            .iter()
            .filter(|e| {
                matches!(
                    e.payment_type,
                    PaymentType::PrincipalPayment | PaymentType::ClosePayment
                ) && e.payment_dttm.month() == 4
                    && e.payment_dttm.year() == 2023
            })
            .collect();
        assert_eq!(april_unclamped.len(), 2);

        let mut c = cfg();
        c.clamp_principal_monthly = true;
        let (ev_clamped, _) = build_cashflow(&dl, &RateBook::new(), &c);
        let april_clamped: Vec<_> = ev_clamped
            .iter()
            .filter(|e| {
                matches!(
                    e.payment_type,
                    PaymentType::PrincipalPayment | PaymentType::ClosePayment
                ) && e.payment_dttm.month() == 4
                    && e.payment_dttm.year() == 2023
            })
            .collect();
        assert_eq!(april_clamped.len(), 1);
        assert_eq!(april_clamped[0].payment_dttm, d("2023-04-30"));
        assert_eq!(april_clamped[0].payment_type, PaymentType::ClosePayment);
        assert_eq!(ev_clamped.last().unwrap().principal_after, 0.0);
    }

    fn monthly_rgm(maturity: &str) -> Deal {
        let mut dl = deal();
        dl.discriminator = Discriminator::Rgm;
        dl.maturity_dttm = d(maturity);
        dl.regular_payment_rule = PaymentRule {
            start_dttm: Some(d("2022-08-20")),
            period_cd: Some(PeriodCd::Months(1)),
            day_num: Some(20),
        };
        dl
    }

    #[test]
    fn h12_prepayment_after_scheduled_principal_same_day() {
        let mut dl = monthly_rgm("2023-04-30");
        let (plain, _) = build_cashflow(&dl, &RateBook::new(), &cfg());
        dl.prepayment_schedule = vec![(d("2022-11-20"), 100_000.0)];
        let (ev, _) = build_cashflow(&dl, &RateBook::new(), &cfg());
        let day: Vec<&Event> = ev
            .iter()
            .filter(|e| e.payment_dttm == d("2022-11-20"))
            .collect();
        let pos = |t: PaymentType| day.iter().position(|e| e.payment_type == t).unwrap();
        assert!(pos(PaymentType::PrincipalPayment) < pos(PaymentType::Prepayment));
        // плановое тело дня — по старой доле: досрочка его не трогает
        let planned = |ev: &[Event]| {
            ev.iter()
                .find(|e| {
                    e.payment_dttm == d("2022-11-20")
                        && e.payment_type == PaymentType::PrincipalPayment
                })
                .unwrap()
                .amount
        };
        assert!((planned(&ev) - planned(&plain)).abs() < 1e-9);
        // остаток после досрочки делится на даты строго позже 20.11: 12.20 … 04.20 + 04.30
        let pre = day[pos(PaymentType::Prepayment)];
        let next = ev
            .iter()
            .find(|e| {
                e.payment_dttm == d("2022-12-20") && e.payment_type == PaymentType::PrincipalPayment
            })
            .unwrap();
        assert!((next.amount - pre.principal_after / 6.0).abs() < 1e-6);
    }

    #[test]
    fn duplicate_principal_in_month_warning_ignores_prepayments() {
        let (_, errs) = build_cashflow(&monthly_rgm("2023-04-30"), &RateBook::new(), &cfg());
        assert!(errs.iter().any(
            |e| e.code == crate::model::codes::DUPLICATE_PRINCIPAL_IN_MONTH
                && e.severity == Severity::Warning
                && e.message.contains("2023-04")
        ));

        // погашение 20-го: в каждом месяце одно тело; досрочка в том же месяце не в счёт
        let mut dl = monthly_rgm("2023-04-20");
        dl.prepayment_schedule = vec![(d("2022-11-25"), 100_000.0)];
        let (_, errs) = build_cashflow(&dl, &RateBook::new(), &cfg());
        assert!(errs.is_empty(), "{errs:?}");

        let mut c = cfg();
        c.clamp_principal_monthly = true;
        let (_, errs) = build_cashflow(&monthly_rgm("2023-04-30"), &RateBook::new(), &c);
        assert!(errs.is_empty(), "{errs:?}");
    }

    #[test]
    fn clamp_monthly_applies_to_every_month_and_simple_schedule() {
        use chrono::Datelike;
        let one_per_month = |ev: &[Event]| {
            let m: Vec<(i32, u32)> = ev
                .iter()
                .filter(|e| {
                    matches!(
                        e.payment_type,
                        PaymentType::PrincipalPayment | PaymentType::ClosePayment
                    )
                })
                .map(|e| (e.payment_dttm.year(), e.payment_dttm.month()))
                .collect();
            m.windows(2).all(|w| w[0] != w[1])
        };
        let mut c = cfg();
        c.clamp_principal_monthly = true;

        // RGM каждые 15 дней: без флага по 2 тела в месяц, с флагом — одно
        let mut dl = monthly_rgm("2023-02-28");
        dl.regular_payment_rule.period_cd = Some(PeriodCd::Days(15));
        dl.regular_payment_rule.day_num = None;
        let (ev, _) = build_cashflow(&dl, &RateBook::new(), &cfg());
        assert!(!one_per_month(&ev));
        let (ev, _) = build_cashflow(&dl, &RateBook::new(), &c);
        assert!(one_per_month(&ev));
        assert_eq!(ev.last().unwrap().principal_after, 0.0);

        // SIMPLE: две даты графика в ноябре — сумма переходит на последнюю
        let mut s = deal();
        s.principal_payment = vec![(d("2022-11-10"), 100_000.0), (d("2022-11-25"), 200_000.0)];
        let (ev, _) = build_cashflow(&s, &RateBook::new(), &c);
        assert!(one_per_month(&ev));
        let nov: Vec<&Event> = ev
            .iter()
            .filter(|e| e.payment_type == PaymentType::PrincipalPayment)
            .collect();
        assert_eq!(nov.len(), 1);
        assert_eq!(nov[0].payment_dttm, d("2022-11-25"));
        assert!((nov[0].amount - 300_000.0).abs() < 1e-9);
    }

    #[test]
    fn behavior_model_prepays_monthly_unless_explicit_schedule() {
        use std::sync::Arc;
        let mut c = cfg();
        c.behavior = Some(Arc::new(behavior::BehaviorModels::builtin()));
        let mut dl = monthly_rgm("2023-04-20");
        dl.behavior_model_cd = Some("PREPAYMENT_CONSUMER".into());
        let (ev, _) = build_cashflow(&dl, &RateBook::new(), &c);
        let pre: Vec<&Event> = ev
            .iter()
            .filter(|e| e.payment_type == PaymentType::Prepayment)
            .collect();
        assert_eq!(
            pre.len(),
            7,
            "по одной в каждую дату процентов до погашения"
        );
        assert!(pre.iter().all(|e| e.amount > 0.0
            && e.amount <= e.principal_before * behavior::H13_MAX_MONTHLY_PREPAY * 1.1));
        assert_eq!(ev.last().unwrap().principal_after, 0.0);

        dl.prepayment_schedule = vec![(d("2022-11-25"), 1_000.0)];
        let (ev, _) = build_cashflow(&dl, &RateBook::new(), &c);
        let n = ev
            .iter()
            .filter(|e| e.payment_type == PaymentType::Prepayment)
            .count();
        assert_eq!(n, 1, "явный график досрочек отключает модель");
    }

    #[test]
    fn simple_deal_ignores_behavioral_prepayment() {
        use std::sync::Arc;
        let mut c = cfg();
        c.behavior = Some(Arc::new(behavior::BehaviorModels::builtin()));
        let mut dl = testing::base_deal();
        dl.discriminator = Discriminator::Simple;
        dl.regular_payment_rule.period_cd = Some(PeriodCd::EndDate);
        dl.behavior_model_cd = Some("PREPAYMENT_AUTO".into());
        let (ev, _) = build_cashflow(&dl, &RateBook::new(), &c);
        assert!(
            ev.iter().all(|e| e.payment_type != PaymentType::Prepayment),
            "для SIMPLE поведенческие досрочки отключены (ответ эксперта 2026-12-14)"
        );
    }

    #[test]
    fn ann_payment_below_interest_does_not_repay_principal() {
        let mut dl = deal();
        dl.discriminator = Discriminator::Ann;
        dl.maturity_dttm = d("2023-02-28");
        dl.regular_payment_rule = PaymentRule {
            start_dttm: Some(d("2022-08-31")),
            period_cd: Some(PeriodCd::Months(1)),
            day_num: Some(-1),
        };
        // накопленные проценты больше аннуитетного платежа: тело в первую дату не гасится
        dl.accrued_interest = Some(300_000.0);
        let (events, _) = build_cashflow(&dl, &RateBook::new(), &cfg());
        let body: Vec<&Event> = events
            .iter()
            .filter(|e| {
                matches!(
                    e.payment_type,
                    PaymentType::PrincipalPayment | PaymentType::ClosePayment
                )
            })
            .collect();
        assert!(body.iter().all(|e| e.amount >= 0.0));
        assert!(body.iter().all(|e| e.payment_dttm != d("2022-09-30")));
        let total: f64 = body.iter().map(|e| e.amount).sum();
        assert!((total - 1_000_000.0).abs() < 1e-6);

        let mut dep = dl.clone();
        dep.current_principal_amt = -1_000_000.0;
        let (events, _) = build_cashflow(&dep, &RateBook::new(), &cfg());
        assert!(events
            .iter()
            .filter(|e| e.payment_type == PaymentType::PrincipalPayment)
            .all(|e| e.amount <= 0.0 && e.payment_dttm != d("2022-09-30")));
    }

    #[test]
    fn fixed_reprices_by_fixed_rate_schedule_only() {
        let mut dl = deal();
        dl.interest_rate = 0.09;
        dl.maturity_dttm = d("2022-12-31");
        dl.interest_payment = vec![d("2022-10-31"), d("2022-11-30")];
        dl.repricing_dttm_rate_schedule_fixed = vec![(d("2022-10-15"), 0.12)];
        // правило пересмотра у FIXED не порождает событий
        dl.repricing_rule = PaymentRule {
            start_dttm: Some(d("2022-08-31")),
            period_cd: Some(PeriodCd::Months(1)),
            day_num: Some(-1),
        };
        let (events, _) = build_cashflow(&dl, &RateBook::new(), &cfg());
        let repr: Vec<&Event> = events
            .iter()
            .filter(|e| e.payment_type == PaymentType::Repricing)
            .collect();
        assert_eq!(repr.len(), 1);
        assert_eq!(repr[0].payment_dttm, d("2022-10-15"));
        assert_eq!(repr[0].rate, Some(0.12));
    }

    #[test]
    fn full_prepayment_pays_subsidy_tail() {
        let mut dl = deal();
        dl.interest_payment_rule = PaymentRule {
            start_dttm: Some(d("2022-08-31")),
            period_cd: Some(PeriodCd::Months(1)),
            day_num: Some(-1),
        };
        dl.sub_rate_type_cd = Some("FIXED".into());
        dl.sub_interest_rate = Some(0.03);
        dl.sub_payment_rule = PaymentRule {
            start_dttm: Some(d("2022-06-30")),
            period_cd: Some(PeriodCd::Months(3)),
            day_num: Some(-1),
        };
        dl.prepayment_schedule = vec![(d("2022-11-15"), 1_000_000.0)];
        let (events, _) = build_cashflow(&dl, &RateBook::new(), &cfg());
        let tail = events
            .iter()
            .find(|e| {
                e.payment_type == PaymentType::SubPayment && e.payment_dttm == d("2022-11-15")
            })
            .expect("хвост субсидии в день полной досрочки");
        assert_eq!(tail.accrual_start_dttm, Some(d("2022-09-30")));
        assert!((tail.amount - 1_000_000.0 * 0.03 * 46.0 / 365.0).abs() < 1e-6);
        assert!(events.iter().all(|e| e.payment_dttm <= d("2022-11-15")));
    }

    #[test]
    fn indicator_lag_in_days() {
        let mut dl = deal();
        dl.rate_type_cd = RateType::Float;
        dl.interest_rate = 0.0;
        dl.base_indicator = Some("CBKEY1M".into());
        dl.deal_dttm = Some(d("2022-07-01"));
        dl.maturity_dttm = d("2022-12-31");
        dl.interest_payment = vec![d("2022-10-31")];
        dl.repricing_dttm_schedule = vec![d("2022-08-01")];
        let mut book = RateBook::new();
        book.insert(crate::rates::RateSeries::new(
            "CBKEY1M",
            vec![(d("2022-07-01"), 0.08), (d("2022-07-25"), 0.09)],
        ));
        let rate = |lag: Option<&str>| {
            let mut x = dl.clone();
            x.indicator_lag_cd = lag.map(String::from);
            let (ev, _) = build_cashflow(&x, &book, &cfg());
            ev.iter()
                .find(|e| e.payment_type == PaymentType::InterestPayment)
                .and_then(|e| e.base_rate)
        };
        assert_eq!(rate(None), Some(0.09));
        assert_eq!(rate(Some("-5D")), Some(0.09)); // смотр 27.07
        assert_eq!(rate(Some("-10D")), Some(0.08)); // смотр 22.07
    }
}
