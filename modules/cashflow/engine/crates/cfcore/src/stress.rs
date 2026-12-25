//! Стресс-сценарий довыдачи новых сделок по 12 месячным бакетам.
//!
//! Позволяет заранее задать условия новых выдач на каждый месяц горизонта
//! (1 бакет = 1 календарный месяц после `report_dttm`) по продуктам и их
//! вариантам (ипотека, IT-ипотека, автокредиты, кредиты ФЛ, депозиты и т.д.).
//! Из параметров строятся обычные [`Deal`], которые далее считаются единым
//! ядром [`crate::generate`] со всеми сценариями ставок и досрочек.

use std::io::Read;

use chrono::{Datelike, NaiveDate};
use serde::{Deserialize, Serialize};

use crate::dates::{add_months, days_in_month, parse_period_cd};
use crate::model::{DayConvention, Deal, Discriminator, PaymentRule, PeriodCd, RateType};

fn default_one() -> u32 {
    1
}

/// Условия выдачи одной группы новых сделок в заданном месячном бакете.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NewBusinessSpec {
    /// Номер бакета: `1..=12` (1 бакет = 1 месяц после `report_dttm`).
    pub bucket: u32,
    /// Продукт (например: `MORTGAGE`, `IT_MORTGAGE`, `AUTO_LOAN`, `CONSUMER_LOAN`, `DEPOSIT`).
    pub product: String,
    /// Необязательный вариант внутри продукта (например: `30y`, `15y`, `float`).
    #[serde(default)]
    pub variant: Option<String>,
    /// Тип погашения: `ANN`, `RGM`, `SIMPLE`.
    pub discriminator: String,
    /// Суммарный объём выдачи в рублях (отрицательный или `is_liability = true` → пассив/депозит).
    pub volume: f64,
    /// Признак пассива (депозита): делает остаток отрицательным, даже если `volume > 0`.
    #[serde(default)]
    pub is_liability: bool,
    /// Количество сделок, на которые дробится `volume` (по умолчанию 1).
    #[serde(default = "default_one")]
    pub deal_count: u32,
    /// Срочность (срок сделки в месяцах, ≥ 1).
    pub term_months: u32,
    /// Тип ставки: `FIXED` (по умолчанию) или `FLOAT`.
    #[serde(default)]
    pub rate_type_cd: Option<String>,
    /// Ставка (для `FIXED`) или маржа (для `FLOAT`) в долях, например `0.16` = 16 %.
    pub interest_rate: f64,
    /// Базовый индикатор для `FLOAT` (по умолчанию `CBKEY1M`).
    #[serde(default)]
    pub base_indicator: Option<String>,
    /// Код поведенческой модели досрочного погашения (для `SIMPLE` игнорируется).
    #[serde(default)]
    pub behavior_model_cd: Option<String>,
    /// Период выплат: `1M`, `3M`, `ENDDATE` (по умолчанию `1M`, для `SIMPLE` тело `ENDDATE`).
    #[serde(default)]
    pub period_cd: Option<String>,
    /// Конвенция дней: `ACT/ACT ISDA` (по умолчанию) или `ACT/365`.
    #[serde(default)]
    pub day_convention_cd: Option<String>,
    /// День месяца выдачи (по умолчанию 15; прижимается к длине месяца).
    #[serde(default)]
    pub origination_day: Option<u32>,
}

/// План новых выдач по 12 бакетам.
#[derive(Debug, Clone, Serialize, Deserialize, Default)]
pub struct NewBusinessPlan {
    pub buckets: Vec<NewBusinessSpec>,
}

#[derive(Deserialize)]
#[serde(untagged)]
enum PlanInput {
    Object(NewBusinessPlan),
    Array(Vec<NewBusinessSpec>),
}

/// Разобрать JSON с описанием новых выдач (`{ "buckets": [...] }` или `[...]`).
pub fn parse_new_business<R: Read>(reader: R) -> Result<Vec<NewBusinessSpec>, String> {
    let parsed: PlanInput =
        serde_json::from_reader(reader).map_err(|e| format!("некорректный JSON выдач: {e}"))?;
    let specs = match parsed {
        PlanInput::Object(p) => p.buckets,
        PlanInput::Array(v) => v,
    };
    Ok(specs)
}

