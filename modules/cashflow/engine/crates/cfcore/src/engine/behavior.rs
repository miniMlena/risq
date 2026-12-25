//! Поведенческие модели досрочек (H13): подключаемый слой по `behavior_model_cd`.
//!
//! Модель отдаёт месячную долю досрочки от текущего остатка (SMM). Движок в каждую
//! будущую дату процентов до погашения гасит `B · (1 − (1 − s)^m)`, где `s` — доля
//! модели, ограниченная [`H13_MAX_MONTHLY_PREPAY`], `m` — месяцев с прошлой такой
//! даты (с даты расчёта для первой). Новая модель — тип с [`BehaviorModel`],
//! зарегистрированный под своим кодом в [`BehaviorModels`].

use std::collections::HashMap;
use std::fmt::Debug;
use std::io::Read;
use std::sync::Arc;

use crate::model::Deal;

/// H13: потолок досрочки — 2 % текущего остатка в месяц.
pub const H13_MAX_MONTHLY_PREPAY: f64 = 0.02;

/// Модель досрочек: месячная доля от текущего остатка для сделки.
pub trait BehaviorModel: Debug + Send + Sync {
    fn monthly_rate(&self, deal: &Deal) -> f64;
}

/// Постоянная месячная доля (CPR-подобная модель).
#[derive(Debug, Clone, Copy)]
pub struct ConstantSmm(pub f64);

impl BehaviorModel for ConstantSmm {
    fn monthly_rate(&self, _deal: &Deal) -> f64 {
        self.0
    }
}

/// Встроенные доли в месяц — гипотеза до ответа экспертов (Q29).
pub const BUILTIN_RATES: [(&str, f64); 5] = [
    ("PREPAYMENT_CONSUMER", 0.015),
    ("PREPAYMENT_MORTGAGE", 0.010),
    ("PREPAYMENT_AUTO", 0.012),
    ("PREPAYMENT_MR8_CRED", 0.005),
    ("PREPAYMENT_MR8_DEP", 0.008),
];

/// Реестр моделей: код `behavior_model_cd` → модель.
#[derive(Debug, Clone, Default)]
pub struct BehaviorModels {
    models: HashMap<String, Arc<dyn BehaviorModel>>,
}

impl BehaviorModels {
    /// Встроенная таблица [`BUILTIN_RATES`].
    pub fn builtin() -> Self {
        let mut m = Self::default();
        for (code, rate) in BUILTIN_RATES {
            m.register(code, Arc::new(ConstantSmm(rate)));
        }
        m
    }

    pub fn register(&mut self, code: &str, model: Arc<dyn BehaviorModel>) {
        self.models.insert(code.to_string(), model);
    }

    /// Таблица из CSV `behavior_model_cd,monthly_rate` (доли: 0.015 = 1,5 %/мес).
    /// Коды из файла дополняют и перекрывают встроенные.
    pub fn from_csv<R: Read>(base: Self, reader: R) -> Result<Self, String> {
        let mut out = base;
        let mut rdr = csv::ReaderBuilder::new()
            .trim(csv::Trim::All)
            .from_reader(reader);
        let headers = rdr.headers().map_err(|e| e.to_string())?.clone();
        let col = |name: &str| {
            headers
                .iter()
                .position(|h| h.trim_start_matches('\u{feff}') == name)
                .ok_or_else(|| format!("нет колонки {name}"))
        };
        let (ci, cr) = (col("behavior_model_cd")?, col("monthly_rate")?);
        for (n, rec) in rdr.records().enumerate() {
            let rec = rec.map_err(|e| e.to_string())?;
            let code = rec.get(ci).unwrap_or_default();
            let rate: f64 = rec
                .get(cr)
                .unwrap_or_default()
                .parse()
                .map_err(|_| format!("строка {}: monthly_rate не число", n + 2))?;
            if !(0.0..=1.0).contains(&rate) {
                return Err(format!("строка {}: monthly_rate вне [0, 1]", n + 2));
            }
            out.register(code, Arc::new(ConstantSmm(rate)));
        }
        Ok(out)
    }

    /// Доля в месяц для сделки с учётом потолка H13; `None` — модели нет.
    pub fn monthly_rate(&self, deal: &Deal) -> Option<f64> {
        let code = deal.behavior_model_cd.as_deref()?;
        let rate = self.models.get(code)?.monthly_rate(deal);
        Some(rate.clamp(0.0, H13_MAX_MONTHLY_PREPAY)).filter(|r| *r > 0.0)
    }
}

/// Доля остатка, гасимая за `months` месяцев при месячной доле `smm`.
pub fn period_share(smm: f64, months: f64) -> f64 {
    1.0 - (1.0 - smm).powf(months)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::engine::testing::base_deal;

    #[test]
    fn builtin_rates_and_cap() {
        let models = BehaviorModels::builtin();
        let mut dl = base_deal();
        assert_eq!(models.monthly_rate(&dl), None);
        dl.behavior_model_cd = Some("PREPAYMENT_CONSUMER".into());
        assert_eq!(models.monthly_rate(&dl), Some(0.015));
        dl.behavior_model_cd = Some("UNKNOWN".into());
        assert_eq!(models.monthly_rate(&dl), None);

        let file = "behavior_model_cd,monthly_rate\nPREPAYMENT_CONSUMER,0.05\nX,0\n";
        let models = BehaviorModels::from_csv(BehaviorModels::builtin(), file.as_bytes()).unwrap();
        dl.behavior_model_cd = Some("PREPAYMENT_CONSUMER".into());
        assert_eq!(models.monthly_rate(&dl), Some(H13_MAX_MONTHLY_PREPAY));
        dl.behavior_model_cd = Some("X".into());
        assert_eq!(models.monthly_rate(&dl), None);
        dl.behavior_model_cd = Some("PREPAYMENT_AUTO".into());
        assert_eq!(models.monthly_rate(&dl), Some(0.012));
    }

    #[test]
    fn period_share_compounds_monthly() {
        assert!((period_share(0.02, 1.0) - 0.02).abs() < 1e-12);
        assert!((period_share(0.02, 3.0) - (1.0 - 0.98_f64.powi(3))).abs() < 1e-12);
        assert_eq!(period_share(0.02, 0.0), 0.0);
    }

    #[test]
    fn bad_file_is_rejected() {
        assert!(
            BehaviorModels::from_csv(BehaviorModels::default(), "a,b\n1,2\n".as_bytes()).is_err()
        );
        let bad = "behavior_model_cd,monthly_rate\nX,abc\n";
        assert!(BehaviorModels::from_csv(BehaviorModels::default(), bad.as_bytes()).is_err());
    }
}
