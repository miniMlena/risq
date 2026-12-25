import assert from "node:assert/strict";
import { test } from "node:test";
import { BANK_MIX, makeBankDeal } from "./bank.ts";
import { DEAL_COLUMNS, makeDeal } from "./deal.ts";
import { makeExpertDeal } from "./expert.ts";
import { Rng } from "./random.ts";

const REPORT = "2022-08-31";
const sample = (n: number, seed = 42) => {
  const rng = new Rng(seed);
  return Array.from({ length: n }, (_, i) => makeDeal(rng, i, REPORT));
};

test("детерминизм: один seed — одинаковые сделки, другой — другие", () => {
  assert.deepEqual(sample(200), sample(200));
  assert.notDeepEqual(sample(200, 1), sample(200, 2));
});

test("распределение близко к заданному", () => {
  const deals = sample(50_000);
  const share = (f: (d: (typeof deals)[number]) => boolean) =>
    deals.filter(f).length / deals.length;
  const near = (v: number, target: number) =>
    assert.ok(Math.abs(v - target) < 0.01, `${v} ≉ ${target}`);
  near(
    share((d) => d.discriminator === "ANN"),
    0.35,
  );
  near(
    share((d) => d.discriminator === "RGM"),
    0.3,
  );
  near(
    share((d) => d.discriminator === "SIMPLE"),
    0.35,
  );
  near(
    share((d) => d.rate_type_cd === "FLOAT"),
    0.3,
  );
  near(
    share((d) => d.sub_rate_type_cd === "FLOAT"),
    0.1,
  );
  near(
    share((d) => Number(d.current_principal_amt) < 0),
    0.1,
  );
});

test("поля в границах контракта", () => {
  for (const d of sample(20_000)) {
    const amt = Math.abs(Number(d.start_principal_amt));
    assert.ok(amt >= 50_000 && amt <= 20_000_000);
    assert.ok(
      String(d.maturity_dttm) > REPORT,
      "сделка не погашена на дату расчёта",
    );
    assert.ok(String(d.deal_dttm) <= REPORT);
    const day = Number(d.interest_payment_rule_day_num);
    assert.ok(day === -1 || (day >= 1 && day <= 28));
    assert.ok(
      ["1M", "3M", "ENDDATE"].includes(
        String(d.interest_payment_rule_period_cd),
      ),
    );
    assert.ok(
      ["ACT/365", "ACT/ACT ISDA"].includes(String(d.day_convention_cd)),
    );
    if (d.rate_type_cd === "FLOAT") assert.equal(d.base_indicator, "CBKEY1M");
  }
  assert.equal(DEAL_COLUMNS.length, 48);
});

test("досрочки: без флага файл прежний, с флагом — своя колонка, остальные поля те же", async () => {
  const { dealStream, columnsFor } = await import("./generate.ts");
  const read = async (prepayShare: number) => {
    const rows: (string | number)[][] = [];
    for await (const r of dealStream({
      n: 3000,
      seed: 7,
      reportDate: REPORT,
      prepayShare,
    }))
      rows.push(r);
    return rows;
  };
  const plain = await read(0);
  const withPrepay = await read(0.3);
  assert.equal(columnsFor(0).length, 48);
  assert.equal(columnsFor(0.3).at(-1), "prepayment_schedule");
  assert.deepEqual(
    withPrepay.map((r) => r.slice(0, 48)),
    plain,
  );
  const sched = withPrepay.map((r) => String(r[48]));
  const share = sched.filter(Boolean).length / sched.length;
  assert.ok(share > 0.2 && share < 0.3, `доля ${share}`);
  for (const [i, s] of sched.entries()) {
    if (!s) continue;
    const row = withPrepay[i]!;
    const current = Number(row[5]);
    assert.ok(current > 0, "досрочки только у кредитов");
    const parts = s.split(" ").map((p) => p.split(","));
    const total = parts.reduce((a, [, v]) => a + Number(v), 0);
    assert.ok(total < current, "досрочки меньше остатка");
    for (const [d] of parts)
      assert.ok(d! > REPORT && d! < String(row[7]), "дата внутри срока");
  }
});

test("профиль bank: доли продуктов, модели досрочек, знаки", () => {
  const rng = new Rng(7);
  const deals = Array.from({ length: 50_000 }, (_, i) =>
    makeBankDeal(rng, i, REPORT),
  );
  const total = BANK_MIX.segments.reduce((s, [, w]) => s + w, 0);
  for (const [segment, w] of BANK_MIX.segments) {
    const spec = BANK_MIX.spec[segment];
    const got = deals.filter((d) => d.product === spec.product);
    assert.ok(Math.abs(got.length / deals.length - w / total) < 0.01, segment);
    assert.ok(
      got.every(
        (d) =>
          d.behavior_model_cd ===
          (d.discriminator === "SIMPLE" ? "" : spec.behavior),
      ),
    );
    const amt = got.map((d) => Math.abs(Number(d.start_principal_amt)));
    assert.ok(
      amt.every((a) => a >= spec.amount.min && a <= spec.amount.max),
      segment,
    );
  }
  for (const d of deals) {
    const deposit = d.product === "SYN_DEPOSIT";
    assert.equal(Number(d.current_principal_amt) < 0, deposit);
    assert.ok(
      String(d.maturity_dttm) > REPORT && String(d.deal_dttm) <= REPORT,
    );
  }
});

test("профиль default не меняется от появления профилей", () => {
  const rng = new Rng(42);
  const first = makeDeal(rng, 0, REPORT);
  assert.equal(first.deal_id, "SYN00000001");
  assert.equal(first.behavior_model_cd, undefined);
});

test("профиль expert: 60 % ANN (40 % из них 30-летние), 20 % SIMPLE, 20 % RGM", () => {
  const rng = new Rng(42);
  const deals = Array.from({ length: 50_000 }, (_, i) =>
    makeExpertDeal(rng, i, REPORT),
  );
  const share = (f: (d: (typeof deals)[number]) => boolean) =>
    deals.filter(f).length / deals.length;
  const near = (v: number, target: number) =>
    assert.ok(Math.abs(v - target) < 0.015, `${v} ≉ ${target}`);

  const ann = deals.filter((d) => d.discriminator === "ANN");
  near(ann.length / deals.length, 0.6);
  near(
    share((d) => d.discriminator === "SIMPLE"),
    0.2,
  );
  near(
    share((d) => d.discriminator === "RGM"),
    0.2,
  );
  assert.ok(
    ann.every((d) => Boolean(d.behavior_model_cd)),
    "у всех ANN задана модель досрочки",
  );
  assert.ok(
    deals
      .filter((d) => d.discriminator === "SIMPLE")
      .every((d) => d.behavior_model_cd === ""),
    "у SIMPLE нет поведенческих досрочек",
  );
  const termYears = (d: (typeof deals)[number]) =>
    Number(String(d.maturity_dttm).slice(0, 4)) -
    Number(String(d.deal_dttm).slice(0, 4));
  const ann30Share = ann.filter((d) => termYears(d) === 30).length / ann.length;
  near(ann30Share, 0.4);
});
