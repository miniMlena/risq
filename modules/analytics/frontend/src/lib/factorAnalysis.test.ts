import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  buildFactorLocalWaterfallOption,
  buildInteractionBarOption,
  buildNonlinearCurveOption,
  escapeHtml,
  formatFactCheckMeta,
  formatPatternLabel,
  formatReliabilityMeta,
  resolveAnalysisTab,
  runEconomicCapital,
  uploadFactorDatasetCsv,
  type FactorAnalysisResult,
  type FactorInteractionItem,
  type FactorNonlinearPattern,
} from './factorAnalysis'

function makeFactorResult(overrides?: Partial<FactorAnalysisResult>): FactorAnalysisResult {
  return {
    meta: {
      method: 'lightgbm_treeshap',
      period_column: 'period_date',
      target_column: 'npv',
      entity_id_column: 'deal_id',
      base_period: '2026-01-01',
      compare_period: '2026-06-01',
      aggregation: 'sum',
      n_total: 200,
      n_base: 100,
      n_compare: 100,
      n_train: 160,
      n_test: 40,
      periods: ['2026-01-01', '2026-06-01'],
      usable_features: ['rate', 'term'],
      numeric_features: ['rate', 'term'],
      boolean_features: [],
      categorical_features: [],
      dropped_features: [],
      column_metadata: {},
    },
    summary: {
      base_value: 50,
      compare_value: -30,
      actual_delta: -80,
      explained_delta: -75,
      volume_base_effect: 0,
      unexplained_residual: -5,
      explained_share: 0.9375,
      residual_share: 0.0625,
    },
    metrics: {
      nonlinear: {
        train: {r2: 0.95, mae: 1.2, rmse: 1.8},
        test: {r2: 0.91, mae: 1.5, rmse: 2.1},
      },
      baseline: {
        train: {r2: 0.65, mae: 4.0, rmse: 5.5},
        test: {r2: 0.6, mae: 4.5, rmse: 6.1},
      },
    },
    global_importance: [],
    local_attribution: [
      {
        feature: 'rate',
        label: 'Ставка',
        feature_type: 'numeric',
        contribution: -90,
        contribution_share: 1.125,
        abs_contribution_share: 0.857,
        base_mean_shap: 0.4,
        compare_mean_shap: -0.5,
        base_mean_value: 0.12,
        compare_mean_value: 0.18,
        ci_low: -98,
        ci_high: -82,
        sign_stability: 1.0,
      },
      {
        feature: 'term',
        label: 'Срок',
        feature_type: 'numeric',
        contribution: 15,
        contribution_share: -0.1875,
        abs_contribution_share: 0.143,
        base_mean_shap: 0.1,
        compare_mean_shap: 0.25,
        base_mean_value: 2.0,
        compare_mean_value: 2.5,
        ci_low: 10,
        ci_high: 20,
        sign_stability: 0.95,
      },
    ],
    entity_bridge: null,
    nonlinear_patterns: [],
    interactions: [],
    stability: {
      n_bootstrap: 15,
      rank_stability: 0.92,
      param_rank_stability: 0.89,
      cross_period_r2: null,
    },
    reliability: {
      status: 'reliable',
      confidence_score: 0.91,
      reasons: [],
      limitations: [],
    },
    baseline_comparison: null,
    artifacts: {},
    ...overrides,
  }
}

