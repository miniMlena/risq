import { useRef, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowRight,
  Database,
  FileSpreadsheet,
  Layers,
  RefreshCw,
  Table2,
  Upload,
} from 'lucide-react'
import { formatCount, formatDate, formatMoney } from '../../lib/api'
import { useValuations } from '../../lib/calculations'
import {
  createFactorDatasetFromRuns,
  formatMetricNumber,
  formatSharePercent,
  getFactorDataset,
  listFactorDatasets,
  recomputeDatasetProfile,
  uploadFactorDatasetCsv,
  type AnalyticalDatasetDetail,
  type BadgeTone,
} from '../../lib/factorAnalysis'
import { Badge, Button, Card, CardHeader, EmptyState, ErrorState, Field, Input, KPI, LoadingState, SectionHeader, Select } from '../../components/ui'
import { cn } from '../../lib/utils'

export interface FactorDatasetPanelProps {
  selectedDatasetId: string
  onSelectDataset: (datasetId: string) => void
  onOpenFactorAnalysis: (datasetId: string) => void
}

function warningTone(severity: 'info' | 'warning' | 'error'): BadgeTone {
  if (severity === 'error') return 'red'
  if (severity === 'warning') return 'amber'
  return 'lime'
}

function roleLabel(role: string): string {
  const labels: Record<string, string> = {
    period: 'Период',
    target: 'Цель',
    entity_id: 'Сущность',
    feature: 'Признак',
  }
  return labels[role] ?? role
}

function inferredTypeLabel(inferred: string): string {
  const labels: Record<string, string> = {
    numeric: 'Числовой',
    categorical: 'Категориальный',
    boolean: 'Логический',
    datetime: 'Дата/время',
    id_like: 'Идентификатор',
    constant: 'Константа',
  }
  return labels[inferred] ?? inferred
}

