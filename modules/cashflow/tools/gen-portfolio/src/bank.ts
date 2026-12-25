import { addYears, DAY, dayNum, iso, r2, r4, type DealRow } from "./deal.ts";
import type { Rng } from "./random.ts";

type Segment = "mortgage" | "consumer" | "auto" | "corporate" | "deposit";

interface SegmentSpec {
  /** Тип погашения с весами. */
  discriminator: readonly (readonly ["ANN" | "RGM" | "SIMPLE", number])[];
  termYears: { min: number; max: number };
  amount: { min: number; max: number; median: number; sigma: number };
  /** Доля FLOAT по CBKEY1M. */
  float: number;
  /** Доля с субсидией (госпрограммы). */
  subsidy: number;
  /** Диапазон ставки FIXED (для FLOAT — маржа 1–5 %). */
  rate: { min: number; max: number };
  regularPeriods: readonly ("1M" | "3M")[];
  interestPeriods: readonly ("1M" | "3M" | "ENDDATE")[];
  behavior: string;
  product: string;
}

/**
 * Профиль `bank`: портфель банка под ежедневный прогон 1,5 млн сделок у команды 3.
 * Доли по числу сделок: 35 % депозиты, 27 % потребкредиты, 18 % ипотека,
 * 12 % кредиты юрлицам, 8 % автокредиты. Код `behavior_model_cd` — по продукту.
 */
export const BANK_MIX = {
  segments: [
    ["deposit", 35],
    ["consumer", 27],
    ["mortgage", 18],
    ["corporate", 12],
    ["auto", 8],
  ] as const satisfies readonly (readonly [Segment, number])[],
  spec: {
    mortgage: {
      discriminator: [["ANN", 1]],
      termYears: { min: 10, max: 30 },
      amount: {
        min: 1_000_000,
        max: 20_000_000,
        median: 4_500_000,
        sigma: 0.6,
      },
      float: 0.05,
      subsidy: 0.3,
      rate: { min: 0.06, max: 0.18 },
      regularPeriods: ["1M"],
      interestPeriods: ["1M"],
      behavior: "PREPAYMENT_MORTGAGE",
      product: "SYN_MORTGAGE",
    },
    consumer: {
      discriminator: [
        ["ANN", 75],
        ["RGM", 25],
      ],
      termYears: { min: 1, max: 5 },
      amount: { min: 50_000, max: 3_000_000, median: 300_000, sigma: 0.8 },
      float: 0,
      subsidy: 0,
      rate: { min: 0.12, max: 0.3 },
      regularPeriods: ["1M"],
      interestPeriods: ["1M"],
      behavior: "PREPAYMENT_CONSUMER",
      product: "SYN_CONSUMER",
    },
    auto: {
      discriminator: [["ANN", 1]],
      termYears: { min: 2, max: 7 },
      amount: { min: 300_000, max: 8_000_000, median: 1_500_000, sigma: 0.5 },
      float: 0,
      subsidy: 0.1,
      rate: { min: 0.08, max: 0.2 },
      regularPeriods: ["1M"],
      interestPeriods: ["1M"],
      behavior: "PREPAYMENT_AUTO",
      product: "SYN_AUTO",
    },
    corporate: {
      discriminator: [
        ["SIMPLE", 50],
        ["RGM", 50],
      ],
      termYears: { min: 1, max: 7 },
      amount: {
        min: 1_000_000,
        max: 20_000_000,
        median: 8_000_000,
        sigma: 0.7,
      },
      float: 0.6,
      subsidy: 0,
      rate: { min: 0.08, max: 0.18 },
      regularPeriods: ["1M", "3M"],
      interestPeriods: ["1M", "3M"],
      behavior: "PREPAYMENT_MR8_CRED",
      product: "SYN_CORPORATE",
    },
    deposit: {
      discriminator: [["SIMPLE", 1]],
      termYears: { min: 1, max: 3 },
      amount: { min: 50_000, max: 20_000_000, median: 500_000, sigma: 1.2 },
      float: 0,
      subsidy: 0,
      rate: { min: 0.04, max: 0.16 },
      regularPeriods: ["1M"],
      interestPeriods: ["1M", "ENDDATE"],
      behavior: "PREPAYMENT_MR8_DEP",
      product: "SYN_DEPOSIT",
    },
  } satisfies Record<Segment, SegmentSpec>,
};

