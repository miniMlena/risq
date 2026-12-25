export type Discriminator = 'ANN' | 'RGM' | 'SIMPLE';

export interface NewBusinessSpec {
  id: string;
  bucket: number; // 1..12
  product: string;
  variant: string;
  discriminator: Discriminator;
  volume: number; // RUB (positive magnitude; sign via is_liability)
  isLiability: boolean;
  dealCount: number;
  termMonths: number;
  rateType: 'FIXED' | 'FLOAT';
  interestRate: number; // decimal, e.g. 0.16
  behaviorModelCd: string;
}

export interface SpawnedDeal {
  bucket: number;
  dealId: string;
  product: string;
  variant: string;
  discriminator: Discriminator;
  reportDttm: string;
  dealDttm: string;
  maturityDttm: string;
  principal: number; // signed
  rateType: 'FIXED' | 'FLOAT';
  interestRate: number;
  termMonths: number;
  behaviorModelCd: string;
}

export interface MonthProjection {
  month: string; // YYYY-MM
  assetsPrincipal: number;
  assetsInterest: number;
  assetsPrepayment: number;
  liabilitiesOutflow: number;
}

export type StressPresetId = 'base' | 'stress_up' | 'volume_drop';

const BEHAVIOR_RATES: Record<string, number> = {
  PREPAYMENT_MORTGAGE: 0.01,
  PREPAYMENT_CONSUMER: 0.015,
  PREPAYMENT_AUTO: 0.012,
  PREPAYMENT_MR8_CRED: 0.005,
};

const MAX_MONTHLY_PREPAY = 0.02;

function daysInMonth(year: number, month1: number): number {
  return new Date(Date.UTC(year, month1, 0)).getUTCDate();
}