export function FactorDatasetPanel({
  selectedDatasetId,
  onSelectDataset,
  onOpenFactorAnalysis,
}: FactorDatasetPanelProps) {
  const queryClient = useQueryClient()
  const datasets = useQuery({
    queryKey: ['factor-datasets'],
    queryFn: listFactorDatasets,
  })
  const valuations = useValuations()

  const activeDatasetId = selectedDatasetId || datasets.data?.[0]?.id || ''
  const datasetDetail = useQuery({
    queryKey: ['factor-dataset', activeDatasetId],
    queryFn: () => getFactorDataset(activeDatasetId),
    enabled: !!activeDatasetId,
  })

  // Состояние формы загрузки произвольного CSV.
  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const [csvFile, setCsvFile] = useState<File | null>(null)
  const [csvName, setCsvName] = useState('')
  const [periodColumn, setPeriodColumn] = useState('period_date')
  const [targetColumn, setTargetColumn] = useState('target')
  const [entityIdColumn, setEntityIdColumn] = useState('')

  // Состояние формы сборки датасета из расчётов Risq.
  const [selectedRunIds, setSelectedRunIds] = useState<string[]>([])
  const [risqTargetMetric, setRisqTargetMetric] = useState<'npv' | 'pv' | 'balance'>('npv')
  const [risqName, setRisqName] = useState('')

  const uploadMutation = useMutation({
    mutationFn: uploadFactorDatasetCsv,
    onSuccess: (created: AnalyticalDatasetDetail) => {
      queryClient.invalidateQueries({queryKey: ['factor-datasets']})
      queryClient.setQueryData(['factor-dataset', created.id], created)
      onSelectDataset(created.id)
      setCsvFile(null)
      setCsvName('')
      if (fileInputRef.current) {
        fileInputRef.current.value = ''
      }
    },
  })

  const fromRunsMutation = useMutation({
    mutationFn: createFactorDatasetFromRuns,
    onSuccess: (created: AnalyticalDatasetDetail) => {
      queryClient.invalidateQueries({queryKey: ['factor-datasets']})
      queryClient.setQueryData(['factor-dataset', created.id], created)
      onSelectDataset(created.id)
      setSelectedRunIds([])
      setRisqName('')
    },
  })

  const recomputeMutation = useMutation({
    mutationFn: (datasetId: string) => recomputeDatasetProfile(datasetId),
    onSuccess: data => {
      queryClient.invalidateQueries({queryKey: ['factor-dataset', data.dataset_id]})
      queryClient.invalidateQueries({queryKey: ['factor-datasets']})
    },
  })

  function handleCsvSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!csvFile || !csvName.trim() || !periodColumn.trim() || !targetColumn.trim()) return
    uploadMutation.mutate({
      file: csvFile,
      name: csvName.trim(),
      period_column: periodColumn.trim(),
      target_column: targetColumn.trim(),
      entity_id_column: entityIdColumn.trim() || null,
    })
  }

  function toggleRunId(runId: string) {
    setSelectedRunIds(prev => (prev.includes(runId) ? prev.filter(id => id !== runId) : [...prev, runId]))
  }

  function handleFromRunsSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (selectedRunIds.length < 2) return
    fromRunsMutation.mutate({
      run_ids: selectedRunIds,
      target_metric: risqTargetMetric,
      name: risqName.trim() || null,
    })
  }

  const detail = datasetDetail.data
  const profile = detail?.profile
  const vifEntries = profile
    ? Object.entries(profile.relationships.vif).sort((left, right) => right[1] - left[1])
    : []

  const activeError =
    datasets.error?.message ||
    datasetDetail.error?.message ||
    uploadMutation.error?.message ||
    fromRunsMutation.error?.message ||
    recomputeMutation.error?.message

  return (
    <div className="flex flex-col gap-5">
      {activeError && <ErrorState message={activeError} />}

      <Card>
        <CardHeader
          title="Аналитические датасеты и профилировщик"
          side={
            <div className="flex flex-wrap items-center gap-2">
              {activeDatasetId && (
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  disabled={recomputeMutation.isPending}
                  onClick={() => recomputeMutation.mutate(activeDatasetId)}
                >
                  <RefreshCw size={14} className={cn(recomputeMutation.isPending && 'animate-spin')} />
                  Пересчитать профиль
                </Button>
              )}
              {activeDatasetId && (
                <Button
                  type="button"
                  size="sm"
                  variant="primary"
                  onClick={() => onOpenFactorAnalysis(activeDatasetId)}
                >
                  Перейти к факторному анализу
                  <ArrowRight size={14} />
                </Button>
              )}
            </div>
          }
        />
        <div className="grid grid-cols-1 lg:grid-cols-[1.2fr_0.8fr] gap-4 items-end">
          <Field label="Выбранный датасет">
            <Select
              aria-label="Выбранный датасет"
              value={activeDatasetId}
              onChange={event => onSelectDataset(event.target.value)}
            >
              <option value="">Нет сохранённых датасетов</option>
              {datasets.data?.map(ds => (
                <option key={ds.id} value={ds.id}>
                  {ds.name} ({ds.row_count} строк · {ds.periods.length} пер. · цель: {ds.target_column})
                </option>
              ))}
            </Select>
          </Field>
          {detail && (
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted pb-1">
              <Badge tone="outline">Источник: {detail.source_type === 'risq_runs' ? 'Расчёты Risq' : 'CSV'}</Badge>
              <Badge tone="slate">Период: {detail.period_column}</Badge>
              <Badge tone="lime">Цель: {detail.target_column}</Badge>
              {detail.entity_id_column && <Badge tone="slate">ID: {detail.entity_id_column}</Badge>}
            </div>
          )}
        </div>
      </Card>

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
        <Card>
          <CardHeader title="Загрузить произвольный CSV" side={<Badge tone="outline">Любой домен</Badge>} />
          <form onSubmit={handleCsvSubmit} className="flex flex-col gap-3.5">
            <Field label="CSV-файл (UTF-8, разделитель ',' или ';')">
              <input
                ref={fileInputRef}
                type="file"
                accept=".csv,text/csv"
                aria-label="CSV-файл аналитического датасета"
                className="block w-full rounded-xl bg-field border border-border px-3 py-2 text-xs text-foreground file:mr-3 file:rounded-lg file:border-0 file:bg-lime/15 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-lime cursor-pointer"
                onChange={event => {
                  const file = event.target.files?.[0] ?? null
                  setCsvFile(file)
                  if (file && !csvName) {
                    setCsvName(file.name.replace(/\.csv$/i, ''))
                  }
                }}
              />
            </Field>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <Field label="Название датасета">
                <Input
                  aria-label="Название CSV датасета"
                  placeholder="Например: Портфель Q1-Q2"
                  value={csvName}
                  onChange={event => setCsvName(event.target.value)}
                />
              </Field>
              <Field label="Колонка периода">
                <Input
                  aria-label="Колонка периода"
                  placeholder="period_date"
                  value={periodColumn}
                  onChange={event => setPeriodColumn(event.target.value)}
                />
              </Field>
              <Field label="Целевая колонка (числовая)">
                <Input
                  aria-label="Целевая колонка"
                  placeholder="npv / revenue / target"
                  value={targetColumn}
                  onChange={event => setTargetColumn(event.target.value)}
                />
              </Field>
              <Field label="Колонка сущности (опционально)">
                <Input
                  aria-label="Колонка сущности"
                  placeholder="deal_id / client_id"
                  value={entityIdColumn}
                  onChange={event => setEntityIdColumn(event.target.value)}
                />
              </Field>
            </div>
            <div className="pt-1">
              <Button
                type="submit"
                variant="primary"
                disabled={!csvFile || !csvName.trim() || !periodColumn.trim() || !targetColumn.trim() || uploadMutation.isPending}
              >
                <Upload size={15} />
                {uploadMutation.isPending ? 'Загрузка и профилирование...' : 'Загрузить и спрофилировать CSV'}
              </Button>
            </div>
          </form>
        </Card>

        <Card>
          <CardHeader title="Собрать датасет из расчётов Risq" side={<Badge tone="lime">2+ расчёта</Badge>} />
          <form onSubmit={handleFromRunsSubmit} className="flex flex-col gap-3.5">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <Field label="Целевая метрика сделки">
                <Select
                  aria-label="Целевая метрика Risq"
                  value={risqTargetMetric}
                  onChange={event => setRisqTargetMetric(event.target.value as 'npv' | 'pv' | 'balance')}
                >
                  <option value="npv">NPV сделки</option>
                  <option value="pv">PV сделки</option>
                  <option value="balance">Балансовый остаток</option>
                </Select>
              </Field>
              <Field label="Название (опционально)">
                <Input
                  aria-label="Название датасета из расчётов"
                  placeholder="Автоматически по датам"
                  value={risqName}
                  onChange={event => setRisqName(event.target.value)}
                />
              </Field>
            </div>

            <div>
              <div className="text-xs font-medium text-muted mb-2">
                Выберите 2 или более завершённых расчёта ({selectedRunIds.length} выбрано)
              </div>
              {valuations.data && valuations.data.length > 0 ? (
                <div className="max-h-[168px] overflow-y-auto rounded-xl border border-border bg-field divide-y divide-border">
                  {valuations.data.map(run => {
                    const checked = selectedRunIds.includes(run.run_id)
                    return (
                      <label
                        key={run.run_id}
                        className="flex items-center justify-between gap-3 px-3 py-2 text-xs cursor-pointer hover:bg-white/3"
                      >
                        <span className="flex items-center gap-2.5 min-w-0">
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggleRunId(run.run_id)}
                            className="accent-lime"
                          />
                          <span className="truncate font-medium">
                            {formatDate(run.valuation_date)} · {run.portfolio_name}
                          </span>
                          <span className="text-faint tnum">{run.run_id.slice(0, 8)}</span>
                        </span>
                        <span className="tnum text-muted shrink-0">{formatMoney(run.npv)}</span>
                      </label>
                    )
                  })}
                </div>
              ) : (
                <div className="rounded-xl border border-border bg-card2 px-3.5 py-3 text-xs text-muted">
                  Завершённые оценки Risq пока отсутствуют. Выполните расчёт портфеля на две даты или загрузите CSV слева.
                </div>
              )}
            </div>

            <div className="pt-1">
              <Button
                type="submit"
                variant="secondary"
                disabled={selectedRunIds.length < 2 || fromRunsMutation.isPending}
              >
                <Layers size={15} />
                {fromRunsMutation.isPending ? 'Сборка датасета...' : 'Собрать из выбранных расчётов'}
              </Button>
            </div>
          </form>
        </Card>
      </div>

      {profile ? (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
            <KPI
              label="Строк в датасете"
              value={formatCount(profile.overview.row_count)}
              sub={`Дубликатов строк: ${formatCount(profile.overview.duplicate_row_count)}`}
              icon={Table2}
            />
            <KPI
              label="Признаков для анализа"
              value={formatCount(profile.overview.feature_count)}
              sub={`Всего колонок: ${formatCount(profile.overview.column_count)}`}
              icon={Database}
            />
            <KPI
              label="Периодов"
              value={formatCount(profile.overview.period_count)}
              sub={profile.overview.periods.join(', ')}
              icon={Layers}
            />
            <KPI
              label="Пропусков в ячейках"
              value={formatSharePercent(profile.overview.missing_cells_share, 2)}
              sub={`Предупреждений качества: ${profile.quality_warnings.length}`}
              icon={FileSpreadsheet}
            />
          </div>

          {profile.quality_warnings.length > 0 && (
            <Card className="border-amber/30">
              <CardHeader
                title="Диагностика качества данных"
                side={<Badge tone="amber">{profile.quality_warnings.length} предупреждений</Badge>}
              />
              <div className="flex flex-col gap-2">
                {profile.quality_warnings.map((warn, idx) => (
                  <div
                    key={`${warn.code}-${warn.column ?? 'all'}-${idx}`}
                    className="flex flex-wrap items-center gap-2.5 rounded-xl border border-border bg-card2 px-3.5 py-2.5 text-xs"
                  >
                    <AlertTriangle size={14} className={warn.severity === 'error' ? 'text-red' : 'text-amber'} />
                    <Badge tone={warningTone(warn.severity)}>{warn.code}</Badge>
                    {warn.column && <Badge tone="outline">{warn.column}</Badge>}
                    <span className="text-foreground">{warn.message}</span>
                  </div>
                ))}
              </div>
            </Card>
          )}

          <Card>
            <CardHeader
              title="Динамика по периодам"
              side={`Целевая колонка: ${detail?.target_column}`}
            />
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left">
                <thead>
                  <tr>
                    {['Период', 'Строк', 'Сумма цели', 'Среднее', 'Медиана', 'Стд. откл.'].map(head => (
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
                  {profile.temporal_structure.periods.map(row => (
                    <tr key={row.period} className="hover:bg-white/3 transition-colors">
                      <td className="border-b border-border px-3 py-2.5 text-xs font-semibold">{row.period}</td>
                      <td className="border-b border-border px-3 py-2.5 text-xs tnum">{formatCount(row.row_count)}</td>
                      <td className="border-b border-border px-3 py-2.5 text-xs tnum">{formatMetricNumber(row.target_sum)}</td>
                      <td className="border-b border-border px-3 py-2.5 text-xs tnum">{formatMetricNumber(row.target_mean)}</td>
                      <td className="border-b border-border px-3 py-2.5 text-xs tnum">{formatMetricNumber(row.target_median)}</td>
                      <td className="border-b border-border px-3 py-2.5 text-xs tnum">{formatMetricNumber(row.target_std)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {profile.temporal_structure.entity_turnover.length > 0 && (
              <div className="mt-4 pt-4 border-t border-border">
                <SectionHeader title="Ротация сущностей между периодами" />
                <div className="flex flex-wrap gap-3">
                  {profile.temporal_structure.entity_turnover.map(item => (
                    <div
                      key={`${item.from_period}-${item.to_period}`}
                      className="rounded-xl border border-border bg-card2 px-3.5 py-2.5 text-xs"
                    >
                      <div className="font-semibold mb-1">
                        {item.from_period} {'->'} {item.to_period}
                      </div>
                      <div className="flex gap-3 text-muted tnum">
                        <span>Общих: <b className="text-foreground">{item.common_count}</b></span>
                        <span>Новых: <b className="text-green">+{item.new_count}</b></span>
                        <span>Выбыло: <b className="text-red">-{item.exited_count}</b></span>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </Card>

          <Card>
            <CardHeader title="Профиль колонок" side={`${profile.columns.length} колонок`} />
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left">
                <thead>
                  <tr>
                    {['Колонка', 'Роль', 'Тип', 'Пропуски', 'Уникальных', 'Среднее / Топ-значение', 'Выбросы (IQR)'].map(head => (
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
                  {profile.columns.map(col => {
                    const topVal = col.top_values?.[0]
                    return (
                      <tr key={col.name} className="hover:bg-white/3 transition-colors">
                        <td className="border-b border-border px-3 py-2.5 text-xs font-semibold">
                          <div>{col.name}</div>
                          {detail?.column_metadata?.[col.name]?.label && (
                            <div className="text-[11px] font-normal text-muted">
                              {detail.column_metadata[col.name].label}
                            </div>
                          )}
                        </td>
                        <td className="border-b border-border px-3 py-2.5 text-xs">
                          <Badge tone={col.role === 'target' ? 'lime' : 'outline'}>{roleLabel(col.role)}</Badge>
                        </td>
                        <td className="border-b border-border px-3 py-2.5 text-xs">
                          <Badge tone={col.inferred_type === 'constant' || col.inferred_type === 'id_like' ? 'amber' : 'slate'}>
                            {inferredTypeLabel(col.inferred_type)}
                          </Badge>
                        </td>
                        <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                          {col.missing_count} ({formatSharePercent(col.missing_share, 1)})
                        </td>
                        <td className="border-b border-border px-3 py-2.5 text-xs tnum">{formatCount(col.n_unique)}</td>
                        <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                          {col.inferred_type === 'numeric'
                            ? `ср. ${formatMetricNumber(col.mean, 3)} / мед. ${formatMetricNumber(col.median, 3)}`
                            : topVal
                              ? `${topVal.value} (${formatSharePercent(topVal.share, 1)})`
                              : '-'}
                        </td>
                        <td className="border-b border-border px-3 py-2.5 text-xs tnum">
                          {col.inferred_type === 'numeric'
                            ? `${col.iqr_outlier_count ?? 0} (${formatSharePercent(col.iqr_outlier_share ?? 0, 1)})`
                            : '-'}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </Card>

          <div className="grid grid-cols-1 xl:grid-cols-2 gap-5">
            <Card>
              <CardHeader title="Корреляции с целью и между признаками" />
              <SectionHeader title="Топ связей с целевой переменной" side="Pearson / Spearman" />
              {profile.relationships.target_correlations.length > 0 ? (
                <div className="overflow-x-auto mb-4">
                  <table className="w-full border-collapse text-left">
                    <thead>
                      <tr>
                        {['Признак', 'Pearson r', 'Spearman rho'].map(head => (
                          <th key={head} className="text-[10.5px] font-bold uppercase tracking-[0.08em] text-faint border-b border-border px-3 py-2">
                            {head}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {profile.relationships.target_correlations.slice(0, 8).map(item => (
                        <tr key={item.feature} className="hover:bg-white/3">
                          <td className="border-b border-border px-3 py-2 text-xs font-medium">{item.feature}</td>
                          <td className="border-b border-border px-3 py-2 text-xs tnum">{formatMetricNumber(item.pearson, 3)}</td>
                          <td className="border-b border-border px-3 py-2 text-xs tnum">{formatMetricNumber(item.spearman, 3)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="text-xs text-muted mb-4">Числовые корреляции с целью не обнаружены.</p>
              )}

              <SectionHeader title="Сильные парные корреляции признаков (|r| >= 0.7)" />
              {profile.relationships.numeric_correlations.length > 0 ? (
                <div className="flex flex-col gap-1.5">
                  {profile.relationships.numeric_correlations.slice(0, 8).map(pair => (
                    <div
                      key={`${pair.feature_a}-${pair.feature_b}`}
                      className="flex items-center justify-between rounded-lg bg-card2 border border-border px-3 py-2 text-xs"
                    >
                      <span className="font-medium">{pair.feature_a} x {pair.feature_b}</span>
                      <span className="tnum text-muted">
                        r={formatMetricNumber(pair.pearson, 3)}, rho={formatMetricNumber(pair.spearman, 3)}
                      </span>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-xs text-muted m-0">Сильных парных линейных корреляций между числовыми признаками нет.</p>
              )}
            </Card>

            <Card>
              <CardHeader title="Мультиколлинеарность (VIF)" side="Порог предупреждения > 10" />
              {vifEntries.length > 0 ? (
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse text-left">
                    <thead>
                      <tr>
                        {['Признак', 'VIF', 'Статус'].map(head => (
                          <th key={head} className="text-[10.5px] font-bold uppercase tracking-[0.08em] text-faint border-b border-border px-3 py-2">
                            {head}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {vifEntries.slice(0, 12).map(([feature, vif]) => {
                        const isCapped = profile.relationships.vif_capped_features.includes(feature)
                        const isHigh = vif > 10
                        return (
                          <tr key={feature} className="hover:bg-white/3">
                            <td className="border-b border-border px-3 py-2 text-xs font-medium">{feature}</td>
                            <td className="border-b border-border px-3 py-2 text-xs tnum">{formatMetricNumber(vif, 2)}</td>
                            <td className="border-b border-border px-3 py-2 text-xs">
                              {isCapped ? (
                                <Badge tone="red">Точная коллинеарность</Badge>
                              ) : isHigh ? (
                                <Badge tone="amber">Высокий VIF</Badge>
                              ) : (
                                <Badge tone="green">Норма</Badge>
                              )}
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
              ) : (
                <EmptyState compact title="Нет данных VIF" text="Для расчёта VIF нужны числовые признаки." />
              )}
            </Card>
          </div>
        </>
      ) : activeDatasetId && datasetDetail.isLoading ? (
        <LoadingState />
      ) : (
        <Card>
          <EmptyState
            icon={Database}
            title="Датасет не выбран"
            text="Загрузите произвольный CSV-файл или соберите датасет из сохранённых расчётов Risq, чтобы увидеть профиль данных."
          />
        </Card>
      )}
    </div>
  )
}