function amount(rng: Rng, a: SegmentSpec["amount"]): number {
  const v = Math.exp(Math.log(a.median) + a.sigma * rng.normal());
  return r2(Math.min(a.max, Math.max(a.min, v)));
}

export function makeBankDeal(
  rng: Rng,
  index: number,
  reportDate: string,
): DealRow {
  const segment = rng.weighted(BANK_MIX.segments);
  const spec: SegmentSpec = BANK_MIX.spec[segment];
  const discriminator = rng.weighted(spec.discriminator);
  const isFloat = rng.chance(spec.float);
  const hasSub = rng.chance(spec.subsidy);
  const isDeposit = segment === "deposit";
  const sign = isDeposit ? -1 : 1;

  const term = rng.int(spec.termYears.min, spec.termYears.max);
  const report = Date.parse(reportDate);
  const ageDays = Math.floor(rng.float() * Math.min(term * 365 - 1, 5 * 365));
  const dealDate = iso(report - ageDays * DAY);
  const maturity = addYears(dealDate, term);

  const start = amount(rng, spec.amount);
  const elapsed = ageDays / (term * 365);
  const current =
    discriminator === "SIMPLE"
      ? start
      : r2(start * Math.max(0.05, 1 - elapsed));

  const interestPeriod = rng.pick(spec.interestPeriods);
  const regularPeriod =
    discriminator === "SIMPLE" ? "ENDDATE" : rng.pick(spec.regularPeriods);
  const interestDay = dayNum(rng);

  const row: DealRow = {
    report_dttm: reportDate,
    discriminator,
    deal_id: `SYN${String(index + 1).padStart(8, "0")}`,
    currency_id: "RUB",
    start_principal_amt: sign * start,
    current_principal_amt: sign * current,
    deal_dttm: dealDate,
    maturity_dttm: maturity,
    rate_type_cd: isFloat ? "FLOAT" : "FIXED",
    interest_rate: isFloat
      ? r4(rng.uniform(0.01, 0.05))
      : r4(rng.uniform(spec.rate.min, spec.rate.max)),
    interest_payment_rule_start_dttm: dealDate,
    interest_payment_rule_period_cd: interestPeriod,
    interest_payment_rule_day_num: interestDay,
    day_convention_cd: rng.pick(["ACT/365", "ACT/ACT ISDA"] as const),
    regular_payment_rule_start_dttm:
      regularPeriod === "ENDDATE" ? "" : dealDate,
    regular_payment_rule_period_cd: regularPeriod,
    regular_payment_rule_day_num:
      regularPeriod === "ENDDATE" ? "" : interestDay,
    product: spec.product,
    behavior_model_cd: discriminator === "SIMPLE" ? "" : spec.behavior,
    deal_report_dttm: reportDate,
  };

  if (isFloat) {
    Object.assign(row, {
      base_indicator: "CBKEY1M",
      base_indicator_rate: 0.08,
      repricing_rule_start_dttm: dealDate,
      repricing_rule_period_cd: rng.pick(["1M", "3M"] as const),
      repricing_rule_day_num: dayNum(rng),
      indicator_lag_cd: "-1M",
      floor_limit_interest_rate: rng.chance(0.5)
        ? r4(rng.uniform(0.04, 0.08))
        : "",
      cap_limit_interest_rate: rng.chance(0.5)
        ? r4(rng.uniform(0.15, 0.3))
        : "",
    } satisfies DealRow);
  }

  if (hasSub) {
    Object.assign(row, {
      sub_rate_type_cd: "FLOAT",
      sub_interest_rate: r4(rng.uniform(0.01, 0.03)),
      sub_float_indicator: "CBKEY1M",
      sub_coeff_index: 1,
      sub_payment_rule_period_cd: "1M",
      sub_payment_rule_day_num: dayNum(rng),
      sub_payment_rule_start_dttm: dealDate,
      sub_repricing_rule_start_dttm: dealDate,
      sub_repricing_rule_period_cd: "1M",
      sub_repricing_rule_day_num: 1,
      sub_indicator_lag_cd: "-1M",
    } satisfies DealRow);
  }
  return row;
}
