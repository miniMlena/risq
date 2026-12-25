import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertCircle,
  CheckCircle2,
  GitCompare,
  MessageSquareText,
  Play,
  ShieldAlert,
  Sparkles,
  TrendingUp,
} from 'lucide-react'
import {
  buildFactorLocalWaterfallOption,
  buildInteractionBarOption,
  buildNonlinearCurveOption,
  formatMetricNumber,
  formatPatternLabel,
  formatReliabilityMeta,
  formatSharePercent,
  formatSignedMetric,
  getFactorDataset,
  getFactorRun,
  listFactorDatasets,
  listFactorRuns,
  runFactorAnalysis,
  type FactorAnalysisRunDetail,
  type FactorGlobalImportanceItem,
} from '../../lib/factorAnalysis'
import { Badge, Button, Card, CardHeader, EmptyState, ErrorState, Field, LoadingState, SectionHeader, Select } from '../../components/ui'
import { Chart } from '../../components/charts/Chart'
import { cn } from '../../lib/utils'

export interface FactorResultsPanelProps {
  selectedDatasetId: string
  selectedRunId: string
  onSelectDataset: (datasetId: string) => void
  onSelectRun: (runId: string) => void
  onOpenLlm: (runId: string) => void
}

function entityStatusBadge(status: 'existing' | 'new' | 'exited'): {label: string; tone: 'slate' | 'green' | 'red'} {
  if (status === 'new') return {label: 'Новая', tone: 'green'}
  if (status === 'exited') return {label: 'Выбывшая', tone: 'red'}
  return {label: 'Существующая', tone: 'slate'}
}

