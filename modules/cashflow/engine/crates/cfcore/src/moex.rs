//! Прогноз индикатора из бескупонной G-кривой MOEX команды 2 (QuantumTeam), H14.
//!
//! Вход — экспорт `GET /api/v1/exports/curves/{id}/moex.csv`:
//! `trade_date,scenario,[bucket_code,]tenor_years,rate`, ставка — годовая
//! эффективная в долях. Выход — ступенчатая кривая формата 2б по сценариям:
//! точка на каждый месяц от даты торгов, значение — простая форвардная ставка
//! на этот месяц, `f = (DF(t₀)/DF(t₁) − 1)/(t₁ − t₀)`, `DF(t) = (1 + z(t))^(−t)`,
//! `t` — годы ACT/365, `z` — линейная интерполяция по сроку, за краями — плоско.

use std::collections::BTreeMap;
use std::io::Read;

use chrono::{Months, NaiveDate};

/// H14: прогноз CBKEY1M = месячная форвардная ставка G-кривой MOEX.
pub const H14_INDICATOR_FROM_MOEX_FORWARD: bool = true;

/// Кривая одного сценария: дата торгов и точки (срок в годах, ставка), по сроку.
#[derive(Debug, Clone)]
pub struct ZeroCurve {
    pub trade_date: NaiveDate,
    pub points: Vec<(f64, f64)>,
}

impl ZeroCurve {
    /// Ставка на срок `t` лет: линейно между узлами, за краями — крайний узел.
    pub fn zero(&self, t: f64) -> f64 {
        let p = &self.points;
        let k = p.partition_point(|(x, _)| *x < t);
        if k == 0 {
            return p[0].1;
        }
        if k == p.len() {
            return p[k - 1].1;
        }
        let ((x0, y0), (x1, y1)) = (p[k - 1], p[k]);
        y0 + (y1 - y0) * (t - x0) / (x1 - x0)
    }

    pub fn discount(&self, t: f64) -> f64 {
        (1.0 + self.zero(t)).powf(-t)
    }

    /// Ступенчатый прогноз: `(дата начала месяца k, форвард на [k, k+1])`, k < `months`.
    pub fn monthly_forwards(&self, months: u32) -> Vec<(NaiveDate, f64)> {
        let years = |d: NaiveDate| (d - self.trade_date).num_days() as f64 / 365.0;
        let at = |k: u32| {
            self.trade_date
                .checked_add_months(Months::new(k))
                .expect("дата в пределах календаря")
        };
        (0..months)
            .map(|k| {
                let (d0, d1) = (at(k), at(k + 1));
                let (t0, t1) = (years(d0), years(d1));
                let f = (self.discount(t0) / self.discount(t1) - 1.0) / (t1 - t0);
                (d0, f)
            })
            .collect()
    }
}

/// Разбор `moex.csv`: сценарий → кривая на последнюю дату торгов в файле.
pub fn parse_moex<R: Read>(reader: R) -> Result<BTreeMap<String, ZeroCurve>, String> {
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
    let (cd, cs, ct, cr) = (
        col("trade_date")?,
        col("scenario")?,
        col("tenor_years")?,
        col("rate")?,
    );
    let mut raw: BTreeMap<(String, NaiveDate), Vec<(f64, f64)>> = BTreeMap::new();
    for (n, rec) in rdr.records().enumerate() {
        let rec = rec.map_err(|e| e.to_string())?;
        let line = n + 2;
        let get = |i: usize| rec.get(i).unwrap_or_default();
        let date = NaiveDate::parse_from_str(get(cd), "%Y-%m-%d")
            .map_err(|_| format!("строка {line}: trade_date не YYYY-MM-DD"))?;
        let num = |i: usize, what: &str| {
            get(i)
                .parse::<f64>()
                .map_err(|_| format!("строка {line}: {what} не число"))
        };
        let (tenor, rate) = (num(ct, "tenor_years")?, num(cr, "rate")?);
        if tenor.is_nan() || tenor <= 0.0 {
            return Err(format!("строка {line}: tenor_years должен быть > 0"));
        }
        if !(-0.5..1.0).contains(&rate) {
            return Err(format!(
                "строка {line}: rate {rate} — ожидаются доли (0.13 = 13 %), не проценты"
            ));
        }
        raw.entry((get(cs).to_string(), date))
            .or_default()
            .push((tenor, rate));
    }
    let mut out: BTreeMap<String, ZeroCurve> = BTreeMap::new();
    // ключи упорядочены по (сценарий, дата): последняя дата сценария перезаписывает ранние
    for ((scenario, trade_date), mut points) in raw {
        points.sort_by(|a, b| a.0.total_cmp(&b.0));
        points.dedup_by(|a, b| a.0 == b.0);
        out.insert(scenario, ZeroCurve { trade_date, points });
    }
    if out.is_empty() {
        return Err("в файле нет точек кривой".into());
    }
    Ok(out)
}

/// Файл формата 2б (`indicator,date,rate,scenario`) по всем сценариям.
pub fn to_curves_csv(curves: &BTreeMap<String, ZeroCurve>, indicator: &str, months: u32) -> String {
    let mut s = String::from("indicator,date,rate,scenario\n");
    for (scenario, curve) in curves {
        for (d, f) in curve.monthly_forwards(months) {
            s.push_str(&format!("{indicator},{d},{f:.8},{scenario}\n"));
        }
    }
    s
}

#[cfg(test)]
mod tests {
    use super::*;

    fn d(s: &str) -> NaiveDate {
        NaiveDate::parse_from_str(s, "%Y-%m-%d").unwrap()
    }

    #[test]
    fn flat_curve_gives_flat_forward() {
        let c = ZeroCurve {
            trade_date: d("2026-09-10"),
            points: vec![(0.5, 0.10), (10.0, 0.10)],
        };
        for (_, f) in c.monthly_forwards(24) {
            // простая ставка на месяц при годовой эффективной 10 %
            let dt = 30.5 / 365.0;
            let approx = (1.1_f64.powf(dt) - 1.0) / dt;
            assert!((f - approx).abs() < 2e-4, "{f} vs {approx}");
        }
    }

    #[test]
    fn rising_curve_gives_forward_above_zero_rate() {
        let c = ZeroCurve {
            trade_date: d("2026-09-10"),
            points: vec![(1.0, 0.10), (2.0, 0.12)],
        };
        let fw = c.monthly_forwards(24);
        assert_eq!(fw[0].0, d("2026-09-10"));
        assert_eq!(fw[1].0, d("2026-10-10"));
        assert!(
            fw[18].1 > c.zero(1.5),
            "форвард на растущей кривой выше нуля"
        );
        assert!(fw.windows(2).skip(12).all(|w| w[1].1 >= w[0].1 - 1e-12));
    }

    #[test]
    fn parse_takes_latest_trade_date_and_rejects_percent() {
        let csv = "trade_date,scenario,tenor_years,rate\n\
                   2026-09-09,base,1,0.11\n2026-09-10,base,2,0.13\n2026-09-10,base,1,0.12\n";
        let c = parse_moex(csv.as_bytes()).unwrap();
        assert_eq!(c["base"].trade_date, d("2026-09-10"));
        assert_eq!(c["base"].points, vec![(1.0, 0.12), (2.0, 0.13)]);

        let pct = "trade_date,scenario,tenor_years,rate\n2026-09-10,base,1,13.2\n";
        assert!(parse_moex(pct.as_bytes()).unwrap_err().contains("доли"));
    }
}
