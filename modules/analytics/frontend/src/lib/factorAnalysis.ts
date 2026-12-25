import type { EChartsOption, LineSeriesOption } from 'echarts'
import { api } from './api'
import {
  buildWaterfallChartOption,
  buildWaterfallSeries,
  type WaterfallChartTheme,
  type WaterfallRow,
} from './calculations'
import { chartColors } from '../components/charts/chartTheme'

export type BadgeTone = 'lime' | 'green' | 'red' | 'amber' | 'slate' | 'outline' | 'solid'

export type ReliabilityStatus = 'reliable' | 'caution' | 'unstable' | 'insufficient_data'

export type PatternType =
  | 'linear'
  | 'threshold'
  | 'saturation'
  | 'u_shape'
  | 'inverted_u'
  | 'regime_shift'
  | 'nonlinear_complex'

export type FactCheckStatus = 'passed' | 'failed'

export const ANALYSIS_TABS = [
  {key: 'scenarios', label: 'Сценарии и ЭК'},
  {key: 'profiler', label: 'Профилировщик'},
  {key: 'factor', label: 'Факторный анализ'},
  {key: 'llm', label: 'LLM-интерпретация'},
] as const

export type AnalysisTab = (typeof ANALYSIS_TABS)[number]['key']

/**
 * Безопасно определить активную вкладку раздела факторного анализа по query-параметру.
 */
export function resolveAnalysisTab(rawTab: string | null): AnalysisTab {
  if (rawTab && ANALYSIS_TABS.some(item => item.key === rawTab)) {
    return rawTab as AnalysisTab
  }
  return 'scenarios'
}

export interface EconomicCapitalScenarioRow {
  scenario: string
  pv: string
  npv: string
  delta_pv: string
  delta_npv: string
  synthetic_basel_shocks: boolean
  extrapolated_left_count: number
  extrapolated_right_count: number
}

export interface EconomicCapitalResponse {
  run_id: string
  status: string
  base_run_id: string
  portfolio_version_id: string
  snapshot_id: string
  valuation_date: string
  pv: string
  balance: string
  npv: string
  base: {
    pv: string
    balance: string
    npv: string
    extrapolated_left_count: number
    extrapolated_right_count: number
  }
  scenarios: EconomicCapitalScenarioRow[]
  min_delta_npv: string
  worst_scenario: string
  economic_capital: string
  synthetic_basel_shocks: boolean
  synthetic_scenarios: string[]
  cashflows_reused: boolean
  has_float_deals?: boolean
  basel_shock_parameters: {
    parallel_bp: string
    short_bp: string
    long_bp: string
    decay_years: string
  }
  method_version: string
  boundary_policy: 'flat' | 'strict'
  extrapolated_left_count: number
  extrapolated_right_count: number
  sign_convention: Record<string, string>
}

export interface ColumnMetadataEntry {
  label: string
  description: string
  unit: string
}

export interface DatasetColumnProfile {
  name: string
  role: 'period' | 'target' | 'entity_id' | 'feature'
  inferred_type: 'numeric' | 'categorical' | 'boolean' | 'datetime' | 'id_like' | 'constant'
  missing_count: number
  missing_share: number
  n_unique: number
  unique_share: number
  mean?: number | null
  std?: number | null
  min?: number | null
  p05?: number | null
  p25?: number | null
  median?: number | null
  p75?: number | null
  p95?: number | null
  max?: number | null
  skewness?: number | null
  kurtosis?: number | null
  iqr_outlier_count?: number
  iqr_outlier_share?: number
  zscore_outlier_count?: number
  top_values?: {value: string; count: number; share: number}[]
}

export interface DatasetProfile {
  overview: {
    row_count: number
    column_count: number
    feature_count: number
    missing_cells_share: number
    duplicate_row_count: number
    period_count: number
    periods: string[]
  }
  columns: DatasetColumnProfile[]
  temporal_structure: {
    periods: {
      period: string
      row_count: number
      target_mean: number
      target_sum: number
      target_std: number
      target_median: number
    }[]
    entity_turnover: {
      from_period: string
      to_period: string
      common_count: number
      new_count: number
      exited_count: number
    }[]
  }
  relationships: {
    numeric_correlations: {feature_a: string; feature_b: string; pearson: number; spearman: number}[]
    categorical_associations: {feature_a: string; feature_b: string; cramers_v: number}[]
    vif: Record<string, number>
    vif_capped_features: string[]
    target_correlations: {feature: string; pearson: number; spearman: number}[]
  }
  quality_warnings: {
    code: string
    severity: 'info' | 'warning' | 'error'
    column: string | null
    message: string
  }[]
}

