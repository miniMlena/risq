import { useQuery } from '@tanstack/react-query'
import type { EChartsOption } from 'echarts'
import { api } from './api'

export type Run = {
  run_id: string
  type: string
  status: string
  stage: string
  created_at: string
  portfolio_version_id?: string
  valuation_date?: string
  market_snapshot_id?: string
  method_version?: string
  engine_sha?: string
  inputs?: Record<string, string | null>
  error_summary?: string
  result?: Record<string, unknown>
}

export type SavedValuation = {
  run_id: string
  portfolio_id: string
  portfolio_name: string
  valuation_date: string
  snapshot_id: string
  method_version: string
  pv: string
  balance: string
  npv: string
}

export function useValuations(portfolioId?: string, enabled = true) {
  return useQuery({
    queryKey: ['valuations', portfolioId],
    queryFn: () => api<SavedValuation[]>(`/analysis/valuations${portfolioId ? `?portfolio_id=${encodeURIComponent(portfolioId)}` : ''}`),
    enabled,
  })
}

export type IndicatorDataset = {
  id: string
  filename: string
  source: string
  valuation_date: string | null
  first_date: string
  last_date: string
  scenarios: string[]
  rows: number
  sha256: string
}

export type RunArtifact = {id: string; filename: string; sha256: string}

export function runArtifacts(run?: Run): RunArtifact[] {
  return Array.isArray(run?.result?.artifacts) ? run.result.artifacts as RunArtifact[] : []
}

export function runActive(run?: Run): boolean {
  return run?.status === 'queued' || run?.status === 'running'
}

export function useTrackedRun(initial?: Run) {
  const query = useQuery({
    queryKey: ['run', initial?.run_id],
    queryFn: () => api<Run>(`/runs/${initial!.run_id}`),
    enabled: runActive(initial),
    refetchInterval: query => !query.state.error && runActive(query.state.data ?? initial) ? 1000 : false,
  })
  return {run: query.data ?? initial, error: query.error}
}

export type WaterfallRow = {
  factor: string
  npv_before: string | number
  npv_after: string | number
  contribution: string | number
}

export type WaterfallBarKind = 'total' | 'positive' | 'negative'

export type WaterfallBarDatum = {
  value: number
  kind: WaterfallBarKind
  start: number
  end: number
  borderRadius: [number, number, number, number]
}

export type WaterfallSeriesModel = {
  categories: string[]
  base: number
  after: number
  positiveBase: (number | null)[]
  positiveBar: (WaterfallBarDatum | null)[]
  negativeBase: (number | null)[]
  negativeBar: (WaterfallBarDatum | null)[]
  intervals: {category: string; start: number; end: number; delta: number; kind: WaterfallBarKind}[]
}

/**
 * Построить данные для каскадной диаграммы (waterfall) ECharts с корректной поддержкой
 * положительных, отрицательных и пересекающих ноль интервалов NPV.
 */
export function buildWaterfallSeries(
  baseNpv: string | number,
  scenarioNpv: string | number,
  rows: WaterfallRow[],
): WaterfallSeriesModel {
  const base = Number(baseNpv)
  const after = Number(scenarioNpv)
  const categories = ['NPV до', ...rows.map(row => row.factor), 'NPV после']

  const positiveBase: (number | null)[] = []
  const positiveBar: (WaterfallBarDatum | null)[] = []
  const negativeBase: (number | null)[] = []
  const negativeBar: (WaterfallBarDatum | null)[] = []
  const intervals: WaterfallSeriesModel['intervals'] = []

  const pushInterval = (category: string, start: number, end: number, delta: number, kind: WaterfallBarKind) => {
    intervals.push({category, start, end, delta, kind})
    const low = Math.min(start, end)
    const high = Math.max(start, end)

    if (low === 0 && high === 0) {
      positiveBase.push(null)
      positiveBar.push({value: 0, kind, start, end, borderRadius: [6, 6, 0, 0]})
      negativeBase.push(null)
      negativeBar.push(null)
      return
    }

    if (low >= 0) {
      // Интервал целиком в неотрицательной области: [low, high].
      positiveBase.push(low > 0 ? low : null)
      positiveBar.push({value: high - low, kind, start, end, borderRadius: [6, 6, 0, 0]})
      negativeBase.push(null)
      negativeBar.push(null)
      return
    }

    if (high <= 0) {
      // Интервал целиком в неположительной области: [low, high] <= 0.
      positiveBase.push(null)
      positiveBar.push(null)
      negativeBase.push(high < 0 ? high : null)
      negativeBar.push({value: low - high, kind, start, end, borderRadius: [0, 0, 6, 6]})
      return
    }

    // Интервал пересекает ноль (low < 0 < high): разбиваем на [0, high] и [low, 0].
    positiveBase.push(null)
    positiveBar.push({value: high, kind, start, end, borderRadius: [6, 6, 0, 0]})
    negativeBase.push(null)
    negativeBar.push({value: low, kind, start, end, borderRadius: [0, 0, 6, 6]})
  }

  pushInterval('NPV до', 0, base, base, 'total')
  rows.forEach(row => {
    const before = Number(row.npv_before)
    const contribution = Number(row.contribution)
    const stepAfter = Number(row.npv_after)
    const kind: WaterfallBarKind = contribution >= 0 ? 'positive' : 'negative'
    pushInterval(row.factor, before, stepAfter, contribution, kind)
  })
  pushInterval('NPV после', 0, after, after, 'total')

  return {
    categories,
    base,
    after,
    positiveBase,
    positiveBar,
    negativeBase,
    negativeBar,
    intervals,
  }
}