describe('buildFactorLocalWaterfallOption', () => {
  it('delegates to buildWaterfallChartOption with legend hidden, samesign stackStrategy, and zero-crossing support', () => {
    const result = makeFactorResult()
    const option = buildFactorLocalWaterfallOption(result)

    expect(option.legend).toEqual({show: false})
    const xAxis = option.xAxis as {data?: string[]}
    expect(xAxis.data).toEqual([
      '2026-01-01',
      'Ставка',
      'Срок',
      'Необъяснённый остаток',
      '2026-06-01',
    ])

    const series = option.series as Array<{
      name?: string
      stack?: string
      stackStrategy?: string
      silent?: boolean
      data?: Array<number | {value: number} | null>
    }>
    expect(series).toHaveLength(4)
    for (const item of series) {
      expect(item.stack).toBe('wf')
      expect(item.stackStrategy).toBe('samesign')
    }
    const basePos = series.find(item => item.name === 'base_pos')
    const baseNeg = series.find(item => item.name === 'base_neg')
    const posBar = series.find(item => item.name === 'ΔNPV+')
    const negBar = series.find(item => item.name === 'ΔNPV-')
    expect(basePos?.silent).toBe(true)
    expect(baseNeg?.silent).toBe(true)

    // Шаг 'Ставка' пересекает ноль: +50 -> -40, поэтому одновременно заполнены posBar (+50) и negBar (-40).
    expect((posBar?.data?.[1] as {value: number} | null)?.value).toBe(50)
    expect((negBar?.data?.[1] as {value: number} | null)?.value).toBe(-40)
  })

  it('aggregates factors beyond top 10 into Прочие факторы and includes Эффект объёма when non-zero', () => {
    const manyFactors = Array.from({length: 12}, (_, idx) => ({
      feature: `f_${idx + 1}`,
      label: `Фактор ${idx + 1}`,
      feature_type: 'numeric',
      contribution: (12 - idx) * 10,
      contribution_share: 0.05,
      abs_contribution_share: 0.05,
      base_mean_shap: 0,
      compare_mean_shap: 0,
      base_mean_value: 1,
      compare_mean_value: 2,
      ci_low: 0,
      ci_high: 0,
      sign_stability: 1,
    }))
    const totalFactors = manyFactors.reduce((acc, item) => acc + item.contribution, 0)
    const result = makeFactorResult({
      local_attribution: manyFactors,
      summary: {
        base_value: 1000,
        compare_value: 1000 + totalFactors + 25 + 5,
        actual_delta: totalFactors + 30,
        explained_delta: totalFactors + 25,
        volume_base_effect: 25,
        unexplained_residual: 5,
        explained_share: 0.99,
        residual_share: 0.01,
      },
    })

    const option = buildFactorLocalWaterfallOption(result)
    const xAxis = option.xAxis as {data?: string[]}
    expect(xAxis.data).toEqual([
      '2026-01-01',
      'Фактор 1',
      'Фактор 2',
      'Фактор 3',
      'Фактор 4',
      'Фактор 5',
      'Фактор 6',
      'Фактор 7',
      'Фактор 8',
      'Фактор 9',
      'Фактор 10',
      'Прочие факторы',
      'Эффект объёма',
      'Необъяснённый остаток',
      '2026-06-01',
    ])
  })
})

describe('buildNonlinearCurveOption', () => {
  const basePattern: FactorNonlinearPattern = {
    feature: 'interest_rate',
    label: 'Договорная ставка',
    mean_abs_shap: 120.5,
    shap_share: 0.42,
    pattern_type: 'threshold',
    nonlinearity_score: 0.68,
    linear_r2: 0.32,
    best_fit_r2: 0.94,
    threshold_or_turning_point: 0.15,
    left_slope: 10,
    right_slope: 250,
    curve_points: [
      {x: 0.1, pdp_y: 100, mean_shap: -20},
      {x: 0.15, pdp_y: 110, mean_shap: 0},
      {x: 0.2, pdp_y: 260, mean_shap: 85},
    ],
    summary: 'Пороговый эффект около 0.15.',
  }

  it('plots PDP and mean_shap series and includes vertical markLine when threshold_or_turning_point is non-null', () => {
    const option = buildNonlinearCurveOption(basePattern)
    const series = option.series as Array<{
      name?: string
      type?: string
      data?: [number, number][]
      markLine?: {data?: Array<{xAxis?: number}>}
    }>
    expect(series).toHaveLength(2)
    expect(series[0].name).toBe('PDP (прогноз)')
    expect(series[0].data).toEqual([[0.1, 100], [0.15, 110], [0.2, 260]])
    expect(series[0].markLine?.data?.[0]?.xAxis).toBe(0.15)
    expect(series[1].name).toBe('Средний SHAP')
    expect(series[1].data).toEqual([[0.1, -20], [0.15, 0], [0.2, 85]])
  })

  it('omits markLine when threshold_or_turning_point is null', () => {
    const option = buildNonlinearCurveOption({...basePattern, pattern_type: 'linear', threshold_or_turning_point: null})
    const series = option.series as Array<{markLine?: unknown}>
    expect(series[0].markLine).toBeUndefined()
  })
})

describe('buildInteractionBarOption', () => {
  it('builds a horizontal bar chart with feature_a x feature_b labels and mean_abs_interaction values', () => {
    const items: FactorInteractionItem[] = [
      {
        feature_a: 'rate',
        feature_b: 'term',
        mean_abs_interaction: 45.2,
        interaction_share: 0.65,
        local_interaction_delta: -12.4,
        threshold_a: 0.14,
        effect_at_low_a: -5,
        effect_at_high_a: -40,
        category_effects: null,
        summary: 'Взаимодействие rate и term.',
      },
      {
        feature_a: 'segment',
        feature_b: 'principal',
        mean_abs_interaction: 24.1,
        interaction_share: 0.35,
        local_interaction_delta: 8.1,
        threshold_a: null,
        effect_at_low_a: 2,
        effect_at_high_a: 18,
        category_effects: [{category: 'CORP', effect: 18, count: 40}],
        summary: 'Взаимодействие segment и principal.',
      },
    ]

    const option = buildInteractionBarOption(items)
    const yAxis = option.yAxis as {type?: string; data?: string[]}
    const xAxis = option.xAxis as {type?: string}
    const series = option.series as Array<{type?: string; data?: number[]}>

    expect(yAxis.type).toBe('category')
    expect(xAxis.type).toBe('value')
    expect(yAxis.data).toEqual(['rate x term', 'segment x principal'])
    expect(series[0].type).toBe('bar')
    expect(series[0].data).toEqual([45.2, 24.1])
  })
})