export interface AnalyticalDatasetSummary {
  id: string
  name: string
  source_type: string
  period_column: string
  target_column: string
  entity_id_column: string | null
  feature_columns: string[]
  row_count: number
  periods: string[]
  source_run_ids: string[]
  created_at: string
}

export interface AnalyticalDatasetDetail extends AnalyticalDatasetSummary {
  column_metadata: Record<string, ColumnMetadataEntry>
  storage_path: string
  profile: DatasetProfile | null
}

export interface FactorRegressionMetrics {
  r2: number
  mae: number
  rmse: number
}

export interface FactorModelMetrics {
  train: FactorRegressionMetrics
  test: FactorRegressionMetrics
}

export interface FactorLocalAttributionItem {
  feature: string
  label: string
  feature_type: string
  contribution: number
  contribution_share: number
  abs_contribution_share: number
  base_mean_shap: number
  compare_mean_shap: number
  base_mean_value: number | null
  compare_mean_value: number | null
  ci_low: number
  ci_high: number
  sign_stability: number
}

export interface FactorGlobalImportanceItem {
  feature: string
  label: string
  feature_type: string
  mean_abs_shap: number
  shap_share: number
  perm_importance_mean: number
  perm_importance_std: number
  pearson: number | null
  spearman: number | null
}

export interface FactorNonlinearCurvePoint {
  x: number
  pdp_y: number
  mean_shap: number
}

export interface FactorNonlinearPattern {
  feature: string
  label: string
  mean_abs_shap: number
  shap_share: number
  pattern_type: PatternType
  nonlinearity_score: number
  linear_r2: number
  best_fit_r2: number
  threshold_or_turning_point: number | null
  left_slope: number
  right_slope: number
  curve_points: FactorNonlinearCurvePoint[]
  summary: string
}

export interface FactorInteractionItem {
  feature_a: string
  feature_b: string
  mean_abs_interaction: number
  interaction_share: number
  local_interaction_delta: number
  threshold_a: number | null
  effect_at_low_a: number
  effect_at_high_a: number
  category_effects: {category: string; effect: number; count: number}[] | null
  summary: string
}

export interface FactorEntityMover {
  entity_id: string
  status: 'existing' | 'new' | 'exited'
  base_target: number
  compare_target: number
  delta_target: number
  top_drivers: {feature: string; delta_shap: number}[]
}

export interface FactorEntityBridge {
  existing_count: number
  new_count: number
  exited_count: number
  existing_entities_delta: number
  new_entities_delta: number
  exited_entities_delta: number
  top_movers: FactorEntityMover[]
}

export interface FactorMissedByLinearItem {
  kind: 'feature' | 'interaction'
  name: string
  label?: string
  shap_share?: number
  pearson?: number
  pattern_type?: PatternType
  features?: string[]
  mean_abs_interaction?: number
  interaction_share?: number
  reason: string
}

export interface FactorBaselineComparison {
  nonlinear: FactorModelMetrics
  linear_ridge: FactorModelMetrics
  r2_gain: number
  mae_reduction_pct: number
  linear_local_attribution: {feature: string; contribution: number}[]
  missed_by_linear: FactorMissedByLinearItem[]
}