export function FactorResultsPanel({
  selectedDatasetId,
  selectedRunId,
  onSelectDataset,
  onSelectRun,
  onOpenLlm,
}: FactorResultsPanelProps) {
  const queryClient = useQueryClient()
  const datasets = useQuery({
    queryKey: ['factor-datasets'],
    queryFn: listFactorDatasets,
  })
  const activeDatasetId = selectedDatasetId || datasets.data?.[0]?.id || ''
  const datasetDetail = useQuery({
    queryKey: ['factor-dataset', activeDatasetId],
    queryFn: () => getFactorDataset(activeDatasetId),
    enabled: !!activeDatasetId,
  })

  const runs = useQuery({
    queryKey: ['factor-runs', activeDatasetId],
    queryFn: () => listFactorRuns(activeDatasetId || undefined),
  })

  const activeRunId =
    (selectedRunId && runs.data?.some(item => item.id === selectedRunId) ? selectedRunId : '') ||
    runs.data?.[0]?.id ||
    ''

  const runDetail = useQuery({
    queryKey: ['factor-run', activeRunId],
    queryFn: () => getFactorRun(activeRunId),
    enabled: !!activeRunId,
  })

  const periods = datasetDetail.data?.periods ?? []
  const [basePeriod, setBasePeriod] = useState('')
  const [comparePeriod, setComparePeriod] = useState('')
  const [aggregation, setAggregation] = useState<'sum' | 'mean'>('sum')
  const [selectedPatternFeature, setSelectedPatternFeature] = useState('')

  const effectiveBase = periods.includes(basePeriod) ? basePeriod : (periods[0] ?? '')
  const effectiveCompare =
    periods.includes(comparePeriod) && comparePeriod !== effectiveBase
      ? comparePeriod
      : (periods.find(item => item !== effectiveBase) ?? '')

  const runMutation = useMutation({
    mutationFn: runFactorAnalysis,
    onSuccess: (created: FactorAnalysisRunDetail) => {
      queryClient.invalidateQueries({queryKey: ['factor-runs']})
      queryClient.setQueryData(['factor-run', created.id], created)
      onSelectRun(created.id)
      setSelectedPatternFeature('')
    },
  })

  const result = runDetail.data?.result ?? null
  const reliability = result?.reliability
  const reliabilityMeta = formatReliabilityMeta(reliability?.status)

  const globalByFeature = useMemo(() => {
    const map = new Map<string, FactorGlobalImportanceItem>()
    for (const item of result?.global_importance ?? []) {
      map.set(item.feature, item)
    }
    return map
  }, [result?.global_importance])

  const waterfallOption = useMemo(
    () => (result && result.reliability.status !== 'insufficient_data' ? buildFactorLocalWaterfallOption(result) : null),
    [result],
  )

  const patterns = result?.nonlinear_patterns ?? []
  const activePattern =
    patterns.find(item => item.feature === selectedPatternFeature) ?? patterns[0] ?? null

  const nonlinearCurveOption = useMemo(
    () => (activePattern ? buildNonlinearCurveOption(activePattern) : null),
    [activePattern],
  )

  const interactions = result?.interactions ?? []
  const interactionBarOption = useMemo(
    () => (interactions.length > 0 ? buildInteractionBarOption(interactions) : null),
    [interactions],
  )

  const activeError =
    datasets.error?.message ||
    datasetDetail.error?.message ||
    runs.error?.message ||
    runDetail.error?.message ||
    runMutation.error?.message

  const canRun =
    !!activeDatasetId &&
    !!effectiveBase &&
    !!effectiveCompare &&
    effectiveBase !== effectiveCompare &&
    !runMutation.isPending

  return (
    <div className="flex flex-col gap-5">
      {activeError && <ErrorState message={activeError} />}

      <Card>
        <CardHeader
          title="Запуск нелинейного факторного анализа (LightGBM + TreeSHAP)"
          side={
            activeRunId && (
              <Button type="button" size="sm" variant="secondary" onClick={() => onOpenLlm(activeRunId)}>
                <MessageSquareText size={14} />
                Объяснить с помощью LLM
              </Button>
            )
          }
        />

        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-5 gap-3.5 items-end">
          <Field label="Датасет">
            <Select
              aria-label="Датасет для факторного анализа"
              value={activeDatasetId}
              onChange={event => {
                onSelectDataset(event.target.value)
                onSelectRun('')
                setBasePeriod('')
                setComparePeriod('')
              }}
            >
              <option value="">Выберите датасет</option>
              {datasets.data?.map(ds => (
                <option key={ds.id} value={ds.id}>
                  {ds.name} ({ds.target_column})
                </option>
              ))}
            </Select>
          </Field>

          <Field label="Базовый период">
            <Select
              aria-label="Базовый период"
              value={effectiveBase}
              onChange={event => setBasePeriod(event.target.value)}
            >
              <option value="">Нет периодов</option>
              {periods.map(period => (
                <option key={period} value={period}>
                  {period}
                </option>
              ))}
            </Select>
          </Field>

          <Field label="Сравниваемый период">
            <Select
              aria-label="Сравниваемый период"
              value={effectiveCompare}
              onChange={event => setComparePeriod(event.target.value)}
            >
              <option value="">Выберите период</option>
              {periods
                .filter(period => period !== effectiveBase)
                .map(period => (
                  <option key={period} value={period}>
                    {period}
                  </option>
                ))}
            </Select>
          </Field>

          <Field label="Агрегация">
            <Select
              aria-label="Режим агрегации"
              value={aggregation}
              onChange={event => setAggregation(event.target.value as 'sum' | 'mean')}
            >
              <option value="sum">Сумма (sum)</option>
              <option value="mean">Среднее (mean)</option>
            </Select>
          </Field>

          <Button
            type="button"
            variant="primary"
            className="h-10"
            disabled={!canRun}
            onClick={() =>
              runMutation.mutate({
                dataset_id: activeDatasetId,
                base_period: effectiveBase,
                compare_period: effectiveCompare,
                aggregation,
              })
            }
          >
            <Play size={15} strokeWidth={2.4} />
            {runMutation.isPending ? 'Обучение модели...' : 'Запустить анализ'}
          </Button>
        </div>

        <div className="border-t border-border mt-4 pt-4">
          <Field label="Сохранённые запуски факторного анализа">
            <Select
              aria-label="Сохранённый запуск факторного анализа"
              value={activeRunId}
              onChange={event => {
                onSelectRun(event.target.value)
                setSelectedPatternFeature('')
              }}
            >
              <option value="">Нет сохранённых запусков</option>
              {runs.data?.map(item => (
                <option key={item.id} value={item.id}>
                  {item.base_period} {'->'} {item.compare_period} ({item.aggregation}) · {item.target_column} ·{' '}
                  {formatReliabilityMeta(item.reliability_status).label} · {item.id.slice(0, 8)}
                </option>
              ))}
            </Select>
          </Field>
        </div>
      </Card>

      {result && reliability ? (
        <>
          {/* Баннер надёжности и ограничений */}
          <Card
            className={cn(
              reliability.status === 'reliable' && 'border-green/35',
              reliability.status === 'caution' && 'border-amber/35',
              (reliability.status === 'unstable' || reliability.status === 'insufficient_data') && 'border-red/40',
            )}
          >
            <div className="flex flex-wrap items-start justify-between gap-4 mb-3">
              <div className="flex items-start gap-3">
                <span
                  className={cn(
                    'grid place-items-center w-10 h-10 rounded-xl shrink-0',
                    reliability.status === 'reliable' && 'bg-green/15 text-green',
                    reliability.status === 'caution' && 'bg-amber/15 text-amber',
                    (reliability.status === 'unstable' || reliability.status === 'insufficient_data') &&
                      'bg-red/15 text-red',
                  )}
                >
                  {reliability.status === 'reliable' ? (
                    <CheckCircle2 size={20} />
                  ) : reliability.status === 'caution' ? (
                    <AlertCircle size={20} />
                  ) : (
                    <ShieldAlert size={20} />
                  )}
                </span>
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-[15px] font-bold m-0">Оценка надёжности модели</h3>
                    <Badge tone={reliabilityMeta.tone}>{reliabilityMeta.label}</Badge>
                    <Badge tone="outline">
                      Индекс доверия: {formatSharePercent(reliability.confidence_score, 1)}
                    </Badge>
                  </div>
                  <p className="text-xs text-muted mt-1 mb-0">{reliabilityMeta.description}</p>
                </div>
              </div>

              <div className="flex flex-wrap gap-2 text-xs tnum">
                <Badge tone="slate">
                  Bootstrap Spearman: {formatMetricNumber(result.stability.rank_stability, 3)}
                </Badge>
                <Badge tone="slate">
                  Чувствит. к глубине: {formatMetricNumber(result.stability.param_rank_stability, 3)}
                </Badge>
                {result.stability.cross_period_r2 != null && (
                  <Badge tone="slate">
                    Кросс-период R2: {formatMetricNumber(result.stability.cross_period_r2, 3)}
                  </Badge>
                )}
              </div>
            </div>

            {reliability.reasons.length > 0 && (
              <div className="flex flex-col gap-1.5 mb-3">
                {reliability.reasons.map((reason, idx) => (
                  <div
                    key={`${reason.code}-${idx}`}
                    className="flex flex-wrap items-center gap-2 rounded-lg bg-card2 border border-border px-3 py-2 text-xs"
                  >
                    <Badge
                      tone={
                        reason.severity === 'error'
                          ? 'red'
                          : reason.severity === 'warning'
                            ? 'amber'
                            : 'lime'
                      }
                    >
                      {reason.code}
                    </Badge>
                    <span>{reason.message}</span>
                  </div>
                ))}
              </div>
            )}

            {reliability.limitations.length > 0 && (
              <div className="rounded-xl bg-card2 border border-border p-3 text-xs text-muted">
                <div className="font-semibold text-foreground mb-1">Ограничения интерпретации</div>
                <ul className="m-0 pl-4 space-y-1">
                  {reliability.limitations.map((item, idx) => (
                    <li key={idx}>{item}</li>
                  ))}
                </ul>
              </div>
            )}
          </Card>

          {reliability.status !== 'insufficient_data' ? (
            <>
              {/* Локальная атрибуция и каскад */}
              <Card>
                <CardHeader
                  title="Локальное факторное разложение (TreeSHAP)"
                  side={`${result.meta.base_period} -> ${result.meta.compare_period} · ${result.meta.target_column}`}
                />
                <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-3 mb-5">
                  {[
                    {
                      label: 'Фактическое изменение (actual_delta)',
                      value: formatSignedMetric(result.summary.actual_delta),
                      negative: result.summary.actual_delta < 0,
                    },
                    {
                      label: 'Объяснённый вклад (explained_delta)',
                      value: formatSignedMetric(result.summary.explained_delta),
                      negative: result.summary.explained_delta < 0,
                    },
                    {
                      label: 'Необъяснённый остаток',
                      value: formatSignedMetric(result.summary.unexplained_residual),
                      negative: Math.abs(result.summary.residual_share) > 0.35,
                    },
                    {
                      label: 'Доля объяснённого изменения',
                      value: formatSharePercent(result.summary.explained_share, 1),
                      negative: false,
                    },
                  ].map(stat => (
                    <div
                      key={stat.label}
                      className="rounded-xl bg-card2 border border-border px-3.5 py-3 flex flex-col gap-1"
                    >
                      <span className="text-[11px] text-faint">{stat.label}</span>
                      <b className={cn('text-[17px] tnum', stat.negative && 'text-red')}>{stat.value}</b>
                    </div>
                  ))}
                </div>

                {waterfallOption && (
                  <div className="mb-5">
                    <SectionHeader
                      title="Каскад вкладов факторов"
                      side={`База: ${formatMetricNumber(result.summary.base_value)} | Итог: ${formatMetricNumber(result.summary.compare_value)}`}
                    />
                    <Chart height={310} option={waterfallOption} />
                  </div>
                )}

                <SectionHeader title="Детализация факторов (локальный вклад, bootstrap ДИ и глобальная важность)" />
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse text-left">
                    <thead>
                      <tr>
                        {[
                          'Фактор',
                          'Вклад в дельту',
                          '90% ДИ (bootstrap)',
                          'Устойчивость знака',
                          'mean |SHAP|',
                          'Permutation R2',
                        ].map(head => (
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
                      {result.local_attribution.map(row => {
                        const globalItem = globalByFeature.get(row.feature)
                        return (
                          <tr key={row.feature} className="hover:bg-white/3 transition-colors">
                            <td className="border-b border-border px-3 py-2.5 text-xs">
                              <div className="font-semibold">{row.label || row.feature}</div>
                              {row.label && row.label !== row.feature && (
                                <div className="text-[11px] text-faint">{row.feature}</div>
                              )}
                            </td>
                            <td
                              className={cn(
                                'border-b border-border px-3 py-2.5 text-xs tnum font-semibold',
                                row.contribution < 0 ? 'text-red' : 'text-lime',
                              )}
                            >
                              {formatSignedMetric(row.contribution, 3)}
                            </td>
                            <td className="border-b border-border px-3 py-2.5 text-xs tnum text-muted">
                              [{formatMetricNumber(row.ci_low, 3)}; {formatMetricNumber(row.ci_high, 3)}]
                            </td>
                            <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                              <Badge
                                tone={
                                  row.sign_stability >= 0.85
                                    ? 'green'
                                    : row.sign_stability >= 0.65
                                      ? 'amber'
                                      : 'red'
                                }
                              >
                                {formatSharePercent(row.sign_stability, 0)}
                              </Badge>
                            </td>
                            <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                              {formatMetricNumber(globalItem?.mean_abs_shap, 3)}
                            </td>
                            <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                              {formatMetricNumber(globalItem?.perm_importance_mean, 4)}
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              </Card>

              {/* Нелинейные паттерны */}
              <Card>
                <CardHeader
                  title="Нелинейные паттерны (PDP + SHAP)"
                  side={`${patterns.length} числовых факторов`}
                />
                {activePattern && nonlinearCurveOption ? (
                  <div className="grid grid-cols-1 xl:grid-cols-[0.75fr_1.25fr] gap-5">
                    <div className="flex flex-col gap-3.5">
                      <Field label="Признак для кривой зависимости">
                        <Select
                          aria-label="Признак нелинейного паттерна"
                          value={activePattern.feature}
                          onChange={event => setSelectedPatternFeature(event.target.value)}
                        >
                          {patterns.map(pat => (
                            <option key={pat.feature} value={pat.feature}>
                              {pat.label || pat.feature} ({formatPatternLabel(pat.pattern_type).label})
                            </option>
                          ))}
                        </Select>
                      </Field>

                      <div className="rounded-xl bg-card2 border border-border p-4 flex flex-col gap-2.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs text-muted">Тип зависимости</span>
                          <Badge tone={formatPatternLabel(activePattern.pattern_type).tone}>
                            {formatPatternLabel(activePattern.pattern_type).label}
                          </Badge>
                        </div>
                        <div className="grid grid-cols-2 gap-2.5 text-xs">
                          <div className="rounded-lg border border-border bg-card px-2.5 py-2">
                            <div className="text-faint text-[11px]">Линейный R2</div>
                            <b className="tnum">{formatMetricNumber(activePattern.linear_r2, 3)}</b>
                          </div>
                          <div className="rounded-lg border border-border bg-card px-2.5 py-2">
                            <div className="text-faint text-[11px]">Лучший fit R2</div>
                            <b className="tnum">{formatMetricNumber(activePattern.best_fit_r2, 3)}</b>
                          </div>
                          <div className="rounded-lg border border-border bg-card px-2.5 py-2">
                            <div className="text-faint text-[11px]">Порог / перегиб</div>
                            <b className="tnum">
                              {activePattern.threshold_or_turning_point != null
                                ? formatMetricNumber(activePattern.threshold_or_turning_point, 4)
                                : 'Не выявлен'}
                            </b>
                          </div>
                          <div className="rounded-lg border border-border bg-card px-2.5 py-2">
                            <div className="text-faint text-[11px]">Наклон слева / справа</div>
                            <b className="tnum">
                              {formatMetricNumber(activePattern.left_slope, 3)} /{' '}
                              {formatMetricNumber(activePattern.right_slope, 3)}
                            </b>
                          </div>
                        </div>
                        <p className="text-xs leading-relaxed text-foreground m-0 pt-1">
                          {activePattern.summary}
                        </p>
                      </div>
                    </div>

                    <div>
                      <Chart height={300} option={nonlinearCurveOption} />
                    </div>
                  </div>
                ) : (
                  <EmptyState
                    compact
                    title="Нет нелинейных кривых"
                    text="Для текущего набора данных числовые кривые PDP не построены."
                  />
                )}
              </Card>

              {/* Попарные взаимодействия */}
              <Card>
                <CardHeader
                  title="Попарные взаимодействия признаков (TreeSHAP)"
                  side={`${interactions.length} пар`}
                />
                {interactions.length > 0 && interactionBarOption ? (
                  <div className="grid grid-cols-1 xl:grid-cols-[0.85fr_1.15fr] gap-5">
                    <div>
                      <SectionHeader title="Сильнейшие пары (mean |SHAP interaction|)" />
                      <Chart height={Math.max(220, interactions.length * 34)} option={interactionBarOption} />
                    </div>
                    <div className="overflow-x-auto">
                      <table className="w-full border-collapse text-left">
                        <thead>
                          <tr>
                            {['Пара признаков', 'Сила (mean |SHAP|)', 'Локальный вклад', 'Условный эффект (низк. -> высок. A)'].map(head => (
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
                          {interactions.map(inter => (
                            <tr
                              key={`${inter.feature_a}-${inter.feature_b}`}
                              className="hover:bg-white/3 transition-colors"
                            >
                              <td className="border-b border-border px-3 py-2.5 text-xs font-semibold">
                                {inter.feature_a} x {inter.feature_b}
                              </td>
                              <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                                {formatMetricNumber(inter.mean_abs_interaction, 3)}
                              </td>
                              <td
                                className={cn(
                                  'border-b border-border px-3 py-2.5 text-xs tnum font-semibold',
                                  inter.local_interaction_delta < 0 ? 'text-red' : 'text-lime',
                                )}
                              >
                                {formatSignedMetric(inter.local_interaction_delta, 3)}
                              </td>
                              <td className="border-b border-border px-3 py-2.5 text-xs text-muted">
                                <div className="tnum text-foreground font-medium">
                                  {formatMetricNumber(inter.effect_at_low_a, 3)} {'->'}{' '}
                                  {formatMetricNumber(inter.effect_at_high_a, 3)}
                                  {inter.threshold_a != null && (
                                    <span className="text-faint ml-1">
                                      (порог {formatMetricNumber(inter.threshold_a, 3)})
                                    </span>
                                  )}
                                </div>
                                <div className="text-[11px] mt-0.5">{inter.summary}</div>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                ) : (
                  <EmptyState
                    compact
                    title="Взаимодействия не выявлены"
                    text="Значимых попарных взаимодействий TreeSHAP не обнаружено."
                  />
                )}
              </Card>

              {/* Сравнение с линейным baseline (Ridge) */}
              {result.baseline_comparison && (
                <Card>
                  <CardHeader
                    title="Сравнение: LightGBM против линейного baseline (Ridge)"
                    side={
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge tone={result.baseline_comparison.r2_gain > 0 ? 'green' : 'slate'}>
                          Прирост test R2: {formatSignedMetric(result.baseline_comparison.r2_gain, 3)}
                        </Badge>
                        <Badge tone={result.baseline_comparison.mae_reduction_pct > 0 ? 'lime' : 'slate'}>
                          Снижение MAE: {formatMetricNumber(result.baseline_comparison.mae_reduction_pct, 1)}%
                        </Badge>
                      </div>
                    }
                  />
                  <div className="overflow-x-auto mb-4">
                    <table className="w-full border-collapse text-left">
                      <thead>
                        <tr>
                          {['Модель', 'Train R2', 'Test R2', 'Train MAE', 'Test MAE', 'Train RMSE', 'Test RMSE'].map(head => (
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
                        <tr className="hover:bg-white/3">
                          <td className="border-b border-border px-3 py-2.5 text-xs font-semibold">
                            <span className="inline-flex items-center gap-1.5">
                              <Sparkles size={13} className="text-lime" /> LightGBM (нелинейная)
                            </span>
                          </td>
                          <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                            {formatMetricNumber(result.baseline_comparison.nonlinear.train.r2, 4)}
                          </td>
                          <td className="border-b border-border px-3 py-2.5 text-xs tnum font-semibold text-lime">
                            {formatMetricNumber(result.baseline_comparison.nonlinear.test.r2, 4)}
                          </td>
                          <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                            {formatMetricNumber(result.baseline_comparison.nonlinear.train.mae, 3)}
                          </td>
                          <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                            {formatMetricNumber(result.baseline_comparison.nonlinear.test.mae, 3)}
                          </td>
                          <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                            {formatMetricNumber(result.baseline_comparison.nonlinear.train.rmse, 3)}
                          </td>
                          <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                            {formatMetricNumber(result.baseline_comparison.nonlinear.test.rmse, 3)}
                          </td>
                        </tr>
                        <tr className="hover:bg-white/3">
                          <td className="border-b border-border px-3 py-2.5 text-xs font-semibold text-muted">
                            <span className="inline-flex items-center gap-1.5">
                              <GitCompare size={13} /> Ridge (линейный baseline)
                            </span>
                          </td>
                          <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                            {formatMetricNumber(result.baseline_comparison.linear_ridge.train.r2, 4)}
                          </td>
                          <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                            {formatMetricNumber(result.baseline_comparison.linear_ridge.test.r2, 4)}
                          </td>
                          <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                            {formatMetricNumber(result.baseline_comparison.linear_ridge.train.mae, 3)}
                          </td>
                          <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                            {formatMetricNumber(result.baseline_comparison.linear_ridge.test.mae, 3)}
                          </td>
                          <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                            {formatMetricNumber(result.baseline_comparison.linear_ridge.train.rmse, 3)}
                          </td>
                          <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                            {formatMetricNumber(result.baseline_comparison.linear_ridge.test.rmse, 3)}
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>

                  {result.baseline_comparison.missed_by_linear.length > 0 && (
                    <div>
                      <SectionHeader title="Эффекты, упущенные линейной моделью" />
                      <div className="flex flex-col gap-2">
                        {result.baseline_comparison.missed_by_linear.map((item, idx) => (
                          <div
                            key={`${item.kind}-${item.name}-${idx}`}
                            className="flex flex-wrap items-center gap-2 rounded-xl bg-card2 border border-border px-3.5 py-2.5 text-xs"
                          >
                            <Badge tone={item.kind === 'interaction' ? 'lime' : 'amber'}>
                              {item.kind === 'interaction' ? 'Взаимодействие' : 'Нелинейный признак'}
                            </Badge>
                            <b className="text-foreground">{item.label || item.name}</b>
                            <span className="text-muted">{item.reason}</span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </Card>
              )}
            </>
          ) : (
            <Card>
              <EmptyState
                icon={ShieldAlert}
                title="Обучение ML-модели не выполнено"
                text="Датасет не прошёл пороги достаточности. Вклады факторов не вычислялись, чтобы исключить недостоверные выводы."
              />
            </Card>
          )}

          {/* Мост по сущностям и топ-муверы (доступен при наличии entity_id) */}
          {result.entity_bridge && (
            <Card>
              <CardHeader
                title="Мост по сущностям и ключевые драйверы изменений"
                side={`Колонка сущности: ${result.meta.entity_id_column}`}
              />
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3 mb-4">
                <div className="rounded-xl bg-card2 border border-border p-3.5 text-xs">
                  <div className="text-faint">Существующие ({result.entity_bridge.existing_count})</div>
                  <div className="text-[16px] font-bold tnum mt-1">
                    {formatSignedMetric(result.entity_bridge.existing_entities_delta)}
                  </div>
                </div>
                <div className="rounded-xl bg-card2 border border-border p-3.5 text-xs">
                  <div className="text-faint">Новые ({result.entity_bridge.new_count})</div>
                  <div className="text-[16px] font-bold tnum text-green mt-1">
                    {formatSignedMetric(result.entity_bridge.new_entities_delta)}
                  </div>
                </div>
                <div className="rounded-xl bg-card2 border border-border p-3.5 text-xs">
                  <div className="text-faint">Выбывшие ({result.entity_bridge.exited_count})</div>
                  <div className="text-[16px] font-bold tnum text-red mt-1">
                    {formatSignedMetric(result.entity_bridge.exited_entities_delta)}
                  </div>
                </div>
              </div>

              {result.entity_bridge.top_movers.length > 0 && (
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse text-left">
                    <thead>
                      <tr>
                        {['Сущность', 'Статус', 'База', 'Сравнение', 'Дельта', 'Главные SHAP-драйверы'].map(head => (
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
                      {result.entity_bridge.top_movers.map(mover => {
                        const statusInfo = entityStatusBadge(mover.status)
                        return (
                          <tr key={mover.entity_id} className="hover:bg-white/3">
                            <td className="border-b border-border px-3 py-2.5 text-xs font-semibold">
                              {mover.entity_id}
                            </td>
                            <td className="border-b border-border px-3 py-2.5 text-xs">
                              <Badge tone={statusInfo.tone}>{statusInfo.label}</Badge>
                            </td>
                            <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                              {formatMetricNumber(mover.base_target)}
                            </td>
                            <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                              {formatMetricNumber(mover.compare_target)}
                            </td>
                            <td
                              className={cn(
                                'border-b border-border px-3 py-2.5 text-xs tnum font-semibold',
                                mover.delta_target < 0 ? 'text-red' : 'text-lime',
                              )}
                            >
                              {formatSignedMetric(mover.delta_target)}
                            </td>
                            <td className="border-b border-border px-3 py-2.5 text-xs text-muted">
                              {mover.top_drivers.length > 0
                                ? mover.top_drivers
                                    .map(d => `${d.feature}: ${formatSignedMetric(d.delta_shap, 2)}`)
                                    .join(', ')
                                : '-'}
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </Card>
          )}
        </>
      ) : activeRunId && runDetail.isLoading ? (
        <LoadingState />
      ) : runDetail.data?.status === 'failed' ? (
        <ErrorState
          message={
            runDetail.data.error_message ||
            'Запуск факторного анализа завершился с ошибкой.'
          }
        />
      ) : (
        <Card>
          <EmptyState
            icon={TrendingUp}
            title="Запуск факторного анализа не выбран"
            text="Выберите датасет, два периода и нажмите «Запустить анализ», либо откройте ранее сохранённый запуск."
          />
        </Card>
      )}
    </div>
  )
}
