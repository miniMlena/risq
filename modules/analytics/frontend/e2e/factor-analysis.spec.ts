import { expect, test, type APIRequestContext, type Page } from '@playwright/test'

interface SavedValuationItem {
  run_id: string
  portfolio_id: string
  portfolio_name: string
  valuation_date: string
  snapshot_id: string
  npv: string
}

interface CurveItem {
  id: string
  trade_date?: string
  source?: string
  scenarios: string[]
}

interface RunStatusPayload {
  run_id: string
  type?: string
  status: string
  error_summary?: string | null
  result?: {
    portfolio_id?: string
    valuation_status?: string
    npv?: string | null
  }
}

interface PortfolioDetailPayload {
  id: string
  runs: RunStatusPayload[]
}

interface EconomicCapitalApiResponse {
  economic_capital: string
  worst_scenario: string
  min_delta_npv: string
  npv: string
  scenarios: Array<{
    scenario: string
    pv: string
    npv: string
    delta_npv: string
  }>
}

interface UploadedDatasetResponse {
  id: string
  name: string
  row_count: number
  periods: string[]
}

interface FactorRunApiResponse {
  id: string
  status: string
  result: {
    reliability: {
      status: 'reliable' | 'caution' | 'unstable' | 'insufficient_data'
      confidence_score: number
    }
    nonlinear_patterns: Array<{feature: string; pattern_type: string}>
    interactions: Array<{feature_a: string; feature_b: string; mean_abs_interaction: number}>
    baseline_comparison: {
      nonlinear: {test: {r2: number}}
      linear_ridge: {test: {r2: number}}
    } | null
  } | null
}

interface LlmExplainApiResponse {
  id: string
  factor_run_id: string
  question: string | null
  response_text: string
  fact_check_status: 'passed' | 'failed'
}

interface BrowserErrorCollector {
  pageErrors: string[]
  consoleErrors: string[]
}

const ANALYSIS_TAB_LABELS = [
  'Сценарии и ЭК',
  'Профилировщик',
  'Факторный анализ',
  'LLM-интерпретация',
] as const

const BASEL_SCENARIO_LABELS = [
  'Параллельный сдвиг вверх (+200 б.п.)',
  'Параллельный сдвиг вниз (-200 б.п.)',
  'Рост коротких ставок (+250 б.п.)',
  'Снижение коротких ставок (-250 б.п.)',
  'Увеличение наклона (Steepener)',
  'Выполаживание кривой (Flattener)',
] as const

/**
 * Подключить сбор необработанных ошибок страницы и console.error на время теста.
 */
function attachErrorCollectors(page: Page): BrowserErrorCollector {
  const collector: BrowserErrorCollector = {
    pageErrors: [],
    consoleErrors: [],
  }
  page.on('pageerror', error => {
    collector.pageErrors.push(error.message)
  })
  page.on('console', message => {
    if (message.type() === 'error') {
      collector.consoleErrors.push(message.text())
    }
  })
  return collector
}

/**
 * Проверить отсутствие необработанных ошибок JS и ошибок в консоли браузера.
 */
function expectNoBrowserErrors(collector: BrowserErrorCollector): void {
  expect(collector.pageErrors, 'Обнаружены необработанные pageerror').toEqual([])
  expect(collector.consoleErrors, 'Обнаружены сообщения console.error').toEqual([])
}

/**
 * Проверить отсутствие горизонтального переполнения страницы.
 */
async function expectNoHorizontalOverflow(page: Page): Promise<void> {
  const withinViewport = await page.evaluate(
    () => document.documentElement.scrollWidth <= document.documentElement.clientWidth,
  )
  expect(withinViewport, 'Обнаружено горизонтальное переполнение страницы').toBe(true)
}

/**
 * Проверить, что ECharts canvas внутри локатора отрисован с ненулевыми размерами.
 */