fn parse_disc(s: &str) -> Result<Discriminator, String> {
    match s.trim().to_ascii_uppercase().as_str() {
        "ANN" => Ok(Discriminator::Ann),
        "RGM" => Ok(Discriminator::Rgm),
        "SIMPLE" => Ok(Discriminator::Simple),
        other => Err(format!("неизвестный discriminator «{other}»")),
    }
}

fn parse_rate_type(s: Option<&str>) -> Result<RateType, String> {
    match s.unwrap_or("FIXED").trim().to_ascii_uppercase().as_str() {
        "" | "FIXED" => Ok(RateType::Fixed),
        "FLOAT" => Ok(RateType::Float),
        other => Err(format!("неизвестный rate_type_cd «{other}»")),
    }
}

fn parse_conv(s: Option<&str>) -> Result<DayConvention, String> {
    match s
        .unwrap_or("ACT/ACT ISDA")
        .trim()
        .to_ascii_uppercase()
        .as_str()
    {
        "" | "ACT/ACT" | "ACT/ACT ISDA" => Ok(DayConvention::ActActIsda),
        "ACT/365" => Ok(DayConvention::Act365),
        other => Err(format!("неизвестная конвенция «{other}»")),
    }
}

fn slug(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        if ch.is_ascii_alphanumeric() {
            out.push(ch.to_ascii_uppercase());
        } else if !out.ends_with('_') {
            out.push('_');
        }
    }
    out.trim_matches('_').to_string()
}

