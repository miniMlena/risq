//! Сквозная связка с командой 2 (QuantumTeam): G-кривая MOEX → прогноз CBKEY1M (H14)
//! → кэшфлоу FLOAT-сделки по сценариям. Фикстура — их выгрузка `moex.csv`
//! (`demo_output/moex_curves_15.csv`, торги 2026-09-10, 7 сценариев × 19 узлов).

use cfcore::engine::build_cashflow;
use cfcore::io::{parse_curves, parse_deals, DEAL_COLUMNS};
use cfcore::model::PaymentType;
use cfcore::moex::{parse_moex, to_curves_csv};
use cfcore::{Config, RateBook, RateSeries};
use chrono::NaiveDate;

const MOEX: &str = include_str!("fixtures/quantum_moex_2026-09-10.csv");

fn d(s: &str) -> NaiveDate {
    NaiveDate::parse_from_str(s, "%Y-%m-%d").unwrap()
}

/// RGM FLOAT: КС + 2 %, пересмотр 15-го каждый месяц, без лага; расчёт на дату торгов.
fn float_deal() -> cfcore::Deal {
    let mut v: Vec<&str> = vec![""; DEAL_COLUMNS.len()];
    let set = |v: &mut Vec<&str>, k: &str, x: &'static str| {
        v[DEAL_COLUMNS.iter().position(|c| *c == k).unwrap()] = x;
    };
    for (k, x) in [
        ("report_dttm", "2026-09-10"),
        ("discriminator", "RGM"),
        ("deal_id", "Q1"),
        ("currency_id", "RUB"),
        ("current_principal_amt", "1000000"),
        ("deal_dttm", "2026-01-15"),
        ("maturity_dttm", "2028-01-15"),
        ("rate_type_cd", "FLOAT"),
        ("interest_rate", "0.02"),
        ("base_indicator", "CBKEY1M"),
        ("interest_payment_rule_start_dttm", "2026-01-15"),
        ("interest_payment_rule_period_cd", "1M"),
        ("interest_payment_rule_day_num", "15"),
        ("day_convention_cd", "ACT/365"),
        ("regular_payment_rule_start_dttm", "2026-01-15"),
        ("regular_payment_rule_period_cd", "1M"),
        ("regular_payment_rule_day_num", "15"),
        ("repricing_rule_start_dttm", "2026-01-15"),
        ("repricing_rule_period_cd", "1M"),
        ("repricing_rule_day_num", "15"),
    ] {
        set(&mut v, k, x);
    }
    let csv = format!("{}\n{}\n", DEAL_COLUMNS.join(","), v.join(","));
    parse_deals(csv.as_bytes()).unwrap().remove(0)
}

#[test]
fn quantum_moex_curve_drives_float_deal_by_scenario() {
    let zero = parse_moex(MOEX.as_bytes()).unwrap();
    assert_eq!(zero.len(), 7);
    assert!(zero
        .values()
        .all(|c| c.trade_date == d("2026-09-10") && c.points.len() == 19));
    let curves_csv = to_curves_csv(&zero, "CBKEY1M", 36);

    let mut history = RateBook::new();
    history.insert(RateSeries::new("CBKEY1M", vec![(d("2026-07-25"), 0.16)]));

    let run = |scenario: &str| {
        let forecast = parse_curves(curves_csv.as_bytes(), Some(scenario)).unwrap();
        let expected = forecast["CBKEY1M"].clone();
        let mut book = history.clone();
        book.set_forecasts(forecast);
        let (ev, errs) = build_cashflow(&float_deal(), &book, &Config::default());
        assert!(errs.is_empty(), "{scenario}: {errs:?}");
        // на каждом будущем пересмотре индикатор = точка кривой, действующая на дату
        for e in ev
            .iter()
            .filter(|e| e.payment_type == PaymentType::Repricing)
        {
            let want = expected
                .iter()
                .rev()
                .find(|(t, _)| *t <= e.payment_dttm)
                .unwrap()
                .1;
            assert!(
                (e.base_rate.unwrap() - want).abs() < 1e-8,
                "{scenario} {}",
                e.payment_dttm
            );
        }
        ev.iter()
            .filter(|e| e.payment_type == PaymentType::InterestPayment)
            .map(|e| e.amount)
            .sum::<f64>()
    };

    let base = run("base");
    assert!(run("parallel_up") > base, "parallel_up поднимает проценты");
    assert!(
        run("parallel_down") < base,
        "parallel_down снижает проценты"
    );
}
