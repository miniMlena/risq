import { describe, expect, it } from 'vitest'
import { buildWaterfallChartOption, buildWaterfallSeries, resolveIntegrationsTab, type WaterfallSeriesModel } from './calculations'

function renderedInterval(model: WaterfallSeriesModel, index: number): [number, number] {
  const posBase = model.positiveBase[index] ?? 0
  const posVal = model.positiveBar[index]?.value ?? 0
  const negBase = model.negativeBase[index] ?? 0
  const negVal = model.negativeBar[index]?.value ?? 0
  const hasPos = model.positiveBar[index] != null
  const hasNeg = model.negativeBar[index] != null
  if (hasPos && hasNeg) {
    return [negBase + negVal, posBase + posVal]
  }
  if (hasPos) {
    return [posBase, posBase + posVal]
  }
  if (hasNeg) {
    return [negBase + negVal, negBase]
  }
  return [0, 0]
}

describe('buildWaterfallSeries', () => {
  it('handles strictly positive NPV waterfall steps accurately', () => {
    const model = buildWaterfallSeries('100', '120', [
      {factor: 'Step A', npv_before: '100', npv_after: '130', contribution: '30'},
      {factor: 'Step B', npv_before: '130', npv_after: '120', contribution: '-10'},
    ])
    expect(model.categories).toEqual(['NPV до', 'Step A', 'Step B', 'NPV после'])
    expect(model.negativeBar.every(item => item === null)).toBe(true)
    expect(renderedInterval(model, 0)).toEqual([0, 100])
    expect(renderedInterval(model, 1)).toEqual([100, 130])
    expect(renderedInterval(model, 2)).toEqual([120, 130])
    expect(renderedInterval(model, 3)).toEqual([0, 120])
    expect(model.positiveBar[1]?.kind).toBe('positive')
    expect(model.positiveBar[2]?.kind).toBe('negative')
  })

  it('handles strictly negative NPV values without flipping bars above zero', () => {
    const model = buildWaterfallSeries('-500', '-600', [
      {factor: 'Rate up', npv_before: '-500', npv_after: '-650', contribution: '-150'},
      {factor: 'Forecast', npv_before: '-650', npv_after: '-600', contribution: '50'},
    ])
    expect(model.positiveBase.every(item => item === null)).toBe(true)
    expect(model.positiveBar.every(item => item === null)).toBe(true)
    expect(renderedInterval(model, 0)).toEqual([-500, 0])
    expect(renderedInterval(model, 1)).toEqual([-650, -500])
    expect(renderedInterval(model, 2)).toEqual([-650, -600])
    expect(renderedInterval(model, 3)).toEqual([-600, 0])
    expect(model.negativeBar[1]?.kind).toBe('negative')
    expect(model.negativeBar[2]?.kind).toBe('positive')
  })

  it('handles sign-crossing waterfall steps in both directions', () => {
    const model = buildWaterfallSeries('40', '30', [
      {factor: 'Down across zero', npv_before: '40', npv_after: '-60', contribution: '-100'},
      {factor: 'Up across zero', npv_before: '-60', npv_after: '30', contribution: '90'},
    ])
    // Downward crossing: [+40 -> -60] splits into [0, +40] and [-60, 0], both negative color
    expect(model.positiveBase[1]).toBeNull()
    expect(model.negativeBase[1]).toBeNull()
    expect(model.positiveBar[1]?.value).toBe(40)
    expect(model.negativeBar[1]?.value).toBe(-60)
    expect(model.positiveBar[1]?.kind).toBe('negative')
    expect(model.negativeBar[1]?.kind).toBe('negative')
    expect(renderedInterval(model, 1)).toEqual([-60, 40])

    // Upward crossing: [-60 -> +30] splits into [-60, 0] and [0, +30], both positive color
    expect(model.positiveBase[2]).toBeNull()
    expect(model.negativeBase[2]).toBeNull()
    expect(model.positiveBar[2]?.value).toBe(30)
    expect(model.negativeBar[2]?.value).toBe(-60)
    expect(model.positiveBar[2]?.kind).toBe('positive')
    expect(model.negativeBar[2]?.kind).toBe('positive')
    expect(renderedInterval(model, 2)).toEqual([-60, 30])
  })

  it('handles zero contribution step cleanly', () => {
    const model = buildWaterfallSeries('0', '0', [
      {factor: 'No change', npv_before: '0', npv_after: '0', contribution: '0'},
    ])
    expect(renderedInterval(model, 0)).toEqual([0, 0])
    expect(renderedInterval(model, 1)).toEqual([0, 0])
    expect(renderedInterval(model, 2)).toEqual([0, 0])
  })
})

describe('buildWaterfallChartOption', () => {
  it('hides legend, sets stackStrategy samesign on all wf series, and silences base helper series', () => {
    const model = buildWaterfallSeries('40', '-20', [
      {factor: 'Shock', npv_before: '40', npv_after: '-20', contribution: '-60'},
    ])
    const option = buildWaterfallChartOption(model, {
      total: '#587987',
      positive: '#0088b9',
      negative: '#b52e4b',
      axis: '#506178',
      grid: '#d5e7ee',
      formatMoney: value => String(value),
    })
    expect(option.legend).toEqual({show: false})
    const series = option.series as Array<{name?: string; stack?: string; stackStrategy?: string; silent?: boolean}>
    expect(series).toHaveLength(4)
    for (const item of series) {
      expect(item.stack).toBe('wf')
      expect(item.stackStrategy).toBe('samesign')
    }
    const helpers = series.filter(item => item.name === 'base_pos' || item.name === 'base_neg')
    expect(helpers).toHaveLength(2)
    for (const helper of helpers) {
      expect(helper.silent).toBe(true)
    }
  })
})

describe('resolveIntegrationsTab', () => {
  it('supports all four integrations tabs and defaults safely to connections', () => {
    expect(resolveIntegrationsTab(null)).toBe('connections')
    expect(resolveIntegrationsTab('')).toBe('connections')
    expect(resolveIntegrationsTab('unknown')).toBe('connections')
    expect(resolveIntegrationsTab('connections')).toBe('connections')
    expect(resolveIntegrationsTab('sources')).toBe('sources')
    expect(resolveIntegrationsTab('runs')).toBe('runs')
    expect(resolveIntegrationsTab('logs')).toBe('logs')
  })
})