describe('status and label formatters', () => {
  it('formats reliability status metadata in Russian with expected tones', () => {
    expect(formatReliabilityMeta('reliable')).toMatchObject({tone: 'green', label: 'Надёжный результат'})
    expect(formatReliabilityMeta('caution')).toMatchObject({tone: 'amber', label: 'Требует осторожности'})
    expect(formatReliabilityMeta('unstable')).toMatchObject({tone: 'red', label: 'Неустойчивая модель'})
    expect(formatReliabilityMeta('insufficient_data')).toMatchObject({tone: 'red', label: 'Недостаточно данных'})
  })

  it('formats nonlinear pattern types in Russian with badge tones', () => {
    expect(formatPatternLabel('linear')).toMatchObject({label: 'Линейная', tone: 'slate'})
    expect(formatPatternLabel('threshold')).toMatchObject({label: 'Пороговый эффект', tone: 'amber'})
    expect(formatPatternLabel('saturation')).toMatchObject({label: 'Насыщение', tone: 'lime'})
    expect(formatPatternLabel('u_shape')).toMatchObject({label: 'U-образная', tone: 'red'})
    expect(formatPatternLabel('inverted_u')).toMatchObject({label: 'Перевёрнутая U', tone: 'red'})
    expect(formatPatternLabel('regime_shift')).toMatchObject({label: 'Смена режима', tone: 'amber'})
    expect(formatPatternLabel('nonlinear_complex')).toMatchObject({label: 'Сложная нелинейность', tone: 'lime'})
  })

  it('formats fact-check statuses in Russian with badge tones', () => {
    expect(formatFactCheckMeta('passed')).toMatchObject({tone: 'green', label: 'Факт-чек пройден'})
    expect(formatFactCheckMeta('failed')).toMatchObject({tone: 'red', label: 'Найдены расхождения'})
  })

  it('resolves analysis tabs safely with scenarios as default', () => {
    expect(resolveAnalysisTab(null)).toBe('scenarios')
    expect(resolveAnalysisTab('unknown')).toBe('scenarios')
    expect(resolveAnalysisTab('scenarios')).toBe('scenarios')
    expect(resolveAnalysisTab('profiler')).toBe('profiler')
    expect(resolveAnalysisTab('factor')).toBe('factor')
    expect(resolveAnalysisTab('llm')).toBe('llm')
  })
})