export interface FactorAnalysisResult {
  meta: {
    method: string
    period_column: string
    target_column: string
    entity_id_column: string | null
    base_period: string
    compare_period: string
    aggregation: 'sum' | 'mean'
    n_total: number
    n_base: number
    n_compare: number
    n_train: number
    n_test: number
    periods: string[]
    usable_features: string[]
    numeric_features: string[]
    boolean_features: string[]
    categorical_features: string[]
    dropped_features: {name: string; reason: string}[]
    column_metadata: Record<string, ColumnMetadataEntry>
  }
  summary: {
    base_value: number
    compare_value: number
    actual_delta: number
    explained_delta: number
    volume_base_effect: number
    unexplained_residual: number
    explained_share: number
    residual_share: number
  }
  metrics: {
    nonlinear: FactorModelMetrics
    baseline: FactorModelMetrics
  } | null
  global_importance: FactorGlobalImportanceItem[]
  local_attribution: FactorLocalAttributionItem[]
  entity_bridge: FactorEntityBridge | null
  nonlinear_patterns: FactorNonlinearPattern[]
  interactions: FactorInteractionItem[]
  stability: {
    n_bootstrap: number
    rank_stability: number | null
    param_rank_stability: number | null
    cross_period_r2: number | null
  }
  reliability: {
    status: ReliabilityStatus
    confidence_score: number
    reasons: {code: string; severity: 'info' | 'warning' | 'error'; message: string}[]
    limitations: string[]
  }
  baseline_comparison: FactorBaselineComparison | null
  artifacts: Record<string, string>
}

export interface FactorAnalysisRunSummary {
  id: string
  dataset_id: string
  status: string
  method: string
  target_column: string
  base_period: string
  compare_period: string
  aggregation: 'sum' | 'mean'
  reliability_status: ReliabilityStatus | null
  confidence_score: number | null
  actual_delta: number | null
  test_r2: number | null
  artifact_dir: string | null
  error_message: string | null
  created_at: string
  completed_at: string | null
}

export interface FactorAnalysisRunDetail extends FactorAnalysisRunSummary {
  config: Record<string, unknown> | null
  result: FactorAnalysisResult | null
  artifacts: Record<string, string>
}

export interface FactCheckResult {
  status: FactCheckStatus
  checked_numbers_count: number
  verified_count: number
  verified_claims: {
    text_token: string
    parsed_value: number
    matched_source_path: string
    expected_value: number
  }[]
  unverified_claims: {
    text_token: string
    parsed_value: number
    reason: string
  }[]
  sign_mismatches: {
    text_token: string
    parsed_value: number
    source_path: string
    expected_value: number
    metric_or_feature: string
    reason: string
  }[]
  reliability_warning_present: boolean
  issues: string[]
  retry_count?: number
  fallback_used?: boolean
  source_refs?: string[]
  original_provider?: string
  original_model?: string
  original_fact_check?: FactCheckResult
}

export interface LLMExplanationResponse {
  id: string
  factor_run_id: string
  provider: string
  model: string
  question: string | null
  response_text: string
  fact_check_status: FactCheckStatus
  fact_check: FactCheckResult
  retry_count: number
  fallback_used: boolean
  source_refs: string[]
  created_at: string
}

export interface EconomicCapitalRequestPayload {
  base_run_id: string
  snapshot_id?: string | null
  boundary_policy?: 'flat' | 'strict'
}

export interface UploadFactorDatasetPayload {
  file: File
  name: string
  period_column: string
  target_column: string
  entity_id_column?: string | null
  feature_columns?: string[] | null
  column_metadata?: Record<string, ColumnMetadataEntry> | null
}

export interface CreateFactorDatasetFromRunsPayload {
  run_ids: string[]
  target_metric: 'npv' | 'pv' | 'balance'
  name?: string | null
}

export interface RunFactorAnalysisPayload {
  dataset_id: string
  base_period: string
  compare_period: string
  aggregation: 'sum' | 'mean'
  feature_columns?: string[] | null
  n_bootstrap?: number | null
  save_models?: boolean
}

export interface ExplainFactorRunPayload {
  question?: string | null
  provider?: string | null
  model?: string | null
  fallback_on_fact_error?: boolean
}