export function addMonthsIso(isoDate: string, months: number, fixedDay?: number): string {
  const parts = isoDate.split('-').map(Number);
  const y0 = parts[0] ?? 2022;
  const m0 = parts[1] ?? 1;
  const d0 = parts[2] ?? 15;
  const total = y0 * 12 + (m0 - 1) + months;
  const y = Math.floor(total / 12);
  const m = (total % 12) + 1;
  const maxD = daysInMonth(y, m);
  const d = Math.min(fixedDay ?? d0, maxD);
  return `${String(y).padStart(4, '0')}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
}

function slug(s: string): string {
  return s
    .toUpperCase()
    .replace(/[^A-Z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '');
}

export interface ProductTemplate {
  product: string;
  variant: string;
  discriminator: Discriminator;
  volume: number;
  isLiability: boolean;
  dealCount: number;
  termMonths: number;
  rateType: 'FIXED' | 'FLOAT';
  interestRate: number;
  behaviorModelCd: string;
}

export const DEFAULT_TEMPLATES: ProductTemplate[] = [
  {
    product: 'MORTGAGE',
    variant: '30y',
    discriminator: 'ANN',
    volume: 180_000_000,
    isLiability: false,
    dealCount: 18,
    termMonths: 360,
    rateType: 'FIXED',
    interestRate: 0.16,
    behaviorModelCd: 'PREPAYMENT_MORTGAGE',
  },
  {
    product: 'IT_MORTGAGE',
    variant: '15y',
    discriminator: 'ANN',
    volume: 75_000_000,
    isLiability: false,
    dealCount: 10,
    termMonths: 180,
    rateType: 'FIXED',
    interestRate: 0.06,
    behaviorModelCd: 'PREPAYMENT_MORTGAGE',
  },
  {
    product: 'AUTO_LOAN',
    variant: 'std',
    discriminator: 'ANN',
    volume: 42_000_000,
    isLiability: false,
    dealCount: 14,
    termMonths: 60,
    rateType: 'FIXED',
    interestRate: 0.15,
    behaviorModelCd: 'PREPAYMENT_AUTO',
  },
  {
    product: 'CONSUMER_LOAN',
    variant: 'std',
    discriminator: 'ANN',
    volume: 32_000_000,
    isLiability: false,
    dealCount: 20,
    termMonths: 36,
    rateType: 'FIXED',
    interestRate: 0.21,
    behaviorModelCd: 'PREPAYMENT_CONSUMER',
  },
  {
    product: 'DEPOSIT',
    variant: '1y',
    discriminator: 'SIMPLE',
    volume: 130_000_000,
    isLiability: true,
    dealCount: 10,
    termMonths: 12,
    rateType: 'FIXED',
    interestRate: 0.145,
    behaviorModelCd: '',
  },
];

export function buildPresetSpecs(preset: StressPresetId): NewBusinessSpec[] {
  const out: NewBusinessSpec[] = [];
  const volFactor = preset === 'volume_drop' ? 0.6 : 1.0;
  const rateDelta = preset === 'stress_up' ? 0.03 : 0.0;

  for (let b = 1; b <= 12; b++) {
    for (const tpl of DEFAULT_TEMPLATES) {
      out.push({
        id: `b${b}_${tpl.product}_${tpl.variant}`,
        bucket: b,
        product: tpl.product,
        variant: tpl.variant,
        discriminator: tpl.discriminator,
        volume: Math.round(tpl.volume * volFactor),
        isLiability: tpl.isLiability,
        dealCount: tpl.dealCount,
        termMonths: tpl.termMonths,
        rateType: tpl.rateType,
        interestRate: Number(
          (tpl.interestRate + (tpl.product === 'IT_MORTGAGE' ? 0 : rateDelta)).toFixed(4),
        ),
        behaviorModelCd: tpl.discriminator === 'SIMPLE' ? '' : tpl.behaviorModelCd,
      });
    }
  }
  return out;
}

export function expandNewBusiness(reportDate: string, specs: NewBusinessSpec[]): SpawnedDeal[] {
  const deals: SpawnedDeal[] = [];
  for (const s of specs) {
    if (s.bucket < 1 || s.bucket > 12 || s.termMonths < 1 || s.volume <= 0) continue;
    const count = Math.max(1, Math.round(s.dealCount));
    const sign = s.isLiability ? -1 : 1;
    const perDeal = sign * (s.volume / count);
    const dealDttm = addMonthsIso(reportDate, s.bucket, 15);
    const maturityDttm = addMonthsIso(dealDttm, s.termMonths);
    const pSlug = slug(s.product) || 'PROD';
    const vSlug = slug(s.variant) || 'STD';
    const behavior = s.discriminator === 'SIMPLE' ? '' : s.behaviorModelCd.trim();

    for (let i = 1; i <= count; i++) {
      deals.push({
        bucket: s.bucket,
        dealId: `NB_B${String(s.bucket).padStart(2, '0')}_${pSlug}_${vSlug}_${String(i).padStart(4, '0')}`,
        product: s.variant.trim() ? `${s.product.trim()}:${s.variant.trim()}` : s.product.trim(),
        variant: s.variant.trim(),
        discriminator: s.discriminator,
        reportDttm: reportDate,
        dealDttm,
        maturityDttm,
        principal: Math.round(perDeal * 100) / 100,
        rateType: s.rateType,
        interestRate: s.interestRate,
        termMonths: s.termMonths,
        behaviorModelCd: behavior,
      });
    }
  }
  return deals;
}

export function projectNewBusinessCashflow(
  reportDate: string,
  deals: SpawnedDeal[],
  opts: { shiftBp: number; useBehavior: boolean; horizonMonths?: number },
): MonthProjection[] {
  const horizon = opts.horizonMonths ?? 24;
  const map = new Map<string, MonthProjection>();
  for (let m = 1; m <= horizon; m++) {
    const ym = addMonthsIso(reportDate, m, 1).slice(0, 7);
    map.set(ym, {
      month: ym,
      assetsPrincipal: 0,
      assetsInterest: 0,
      assetsPrepayment: 0,
      liabilitiesOutflow: 0,
    });
  }

  const shift = opts.shiftBp / 10_000;
  for (const d of deals) {
    const sign = d.principal < 0 ? -1 : 1;
    let bal = Math.abs(d.principal);
    const r = Math.max(0, d.interestRate + (d.rateType === 'FLOAT' ? shift : 0));
    const i = r / 12;
    const nTotal = d.termMonths;
    const smm =
      opts.useBehavior && d.discriminator !== 'SIMPLE'
        ? Math.min(MAX_MONTHLY_PREPAY, Math.max(0, BEHAVIOR_RATES[d.behaviorModelCd] ?? 0))
        : 0;

    let annPmt =
      d.discriminator === 'ANN' && nTotal > 0
        ? i === 0
          ? bal / nTotal
          : (bal * i) / (1 - Math.pow(1 + i, -nTotal))
        : 0;
    let rgmShare = d.discriminator === 'RGM' && nTotal > 0 ? bal / nTotal : 0;

    for (let k = 1; k <= nTotal && bal > 0.005; k++) {
      const payDate = addMonthsIso(d.dealDttm, k);
      const ym = payDate.slice(0, 7);
      const slot = map.get(ym);

      const interest = bal * i;
      let principal = 0;
      if (k === nTotal) {
        principal = bal;
      } else if (d.discriminator === 'ANN') {
        principal = Math.min(bal, Math.max(0, annPmt - interest));
      } else if (d.discriminator === 'RGM') {
        principal = Math.min(bal, rgmShare);
      }
      bal = Math.max(0, bal - principal);

      let prepay = 0;
      if (smm > 0 && k < nTotal && bal > 0.005) {
        prepay = Math.min(bal, bal * smm);
        bal = Math.max(0, bal - prepay);
        const rem = nTotal - k;
        if (rem > 0 && bal > 0.005) {
          if (d.discriminator === 'ANN') {
            annPmt = i === 0 ? bal / rem : (bal * i) / (1 - Math.pow(1 + i, -rem));
          } else if (d.discriminator === 'RGM') {
            rgmShare = bal / rem;
          }
        }
      }

      if (slot) {
        if (sign > 0) {
          slot.assetsPrincipal += principal;
          slot.assetsInterest += interest;
          slot.assetsPrepayment += prepay;
        } else {
          slot.liabilitiesOutflow += principal + interest;
        }
      }
    }
  }

  return Array.from(map.values());
}

export function toCfgenJson(specs: NewBusinessSpec[]): string {
  const payload = {
    buckets: specs
      .filter((s) => s.volume > 0)
      .map((s) => ({
        bucket: s.bucket,
        product: s.product,
        variant: s.variant || undefined,
        discriminator: s.discriminator,
        volume: s.volume,
        is_liability: s.isLiability || undefined,
        deal_count: s.dealCount,
        term_months: s.termMonths,
        rate_type_cd: s.rateType,
        interest_rate: s.interestRate,
        behavior_model_cd:
          s.discriminator === 'SIMPLE' ? undefined : s.behaviorModelCd || undefined,
      })),
  };
  return JSON.stringify(payload, null, 2);
}

const CONTRACT_COLUMNS = [
  'report_dttm',
  'discriminator',
  'deal_id',
  'currency_id',
  'start_principal_amt',
  'current_principal_amt',
  'deal_dttm',
  'maturity_dttm',
  'rate_type_cd',
  'interest_rate',
  'base_indicator_rate',
  'base_indicator',
  'interest_payment_rule_start_dttm',
  'interest_payment_rule_period_cd',
  'interest_payment_rule_day_num',
  'day_convention_cd',
  'regular_payment_rule_start_dttm',
  'regular_payment_rule_period_cd',
  'regular_payment_rule_day_num',
  'repricing_rule_start_dttm',
  'repricing_rule_period_cd',
  'repricing_rule_day_num',
  'accrued_interest',
  'product',
  'behavior_model_cd',
  'interest_payment',
  'principal_payment',
  'repricing_dttm_schedule',
  'repricing_dttm_rate_schedule',
  'repricing_dttm_rate_schedule_fixed',
  'cap_limit_interest_rate',
  'floor_limit_interest_rate',
  'sub_rate_type_cd',
  'sub_interest_rate',
  'sub_float_indicator',
  'sub_payment_rule_period_cd',
  'sub_payment_rule_day_num',
  'sub_payment_rule_start_dttm',
  'sub_repricing_rule_start_dttm',
  'sub_repricing_rule_period_cd',
  'sub_repricing_rule_day_num',
  'sub_cap_limit_interest_rate',
  'sub_floor_limit_interest_rate',
  'sub_coeff_index',
  'deal_report_dttm',
  'sub_repricing_rule_first_event_flg',
  'indicator_lag_cd',
  'sub_indicator_lag_cd',
] as const;

export function toDealsCsv(deals: SpawnedDeal[]): string {
  const lines = [CONTRACT_COLUMNS.join(',')];
  for (const d of deals) {
    const day = Number(d.dealDttm.slice(8, 10));
    const row: Record<string, string> = {
      report_dttm: d.reportDttm,
      discriminator: d.discriminator,
      deal_id: d.dealId,
      currency_id: 'RUB',
      start_principal_amt: d.principal.toFixed(2),
      current_principal_amt: d.principal.toFixed(2),
      deal_dttm: d.dealDttm,
      maturity_dttm: d.maturityDttm,
      rate_type_cd: d.rateType,
      interest_rate: d.interestRate.toFixed(6),
      base_indicator: d.rateType === 'FLOAT' ? 'CBKEY1M' : '',
      interest_payment_rule_start_dttm: d.dealDttm,
      interest_payment_rule_period_cd: '1M',
      interest_payment_rule_day_num: String(day),
      day_convention_cd: 'ACT/ACT ISDA',
      regular_payment_rule_start_dttm: d.discriminator === 'SIMPLE' ? '' : d.dealDttm,
      regular_payment_rule_period_cd: d.discriminator === 'SIMPLE' ? 'ENDDATE' : '1M',
      regular_payment_rule_day_num: d.discriminator === 'SIMPLE' ? '' : String(day),
      repricing_rule_start_dttm: d.rateType === 'FLOAT' ? d.dealDttm : '',
      repricing_rule_period_cd: d.rateType === 'FLOAT' ? '1M' : '',
      repricing_rule_day_num: d.rateType === 'FLOAT' ? String(day) : '',
      product: d.product,
      behavior_model_cd: d.behaviorModelCd,
      deal_report_dttm: d.reportDttm,
    };
    lines.push(CONTRACT_COLUMNS.map((c) => row[c] ?? '').join(','));
  }
  return lines.join('\n') + '\n';
}
