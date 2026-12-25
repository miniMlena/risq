import { describe, expect, it } from 'vitest';
import {
  buildPresetSpecs,
  expandNewBusiness,
  projectNewBusinessCashflow,
  toCfgenJson,
  toDealsCsv,
} from './newBusiness';

describe('newBusiness stress 12-bucket model', () => {
  it('builds 12 buckets across multiple products and expands deals with provenance', () => {
    const specs = buildPresetSpecs('base');
    expect(new Set(specs.map((s) => s.bucket)).size).toBe(12);
    const deals = expandNewBusiness('2022-08-31', specs);
    expect(deals.length).toBeGreaterThan(500);

    const b1 = deals.find((d) => d.bucket === 1 && d.product === 'MORTGAGE:30y');
    expect(b1).toBeDefined();
    expect(b1?.dealDttm).toBe('2022-09-15');
    expect(b1?.principal).toBeGreaterThan(0);

    const dep = deals.find((d) => d.discriminator === 'SIMPLE');
    expect(dep?.principal).toBeLessThan(0);
    expect(dep?.behaviorModelCd).toBe('');
  });

  it('projects cashflows without prepayment on SIMPLE and serializes JSON/CSV', () => {
    const specs = buildPresetSpecs('stress_up').filter((s) => s.bucket <= 2);
    const deals = expandNewBusiness('2022-08-31', specs);
    const proj = projectNewBusinessCashflow('2022-08-31', deals, {
      shiftBp: 300,
      useBehavior: true,
      horizonMonths: 15,
    });
    expect(proj).toHaveLength(15);
    expect(proj.some((m) => m.assetsPrepayment > 0)).toBe(true);
    expect(proj.some((m) => m.liabilitiesOutflow > 0)).toBe(true);

    const json = JSON.parse(toCfgenJson(specs));
    expect(json.buckets.length).toBe(specs.length);

    const csv = toDealsCsv(deals.slice(0, 3));
    const lines = csv.trim().split('\n');
    expect(lines).toHaveLength(4);
    expect(lines[0]?.split(',')).toHaveLength(48);
  });
});