export async function runEconomicCapital(
  payload: EconomicCapitalRequestPayload,
): Promise<EconomicCapitalResponse> {
  return api<EconomicCapitalResponse>('/analysis/economic-capital', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function listFactorDatasets(): Promise<AnalyticalDatasetSummary[]> {
  return api<AnalyticalDatasetSummary[]>('/factor-datasets')
}

export async function getFactorDataset(datasetId: string): Promise<AnalyticalDatasetDetail> {
  return api<AnalyticalDatasetDetail>(`/factor-datasets/${encodeURIComponent(datasetId)}`)
}

export async function uploadFactorDatasetCsv(
  payload: UploadFactorDatasetPayload,
): Promise<AnalyticalDatasetDetail> {
  const form = new FormData()
  form.append('file', payload.file)
  form.append('name', payload.name)
  form.append('period_column', payload.period_column)
  form.append('target_column', payload.target_column)
  if (payload.entity_id_column && payload.entity_id_column.trim()) {
    form.append('entity_id_column', payload.entity_id_column.trim())
  }
  if (payload.feature_columns && payload.feature_columns.length > 0) {
    form.append('feature_columns', JSON.stringify(payload.feature_columns))
  }
  if (payload.column_metadata) {
    form.append('column_metadata', JSON.stringify(payload.column_metadata))
  }
  return api<AnalyticalDatasetDetail>('/factor-datasets/upload', {
    method: 'POST',
    body: form,
  })
}

export async function createFactorDatasetFromRuns(
  payload: CreateFactorDatasetFromRunsPayload,
): Promise<AnalyticalDatasetDetail> {
  return api<AnalyticalDatasetDetail>('/factor-datasets/from-runs', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function recomputeDatasetProfile(
  datasetId: string,
): Promise<{dataset_id: string; profile: DatasetProfile}> {
  return api<{dataset_id: string; profile: DatasetProfile}>(
    `/factor-datasets/${encodeURIComponent(datasetId)}/profile`,
    {method: 'POST'},
  )
}

export async function runFactorAnalysis(
  payload: RunFactorAnalysisPayload,
): Promise<FactorAnalysisRunDetail> {
  return api<FactorAnalysisRunDetail>('/factor-analysis/run', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function listFactorRuns(datasetId?: string): Promise<FactorAnalysisRunSummary[]> {
  const suffix = datasetId ? `?dataset_id=${encodeURIComponent(datasetId)}` : ''
  return api<FactorAnalysisRunSummary[]>(`/factor-analysis/runs${suffix}`)
}

export async function getFactorRun(runId: string): Promise<FactorAnalysisRunDetail> {
  return api<FactorAnalysisRunDetail>(`/factor-analysis/runs/${encodeURIComponent(runId)}`)
}

export async function explainFactorRun(
  runId: string,
  payload: ExplainFactorRunPayload = {},
): Promise<LLMExplanationResponse> {
  return api<LLMExplanationResponse>(
    `/factor-analysis/runs/${encodeURIComponent(runId)}/explain`,
    {
      method: 'POST',
      body: JSON.stringify(payload),
    },
  )
}

export async function listFactorExplanations(runId: string): Promise<LLMExplanationResponse[]> {
  return api<LLMExplanationResponse[]>(
    `/factor-analysis/runs/${encodeURIComponent(runId)}/explanations`,
  )
}

/**
 * Отформатировать произвольную числовую метрику в читаемом российском формате.
 */
export function formatMetricNumber(value: number | null | undefined, maxFractionDigits = 2): string {
  if (value == null || !Number.isFinite(value)) return '-'
  const abs = Math.abs(value)
  const digits = abs > 0 && abs < 0.01 ? 4 : maxFractionDigits
  return new Intl.NumberFormat('ru-RU', {maximumFractionDigits: digits})
    .format(value)
    .replace(/^-/, '−')
}

export function formatSignedMetric(value: number | null | undefined, maxFractionDigits = 2): string {
  if (value == null || !Number.isFinite(value)) return '-'
  const prefix = value > 0 ? '+' : ''
  return `${prefix}${formatMetricNumber(value, maxFractionDigits)}`
}

export function formatSharePercent(value: number | null | undefined, digits = 1): string {
  if (value == null || !Number.isFinite(value)) return '-'
  return `${new Intl.NumberFormat('ru-RU', {maximumFractionDigits: digits}).format(value * 100)}%`
}

export function formatBaselScenarioLabel(code: string): string {
  const labels: Record<string, string> = {
    parallel_up: 'Параллельный сдвиг вверх (+200 б.п.)',
    parallel_down: 'Параллельный сдвиг вниз (-200 б.п.)',
    short_up: 'Рост коротких ставок (+250 б.п.)',
    short_down: 'Снижение коротких ставок (-250 б.п.)',
    steepener: 'Увеличение наклона (Steepener)',
    flattener: 'Выполаживание кривой (Flattener)',
  }
  return labels[code] ?? code
}

export function formatReliabilityMeta(status: ReliabilityStatus | string | null | undefined): {
  label: string
  tone: BadgeTone
  description: string
} {
  switch (status) {
    case 'reliable':
      return {
        label: 'Надёжный результат',
        tone: 'green',
        description: 'Качество на отложенной выборке и bootstrap-устойчивость выше целевых порогов.',
      }
    case 'caution':
      return {
        label: 'Требует осторожности',
        tone: 'amber',
        description: 'Модель применима для ориентировочной оценки, но есть умеренные ограничения качества или устойчивости.',
      }
    case 'unstable':
      return {
        label: 'Неустойчивая модель',
        tone: 'red',
        description: 'Низкое качество прогноза или нестабильное ранжирование признаков. Выводы требуют ручной проверки.',
      }
    case 'insufficient_data':
      return {
        label: 'Недостаточно данных',
        tone: 'red',
        description: 'Сработал защитный отказ от обучения ML-модели из-за нехватки данных или нулевой дисперсии цели.',
      }
    default:
      return {
        label: 'Нет оценки',
        tone: 'slate',
        description: 'Оценка надёжности ещё не сформирована.',
      }
  }
}

export function formatPatternLabel(patternType: PatternType | string): {
  label: string
  tone: BadgeTone
} {
  switch (patternType) {
    case 'linear':
      return {label: 'Линейная', tone: 'slate'}
    case 'threshold':
      return {label: 'Пороговый эффект', tone: 'amber'}
    case 'saturation':
      return {label: 'Насыщение', tone: 'lime'}
    case 'u_shape':
      return {label: 'U-образная', tone: 'red'}
    case 'inverted_u':
      return {label: 'Перевёрнутая U', tone: 'red'}
    case 'regime_shift':
      return {label: 'Смена режима', tone: 'amber'}
    case 'nonlinear_complex':
      return {label: 'Сложная нелинейность', tone: 'lime'}
    default:
      return {label: String(patternType), tone: 'slate'}
  }
}

export function formatFactCheckMeta(status: FactCheckStatus | string | null | undefined): {
  label: string
  tone: BadgeTone
  description: string
} {
  if (status === 'passed') {
    return {
      label: 'Факт-чек пройден',
      tone: 'green',
      description: 'Все упомянутые числа, знаки и предупреждения о надёжности подтверждены результатами модели.',
    }
  }
  return {
    label: 'Найдены расхождения',
    tone: 'red',
    description: 'В ответе обнаружены неподтверждённые числа, ошибки знака или отсутствующее предупреждение.',
  }
}

function formatAxisCompact(value: number, maxAbs: number): string {
  if (maxAbs >= 1_000_000) {
    return `${(value / 1_000_000).toLocaleString('ru-RU', {maximumFractionDigits: 1})} млн`
  }
  if (maxAbs >= 10_000) {
    return `${(value / 1_000).toLocaleString('ru-RU', {maximumFractionDigits: 1})} тыс`
  }
  return value.toLocaleString('ru-RU', {maximumFractionDigits: 2})
}

/**
 * Экранировать HTML-символы перед вставкой пользовательских строк в ECharts HTML tooltip.
 */
export function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

/**
 * Построить ECharts-конфигурацию каскадной диаграммы локального разложения TreeSHAP:
 * base_value -> топ-10 факторов (+ "Прочие факторы") -> volume_base_effect (если != 0)
 * -> unexplained_residual -> compare_value.
 */
export function buildFactorLocalWaterfallOption(
  result: FactorAnalysisResult,
  themeOverride?: Partial<WaterfallChartTheme>,
): EChartsOption {
  const sorted = [...result.local_attribution].sort(
    (left, right) => Math.abs(right.contribution) - Math.abs(left.contribution),
  )
  const topFactors = sorted.slice(0, 10)
  const restFactors = sorted.slice(10)

  const rows: WaterfallRow[] = []
  let cursor = result.summary.base_value

  for (const item of topFactors) {
    const next = cursor + item.contribution
    rows.push({
      factor: item.label || item.feature,
      npv_before: cursor,
      npv_after: next,
      contribution: item.contribution,
    })
    cursor = next
  }

  if (restFactors.length > 0) {
    const otherContrib = restFactors.reduce((acc, item) => acc + item.contribution, 0)
    const next = cursor + otherContrib
    rows.push({
      factor: 'Прочие факторы',
      npv_before: cursor,
      npv_after: next,
      contribution: otherContrib,
    })
    cursor = next
  }

  if (Math.abs(result.summary.volume_base_effect) > 1e-9) {
    const next = cursor + result.summary.volume_base_effect
    rows.push({
      factor: 'Эффект объёма',
      npv_before: cursor,
      npv_after: next,
      contribution: result.summary.volume_base_effect,
    })
    cursor = next
  }

  rows.push({
    factor: 'Необъяснённый остаток',
    npv_before: cursor,
    npv_after: result.summary.compare_value,
    contribution: result.summary.unexplained_residual,
  })

  const model = buildWaterfallSeries(result.summary.base_value, result.summary.compare_value, rows)
  model.categories[0] = result.meta.base_period
  model.categories[model.categories.length - 1] = result.meta.compare_period

  const formatter = (val?: string | number | null) =>
    formatMetricNumber(val == null ? null : Number(val), 2)

  const theme: WaterfallChartTheme = {
    total: themeOverride?.total ?? chartColors.total,
    positive: themeOverride?.positive ?? chartColors.lime,
    negative: themeOverride?.negative ?? chartColors.red,
    axis: themeOverride?.axis ?? chartColors.axis,
    grid: themeOverride?.grid ?? chartColors.grid,
    formatMoney: themeOverride?.formatMoney ?? formatter,
  }

  const option = buildWaterfallChartOption(model, theme, rows)
  const allValues = [
    Math.abs(result.summary.base_value),
    Math.abs(result.summary.compare_value),
    ...rows.map(row => Math.max(Math.abs(Number(row.npv_before)), Math.abs(Number(row.npv_after)))),
  ]
  const maxAbs = Math.max(0, ...allValues)

  return {
    ...option,
    yAxis: {
      type: 'value',
      axisLabel: {
        color: theme.axis,
        fontSize: 11,
        formatter: (value: number) => formatAxisCompact(value, maxAbs),
      },
      splitLine: {lineStyle: {color: theme.grid, type: 'dashed'}},
    },
    tooltip: {
      trigger: 'axis',
      formatter: params => {
        const items = (Array.isArray(params) ? params : [params]) as {dataIndex?: number}[]
        if (!items.length || typeof items[0]?.dataIndex !== 'number') return ''
        const index = items[0].dataIndex
        if (index === 0) {
          return `${escapeHtml(result.meta.base_period)}<br/>База: <b>${escapeHtml(theme.formatMoney(model.base))}</b>`
        }
        if (index === model.categories.length - 1) {
          return `${escapeHtml(result.meta.compare_period)}<br/>Итог: <b>${escapeHtml(theme.formatMoney(model.after))}</b>`
        }
        const row = rows[index - 1]
        if (!row) return ''
        return `${escapeHtml(row.factor)}<br/>Вклад: <b>${escapeHtml(formatSignedMetric(Number(row.contribution), 2))}</b><br/>После шага: ${escapeHtml(theme.formatMoney(row.npv_after))}`
      },
    },
  }
}

/**
 * Построить ECharts-график нелинейной зависимости: PDP (прогноз) и средний SHAP от значения признака
 * с вертикальной отметкой порога / точки перегиба (если выявлена).
 */
export function buildNonlinearCurveOption(pattern: FactorNonlinearPattern): EChartsOption {
  const pdpData: [number, number][] = pattern.curve_points.map(pt => [pt.x, pt.pdp_y])
  const shapData: [number, number][] = pattern.curve_points.map(pt => [pt.x, pt.mean_shap])

  const pdpSeries: LineSeriesOption = {
    name: 'PDP (прогноз)',
    type: 'line',
    yAxisIndex: 0,
    smooth: true,
    symbol: 'circle',
    symbolSize: 6,
    data: pdpData,
    lineStyle: {width: 2.5, color: chartColors.lime},
    itemStyle: {color: chartColors.lime},
  }

  if (pattern.threshold_or_turning_point != null && Number.isFinite(pattern.threshold_or_turning_point)) {
    pdpSeries.markLine = {
      symbol: ['none', 'none'],
      silent: true,
      lineStyle: {color: chartColors.amber, type: 'dashed', width: 2},
      label: {
        formatter: `Порог: ${formatMetricNumber(pattern.threshold_or_turning_point, 3)}`,
        color: chartColors.amber,
        fontSize: 11,
      },
      data: [{xAxis: pattern.threshold_or_turning_point, name: 'Порог / перегиб'}],
    }
  }

  return {
    legend: {
      top: 0,
      textStyle: {color: chartColors.axis, fontSize: 11},
    },
    grid: {left: 12, right: 16, top: 34, bottom: 26, containLabel: true},
    tooltip: {
      trigger: 'axis',
      formatter: params => {
        const items = Array.isArray(params) ? params : [params]
        const valid = items
          .map(item => ({
            seriesName: String(item.seriesName ?? ''),
            pair: Array.isArray(item.data) ? item.data : null,
          }))
          .filter(
            (entry): entry is {seriesName: string; pair: [number, number]} =>
              entry.pair !== null &&
              entry.pair.length >= 2 &&
              typeof entry.pair[0] === 'number' &&
              typeof entry.pair[1] === 'number',
          )
        if (!valid.length) return ''
        const xVal = valid[0].pair[0]
        const lines = valid.map(
          item => `${escapeHtml(item.seriesName)}: <b>${escapeHtml(formatMetricNumber(item.pair[1], 3))}</b>`,
        )
        return `${escapeHtml(pattern.label || pattern.feature)} = <b>${escapeHtml(formatMetricNumber(xVal, 4))}</b><br/>${lines.join('<br/>')}`
      },
    },
    xAxis: {
      type: 'value',
      name: pattern.label || pattern.feature,
      nameLocation: 'middle',
      nameGap: 22,
      scale: true,
      axisLabel: {color: chartColors.axis, fontSize: 11},
      splitLine: {lineStyle: {color: chartColors.grid, type: 'dashed'}},
    },
    yAxis: [
      {
        type: 'value',
        name: 'PDP',
        scale: true,
        axisLabel: {color: chartColors.axis, fontSize: 11},
        splitLine: {lineStyle: {color: chartColors.grid, type: 'dashed'}},
      },
      {
        type: 'value',
        name: 'SHAP',
        scale: true,
        axisLabel: {color: chartColors.olive, fontSize: 11},
        splitLine: {show: false},
      },
    ],
    series: [
      pdpSeries,
      {
        name: 'Средний SHAP',
        type: 'line',
        yAxisIndex: 1,
        smooth: true,
        symbol: 'diamond',
        symbolSize: 6,
        data: shapData,
        lineStyle: {width: 2, type: 'dashed', color: chartColors.olive},
        itemStyle: {color: chartColors.olive},
      },
    ],
  }
}

/**
 * Построить горизонтальную столбчатую диаграмму сильнейших попарных взаимодействий TreeSHAP.
 */
export function buildInteractionBarOption(interactions: FactorInteractionItem[]): EChartsOption {
  const labels = interactions.map(item => `${item.feature_a} x ${item.feature_b}`)
  const values = interactions.map(item => item.mean_abs_interaction)

  return {
    legend: {show: false},
    grid: {left: 10, right: 20, top: 12, bottom: 8, containLabel: true},
    tooltip: {
      trigger: 'axis',
      axisPointer: {type: 'shadow'},
      formatter: params => {
        const items = (Array.isArray(params) ? params : [params]) as {dataIndex?: number}[]
        if (!items.length || typeof items[0]?.dataIndex !== 'number') return ''
        const entry = interactions[items[0].dataIndex]
        if (!entry) return ''
        return `${escapeHtml(entry.feature_a)} x ${escapeHtml(entry.feature_b)}<br/>Сила (mean |SHAP|): <b>${escapeHtml(formatMetricNumber(entry.mean_abs_interaction, 3))}</b><br/>Локальный вклад: <b>${escapeHtml(formatSignedMetric(entry.local_interaction_delta, 3))}</b>`
      },
    },
    xAxis: {
      type: 'value',
      axisLabel: {color: chartColors.axis, fontSize: 11},
      splitLine: {lineStyle: {color: chartColors.grid, type: 'dashed'}},
    },
    yAxis: {
      type: 'category',
      inverse: true,
      data: labels,
      axisLabel: {color: chartColors.axis, fontSize: 11},
    },
    series: [
      {
        name: 'Сила взаимодействия',
        type: 'bar',
        barMaxWidth: 22,
        data: values,
        itemStyle: {color: chartColors.lime, borderRadius: [0, 6, 6, 0]},
      },
    ],
  }
}