/// Развернуть спецификации 12 бакетов в список [`Deal`] относительно `report_dttm`.
pub fn expand_new_business(
    report_dttm: NaiveDate,
    specs: &[NewBusinessSpec],
) -> Result<Vec<Deal>, String> {
    let mut deals = Vec::new();
    for (spec_idx, s) in specs.iter().enumerate() {
        if !(1..=12).contains(&s.bucket) {
            return Err(format!(
                "запись #{}: bucket={} вне диапазона 1..=12",
                spec_idx + 1,
                s.bucket
            ));
        }
        if s.term_months == 0 {
            return Err(format!(
                "запись #{}: term_months должен быть ≥ 1",
                spec_idx + 1
            ));
        }
        if !s.volume.is_finite() || s.volume == 0.0 {
            continue;
        }
        let disc = parse_disc(&s.discriminator)?;
        let rate_type = parse_rate_type(s.rate_type_cd.as_deref())?;
        let conv = parse_conv(s.day_convention_cd.as_deref())?;
        let count = s.deal_count.max(1);
        let sign = if s.is_liability || s.volume < 0.0 {
            -1.0
        } else {
            1.0
        };
        let per_deal = sign * (s.volume.abs() / f64::from(count));

        // Дата выдачи в месяце (report_dttm + bucket мес.), строго > report_dttm.
        let bucket_month = add_months(report_dttm, s.bucket as i32);
        let max_day = days_in_month(bucket_month.year(), bucket_month.month());
        let orig_day = s.origination_day.unwrap_or(15).clamp(1, max_day);
        let mut deal_dttm =
            NaiveDate::from_ymd_opt(bucket_month.year(), bucket_month.month(), orig_day)
                .ok_or_else(|| "некорректная дата выдачи".to_string())?;
        if deal_dttm <= report_dttm {
            deal_dttm = report_dttm + chrono::Duration::days(1);
        }
        let maturity_dttm = add_months(deal_dttm, s.term_months as i32);

        let interest_period = match s
            .period_cd
            .as_deref()
            .map(str::trim)
            .filter(|p| !p.is_empty())
        {
            Some(raw) => parse_period_cd(raw).ok_or_else(|| {
                format!("запись #{}: некорректный period_cd «{raw}»", spec_idx + 1)
            })?,
            None => PeriodCd::Months(1),
        };
        let regular_period = if disc == Discriminator::Simple {
            PeriodCd::EndDate
        } else if interest_period == PeriodCd::EndDate {
            PeriodCd::Months(1)
        } else {
            interest_period
        };

        let day_num = i32::try_from(deal_dttm.day()).unwrap_or(15);
        // start_dttm = deal_dttm и day_num = день выдачи → k=0 == deal_dttm (пропускается
        // правилом cand > anchor), первый платёж приходится на k=1 (через 1 период).
        let interest_rule = PaymentRule {
            start_dttm: Some(deal_dttm),
            period_cd: Some(interest_period),
            day_num: Some(day_num),
        };
        let regular_rule = if regular_period == PeriodCd::EndDate {
            PaymentRule {
                start_dttm: None,
                period_cd: Some(PeriodCd::EndDate),
                day_num: None,
            }
        } else {
            PaymentRule {
                start_dttm: Some(deal_dttm),
                period_cd: Some(regular_period),
                day_num: Some(day_num),
            }
        };
        let repricing_rule = if rate_type == RateType::Float {
            PaymentRule {
                start_dttm: Some(deal_dttm),
                period_cd: Some(PeriodCd::Months(1)),
                day_num: Some(day_num),
            }
        } else {
            PaymentRule::default()
        };

        let prod_label = match &s.variant {
            Some(v) if !v.trim().is_empty() => format!("{}:{}", s.product.trim(), v.trim()),
            _ => s.product.trim().to_string(),
        };
        let prod_slug = slug(&s.product);
        let var_slug = s
            .variant
            .as_deref()
            .map(slug)
            .filter(|v| !v.is_empty())
            .unwrap_or_else(|| "STD".to_string());
        let behavior = if disc == Discriminator::Simple {
            None
        } else {
            s.behavior_model_cd
                .as_deref()
                .map(str::trim)
                .filter(|v| !v.is_empty())
                .map(str::to_string)
        };
        let base_indicator = if rate_type == RateType::Float {
            Some(
                s.base_indicator
                    .as_deref()
                    .map(str::trim)
                    .filter(|v| !v.is_empty())
                    .unwrap_or("CBKEY1M")
                    .to_string(),
            )
        } else {
            None
        };

        for idx in 1..=count {
            let deal_id = format!("NB_B{:02}_{}_{}_{:04}", s.bucket, prod_slug, var_slug, idx);
            deals.push(Deal {
                report_dttm,
                discriminator: disc,
                deal_id,
                currency_id: "RUB".to_string(),
                start_principal_amt: Some(per_deal),
                current_principal_amt: per_deal,
                deal_dttm: Some(deal_dttm),
                maturity_dttm,
                rate_type_cd: rate_type,
                interest_rate: s.interest_rate,
                base_indicator_rate: None,
                base_indicator: base_indicator.clone(),
                day_convention_cd: conv,
                accrued_interest: None,
                cap_limit_interest_rate: None,
                floor_limit_interest_rate: None,
                interest_payment_rule: interest_rule.clone(),
                regular_payment_rule: regular_rule.clone(),
                repricing_rule: repricing_rule.clone(),
                interest_payment: Vec::new(),
                principal_payment: Vec::new(),
                repricing_dttm_schedule: Vec::new(),
                repricing_dttm_rate_schedule: Vec::new(),
                repricing_dttm_rate_schedule_fixed: Vec::new(),
                product: Some(prod_label.clone()),
                behavior_model_cd: behavior.clone(),
                sub_rate_type_cd: None,
                sub_interest_rate: None,
                sub_float_indicator: None,
                sub_payment_rule: PaymentRule::default(),
                sub_repricing_rule: PaymentRule::default(),
                sub_cap_limit_interest_rate: None,
                sub_floor_limit_interest_rate: None,
                sub_coeff_index: None,
                sub_repricing_rule_first_event_flg: None,
                deal_report_dttm: Some(report_dttm),
                indicator_lag_cd: None,
                sub_indicator_lag_cd: None,
                prepayment_schedule: Vec::new(),
            });
        }
    }
    Ok(deals)
}