export type WaterfallChartTheme = {
  total: string
  positive: string
  negative: string
  axis: string
  grid: string
  formatMoney: (value?: string | number | null) => string
}

function waterfallBarColor(kind: WaterfallBarKind, theme: WaterfallChartTheme): string {
  if (kind === 'total') return theme.total
  return kind === 'positive' ? theme.positive : theme.negative
}

function toChartBarData(items: (WaterfallBarDatum | null)[], theme: WaterfallChartTheme) {
  return items.map(item =>
    item == null
      ? null
      : {
          value: item.value,
          itemStyle: {color: waterfallBarColor(item.kind, theme), borderRadius: item.borderRadius},
        },
  )
}

/**
 * Построить конфигурацию ECharts для каскадной диаграммы NPV с отключённой легендой
 * служебных серий, stackStrategy='samesign' и silent=true для прозрачных опор.
 */
export function buildWaterfallChartOption(
  model: WaterfallSeriesModel,
  theme: WaterfallChartTheme,
  rows?: WaterfallRow[],
): EChartsOption {
  const stepRows = rows ?? []
  return {
    legend: {show: false},
    grid: {left: 8, right: 12, top: 24, bottom: 4, containLabel: true},
    xAxis: {
      type: 'category',
      data: model.categories,
      axisLabel: {color: theme.axis, fontSize: 11, interval: 0, rotate: model.categories.length > 5 ? 25 : 0},
    },
    yAxis: {
      type: 'value',
      axisLabel: {
        color: theme.axis,
        fontSize: 11,
        formatter: (value: number) => `${(value / 1_000_000).toLocaleString('ru-RU', {maximumFractionDigits: 1})} млн`,
      },
      splitLine: {lineStyle: {color: theme.grid, type: 'dashed'}},
    },
    tooltip: {
      trigger: 'axis',
      formatter: params => {
        const items = params as {dataIndex: number}[]
        if (!items.length) return ''
        const index = items[0].dataIndex
        if (index === 0) return `NPV до<br/><b>${theme.formatMoney(model.base)}</b>`
        if (index === model.categories.length - 1) return `NPV после<br/><b>${theme.formatMoney(model.after)}</b>`
        const row = stepRows[index - 1]
        if (!row) {
          const interval = model.intervals[index]
          return interval ? `${interval.category}<br/>Вклад: <b>${theme.formatMoney(interval.delta)}</b>` : ''
        }
        return `${row.factor}<br/>Вклад: <b>${theme.formatMoney(row.contribution)}</b><br/>NPV после шага: ${theme.formatMoney(row.npv_after)}`
      },
    },
    series: [
      {
        name: 'base_pos',
        type: 'bar',
        stack: 'wf',
        stackStrategy: 'samesign',
        silent: true,
        data: model.positiveBase,
        itemStyle: {color: 'transparent'},
        emphasis: {itemStyle: {color: 'transparent'}},
        tooltip: {show: false},
        barMaxWidth: 46,
      },
      {
        name: 'ΔNPV+',
        type: 'bar',
        stack: 'wf',
        stackStrategy: 'samesign',
        data: toChartBarData(model.positiveBar, theme),
        barMaxWidth: 46,
      },
      {
        name: 'base_neg',
        type: 'bar',
        stack: 'wf',
        stackStrategy: 'samesign',
        silent: true,
        data: model.negativeBase,
        itemStyle: {color: 'transparent'},
        emphasis: {itemStyle: {color: 'transparent'}},
        tooltip: {show: false},
        barMaxWidth: 46,
      },
      {
        name: 'ΔNPV-',
        type: 'bar',
        stack: 'wf',
        stackStrategy: 'samesign',
        data: toChartBarData(model.negativeBar, theme),
        barMaxWidth: 46,
      },
    ],
  }
}

export const INTEGRATIONS_TABS = [
  {key: 'connections', label: 'Подключения'},
  {key: 'sources', label: 'Источники данных'},
  {key: 'runs', label: 'Запуски расчётов'},
  {key: 'logs', label: 'Журнал и диагностика'},
] as const

export type IntegrationsTab = (typeof INTEGRATIONS_TABS)[number]['key']

export function resolveIntegrationsTab(rawTab: string | null): IntegrationsTab {
  if (rawTab && INTEGRATIONS_TABS.some(entry => entry.key === rawTab)) {
    return rawTab as IntegrationsTab
  }
  return 'connections'
}
