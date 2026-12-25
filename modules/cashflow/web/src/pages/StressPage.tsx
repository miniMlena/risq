import { useMemo, useState } from 'react';
import { EChart, type EChartOption } from '../components/EChart';
import { StatTile } from '../components/StatTile';
import ui from '../components/ui.module.css';
import { fmtDate, fmtInt, fmtMoney, fmtRate } from '../format';
import {
  buildPresetSpecs,
  expandNewBusiness,
  projectNewBusinessCashflow,
  toCfgenJson,
  toDealsCsv,
  type Discriminator,
  type NewBusinessSpec,
  type StressPresetId,
} from '../stress/newBusiness';
import styles from './Page.module.css';
import sp from './StressPage.module.css';

function downloadFile(filename: string, content: string, mime: string) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

const BUCKETS = Array.from({ length: 12 }, (_, i) => i + 1);

export function StressPage() {
  const [reportDate, setReportDate] = useState('2022-08-31');
  const [shiftBp, setShiftBp] = useState(0);
  const [useBehavior, setUseBehavior] = useState(true);
  const [activeBucket, setActiveBucket] = useState<number>(1);
  const [specs, setSpecs] = useState<NewBusinessSpec[]>(() => buildPresetSpecs('base'));

  const deals = useMemo(() => expandNewBusiness(reportDate, specs), [reportDate, specs]);
  const projection = useMemo(
    () =>
      projectNewBusinessCashflow(reportDate, deals, { shiftBp, useBehavior, horizonMonths: 24 }),
    [reportDate, deals, shiftBp, useBehavior],
  );

  const visibleSpecs = useMemo(
    () => specs.filter((s) => s.bucket === activeBucket),
    [specs, activeBucket],
  );

  const totals = useMemo(() => {
    let assetsVol = 0;
    let liabVol = 0;
    for (const d of deals) {
      if (d.principal >= 0) assetsVol += d.principal;
      else liabVol += Math.abs(d.principal);
    }
    const projInterest = projection.reduce((s, m) => s + m.assetsInterest, 0);
    const projPrepay = projection.reduce((s, m) => s + m.assetsPrepayment, 0);
    return { assetsVol, liabVol, projInterest, projPrepay };
  }, [deals, projection]);

  const applyPreset = (id: StressPresetId) => {
    setSpecs(buildPresetSpecs(id));
    setShiftBp(id === 'stress_up' ? 300 : 0);
  };

  const updateSpec = (id: string, patch: Partial<NewBusinessSpec>) => {
    setSpecs((prev) => prev.map((s) => (s.id === id ? { ...s, ...patch } : s)));
  };

  const replicateToAllBuckets = (src: NewBusinessSpec) => {
    setSpecs((prev) => {
      const rest = prev.filter((s) => !(s.product === src.product && s.variant === src.variant));
      const copies = BUCKETS.map((b) => ({
        ...src,
        id: `b${b}_${src.product}_${src.variant}`,
        bucket: b,
      }));
      return [...rest, ...copies].sort((a, b) => a.bucket - b.bucket);
    });
  };

  const addProductRow = () => {
    const idx = specs.length + 1;
    setSpecs((prev) => [
      ...prev,
      {
        id: `b${activeBucket}_custom_${idx}`,
        bucket: activeBucket,
        product: 'NEW_PRODUCT',
        variant: `v${idx}`,
        discriminator: 'ANN',
        volume: 50_000_000,
        isLiability: false,
        dealCount: 10,
        termMonths: 60,
        rateType: 'FIXED',
        interestRate: 0.15,
        behaviorModelCd: 'PREPAYMENT_CONSUMER',
      },
    ]);
  };

  const removeSpec = (id: string) => {
    setSpecs((prev) => prev.filter((s) => s.id !== id));
  };

  const volumeChartOption = useMemo<EChartOption>(() => {
    const products = Array.from(
      new Set(specs.map((s) => (s.variant ? `${s.product}:${s.variant}` : s.product))),
    );
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0, type: 'scroll' },
      grid: { left: 60, right: 16, top: 20, bottom: 54 },
      xAxis: { type: 'category', data: BUCKETS.map((b) => `Бакет ${b}`) },
      yAxis: {
        type: 'value',
        axisLabel: { formatter: (v: number) => `${(v / 1e6).toFixed(0)} млн` },
      },
      series: products.map((prod) => ({
        name: prod,
        type: 'bar',
        stack: 'origination',
        data: BUCKETS.map((b) => {
          const sum = specs
            .filter(
              (s) =>
                s.bucket === b && (s.variant ? `${s.product}:${s.variant}` : s.product) === prod,
            )
            .reduce((acc, s) => acc + (s.isLiability ? -s.volume : s.volume), 0);
          return Math.round(sum);
        }),
      })),
    };
  }, [specs]);

  const cashflowChartOption = useMemo<EChartOption>(() => {
    return {
      tooltip: { trigger: 'axis' },
      legend: { bottom: 0 },
      grid: { left: 60, right: 16, top: 20, bottom: 48 },
      xAxis: { type: 'category', data: projection.map((m) => m.month) },
      yAxis: {
        type: 'value',
        axisLabel: { formatter: (v: number) => `${(v / 1e6).toFixed(0)} млн` },
      },
      series: [
        {
          name: 'Тело (активы)',
          type: 'bar',
          stack: 'inflow',
          data: projection.map((m) => Math.round(m.assetsPrincipal)),
        },
        {
          name: 'Проценты (активы)',
          type: 'bar',
          stack: 'inflow',
          data: projection.map((m) => Math.round(m.assetsInterest)),
        },
        {
          name: 'Досрочно (prepayment)',
          type: 'bar',
          stack: 'inflow',
          data: projection.map((m) => Math.round(m.assetsPrepayment)),
        },
        {
          name: 'Пассивы (выплаты)',
          type: 'line',
          data: projection.map((m) => Math.round(m.liabilitiesOutflow)),
        },
      ],
    };
  }, [projection]);

  return (
    <div className={styles.page}>
      <section className={ui.card}>
        <div className={styles.headerRow}>
          <div>
            <h1 className={styles.title}>Стресс-выдачи: 12 месячных бакетов</h1>
            <p className={styles.subtitle}>
              Планирование новых сделок по продуктам на 12 месяцев вперёд, быстрый расчёт потоков и
              выгрузка JSON/CSV для <code>cfgen --new-business</code>
            </p>
          </div>
          <div className={styles.actions}>
            <button
              type="button"
              className={ui.button}
              onClick={() =>
                downloadFile('stress_new_business.json', toCfgenJson(specs), 'application/json')
              }
            >
              Скачать JSON (для cfgen)
            </button>
            <button
              type="button"
              className={ui.button}
              onClick={() => downloadFile('new_business_deals.csv', toDealsCsv(deals), 'text/csv')}
            >
              Скачать сделки CSV
            </button>
          </div>
        </div>

        <div className={sp.controls}>
          <label className={sp.field}>
            <span>Дата расчёта (T0)</span>
            <input
              type="date"
              className={sp.input}
              value={reportDate}
              onChange={(e) => e.target.value && setReportDate(e.target.value)}
            />
          </label>
          <label className={sp.field}>
            <span>Сдвиг ставок FLOAT, б.п.</span>
            <input
              type="number"
              className={sp.input}
              value={shiftBp}
              onChange={(e) => setShiftBp(Number(e.target.value) || 0)}
            />
          </label>
          <label className={sp.field}>
            <span>Досрочки H13 (≤2%/мес, без SIMPLE)</span>
            <input
              type="checkbox"
              checked={useBehavior}
              onChange={(e) => setUseBehavior(e.target.checked)}
            />
          </label>
          <button type="button" className={ui.button} onClick={() => applyPreset('base')}>
            Базовый план
          </button>
          <button type="button" className={ui.button} onClick={() => applyPreset('stress_up')}>
            Стресс +300 б.п.
          </button>
          <button type="button" className={ui.button} onClick={() => applyPreset('volume_drop')}>
            Спад выдач −40%
          </button>
        </div>
      </section>

      <div className={styles.statsGrid}>
        <StatTile label="Создано сделок (12 бакетов)" value={fmtInt(deals.length)} />
        <StatTile label="Новые активы (выдачи)" value={fmtMoney(totals.assetsVol)} />
        <StatTile label="Новые пассивы (депозиты)" value={fmtMoney(totals.liabVol)} />
        <StatTile label="Прогноз % за 24 мес." value={fmtMoney(totals.projInterest)} />
        <StatTile label="Досрочки за 24 мес." value={fmtMoney(totals.projPrepay)} />
      </div>

      <section className={ui.card}>
        <div className={styles.headerRow}>
          <h2 className={styles.sectionTitle}>Параметры выдач по бакетам</h2>
          <button type="button" className={ui.button} onClick={addProductRow}>
            + Добавить продукт / вид
          </button>
        </div>

        <div className={sp.bucketTabs}>
          {BUCKETS.map((b) => (
            <button
              key={b}
              type="button"
              className={b === activeBucket ? `${sp.bucketTab} ${sp.bucketActive}` : sp.bucketTab}
              onClick={() => setActiveBucket(b)}
            >
              Бакет {b} ({b}M)
            </button>
          ))}
        </div>

        <div className={sp.tableWrap}>
          <table className={sp.table}>
            <thead>
              <tr>
                <th>Продукт</th>
                <th>Вид</th>
                <th>Тип</th>
                <th>Сторона</th>
                <th>Объём, ₽</th>
                <th>Сделок</th>
                <th>Срок, мес.</th>
                <th>Ставка, %</th>
                <th>Модель досрочек</th>
                <th>Действия</th>
              </tr>
            </thead>
            <tbody>
              {visibleSpecs.map((s) => (
                <tr key={s.id}>
                  <td>
                    <input
                      className={sp.numInput}
                      value={s.product}
                      onChange={(e) => updateSpec(s.id, { product: e.target.value })}
                    />
                  </td>
                  <td>
                    <input
                      className={`${sp.numInput} ${sp.smallInput}`}
                      value={s.variant}
                      onChange={(e) => updateSpec(s.id, { variant: e.target.value })}
                    />
                  </td>
                  <td>
                    <select
                      className={sp.input}
                      value={s.discriminator}
                      onChange={(e) => {
                        const d = e.target.value as Discriminator;
                        updateSpec(s.id, {
                          discriminator: d,
                          behaviorModelCd: d === 'SIMPLE' ? '' : s.behaviorModelCd,
                        });
                      }}
                    >
                      <option value="ANN">ANN</option>
                      <option value="RGM">RGM</option>
                      <option value="SIMPLE">SIMPLE</option>
                    </select>
                  </td>
                  <td>
                    <select
                      className={sp.input}
                      value={s.isLiability ? 'liability' : 'asset'}
                      onChange={(e) =>
                        updateSpec(s.id, { isLiability: e.target.value === 'liability' })
                      }
                    >
                      <option value="asset">Актив</option>
                      <option value="liability">Пассив</option>
                    </select>
                  </td>
                  <td>
                    <input
                      type="number"
                      className={sp.numInput}
                      value={s.volume}
                      onChange={(e) =>
                        updateSpec(s.id, { volume: Math.max(0, Number(e.target.value) || 0) })
                      }
                    />
                  </td>
                  <td>
                    <input
                      type="number"
                      min={1}
                      className={`${sp.numInput} ${sp.smallInput}`}
                      value={s.dealCount}
                      onChange={(e) =>
                        updateSpec(s.id, { dealCount: Math.max(1, Number(e.target.value) || 1) })
                      }
                    />
                  </td>
                  <td>
                    <input
                      type="number"
                      min={1}
                      className={`${sp.numInput} ${sp.smallInput}`}
                      value={s.termMonths}
                      onChange={(e) =>
                        updateSpec(s.id, { termMonths: Math.max(1, Number(e.target.value) || 1) })
                      }
                    />
                  </td>
                  <td>
                    <input
                      type="number"
                      step={0.5}
                      className={`${sp.numInput} ${sp.smallInput}`}
                      value={Number((s.interestRate * 100).toFixed(2))}
                      onChange={(e) =>
                        updateSpec(s.id, {
                          interestRate: Math.max(0, (Number(e.target.value) || 0) / 100),
                        })
                      }
                    />
                  </td>
                  <td>
                    <input
                      className={sp.numInput}
                      disabled={s.discriminator === 'SIMPLE'}
                      value={s.discriminator === 'SIMPLE' ? '' : s.behaviorModelCd}
                      onChange={(e) => updateSpec(s.id, { behaviorModelCd: e.target.value })}
                    />
                  </td>
                  <td>
                    <button
                      type="button"
                      className={ui.button}
                      title="Скопировать строку во все 12 бакетов"
                      onClick={() => replicateToAllBuckets(s)}
                    >
                      На 12 бакетов
                    </button>{' '}
                    <button type="button" className={ui.button} onClick={() => removeSpec(s.id)}>
                      ×
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <div className={sp.chartsGrid}>
        <section className={ui.card}>
          <h2 className={styles.sectionTitle}>Объём новых выдач по 12 бакетам</h2>
          <EChart option={volumeChartOption} height={320} />
        </section>
        <section className={ui.card}>
          <h2 className={styles.sectionTitle}>Прогноз денежных потоков (24 мес.)</h2>
          <EChart option={cashflowChartOption} height={320} />
        </section>
      </div>

      <section className={ui.card}>
        <h2 className={styles.sectionTitle}>
          Сгенерированные сделки (показаны первые {Math.min(100, deals.length)} из {deals.length})
        </h2>
        <div className={sp.tableWrap}>
          <table className={sp.table}>
            <thead>
              <tr>
                <th>Бакет</th>
                <th>deal_id</th>
                <th>Продукт</th>
                <th>Тип</th>
                <th>Дата выдачи</th>
                <th>Погашение</th>
                <th>Сумма, ₽</th>
                <th>Ставка</th>
                <th>Срок, мес.</th>
              </tr>
            </thead>
            <tbody>
              {deals.slice(0, 100).map((d) => (
                <tr key={d.dealId}>
                  <td>{d.bucket}</td>
                  <td className={ui.mono}>{d.dealId}</td>
                  <td>{d.product}</td>
                  <td>{d.discriminator}</td>
                  <td>{fmtDate(d.dealDttm)}</td>
                  <td>{fmtDate(d.maturityDttm)}</td>
                  <td>{fmtMoney(d.principal)}</td>
                  <td>{fmtRate(d.interestRate)}</td>
                  <td>{d.termMonths}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}