async function expectCanvasRendered(container: ReturnType<Page['locator']>): Promise<void> {
  const canvas = container.locator('canvas').first()
  await expect(canvas).toBeVisible()
  const box = await canvas.boundingBox()
  expect(box).not.toBeNull()
  expect(box!.width).toBeGreaterThan(0)
  expect(box!.height).toBeGreaterThan(0)
}

/**
 * Сгенерировать детерминированный многопериодный CSV (120 строк, 2 периода)
 * с выраженным пороговым эффектом по ставке и сильным взаимодействием rate x volume.
 */
function buildSyntheticFactorCsv(): Buffer {
  let state = 42
  const nextRand = (): number => {
    state = (Math.imul(1664525, state) + 1013904223) >>> 0
    return state / 4294967296
  }

  const lines: string[] = ['period_date,deal_id,rate,volume,tenor_years,segment,target']
  const periods = ['2026-01-01', '2026-02-01'] as const

  for (let periodIndex = 0; periodIndex < periods.length; periodIndex += 1) {
    const period = periods[periodIndex]
    for (let i = 0; i < 60; i += 1) {
      const entityNumber = periodIndex === 0 ? i + 1 : i < 55 ? i + 1 : i + 6
      const dealId = `DEAL-${String(entityNumber).padStart(3, '0')}`
      const rate = periodIndex === 0 ? 0.06 + 0.09 * nextRand() : 0.09 + 0.1 * nextRand()
      const volume = 20 + 100 * nextRand() + (periodIndex === 1 ? 8 : 0)
      const tenorYears = 1 + 9 * nextRand()
      const segment = i % 2 === 0 ? 'corp' : 'retail'
      const noise = (nextRand() - 0.5) * 1.6
      const excessRate = Math.max(0, rate - 0.12)
      const segmentShift = segment === 'corp' ? 18 : -10
      const target =
        240 -
        1600 * excessRate -
        55 * excessRate * volume +
        2.2 * volume -
        10 * Math.sqrt(tenorYears) +
        segmentShift +
        noise

      lines.push(
        [
          period,
          dealId,
          rate.toFixed(5),
          volume.toFixed(2),
          tenorYears.toFixed(2),
          segment,
          target.toFixed(3),
        ].join(','),
      )
    }
  }

  return Buffer.from(`${lines.join('\n')}\n`, 'utf-8')
}

/**
 * Дождаться завершения асинхронного расчётного запуска через /api/runs/{id}.
 */
async function waitForRunFinished(
  request: APIRequestContext,
  runId: string,
): Promise<RunStatusPayload> {
  let latest: RunStatusPayload = {run_id: runId, status: 'queued'}
  await expect
    .poll(
      async () => {
        const resp = await request.get(`/api/runs/${encodeURIComponent(runId)}`)
        expect(resp.ok()).toBe(true)
        latest = (await resp.json()) as RunStatusPayload
        return ['queued', 'running'].includes(latest.status) ? 'waiting' : latest.status
      },
      {timeout: 60_000},
    )
    .toBe('succeeded')
  return latest
}

/**
 * Найти существующий завершённый базовый расчёт NPV или создать минимальный тестовый портфель
 * с фиксированными сделками и дисконтной кривой, если стенд ещё пуст.
 */
