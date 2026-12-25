import { useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  History,
  Send,
  ShieldAlert,
  Sparkles,
} from 'lucide-react'
import {
  explainFactorRun,
  formatFactCheckMeta,
  formatReliabilityMeta,
  listFactorExplanations,
  listFactorRuns,
  type LLMExplanationResponse,
} from '../../lib/factorAnalysis'
import { Badge, Button, Card, CardHeader, EmptyState, ErrorState, Field, Input, LoadingState, SectionHeader, Select } from '../../components/ui'
import { cn } from '../../lib/utils'

export interface FactorLlmPanelProps {
  selectedRunId: string
  onSelectRun: (runId: string) => void
}

const PROVIDER_OPTIONS = [
  {value: 'auto', label: 'Автовыбор (auto)'},
  {value: 'offline', label: 'Детерминированный офлайн (offline)'},
  {value: 'openai_compatible', label: 'OpenAI-совместимый API (openai_compatible)'},
  {value: 'deepseek', label: 'DeepSeek (deepseek)'},
  {value: 'yandex', label: 'YandexGPT (yandex)'},
  {value: 'ollama', label: 'Ollama локально (ollama)'},
] as const

function formatTimestamp(iso: string): string {
  const dt = new Date(iso)
  if (Number.isNaN(dt.getTime())) return iso
  return new Intl.DateTimeFormat('ru-RU', {
    dateStyle: 'short',
    timeStyle: 'short',
  }).format(dt)
}