fn period_to_str(p: PeriodCd) -> String {
    match p {
        PeriodCd::Months(m) => format!("{m}M"),
        PeriodCd::Days(d) => format!("{d}D"),
        PeriodCd::EndDate => "ENDDATE".to_string(),
    }
}

/// Сериализовать список сделок в CSV формата 1 контракта (48 колонок).
pub fn deals_to_csv(deals: &[Deal]) -> Result<String, String> {
    let mut wtr = csv::Writer::from_writer(Vec::new());
    wtr.write_record(crate::io::DEAL_COLUMNS)
        .map_err(|e| e.to_string())?;
    for d in deals {
        let conv = match d.day_convention_cd {
            DayConvention::Act365 => "ACT/365",
            DayConvention::ActActIsda => "ACT/ACT ISDA",
        };
        let rate_type = match d.rate_type_cd {
            RateType::Fixed => "FIXED",
            RateType::Float => "FLOAT",
        };
        let row = [
            d.report_dttm.to_string(),
            d.discriminator.as_str().to_string(),
            d.deal_id.clone(),
            d.currency_id.clone(),
            d.start_principal_amt
                .map(|v| format!("{v:.2}"))
                .unwrap_or_default(),
            format!("{:.2}", d.current_principal_amt),
            d.deal_dttm.map(|v| v.to_string()).unwrap_or_default(),
            d.maturity_dttm.to_string(),
            rate_type.to_string(),
            format!("{:.6}", d.interest_rate),
            String::new(),
            d.base_indicator.clone().unwrap_or_default(),
            d.interest_payment_rule
                .start_dttm
                .map(|v| v.to_string())
                .unwrap_or_default(),
            d.interest_payment_rule
                .period_cd
                .map(period_to_str)
                .unwrap_or_default(),
            d.interest_payment_rule
                .day_num
                .map(|v| v.to_string())
                .unwrap_or_default(),
            conv.to_string(),
            d.regular_payment_rule
                .start_dttm
                .map(|v| v.to_string())
                .unwrap_or_default(),
            d.regular_payment_rule
                .period_cd
                .map(period_to_str)
                .unwrap_or_default(),
            d.regular_payment_rule
                .day_num
                .map(|v| v.to_string())
                .unwrap_or_default(),
            d.repricing_rule
                .start_dttm
                .map(|v| v.to_string())
                .unwrap_or_default(),
            d.repricing_rule
                .period_cd
                .map(period_to_str)
                .unwrap_or_default(),
            d.repricing_rule
                .day_num
                .map(|v| v.to_string())
                .unwrap_or_default(),
            String::new(),
            d.product.clone().unwrap_or_default(),
            d.behavior_model_cd.clone().unwrap_or_default(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            String::new(),
            d.deal_report_dttm
                .map(|v| v.to_string())
                .unwrap_or_default(),
            String::new(),
            String::new(),
            String::new(),
        ];
        wtr.write_record(&row).map_err(|e| e.to_string())?;
    }
    let bytes = wtr.into_inner().map_err(|e| e.to_string())?;
    String::from_utf8(bytes).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::engine::behavior::BehaviorModels;
    use crate::model::{Config, PaymentType};
    use crate::{generate, RateBook};
    use std::sync::Arc;

    fn d(s: &str) -> NaiveDate {
        NaiveDate::parse_from_str(s, "%Y-%m-%d").unwrap()
    }

    #[test]
    fn expands_12_buckets_and_variants_cleanly() {
        let json = r#"{
            "buckets": [
                {"bucket": 1, "product": "MORTGAGE", "variant": "30y", "discriminator": "ANN", "volume": 10000000, "deal_count": 2, "term_months": 360, "interest_rate": 0.16, "behavior_model_cd": "PREPAYMENT_MORTGAGE"},
                {"bucket": 1, "product": "MORTGAGE", "variant": "it", "discriminator": "ANN", "volume": 5000000, "deal_count": 1, "term_months": 180, "interest_rate": 0.06, "behavior_model_cd": "PREPAYMENT_MORTGAGE"},
                {"bucket": 12, "product": "DEPOSIT", "discriminator": "SIMPLE", "volume": 3000000, "is_liability": true, "deal_count": 1, "term_months": 12, "interest_rate": 0.14, "behavior_model_cd": "PREPAYMENT_MR8_DEP"}
            ]
        }"#;
        let specs = parse_new_business(json.as_bytes()).unwrap();
        let deals = expand_new_business(d("2022-08-31"), &specs).unwrap();
        assert_eq!(deals.len(), 4);
        assert_eq!(deals[0].deal_id, "NB_B01_MORTGAGE_30Y_0001");
        assert_eq!(deals[0].deal_dttm, Some(d("2022-09-15")));
        assert_eq!(deals[0].current_principal_amt, 5_000_000.0);
        assert_eq!(deals[2].product.as_deref(), Some("MORTGAGE:it"));
        assert_eq!(deals[3].deal_dttm, Some(d("2023-08-15")));
        assert_eq!(deals[3].current_principal_amt, -3_000_000.0);
        assert_eq!(deals[3].behavior_model_cd, None);
    }

    #[test]
    fn new_business_cashflow_has_no_zero_day_or_negative_accrual() {
        let specs = parse_new_business(
            r#"[
                {"bucket": 2, "product": "CONSUMER_LOAN", "discriminator": "ANN", "volume": 1200000, "term_months": 12, "interest_rate": 0.18, "behavior_model_cd": "PREPAYMENT_CONSUMER"},
                {"bucket": 3, "product": "DEPOSIT", "discriminator": "SIMPLE", "volume": -500000, "term_months": 6, "interest_rate": 0.12}
            ]"#
            .as_bytes(),
        )
        .unwrap();
        let deals = expand_new_business(d("2022-08-31"), &specs).unwrap();
        let cfg = Config {
            behavior: Some(Arc::new(BehaviorModels::builtin())),
            ..Config::default()
        };

        // ANN сделка из бакета 2
        let (ev_ann, err_ann) = generate(&deals[0], &RateBook::new(), &cfg);
        assert!(err_ann.is_empty());
        let first_int = ev_ann
            .iter()
            .find(|e| e.payment_type == PaymentType::InterestPayment)
            .unwrap();
        assert_eq!(first_int.payment_dttm, d("2022-11-15"));
        assert!(first_int.amount > 0.0, "первый процент положителен");
        let first_prepay = ev_ann
            .iter()
            .find(|e| e.payment_type == PaymentType::Prepayment)
            .unwrap();
        // Между 2022-10-15 и 2022-11-15 ровно ~1 месяц, а не 2.5 месяца от report_dttm
        assert!(
            first_prepay.amount <= deals[0].current_principal_amt * 0.016,
            "досрочка считается от deal_dttm, не от report_dttm: {}",
            first_prepay.amount
        );
        let last = ev_ann.last().unwrap();
        assert_eq!(last.payment_type, PaymentType::ClosePayment);
        assert_eq!(last.principal_after, 0.0);

        // SIMPLE депозит из бакета 3
        let (ev_dep, err_dep) = generate(&deals[1], &RateBook::new(), &cfg);
        assert!(err_dep.is_empty());
        assert!(ev_dep
            .iter()
            .all(|e| e.payment_type != PaymentType::Prepayment));
        assert_eq!(ev_dep.last().unwrap().principal_after, 0.0);
    }

    #[test]
    fn deals_roundtrip_to_csv() {
        let specs = parse_new_business(
            r#"[{"bucket": 1, "product": "AUTO_LOAN", "discriminator": "RGM", "volume": 1500000, "term_months": 24, "interest_rate": 0.14}]"#
                .as_bytes(),
        )
        .unwrap();
        let deals = expand_new_business(d("2022-08-31"), &specs).unwrap();
        let csv_text = deals_to_csv(&deals).unwrap();
        let parsed = crate::io::parse_deals(std::io::Cursor::new(csv_text)).unwrap();
        assert_eq!(parsed.len(), 1);
        assert_eq!(parsed[0].deal_id, deals[0].deal_id);
        assert_eq!(parsed[0].current_principal_amt, 1_500_000.0);
    }
}