async function ensureBaseValuation(
  request: APIRequestContext,
): Promise<{portfolioId: string; runId: string}> {
  const existingResp = await request.get('/api/analysis/valuations')
  if (existingResp.ok()) {
    const existing = (await existingResp.json()) as SavedValuationItem[]
    for (const item of existing) {
      const portfolioResp = await request.get(`/api/portfolios/${encodeURIComponent(item.portfolio_id)}`)
      if (!portfolioResp.ok()) continue
      const detail = (await portfolioResp.json()) as PortfolioDetailPayload
      const matchingRun = detail.runs.find(
        run =>
          run.run_id === item.run_id &&
          run.type === 'valuation' &&
          run.status === 'succeeded' &&
          run.result?.npv != null,
      )
      if (matchingRun) {
        return {
          portfolioId: item.portfolio_id,
          runId: item.run_id,
        }
      }
    }
  }

  const valuationDate = '2026-11-21'
  const genResp = await request.post('/api/portfolios/generate', {
    data: {
      name: 'E2E IRRBB портфель',
      portfolio_type: 'mixed',
      count: 10,
      valuation_date: valuationDate,
      seed: 42,
      credit_share: 70,
      fixed_share: 100,
    },
  })
  expect(genResp.ok(), 'Не удалось сгенерировать базовый портфель для теста ЭК').toBe(true)
  const genPayload = (await genResp.json()) as RunStatusPayload
  const completedGen =
    genPayload.status === 'succeeded' && genPayload.result?.portfolio_id
      ? genPayload
      : await waitForRunFinished(request, genPayload.run_id)
  const portfolioId = completedGen.result?.portfolio_id
  expect(portfolioId, 'В результате генерации отсутствует portfolio_id').toBeTruthy()

  const curvesResp = await request.get('/api/curves')
  expect(curvesResp.ok()).toBe(true)
  const curves = (await curvesResp.json()) as CurveItem[]
  const compatibleCurve = curves.find(item => !item.trade_date || item.trade_date <= valuationDate)
  let snapshotId = compatibleCurve?.id
  if (!snapshotId) {
    const importResp = await request.post('/api/curves/import', {
      data: {
        source: 'educational_reference',
        trade_date: valuationDate,
        convention: 'continuous_zero_rate_ACT365',
        points: [
          {bucket_code: '1d', tenor_years: '0.0027', rate_percent: '10.0'},
          {bucket_code: '1y', tenor_years: '1', rate_percent: '10.5'},
          {bucket_code: '5y', tenor_years: '5', rate_percent: '11.2'},
          {bucket_code: '30y', tenor_years: '30', rate_percent: '12.0'},
        ],
      },
    })
    expect(importResp.ok(), 'Не удалось импортировать опорную кривую для теста ЭК').toBe(true)
    const createdCurve = (await importResp.json()) as CurveItem
    snapshotId = createdCurve.id
  }

  const calcResp = await request.post(`/api/portfolios/${encodeURIComponent(portfolioId!)}/calculate`, {
    data: {snapshot_id: snapshotId},
  })
  expect(calcResp.ok(), 'Не удалось запустить базовый расчёт NPV для теста ЭК').toBe(true)
  const calcPayload = (await calcResp.json()) as RunStatusPayload
  const completedCalc =
    calcPayload.status === 'succeeded' && calcPayload.result?.npv != null
      ? calcPayload
      : await waitForRunFinished(request, calcPayload.run_id)
  expect(completedCalc.result?.npv).not.toBeNull()

  return {
    portfolioId: portfolioId!,
    runId: completedCalc.run_id,
  }
}