export function FactorLlmPanel({selectedRunId, onSelectRun}: FactorLlmPanelProps) {
  const queryClient = useQueryClient()
  const runs = useQuery({
    queryKey: ['factor-runs', 'all'],
    queryFn: () => listFactorRuns(),
  })

  const succeededRuns = (runs.data ?? []).filter(item => item.status === 'succeeded')
  const activeRunId =
    (selectedRunId && succeededRuns.some(item => item.id === selectedRunId) ? selectedRunId : '') ||
    succeededRuns[0]?.id ||
    ''

  const explanations = useQuery({
    queryKey: ['factor-explanations', activeRunId],
    queryFn: () => listFactorExplanations(activeRunId),
    enabled: !!activeRunId,
  })

  const [question, setQuestion] = useState('')
  const [provider, setProvider] = useState<string>('auto')
  const [fallbackOnFactError, setFallbackOnFactError] = useState(true)
  const [selectedExplanationId, setSelectedExplanationId] = useState('')
  const [showFactDetails, setShowFactDetails] = useState(true)

  const explainMutation = useMutation({
    mutationFn: (payload: {question: string | null}) =>
      explainFactorRun(activeRunId, {
        question: payload.question,
        provider: provider === 'auto' ? null : provider,
        fallback_on_fact_error: fallbackOnFactError,
      }),
    onSuccess: (created: LLMExplanationResponse) => {
      queryClient.invalidateQueries({queryKey: ['factor-explanations', created.factor_run_id]})
      setSelectedExplanationId(created.id)
      if (created.question) {
        setQuestion('')
      }
    },
  })

  const historyItems = explanations.data ?? []
  const activeExplanation =
    historyItems.find(item => item.id === selectedExplanationId) ??
    (explainMutation.data?.factor_run_id === activeRunId ? explainMutation.data : undefined) ??
    historyItems[0] ??
    null

  function handleAskSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!activeRunId || !question.trim() || explainMutation.isPending) return
    explainMutation.mutate({question: question.trim()})
  }

  const activeError =
    runs.error?.message || explanations.error?.message || explainMutation.error?.message

  const factCheck = activeExplanation?.fact_check
  const factMeta = activeExplanation ? formatFactCheckMeta(activeExplanation.fact_check_status) : null
  const hasFactProblems =
    !!factCheck &&
    (factCheck.issues.length > 0 ||
      factCheck.unverified_claims.length > 0 ||
      factCheck.sign_mismatches.length > 0)

  return (
    <div className="flex flex-col gap-5">
      {activeError && <ErrorState message={activeError} />}

      <Card>
        <CardHeader
          title="LLM-интерпретация, Q&A и автоматический факт-чек"
          side={
            <Button
              type="button"
              variant="primary"
              size="sm"
              disabled={!activeRunId || explainMutation.isPending}
              onClick={() => explainMutation.mutate({question: null})}
            >
              <Sparkles size={14} />
              {explainMutation.isPending ? 'Генерация и проверка...' : 'Сформировать общее объяснение'}
            </Button>
          }
        />

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 items-end mb-4">
          <Field label="Запуск факторного анализа" className="lg:col-span-2">
            <Select
              aria-label="Запуск факторного анализа для LLM"
              value={activeRunId}
              onChange={event => {
                onSelectRun(event.target.value)
                setSelectedExplanationId('')
                explainMutation.reset()
              }}
            >
              <option value="">Нет завершённых запусков факторного анализа</option>
              {succeededRuns.map(run => (
                <option key={run.id} value={run.id}>
                  {run.base_period} {'->'} {run.compare_period} ({run.aggregation}) · {run.target_column} ·{' '}
                  {formatReliabilityMeta(run.reliability_status).label} · {run.id.slice(0, 8)}
                </option>
              ))}
            </Select>
          </Field>

          <Field label="LLM-провайдер">
            <Select
              aria-label="LLM-провайдер"
              value={provider}
              onChange={event => setProvider(event.target.value)}
            >
              {PROVIDER_OPTIONS.map(opt => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </Select>
          </Field>
        </div>

        <form onSubmit={handleAskSubmit} className="flex flex-col gap-3">
          <div className="flex flex-col sm:flex-row gap-3 items-stretch sm:items-end">
            <Field label="Уточняющий вопрос (Q&A по результатам запуска)" className="flex-1">
              <Input
                aria-label="Вопрос к результатам факторного анализа"
                placeholder="Например: Почему изменилась метрика и какие нелинейные пороги сработали?"
                value={question}
                onChange={event => setQuestion(event.target.value)}
              />
            </Field>
            <Button
              type="submit"
              variant="secondary"
              className="h-10 shrink-0"
              disabled={!activeRunId || !question.trim() || explainMutation.isPending}
            >
              <Send size={14} />
              Задать вопрос
            </Button>
          </div>

          <label className="inline-flex items-center gap-2 text-xs text-muted cursor-pointer select-none">
            <input
              type="checkbox"
              checked={fallbackOnFactError}
              onChange={event => setFallbackOnFactError(event.target.checked)}
              className="accent-lime"
            />
            <span>Переключаться на детерминированное офлайн-объяснение при неустранённой ошибке факт-чекера</span>
          </label>
        </form>
      </Card>

      {activeExplanation && factCheck && factMeta ? (
        <div className="grid grid-cols-1 xl:grid-cols-[1.35fr_0.65fr] gap-5">
          <Card>
            <CardHeader
              title={
                activeExplanation.question
                  ? `Ответ на вопрос: «${activeExplanation.question}»`
                  : 'Общее бизнес-объяснение результатов'
              }
              side={
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={factMeta.tone}>
                    {activeExplanation.fact_check_status === 'passed' ? (
                      <CheckCircle2 size={12} />
                    ) : (
                      <ShieldAlert size={12} />
                    )}
                    {factMeta.label} ({factCheck.verified_count} / {factCheck.checked_numbers_count})
                  </Badge>
                </div>
              }
            />

            <div className="flex flex-wrap items-center gap-2 mb-4 text-xs">
              <Badge tone="outline">Провайдер: {activeExplanation.provider}</Badge>
              <Badge tone="slate">Модель: {activeExplanation.model}</Badge>
              <Badge tone="slate">{formatTimestamp(activeExplanation.created_at)}</Badge>
              {activeExplanation.retry_count > 0 && (
                <Badge tone="amber">Повторов факт-чека: {activeExplanation.retry_count}</Badge>
              )}
              {activeExplanation.fallback_used && (
                <Badge tone="amber">Применён офлайн-fallback</Badge>
              )}
            </div>

            <div className="rounded-xl bg-card2 border border-border p-4 text-[13px] leading-relaxed whitespace-pre-wrap text-foreground">
              {activeExplanation.response_text}
            </div>

            {/* Детали факт-чека */}
            <div className="mt-4 rounded-xl border border-border bg-card2 p-3.5">
              <div className="flex items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <b className="text-foreground">Отчёт факт-чекера</b>
                  <Badge tone={factMeta.tone}>
                    Подтверждено чисел: {factCheck.verified_count} из {factCheck.checked_numbers_count}
                  </Badge>
                  {!factCheck.reliability_warning_present && (
                    <Badge tone="red">Нет предупреждения о надёжности</Badge>
                  )}
                </div>
                {hasFactProblems && (
                  <button
                    type="button"
                    onClick={() => setShowFactDetails(prev => !prev)}
                    className="inline-flex items-center gap-1 text-xs font-semibold text-lime bg-transparent border-0 cursor-pointer p-0"
                  >
                    {showFactDetails ? 'Скрыть детали' : 'Показать детали'}
                    {showFactDetails ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                  </button>
                )}
              </div>

              <p className="text-xs text-muted mt-1.5 mb-0">{factMeta.description}</p>

              {hasFactProblems && showFactDetails && (
                <div className="mt-3 pt-3 border-t border-border flex flex-col gap-2.5 text-xs">
                  {factCheck.issues.length > 0 && (
                    <div>
                      <div className="font-semibold text-red mb-1">Замечания ({factCheck.issues.length})</div>
                      <ul className="m-0 pl-4 space-y-1 text-muted">
                        {factCheck.issues.map((issue, idx) => (
                          <li key={idx}>{issue}</li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {factCheck.sign_mismatches.length > 0 && (
                    <div>
                      <div className="font-semibold text-red mb-1">
                        Ошибки знака ({factCheck.sign_mismatches.length})
                      </div>
                      <div className="flex flex-col gap-1">
                        {factCheck.sign_mismatches.map((item, idx) => (
                          <div
                            key={idx}
                            className="rounded-lg bg-card border border-red/25 px-2.5 py-1.5"
                          >
                            <b className="text-red">{item.text_token}</b> ({item.metric_or_feature}): {item.reason}
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {factCheck.unverified_claims.length > 0 && (
                    <div>
                      <div className="font-semibold text-amber mb-1">
                        Неподтверждённые числа ({factCheck.unverified_claims.length})
                      </div>
                      <div className="flex flex-col gap-1">
                        {factCheck.unverified_claims.map((item, idx) => (
                          <div
                            key={idx}
                            className="rounded-lg bg-card border border-amber/25 px-2.5 py-1.5"
                          >
                            <b className="text-amber">{item.text_token}</b>: {item.reason}
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>

            {activeExplanation.source_refs.length > 0 && (
              <div className="mt-4">
                <SectionHeader
                  title="Трассировка источников (source_refs)"
                  side={`${activeExplanation.source_refs.length} ссылок`}
                />
                <div className="flex flex-wrap gap-1.5">
                  {activeExplanation.source_refs.map(ref => (
                    <Badge key={ref} tone="outline" className="font-mono text-[10.5px]">
                      {ref}
                    </Badge>
                  ))}
                </div>
              </div>
            )}
          </Card>

          <Card>
            <CardHeader
              title="История объяснений и Q&A"
              side={<Badge tone="slate">{historyItems.length}</Badge>}
            />
            {historyItems.length > 0 ? (
              <div className="flex flex-col gap-2">
                {historyItems.map(item => {
                  const selected = item.id === activeExplanation.id
                  const itemMeta = formatFactCheckMeta(item.fact_check_status)
                  return (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => setSelectedExplanationId(item.id)}
                      className={cn(
                        'w-full text-left rounded-xl border p-3 transition-colors cursor-pointer bg-card2',
                        selected ? 'border-lime bg-lime/5' : 'border-border hover:border-border-strong',
                      )}
                    >
                      <div className="flex items-center justify-between gap-2 mb-1">
                        <Badge tone={itemMeta.tone} className="text-[10px]">
                          {itemMeta.label}
                        </Badge>
                        <span className="text-[10.5px] text-faint tnum">
                          {formatTimestamp(item.created_at)}
                        </span>
                      </div>
                      <div className="text-xs font-semibold text-foreground line-clamp-2">
                        {item.question ? `Q: ${item.question}` : 'Общее объяснение запуска'}
                      </div>
                      <div className="text-[11px] text-muted mt-1">
                        {item.provider} / {item.model}
                      </div>
                    </button>
                  )
                })}
              </div>
            ) : (
              <EmptyState
                compact
                icon={History}
                title="История пуста"
                text="Сформируйте общее объяснение или задайте уточняющий вопрос."
              />
            )}
          </Card>
        </div>
      ) : activeRunId && explanations.isLoading ? (
        <LoadingState />
      ) : (
        <Card>
          <EmptyState
            icon={Bot}
            title={activeRunId ? 'Объяснение ещё не сформировано' : 'Нет запуска для интерпретации'}
            text={
              activeRunId
                ? 'Нажмите «Сформировать общее объяснение» или введите вопрос в поле выше. Все числа в ответе будут проверены факт-чекером.'
                : 'Сначала выполните запуск факторного анализа на соседней вкладке.'
            }
          />
        </Card>
      )}
    </div>
  )
}
