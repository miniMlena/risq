import { useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { ChartSpline, Info, Play, Shield, TrendingUp } from 'lucide-react'
import { api, formatDate, formatMoney } from '../lib/api'
import {
  buildWaterfallChartOption,
  buildWaterfallSeries,
  runActive,
  useTrackedRun,
  useValuations,
  type IndicatorDataset,
  type Run,
  type WaterfallRow,
} from '../lib/calculations'
import {
  ANALYSIS_TABS,
  formatBaselScenarioLabel,
  resolveAnalysisTab,
  runEconomicCapital,
  type EconomicCapitalResponse,
} from '../lib/factorAnalysis'
import { Badge, Button, Card, CardHeader, EmptyState, ErrorState, Field, PageHeader, SectionHeader, Select, Tabs } from '../components/ui'
import { Chart } from '../components/charts/Chart'
import { chartColors } from '../components/charts/chartTheme'
import { cn } from '../lib/utils'
import { FactorDatasetPanel } from './factor/FactorDatasetPanel'
import { FactorResultsPanel } from './factor/FactorResultsPanel'
import { FactorLlmPanel } from './factor/FactorLlmPanel'

type Portfolio = {id: string; name: string; version: {id?: string; valuation_date: string}; last_run?: Run}
type CurveSnapshotOption = {id: string; trade_date?: string; source?: string; scenarios: string[]}

function WaterfallChart({result}: {result: Record<string, unknown>}) {
  const rows = Array.isArray(result.waterfall) ? (result.waterfall as WaterfallRow[]) : []
  const model = buildWaterfallSeries(String(result.base_npv ?? 0), String(result.scenario_npv ?? 0), rows)
  const option = buildWaterfallChartOption(
    model,
    {
      total: chartColors.total,
      positive: chartColors.lime,
      negative: chartColors.red,
      axis: chartColors.axis,
      grid: chartColors.grid,
      formatMoney,
    },
    rows,
  )
  return <Chart height={300} option={option} />
}

function EconomicCapitalCard({
  base,
  curves,
  ecData,
  ecError,
  ecPending,
  ecSnapshotId,
  ecBoundaryPolicy,
  onChangeSnapshot,
  onChangeBoundaryPolicy,
  onRun,
}: {
  base?: Run
  curves?: CurveSnapshotOption[]
  ecData?: EconomicCapitalResponse
  ecError?: string
  ecPending: boolean
  ecSnapshotId: string
  ecBoundaryPolicy: 'flat' | 'strict'
  onChangeSnapshot: (value: string) => void
  onChangeBoundaryPolicy: (value: 'flat' | 'strict') => void
  onRun: () => void
}) {
  const effectiveSnapshot = ecSnapshotId || base?.market_snapshot_id || ''
  return (
    <Card>
      <CardHeader
        title="Экономический капитал (IRRBB)"
        side={
          <div className="flex flex-wrap items-center gap-2">
            {ecData && (
              <Badge tone={ecData.synthetic_basel_shocks ? 'amber' : 'green'}>
                {ecData.synthetic_basel_shocks ? 'Синтетические шоки Базеля' : 'Сценарии из снимка кривой'}
              </Badge>
            )}
            <Button
              type="button"
              size="sm"
              variant="primary"
              disabled={!base || ecPending}
              onClick={onRun}
            >
              <Shield size={14} />
              {ecPending ? 'Расчёт ЭК...' : 'Рассчитать ЭК (6 сценариев)'}
            </Button>
          </div>
        }
      />

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mb-4">
        <Field label="Снимок дисконтной кривой для расчёта ЭК">
          <Select
            aria-label="Снимок кривой для ЭК"
            value={effectiveSnapshot}
            onChange={event => onChangeSnapshot(event.target.value)}
          >
            <option value="">Кривая базового запуска</option>
            {curves?.map(curve => (
              <option key={curve.id} value={curve.id}>
                {curve.trade_date ? formatDate(curve.trade_date) : curve.id.slice(0, 8)}
                {curve.source ? ` · ${curve.source}` : ''} ({curve.scenarios.length} сц.)
              </option>
            ))}
          </Select>
        </Field>

        <Field label="Политика на границах кривой">
          <Select
            aria-label="Политика границ кривой для ЭК"
            value={ecBoundaryPolicy}
            onChange={event => onChangeBoundaryPolicy(event.target.value as 'flat' | 'strict')}
          >
            <option value="flat">Flat (плоская экстраполяция со счётчиками)</option>
            <option value="strict">Strict (строго в пределах узлов кривой)</option>
          </Select>
        </Field>
      </div>

      {ecError && (
        <div className="mb-4">
          <ErrorState message={ecError} />
        </div>
      )}

      {ecData ? (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3 mb-4">
            <div className="rounded-xl bg-card2 border border-border px-3.5 py-3 flex flex-col gap-1">
              <span className="text-[11px] text-faint">Экономический капитал (ЭК_прбк)</span>
              <b className="text-[17px] tnum text-lime">{formatMoney(ecData.economic_capital)}</b>
            </div>
            <div className="rounded-xl bg-card2 border border-border px-3.5 py-3 flex flex-col gap-1">
              <span className="text-[11px] text-faint">Худший сценарий</span>
              <b className="text-[13px] leading-snug">{formatBaselScenarioLabel(ecData.worst_scenario)}</b>
            </div>
            <div className="rounded-xl bg-card2 border border-border px-3.5 py-3 flex flex-col gap-1">
              <span className="text-[11px] text-faint">Худшее ΔNPV (min_delta_npv)</span>
              <b className={cn('text-[17px] tnum', Number(ecData.min_delta_npv) < 0 && 'text-red')}>
                {formatMoney(ecData.min_delta_npv)}
              </b>
            </div>
            <div className="rounded-xl bg-card2 border border-border px-3.5 py-3 flex flex-col gap-1">
              <span className="text-[11px] text-faint">Базовый NPV (PV - баланс)</span>
              <b className="text-[17px] tnum">{formatMoney(ecData.npv)}</b>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 mb-4 text-xs">
            <Badge tone="slate">Метод: {ecData.method_version}</Badge>
            <Badge tone="outline">Границы: {ecData.boundary_policy}</Badge>
            {ecData.cashflows_reused && <Badge tone="slate">CF переиспользованы</Badge>}
            {ecData.has_float_deals && (
              <Badge tone="amber">В портфеле есть FLOAT-сделки (стресс только по DF)</Badge>
            )}
          </div>

          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left">
              <thead>
                <tr>
                  {['Сценарий Basel IRRBB', 'PV', 'NPV', 'ΔNPV', 'Источник шока'].map(head => (
                    <th
                      key={head}
                      className="text-[10.5px] font-bold uppercase tracking-[0.08em] text-faint border-b border-border px-3 py-2.5"
                    >
                      {head}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {ecData.scenarios.map(row => {
                  const isWorst = row.scenario === ecData.worst_scenario
                  return (
                    <tr
                      key={row.scenario}
                      className={cn(
                        'hover:bg-white/3 transition-colors',
                        isWorst && 'bg-red/5',
                      )}
                    >
                      <td className="border-b border-border px-3 py-2.5 text-xs font-semibold">
                        <span>{formatBaselScenarioLabel(row.scenario)}</span>
                        {isWorst && <Badge tone="red" className="ml-2">Худший</Badge>}
                      </td>
                      <td className="border-b border-border px-3 py-2.5 text-xs tnum">{formatMoney(row.pv)}</td>
                      <td className="border-b border-border px-3 py-2.5 text-xs tnum">{formatMoney(row.npv)}</td>
                      <td
                        className={cn(
                          'border-b border-border px-3 py-2.5 text-xs tnum font-semibold',
                          Number(row.delta_npv) < 0 ? 'text-red' : 'text-lime',
                        )}
                      >
                        {formatMoney(row.delta_npv)}
                      </td>
                      <td className="border-b border-border px-3 py-2.5 text-xs">
                        <Badge tone={row.synthetic_basel_shocks ? 'amber' : 'green'}>
                          {row.synthetic_basel_shocks ? 'Синтетический BCBS' : 'Снимок рынка'}
                        </Badge>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </>
      ) : (
        <EmptyState
          compact
          icon={Shield}
          title="Экономический капитал ещё не рассчитан"
          text={
            base
              ? 'Нажмите «Рассчитать ЭК (6 сценариев)», чтобы оценить худшую просадку NPV по 6 стресс-сценариям Базеля.'
              : 'Сначала выберите портфель с завершённым базовым расчётом NPV.'
          }
        />
      )}
    </Card>
  )
}

export function AnalysisPage() {
  const [params, setParams] = useSearchParams()
  const historical = params.get('mode') === 'history'
  const activeTab = historical ? 'scenarios' : resolveAnalysisTab(params.get('tab'))

  const [selectedDatasetId, setSelectedDatasetId] = useState('')
  const [selectedFactorRunId, setSelectedFactorRunId] = useState('')

  const portfolios = useQuery({queryKey: ['portfolios'], queryFn: () => api<Portfolio[]>('/portfolios')})
  const [portfolioId, setPortfolioId] = useState('')
  const [baseRun, setBaseRun] = useState('')
  const [shift, setShift] = useState(100)
  const [mode, setMode] = useState('market')
  const [discountScenario, setDiscountScenario] = useState('')
  const [indicatorScenario, setIndicatorScenario] = useState('')
  const [ecSnapshotId, setEcSnapshotId] = useState('')
  const [ecBoundaryPolicy, setEcBoundaryPolicy] = useState<'flat' | 'strict'>('flat')

  const selectedPortfolio = portfolioId || params.get('portfolio') || portfolios.data?.[0]?.id || ''
  const portfolio = useQuery({
    queryKey: ['portfolio', selectedPortfolio],
    queryFn: () => api<{runs: Run[]}>(`/portfolios/${selectedPortfolio}`),
    enabled: !!selectedPortfolio && activeTab === 'scenarios' && !historical,
  })
  const completeRuns = portfolio.data?.runs.filter(run => run.type === 'valuation' && run.status === 'succeeded' && run.result?.npv != null) ?? []
  const base = completeRuns.find(run => run.run_id === baseRun) ?? completeRuns[0]
  const forecastId = base?.inputs?.forecast_id
  const snapshotId = base?.market_snapshot_id
  const curves = useQuery({
    queryKey: ['curves'],
    queryFn: () => api<CurveSnapshotOption[]>('/curves'),
    enabled: activeTab === 'scenarios' && !historical,
  })
  const forecasts = useQuery({
    queryKey: ['indicator-forecasts'],
    queryFn: () => api<IndicatorDataset[]>('/data/key-rate-forecasts'),
    enabled: activeTab === 'scenarios' && !historical,
  })
  const discountOptions = curves.data?.find(item => item.id === snapshotId)?.scenarios.filter(code => code !== 'base') ?? []
  const indicatorOptions = forecasts.data?.find(item => item.id === forecastId)?.scenarios.filter(code => code !== 'base') ?? []
  const selectedDiscount = discountOptions.includes(discountScenario) ? discountScenario : ''
  const selectedIndicator = indicatorOptions.includes(indicatorScenario) ? indicatorScenario : ''

  const scenario = useMutation({
    mutationFn: () => mode === 'market'
      ? api<Run>('/analysis/market-scenario', {method: 'POST', body: JSON.stringify({
        base_run_id: base?.run_id, discount_scenario: selectedDiscount || null, indicator_scenario: selectedIndicator || null,
      })})
      : api<Run>('/analysis/scenario', {method: 'POST', body: JSON.stringify({
        portfolio_id: selectedPortfolio, base_run_id: base?.run_id,
        name: `Сдвиг кривой ${shift} б.п.`, factors: [{kind: 'discount_shift_bp', value: String(shift)}],
      })}),
  })
  const ecMutation = useMutation({
    mutationFn: () =>
      runEconomicCapital({
        base_run_id: base!.run_id,
        snapshot_id: ecSnapshotId || base?.market_snapshot_id || null,
        boundary_policy: ecBoundaryPolicy,
      }),
  })

  const tracked = useTrackedRun(scenario.data)
  const result = tracked.run?.status === 'succeeded' ? tracked.run.result : undefined
  const isPending = scenario.isPending || (runActive(tracked.run) && !tracked.error)
  const scenarioError = scenario.error?.message || tracked.error?.message || tracked.run?.error_summary
    || (typeof tracked.run?.result?.valuation_reason === 'string' ? tracked.run.result.valuation_reason : undefined)

  function resetScenario() {
    setDiscountScenario('')
    setIndicatorScenario('')
    setEcSnapshotId('')
    scenario.reset()
    ecMutation.reset()
  }

  const pageDescription =
    activeTab === 'profiler'
      ? 'Загрузка многопериодных CSV или сборка датасета из расчётов Risq с автоматическим профилированием качества данных'
      : activeTab === 'factor'
        ? 'Нелинейный факторный анализ (LightGBM + TreeSHAP), кривые PDP, попарные взаимодействия и сравнение с Ridge'
        : activeTab === 'llm'
          ? 'Бизнес-интерпретация результатов факторного анализа и Q&A с автоматической проверкой чисел и знаков'
          : historical
            ? 'Сравнение экономической стоимости портфеля между двумя датами'
            : 'Моделирование изменений, расчёт экономического капитала (IRRBB) и объяснение влияния факторов на стоимость портфеля'

  return (
    <>
      <PageHeader
        crumb="ФАКТОРНЫЙ АНАЛИЗ NPV"
        title="Факторный анализ NPV"
        description={pageDescription}
        actions={
          activeTab === 'scenarios' && !historical && (
            <Button
              variant="primary"
              size="lg"
              disabled={!base || isPending || (mode === 'market' && !selectedDiscount && !selectedIndicator)}
              onClick={() => scenario.mutate()}
            >
              <Play size={15} strokeWidth={2.4} /> {isPending ? 'Расчёт…' : 'Рассчитать'}
            </Button>
          )
        }
      />

      <Tabs
        items={ANALYSIS_TABS.map(tab => ({
          label: tab.label,
          to: tab.key === 'scenarios' ? '/analysis' : `/analysis?tab=${tab.key}`,
          active: activeTab === tab.key,
        }))}
      />

      {activeTab === 'scenarios' && (
        <>
          <div className="mb-5">
            <Tabs
              items={[
                {label: 'Сценарный', to: '/analysis', active: !historical},
                {label: 'Исторический', to: '/analysis?mode=history', active: historical},
              ]}
            />
          </div>

          {scenarioError && <div className="mb-5"><ErrorState message={scenarioError} /></div>}

          {historical ? <Historical /> : (
            <div className="flex flex-col gap-5">
              <div className="grid grid-cols-1 xl:grid-cols-[0.75fr_1.25fr] gap-5">
                <Card>
                  <CardHeader title="Факторы сценария" side={<Badge tone="outline">Что, если?</Badge>} />
                  <Field label="Объект анализа" className="mb-4">
                    <Select aria-label="Объект анализа" value={selectedPortfolio} onChange={event => {
                      setPortfolioId(event.target.value)
                      setBaseRun('')
                      resetScenario()
                    }}>
                      <option value="">Нет портфеля</option>
                      {portfolios.data?.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
                    </Select>
                  </Field>
                  <Field label="Базовый расчёт" className="mb-4">
                    <Select aria-label="Базовый расчёт" value={base?.run_id ?? ''} onChange={event => {
                      setBaseRun(event.target.value)
                      resetScenario()
                    }}>
                      <option value="">Нет полного NPV</option>
                      {completeRuns.map(run => <option value={run.run_id} key={run.run_id}>{run.run_id.slice(0, 8)} · {formatMoney(String(run.result?.npv))}{run.inputs?.forecast_id ? ' · с прогнозом CBKEY1M' : ''}</option>)}
                    </Select>
                  </Field>
                  <div className="border-t border-border my-5" />
                  <SectionHeader title="Изменяемые факторы" />
                  <Field label="Режим сценария" className="mb-4">
                    <Select aria-label="Режим сценария" value={mode} onChange={event => {
                      setMode(event.target.value)
                      resetScenario()
                    }}>
                      <option value="market">Сохранённые рыночные сценарии</option>
                      <option value="manual">Ручной сдвиг дисконтной кривой</option>
                    </Select>
                  </Field>
                  {mode === 'market' ? (
                    <>
                      <Field label="Стресс кривой MOEX" className="mb-4">
                        <Select aria-label="Стресс кривой MOEX" value={selectedDiscount} onChange={event => setDiscountScenario(event.target.value)}>
                          <option value="">{discountOptions.length ? 'Базовая кривая' : 'Для снимка нет сохранённых стрессов'}</option>
                          {discountOptions.map(code => <option key={code} value={code}>{code}</option>)}
                        </Select>
                      </Field>
                      <Field label="Стресс прогноза CBKEY1M">
                        <Select aria-label="Стресс прогноза CBKEY1M" value={selectedIndicator} onChange={event => setIndicatorScenario(event.target.value)}>
                          <option value="">{indicatorOptions.length ? 'Базовый прогноз' : 'Для базового прогона нет стрессов прогноза'}</option>
                          {indicatorOptions.map(code => <option key={code} value={code}>{code}</option>)}
                        </Select>
                      </Field>
                    </>
                  ) : <div className="rounded-panel bg-card2 border border-border p-4">
                    <div className="flex items-center justify-between text-xs mb-1">
                      <span className="text-muted">Сдвиг дисконтной кривой</span>
                      <Badge tone="lime">{shift > 0 ? '+' : ''}{shift} б.п.</Badge>
                    </div>
                    <input
                      type="range"
                      aria-label="Сдвиг дисконтной кривой"
                      min={-500}
                      max={500}
                      step={25}
                      value={shift}
                      className="lime-range"
                      style={{'--fill': `${((shift + 500) / 1000) * 100}%`} as React.CSSProperties}
                      onChange={event => setShift(Number(event.target.value))}
                    />
                    <div className="flex justify-between text-[10px] text-faint"><span>−500 б.п.</span><span>+500 б.п.</span></div>
                  </div>}
                  <div className="rounded-panel bg-card2 border border-border p-3.5 mt-5 flex gap-3">
                    <Info size={16} className="text-lime shrink-0 mt-0.5" strokeWidth={1.8} />
                    <div>
                      <b className="text-xs">Метод факторного разложения</b>
                      <p className="text-[11px] leading-relaxed text-muted mt-1 mb-0">Последовательная подстановка. CF не пересчитываются при изменении только DF; сумма вкладов равна итоговой ΔNPV.</p>
                    </div>
                  </div>
                </Card>
                <Card>
                  <CardHeader title="Результаты сценария" side={<Badge tone={result ? 'lime' : 'slate'}>{result ? 'Реальный расчёт' : 'Нет результата'}</Badge>} />
                  {result ? (
                    <>
                      <div className="grid grid-cols-3 gap-2.5 mb-5 max-md:grid-cols-1">
                        {[{label: 'NPV до', value: formatMoney(String(result.base_npv)), negative: false}, {label: 'NPV после', value: formatMoney(String(result.scenario_npv)), negative: false}, {label: 'ΔNPV', value: formatMoney(String(result.delta_npv)), negative: Number(result.delta_npv) < 0}].map(stat => (
                          <div key={stat.label} className="rounded-xl bg-card2 border border-border px-3.5 py-3.5 flex flex-col gap-1.5">
                            <span className="text-[10.5px] text-faint">{stat.label}</span>
                            <b className={cn('text-[17px] tnum', stat.negative && 'text-red')}>{stat.value}</b>
                          </div>
                        ))}
                      </div>
                      <SectionHeader title="Разложение изменения NPV" side="Суммы в ₽" />
                      <WaterfallChart result={result} />
                    </>
                  ) : (
                    <EmptyState icon={TrendingUp} title={isPending ? 'Сценарий рассчитывается' : 'Сценарий ещё не рассчитан'} text={base ? 'Выберите факторы для расчёта' : 'Сначала выполните полный базовый NPV с денежными потоками и кривой'} />
                  )}
                </Card>
              </div>

              <Card>
                <CardHeader title="Детализация факторов" side="Последовательный порядок" />
                {Array.isArray(result?.waterfall) ? (
                  <table className="w-full border-collapse text-left">
                    <thead>
                      <tr>{['Фактор', 'NPV до шага', 'NPV после шага', 'Вклад в ΔNPV', 'Метод'].map(head => <th key={head} className="text-[10.5px] font-bold uppercase tracking-[0.08em] text-faint border-b border-border px-3 py-3">{head}</th>)}</tr>
                    </thead>
                    <tbody>
                      {(result.waterfall as Record<string, string>[]).map((row, index) => (
                        <tr key={index} className="hover:bg-white/3 transition-colors">
                          <td className="border-b border-border px-3 py-3 text-[12.5px]">{row.factor}</td>
                          <td className="border-b border-border px-3 py-3 text-[12.5px] tnum">{formatMoney(row.npv_before)}</td>
                          <td className="border-b border-border px-3 py-3 text-[12.5px] tnum">{formatMoney(row.npv_after)}</td>
                          <td className={cn('border-b border-border px-3 py-3 text-[12.5px] tnum font-semibold', Number(row.contribution) < 0 ? 'text-red' : 'text-lime')}>{formatMoney(row.contribution)}</td>
                          <td className="border-b border-border px-3 py-3 text-[12px] text-muted">{row.factor.startsWith('Прогноз CBKEY1M') ? 'Пересчёт CF и PV' : 'Пересчёт DF · CF неизменны'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                ) : (
                  <EmptyState compact title="Нет шагов" text="Вклады появятся после расчёта" />
                )}
              </Card>

              <EconomicCapitalCard
                base={base}
                curves={curves.data}
                ecData={ecMutation.data}
                ecError={ecMutation.error?.message}
                ecPending={ecMutation.isPending}
                ecSnapshotId={ecSnapshotId}
                ecBoundaryPolicy={ecBoundaryPolicy}
                onChangeSnapshot={setEcSnapshotId}
                onChangeBoundaryPolicy={setEcBoundaryPolicy}
                onRun={() => ecMutation.mutate()}
              />
            </div>
          )}
        </>
      )}

      {activeTab === 'profiler' && (
        <FactorDatasetPanel
          selectedDatasetId={selectedDatasetId}
          onSelectDataset={setSelectedDatasetId}
          onOpenFactorAnalysis={datasetId => {
            setSelectedDatasetId(datasetId)
            setParams({tab: 'factor'})
          }}
        />
      )}

      {activeTab === 'factor' && (
        <FactorResultsPanel
          selectedDatasetId={selectedDatasetId}
          selectedRunId={selectedFactorRunId}
          onSelectDataset={setSelectedDatasetId}
          onSelectRun={setSelectedFactorRunId}
          onOpenLlm={runId => {
            setSelectedFactorRunId(runId)
            setParams({tab: 'llm'})
          }}
        />
      )}

      {activeTab === 'llm' && (
        <FactorLlmPanel
          selectedRunId={selectedFactorRunId}
          onSelectRun={setSelectedFactorRunId}
        />
      )}
    </>
  )
}


type HistoricalComparison = {
  first: {date: string; npv: string; pv: string; balance: string}
  last: {date: string; npv: string; pv: string; balance: string}
  delta: {npv: string; pv: string; balance: string}
}

function Historical() {
  const saved = useValuations()
  const [firstId, setFirst] = useState('')
  const [lastId, setLast] = useState('')
  const last = saved.data?.find(item => item.run_id === lastId) || saved.data?.[0]
  const earlier = saved.data?.filter(item => last && item.valuation_date < last.valuation_date) || []
  const first = earlier.find(item => item.run_id === firstId) || earlier[0]
  const comparison = useMutation({
    mutationFn: () => api<HistoricalComparison>('/analysis/historical', {
      method: 'POST', body: JSON.stringify({first_run_id: first?.run_id, last_run_id: last?.run_id}),
    }),
  })
  const result = comparison.data
  const metrics = [{key: 'npv', label: 'NPV'}, {key: 'pv', label: 'PV'}, {key: 'balance', label: 'Баланс со знаком'}] as const
  return (
    <div className="flex flex-col gap-5">
      <Card>
        <CardHeader title="Сохранённые оценки на две даты" />
        <div className="grid grid-cols-2 gap-4 max-md:grid-cols-1">
          <Field label="Первый расчёт">
            <Select aria-label="Первый исторический расчёт" value={first?.run_id || ''} onChange={event => {setFirst(event.target.value); comparison.reset()}}>
              <option value="" disabled>Нет более раннего расчёта</option>
              {earlier.map(item => <option key={item.run_id} value={item.run_id}>{formatDate(item.valuation_date)} · {item.portfolio_name} · {item.run_id.slice(0, 8)}</option>)}
            </Select>
          </Field>
          <Field label="Второй расчёт">
            <Select aria-label="Второй исторический расчёт" value={last?.run_id || ''} onChange={event => {setLast(event.target.value); comparison.reset()}}>
              <option value="" disabled>Нет расчёта</option>
              {saved.data?.map(item => <option key={item.run_id} value={item.run_id}>{formatDate(item.valuation_date)} · {item.portfolio_name} · {item.run_id.slice(0, 8)}</option>)}
            </Select>
          </Field>
        </div>
        <div className="mt-4">
          <Button variant="primary" disabled={!first || !last || comparison.isPending} onClick={() => comparison.mutate()}>Сравнить сохранённые расчёты</Button>
        </div>
      </Card>
      {(saved.error || comparison.error) && <ErrorState message={(saved.error || comparison.error)!.message} />}
      {result ? <Card>
        <CardHeader title="Сравнение NPV" />
        <table className="w-full border-collapse text-left text-sm">
          <thead><tr>{['Показатель', formatDate(result.first.date), formatDate(result.last.date), 'Изменение'].map(label => <th key={label} className="p-3 border-b border-border">{label}</th>)}</tr></thead>
          <tbody>{metrics.map(({key, label}) => <tr key={key} className="border-b border-border">
            <th className="p-3">{label}</th>
            <td className="p-3 tnum">{formatMoney(result.first[key])}</td>
            <td className="p-3 tnum">{formatMoney(result.last[key])}</td>
            <td className="p-3 tnum">{formatMoney(result.delta[key])}</td>
          </tr>)}</tbody>
        </table>
        <p className="text-muted text-xs mb-0">Разница NPV равна изменению PV за вычетом изменения баланса. Для атрибуции по времени, ставкам и составу нужны согласованная методика и исторические данные по сделкам.</p>
      </Card> : !saved.isLoading && <Card>
        <EmptyState icon={ChartSpline} title={first ? 'Сравнение готово к запуску' : 'Нужны полные расчёты на две даты'}
          text={first ? 'Выберите две сохранённые оценки и сравните значения' : 'Рассчитайте портфели с кривыми на разные даты'}
          action={!first && <Link className="text-lime" to="/portfolios">Открыть портфели</Link>} />
      </Card>}
    </div>
  )
}