test.describe('Факторный анализ NPV (все 4 вкладки)', () => {
  test('tab 1: economic capital IRRBB renders 6 Basel scenarios', async ({page, request}) => {
    test.setTimeout(120_000)
    const errors = attachErrorCollectors(page)
    const baseValuation = await ensureBaseValuation(request)

    await page.goto('/analysis')
    const main = page.locator('main')

    for (const tabLabel of ANALYSIS_TAB_LABELS) {
      await expect(main.getByRole('link', {name: tabLabel, exact: true})).toBeVisible()
    }

    const portfolioSelect = main.getByLabel('Объект анализа')
    await expect(portfolioSelect.locator(`option[value="${baseValuation.portfolioId}"]`)).toHaveCount(1, {
      timeout: 15_000,
    })
    if ((await portfolioSelect.inputValue()) !== baseValuation.portfolioId) {
      await portfolioSelect.selectOption(baseValuation.portfolioId)
    }

    const baseRunSelect = main.getByLabel('Базовый расчёт')
    await expect(baseRunSelect.locator(`option[value="${baseValuation.runId}"]`)).toHaveCount(1, {
      timeout: 15_000,
    })
    if ((await baseRunSelect.inputValue()) !== baseValuation.runId) {
      await baseRunSelect.selectOption(baseValuation.runId)
    }

    const ecSection = main
      .locator('section')
      .filter({has: page.getByRole('heading', {name: 'Экономический капитал (IRRBB)'})})
    await expect(ecSection).toBeVisible()

    const runEcButton = ecSection.getByRole('button', {name: 'Рассчитать ЭК (6 сценариев)'})
    await expect(runEcButton).toBeEnabled({timeout: 15_000})

    const ecResponsePromise = page.waitForResponse(
      response =>
        response.url().includes('/analysis/economic-capital') &&
        response.request().method() === 'POST',
      {timeout: 60_000},
    )
    await runEcButton.click()
    const ecResponse = await ecResponsePromise
    expect(ecResponse.status()).toBe(200)
    const ecPayload = (await ecResponse.json()) as EconomicCapitalApiResponse
    expect(ecPayload.scenarios).toHaveLength(6)
    expect(Number.isFinite(Number(ecPayload.economic_capital))).toBe(true)
    expect(Number.isFinite(Number(ecPayload.min_delta_npv))).toBe(true)
    expect(Number.isFinite(Number(ecPayload.npv))).toBe(true)

    await expect(ecSection.getByText('Экономический капитал (ЭК_прбк)', {exact: true})).toBeVisible()
    await expect(ecSection.getByText('Худший сценарий', {exact: true})).toBeVisible()
    await expect(ecSection.getByText('Худшее ΔNPV (min_delta_npv)', {exact: true})).toBeVisible()
    await expect(ecSection.getByText('Базовый NPV (PV - баланс)', {exact: true})).toBeVisible()

    for (const kpiLabel of [
      'Экономический капитал (ЭК_прбк)',
      'Худшее ΔNPV (min_delta_npv)',
      'Базовый NPV (PV - баланс)',
    ]) {
      const kpiValue = ecSection.getByText(kpiLabel, {exact: true}).locator('..').locator('b')
      await expect(kpiValue).toHaveCount(1)
      await expect(kpiValue).toBeVisible()
      await expect(kpiValue).toContainText('₽')
      await expect(kpiValue).not.toContainText('NaN')
    }

    const ecTable = ecSection.locator('table').filter({hasText: 'Сценарий Basel IRRBB'})
    await expect(ecTable.locator('tbody tr')).toHaveCount(6)

    for (const scenarioLabel of BASEL_SCENARIO_LABELS) {
      await expect(ecTable.getByText(scenarioLabel, {exact: true})).toBeVisible()
    }
    await expect(ecTable.getByText('Худший', {exact: true})).toHaveCount(1)
    await expect(ecTable.getByText('Худший', {exact: true})).toBeVisible()

    await expectNoHorizontalOverflow(page)
    expectNoBrowserErrors(errors)
  })

  test('tabs 2-4: upload CSV -> profile -> nonlinear factor analysis -> LLM explanation + Q&A with fact-check', async ({
    page,
  }) => {
    test.setTimeout(180_000)
    const errors = attachErrorCollectors(page)
    const datasetName = `E2E Factor Synthetic ${Date.now()}`
    const csvBuffer = buildSyntheticFactorCsv()

    // Вкладка 2: Профилировщик (загрузка CSV и проверка профиля данных).
    await page.goto('/analysis?tab=profiler')
    const main = page.locator('main')

    for (const tabLabel of ANALYSIS_TAB_LABELS) {
      await expect(main.getByRole('link', {name: tabLabel, exact: true})).toBeVisible()
    }
    await expect(main.getByRole('heading', {name: 'Загрузить произвольный CSV'})).toBeVisible()

    await main.getByLabel('CSV-файл аналитического датасета').setInputFiles({
      name: 'e2e_synthetic_factor.csv',
      mimeType: 'text/csv',
      buffer: csvBuffer,
    })
    await main.getByLabel('Название CSV датасета').fill(datasetName)
    await main.getByLabel('Колонка периода').fill('period_date')
    await main.getByLabel('Целевая колонка').fill('target')
    await main.getByLabel('Колонка сущности').fill('deal_id')

    const uploadResponsePromise = page.waitForResponse(
      response =>
        response.url().includes('/factor-datasets/upload') &&
        response.request().method() === 'POST',
      {timeout: 30_000},
    )
    await main.getByRole('button', {name: 'Загрузить и спрофилировать CSV'}).click()
    const uploadResponse = await uploadResponsePromise
    expect(uploadResponse.ok()).toBe(true)
    const uploaded = (await uploadResponse.json()) as UploadedDatasetResponse
    expect(uploaded.row_count).toBe(120)
    expect(uploaded.periods).toEqual(['2026-01-01', '2026-02-01'])

    await expect(main.getByLabel('Выбранный датасет')).toHaveValue(uploaded.id)

    // KPI обзора датасета.
    const rowsKpi = main.locator('section').filter({hasText: 'Строк в датасете'})
    await expect(rowsKpi).toBeVisible()
    await expect(rowsKpi.getByText('120', {exact: true})).toBeVisible()
    await expect(main.getByText('Признаков для анализа')).toBeVisible()
    await expect(main.getByText('Периодов', {exact: true})).toBeVisible()
    await expect(main.getByText('Пропусков в ячейках')).toBeVisible()

    // Таблица динамики по периодам и ротация сущностей.
    const periodSection = main
      .locator('section')
      .filter({has: page.getByRole('heading', {name: 'Динамика по периодам'})})
    await expect(periodSection).toBeVisible()
    const periodTable = periodSection.locator('table').filter({hasText: 'Сумма цели'})
    await expect(periodTable.locator('tbody tr')).toHaveCount(2)
    await expect(periodTable.getByText('2026-01-01')).toBeVisible()
    await expect(periodTable.getByText('2026-02-01')).toBeVisible()
    await expect(periodSection.getByText('Ротация сущностей между периодами')).toBeVisible()

    // Таблица профилей колонок.
    const columnsSection = main
      .locator('section')
      .filter({has: page.getByRole('heading', {name: 'Профиль колонок'})})
    await expect(columnsSection).toBeVisible()
    const columnsTable = columnsSection.locator('table').filter({hasText: 'Выбросы (IQR)'})
    await expect(columnsTable.locator('tbody tr')).toHaveCount(7)
    for (const columnName of ['rate', 'volume', 'tenor_years', 'segment', 'target']) {
      await expect(columnsTable.getByText(columnName, {exact: true})).toBeVisible()
    }

    // Раздел мультиколлинеарности (VIF).
    const vifSection = main
      .locator('section')
      .filter({has: page.getByRole('heading', {name: 'Мультиколлинеарность (VIF)'})})
    await expect(vifSection).toBeVisible()
    const vifTable = vifSection.locator('table').filter({hasText: 'VIF'})
    await expect(vifTable.locator('tbody tr')).toHaveCount(3)
    await expect(vifTable.getByText('rate', {exact: true})).toBeVisible()
    await expect(vifTable.getByText('volume', {exact: true})).toBeVisible()
    await expect(vifTable.getByText('tenor_years', {exact: true})).toBeVisible()

    await expectNoHorizontalOverflow(page)

    // Вкладка 3: Факторный анализ (сохранение выбранного датасета и запуск LightGBM + TreeSHAP).
    await main.getByRole('link', {name: 'Факторный анализ', exact: true}).click()
    await expect(page).toHaveURL(/\/analysis\?tab=factor/)

    await expect(main.getByLabel('Датасет для факторного анализа')).toHaveValue(uploaded.id)
    await expect(main.getByLabel('Базовый период')).toHaveValue('2026-01-01')
    await expect(main.getByLabel('Сравниваемый период')).toHaveValue('2026-02-01')

    const runButton = main.getByRole('button', {name: 'Запустить анализ'})
    await expect(runButton).toBeEnabled()

    const factorRunPromise = page.waitForResponse(
      response =>
        response.url().includes('/factor-analysis/run') &&
        response.request().method() === 'POST',
      {timeout: 90_000},
    )
    await runButton.click()
    const factorRunResponse = await factorRunPromise
    expect(factorRunResponse.ok()).toBe(true)
    const factorRun = (await factorRunResponse.json()) as FactorRunApiResponse
    expect(factorRun.status).toBe('succeeded')
    expect(factorRun.result).not.toBeNull()
    expect(['reliable', 'caution']).toContain(factorRun.result!.reliability.status)

    // Баннер надёжности модели.
    const reliabilitySection = main
      .locator('section')
      .filter({has: page.getByRole('heading', {name: 'Оценка надёжности модели'})})
    await expect(reliabilitySection).toBeVisible()
    await expect(
      reliabilitySection.getByText(/Надёжный результат|Требует осторожности/).first(),
    ).toBeVisible()
    await expect(reliabilitySection.getByText(/Индекс доверия:/)).toBeVisible()

    // Локальная атрибуция (KPI + каскад ECharts canvas + таблица факторов).
    const localSection = main
      .locator('section')
      .filter({has: page.getByRole('heading', {name: 'Локальное факторное разложение (TreeSHAP)'})})
    await expect(localSection).toBeVisible()
    await expect(localSection.getByText('Фактическое изменение (actual_delta)')).toBeVisible()
    await expect(localSection.getByText('Объяснённый вклад (explained_delta)')).toBeVisible()
    await expect(localSection.getByText('Необъяснённый остаток')).toBeVisible()
    await expect(localSection.getByText('Доля объяснённого изменения')).toBeVisible()
    await expect(localSection.getByText('Каскад вкладов факторов')).toBeVisible()
    await expectCanvasRendered(localSection)
    const localTable = localSection.locator('table').filter({hasText: '90% ДИ (bootstrap)'})
    await expect.poll(() => localTable.locator('tbody tr').count()).toBeGreaterThanOrEqual(4)

    // Нелинейные паттерны (PDP + SHAP кривая на canvas).
    const nonlinearSection = main
      .locator('section')
      .filter({has: page.getByRole('heading', {name: 'Нелинейные паттерны (PDP + SHAP)'})})
    await expect(nonlinearSection).toBeVisible()
    await expect(nonlinearSection.getByLabel('Признак нелинейного паттерна')).toBeVisible()
    await expectCanvasRendered(nonlinearSection)

    // Попарные взаимодействия признаков (TreeSHAP).
    const interactionsSection = main
      .locator('section')
      .filter({
        has: page.getByRole('heading', {name: 'Попарные взаимодействия признаков (TreeSHAP)'}),
      })
    await expect(interactionsSection).toBeVisible()
    await expect(interactionsSection.getByText('Сильнейшие пары (mean |SHAP interaction|)')).toBeVisible()
    await expectCanvasRendered(interactionsSection)
    const interactionsTable = interactionsSection.locator('table').filter({hasText: 'Пара признаков'})
    await expect.poll(() => interactionsTable.locator('tbody tr').count()).toBeGreaterThanOrEqual(1)

    // Сравнение с линейным baseline (LightGBM против Ridge).
    const baselineSection = main
      .locator('section')
      .filter({
        has: page.getByRole('heading', {
          name: 'Сравнение: LightGBM против линейного baseline (Ridge)',
        }),
      })
    await expect(baselineSection).toBeVisible()
    const baselineTable = baselineSection.locator('table').filter({hasText: 'Train R2'})
    await expect(baselineTable.locator('tbody tr')).toHaveCount(2)
    await expect(baselineTable.getByText('LightGBM (нелинейная)')).toBeVisible()
    await expect(baselineTable.getByText('Ridge (линейный baseline)')).toBeVisible()

    // Мост по сущностям (deal_id).
    const entityBridgeSection = main
      .locator('section')
      .filter({
        has: page.getByRole('heading', {
          name: 'Мост по сущностям и ключевые драйверы изменений',
        }),
      })
    await expect(entityBridgeSection).toBeVisible()

    await expectNoHorizontalOverflow(page)

    // Вкладка 4: LLM-интерпретация, Q&A и факт-чек (сохранение выбранного запуска).
    await main.getByRole('link', {name: 'LLM-интерпретация', exact: true}).click()
    await expect(page).toHaveURL(/\/analysis\?tab=llm/)
    await expect(main.getByLabel('Запуск факторного анализа для LLM')).toHaveValue(factorRun.id)

    const generalExplainPromise = page.waitForResponse(
      response =>
        response.url().includes(`/factor-analysis/runs/${factorRun.id}/explain`) &&
        response.request().method() === 'POST',
      {timeout: 60_000},
    )
    await main.getByRole('button', {name: 'Сформировать общее объяснение'}).click()
    const generalExplainResponse = await generalExplainPromise
    expect(generalExplainResponse.ok()).toBe(true)
    const generalExplanation = (await generalExplainResponse.json()) as LlmExplainApiResponse
    expect(generalExplanation.fact_check_status).toBe('passed')
    expect(generalExplanation.response_text.trim().length).toBeGreaterThan(50)

    const generalCard = main
      .locator('section')
      .filter({has: page.getByRole('heading', {name: 'Общее бизнес-объяснение результатов'})})
    await expect(generalCard).toBeVisible({timeout: 30_000})
    await expect(generalCard.getByText(/Факт-чек пройден/).first()).toBeVisible()
    await expect(generalCard.getByText('Отчёт факт-чекера')).toBeVisible()

    const historySection = main
      .locator('section')
      .filter({has: page.getByRole('heading', {name: 'История объяснений и Q&A'})})
    await expect(historySection).toBeVisible()
    await expect(historySection.getByText('Общее объяснение запуска')).toBeVisible()
    await expect(historySection.getByRole('button')).toHaveCount(1)

    // Уточняющий вопрос (Q&A) с проверкой факт-чека и записи в истории.
    const qaQuestion = 'Какие нелинейности и взаимодействия обнаружены?'
    await main.getByLabel('Вопрос к результатам факторного анализа').fill(qaQuestion)

    const qaExplainPromise = page.waitForResponse(
      response =>
        response.url().includes(`/factor-analysis/runs/${factorRun.id}/explain`) &&
        response.request().method() === 'POST',
      {timeout: 60_000},
    )
    await main.getByRole('button', {name: 'Задать вопрос'}).click()
    const qaExplainResponse = await qaExplainPromise
    expect(qaExplainResponse.ok()).toBe(true)
    const qaExplanation = (await qaExplainResponse.json()) as LlmExplainApiResponse
    expect(qaExplanation.fact_check_status).toBe('passed')
    expect(qaExplanation.question).toBe(qaQuestion)
    expect(qaExplanation.response_text.trim().length).toBeGreaterThan(30)

    const qaCard = main
      .locator('section')
      .filter({has: page.getByRole('heading', {name: `Ответ на вопрос: «${qaQuestion}»`})})
    await expect(qaCard).toBeVisible({timeout: 30_000})
    await expect(qaCard.getByText(/Факт-чек пройден/).first()).toBeVisible()
    await expect(qaCard.getByText('Отчёт факт-чекера')).toBeVisible()

    await expect(historySection.getByText(`Q: ${qaQuestion}`)).toBeVisible()
    await expect(historySection.getByRole('button')).toHaveCount(2)

    await expectNoHorizontalOverflow(page)
    expectNoBrowserErrors(errors)
  })
})
