import { addYears, DAY, dayNum, iso, r2, r4, type DealRow } from "./deal.ts";
import type { Rng } from "./random.ts";

type ExpertSegment =
  | "mortgage_30y"
  | "mortgage_other"
  | "consumer"
  | "auto"
  | "simple_deposit"
  | "simple_corp"
  | "rgm_loan";

interface ExpertSpec {
  discriminator: "ANN" | "RGM" | "SIMPLE";
  termYears: { min: number; max: number };
  amount: { min: number; max: number; median: number; sigma: number };
  float: number;
  subsidy: number;
  rate: { min: number; max: number };
  regularPeriods: readonly ("1M" | "3M")[];
  interestPeriods: readonly ("1M" | "3M" | "ENDDATE")[];
  behavior: string;
  isDeposit?: boolean;
  pickProduct: (rng: Rng) => string;
}

/**
 * Профиль `expert`: 1,5 млн сделок по ТЗ экспертов 3-го спринта:
 * - 60 % ANN с поведенческими досрочками (кредиты ФЛ: ипотека, потреб, авто);
 *   из них 40 % (24 % от всего портфеля) — 30-летние сделки;
 * - 20 % SIMPLE (равномерно/в конце срока, без поведенческих досрочек);
 * - 20 % RGM (дифференцированные).
 * Максимально разнообразная группировка по суммам, ставкам, срокам, датам и конвенциям.
 */
export const EXPERT_MIX = {
  segments: [
    ["mortgage_30y", 24],
    ["mortgage_other", 10],
    ["consumer", 16],
    ["auto", 10],
    ["simple_deposit", 12],
    ["simple_corp", 8],
    ["rgm_loan", 20],
  ] as const satisfies readonly (readonly [ExpertSegment, number])[],
  spec: {
    mortgage_30y: {
      discriminator: "ANN",
      termYears: { min: 30, max: 30 },
      amount: { min: 1_500_000, max: 25_000_000, median: 6_000_000, sigma: 0.7 },
      float: 0.1,
      subsidy: 0.3,
      rate: { min: 0.05, max: 0.19 },
      regularPeriods: ["1M"],
      interestPeriods: ["1M"],
      behavior: "PREPAYMENT_MORTGAGE",
      pickProduct: (rng) => (rng.chance(0.35) ? "IT_MORTGAGE" : "MORTGAGE_30Y"),
    },
    mortgage_other: {
      discriminator: "ANN",
      termYears: { min: 10, max: 25 },
      amount: { min: 1_000_000, max: 20_000_000, median: 4_200_000, sigma: 0.65 },
      float: 0.08,
      subsidy: 0.25,
      rate: { min: 0.06, max: 0.18 },
      regularPeriods: ["1M"],
      interestPeriods: ["1M"],
      behavior: "PREPAYMENT_MORTGAGE",
      pickProduct: () => "MORTGAGE",
    },
    consumer: {
      discriminator: "ANN",
      termYears: { min: 1, max: 7 },
      amount: { min: 50_000, max: 5_000_000, median: 400_000, sigma: 0.9 },
      float: 0,
      subsidy: 0,
      rate: { min: 0.11, max: 0.3 },
      regularPeriods: ["1M"],
      interestPeriods: ["1M"],
      behavior: "PREPAYMENT_CONSUMER",
      pickProduct: () => "CONSUMER_LOAN",
    },
    auto: {
      discriminator: "ANN",
      termYears: { min: 2, max: 7 },
      amount: { min: 300_000, max: 8_000_000, median: 1_600_000, sigma: 0.55 },
      float: 0,
      subsidy: 0.1,
      rate: { min: 0.08, max: 0.22 },
      regularPeriods: ["1M"],
      interestPeriods: ["1M"],
      behavior: "PREPAYMENT_AUTO",
      pickProduct: () => "AUTO_LOAN",
    },
    simple_deposit: {
      discriminator: "SIMPLE",
      termYears: { min: 1, max: 3 },
      amount: { min: 50_000, max: 20_000_000, median: 600_000, sigma: 1.2 },
      float: 0,
      subsidy: 0,
      rate: { min: 0.04, max: 0.16 },
      regularPeriods: ["1M"],
      interestPeriods: ["1M", "ENDDATE"],
      behavior: "",
      isDeposit: true,
      pickProduct: () => "DEPOSIT",
    },
    simple_corp: {
      discriminator: "SIMPLE",
      termYears: { min: 1, max: 7 },
      amount: { min: 1_000_000, max: 25_000_000, median: 8_000_000, sigma: 0.8 },
      float: 0.5,
      subsidy: 0,
      rate: { min: 0.07, max: 0.19 },
      regularPeriods: ["1M", "3M"],
      interestPeriods: ["1M", "3M"],
      behavior: "",
      pickProduct: () => "CORPORATE_SIMPLE",
    },
    rgm_loan: {
      discriminator: "RGM",
      termYears: { min: 1, max: 10 },
      amount: { min: 200_000, max: 25_000_000, median: 3_000_000, sigma: 1.0 },
      float: 0.4,
      subsidy: 0.05,
      rate: { min: 0.07, max: 0.22 },
      regularPeriods: ["1M", "3M"],
      interestPeriods: ["1M", "3M"],
      behavior: "PREPAYMENT_MR8_CRED",
      pickProduct: () => "CORPORATE_RGM",
    },
  } satisfies Record<ExpertSegment, ExpertSpec>,
};

function amount(rng: Rng, a: ExpertSpec["amount"]): number {
  const v = Math.exp(Math.log(a.median) + a.sigma * rng.normal());
  return r2(Math.min(a.max, Math.max(a.min, v)));
}

export function makeExpertDeal(
  rng: Rng,
  index: number,
  reportDate: string,
): DealRow {
  const segment = rng.weighted(EXPERT_MIX.segments);
  const spec: ExpertSpec = EXPERT_MIX.spec[segment];
  const discriminator = spec.discriminator;
  const isFloat = rng.chance(spec.float);
  const hasSub = rng.chance(spec.subsidy);
  const sign = spec.isDeposit ? -1 : 1;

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
    deal_id: `EXP${String(index + 1).padStart(8, "0")}`,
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
    product: spec.pickProduct(rng),
    behavior_model_cd: spec.behavior,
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