describe('API wrappers', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('sends JSON body for runEconomicCapital', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({run_id: 'ec-1', economic_capital: '1500.00'}), {
        status: 200,
        headers: {'Content-Type': 'application/json'},
      }),
    )

    const res = await runEconomicCapital({base_run_id: 'run-1', snapshot_id: 'snap-1', boundary_policy: 'flat'})
    expect(res.run_id).toBe('ec-1')
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/analysis/economic-capital')
    expect(init?.method).toBe('POST')
    expect(init?.body).toBe(JSON.stringify({base_run_id: 'run-1', snapshot_id: 'snap-1', boundary_policy: 'flat'}))
  })

  it('sends multipart FormData for uploadFactorDatasetCsv', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({id: 'ds-1', name: 'Тест'}), {
        status: 201,
        headers: {'Content-Type': 'application/json'},
      }),
    )

    const file = new File(['period,target,x\n2025,1,2'], 'sample.csv', {type: 'text/csv'})
    const res = await uploadFactorDatasetCsv({
      file,
      name: 'Тест',
      period_column: 'period',
      target_column: 'target',
      entity_id_column: 'deal_id',
    })

    expect(res.id).toBe('ds-1')
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/factor-datasets/upload')
    expect(init?.method).toBe('POST')
    expect(init?.body).toBeInstanceOf(FormData)
    const body = init?.body as FormData
    expect(body.get('name')).toBe('Тест')
    expect(body.get('period_column')).toBe('period')
    expect(body.get('target_column')).toBe('target')
    expect(body.get('entity_id_column')).toBe('deal_id')
    expect(body.get('file')).toBeInstanceOf(File)
  })

  it('escapes HTML in tooltip formatters to prevent stored XSS', () => {
    const xssPayload = '<img src=x onerror=alert(1)> & "VIP"'
    expect(escapeHtml(xssPayload)).toBe('&lt;img src=x onerror=alert(1)&gt; &amp; &quot;VIP&quot;')

    const result = makeFactorResult({
      meta: {
        ...makeFactorResult().meta,
        base_period: '<script>base</script>',
        compare_period: '<b>end</b>',
      },
      local_attribution: [
        {
          ...makeFactorResult().local_attribution[0],
          feature: 'f1',
          label: xssPayload,
          contribution: 10,
        },
      ],
    })
    const wfOption = buildFactorLocalWaterfallOption(result)
    const wfFormatter = (wfOption.tooltip as {formatter: (p: unknown) => string}).formatter
    expect(wfFormatter({dataIndex: 0})).not.toContain('<script>')
    expect(wfFormatter({dataIndex: 0})).toContain('&lt;script&gt;base&lt;/script&gt;')
    expect(wfFormatter([{dataIndex: 1}])).not.toContain('<img')
    expect(wfFormatter([{dataIndex: 1}])).toContain('&lt;img src=x onerror=alert(1)&gt;')

    const pattern: FactorNonlinearPattern = {
      feature: 'rate',
      label: xssPayload,
      mean_abs_shap: 4.2,
      shap_share: 0.5,
      pattern_type: 'threshold',
      nonlinearity_score: 0.4,
      linear_r2: 0.6,
      best_fit_r2: 0.95,
      threshold_or_turning_point: 5,
      left_slope: 0.1,
      right_slope: 2.0,
      curve_points: [{x: 5, pdp_y: 10, mean_shap: 2}],
      summary: 'test',
    }
    const curveOption = buildNonlinearCurveOption(pattern)
    const curveFormatter = (curveOption.tooltip as {formatter: (p: unknown) => string}).formatter
    const curveHtml = curveFormatter([{seriesName: '<b>PDP</b>', data: [5, 10]}])
    expect(curveHtml).not.toContain('<img')
    expect(curveHtml).toContain('&lt;img src=x onerror=alert(1)&gt;')
    expect(curveHtml).toContain('&lt;b&gt;PDP&lt;/b&gt;')

    const interaction: FactorInteractionItem = {
      feature_a: '<svg/onload=alert(1)>',
      feature_b: 'rate < 10%',
      mean_abs_interaction: 5.5,
      interaction_share: 0.4,
      local_interaction_delta: 2.1,
      threshold_a: 5,
      effect_at_low_a: 1,
      effect_at_high_a: 4,
      category_effects: [],
      summary: 'test',
    }
    const barOption = buildInteractionBarOption([interaction])
    const barFormatter = (barOption.tooltip as {formatter: (p: unknown) => string}).formatter
    const barHtml = barFormatter({dataIndex: 0})
    expect(barHtml).not.toContain('<svg')
    expect(barHtml).toContain('&lt;svg/onload=alert(1)&gt;')
    expect(barHtml).toContain('rate &lt; 10%')
  })

  it('handles empty local_attribution, curve_points, and interactions safely', () => {
    const emptyResult = makeFactorResult({
      local_attribution: [],
      summary: {
        base_value: 100,
        compare_value: 100,
        actual_delta: 0,
        explained_delta: 0,
        volume_base_effect: 0,
        unexplained_residual: 0,
        explained_share: 1,
        residual_share: 0,
      },
    })
    const wfOption = buildFactorLocalWaterfallOption(emptyResult)
    expect((wfOption.xAxis as {data: string[]}).data).toEqual([
      '2026-01-01',
      'Необъяснённый остаток',
      '2026-06-01',
    ])

    const emptyPattern: FactorNonlinearPattern = {
      feature: 'rate',
      label: 'Ставка',
      mean_abs_shap: 1.0,
      shap_share: 1.0,
      pattern_type: 'linear',
      nonlinearity_score: 0,
      linear_r2: 1,
      best_fit_r2: 1,
      threshold_or_turning_point: null,
      left_slope: 1,
      right_slope: 1,
      curve_points: [],
      summary: 'linear',
    }
    const curveOption = buildNonlinearCurveOption(emptyPattern)
    expect((curveOption.series as {data: unknown[]}[])[0].data).toEqual([])

    const barOption = buildInteractionBarOption([])
    expect((barOption.yAxis as {data: string[]}).data).toEqual([])
    const barFormatter = (barOption.tooltip as {formatter: (p: unknown) => string}).formatter
    expect(barFormatter([])).toBe('')
  })
})
