import type { EChartsOption, SeriesOption } from 'echarts'

export const chartColors = {
  lime: '#0088b9',
  green: '#147357',
  red: '#b52e4b',
  amber: '#a46b1c',
  olive: '#005675',
  steel: '#8B9DA8',
  total: '#587987',
  grid: '#d5e7ee',
  axis: '#506178',
  tooltipBg: '#ffffff',
  tooltipBorder: '#cddce5',
  text: '#101c2c',
} as const

export const chartPalette = [chartColors.lime, chartColors.olive, chartColors.steel, chartColors.total]

const axisBase = {
  axisLine: {show: false},
  axisTick: {show: false},
  axisLabel: {color: chartColors.axis, fontSize: 11, fontFamily: 'Inter Variable, Inter, sans-serif'},
} as const

export function baseOption(): EChartsOption {
  return {
    color: chartPalette as unknown as string[],
    textStyle: {fontFamily: 'Inter Variable, Inter, sans-serif', color: chartColors.text},
    grid: {left: 8, right: 12, top: 24, bottom: 4, containLabel: true},
    tooltip: {
      trigger: 'axis',
      backgroundColor: chartColors.tooltipBg,
      borderColor: chartColors.tooltipBorder,
      borderWidth: 1,
      padding: [10, 14],
      textStyle: {color: chartColors.text, fontSize: 12},
      axisPointer: {lineStyle: {color: 'rgba(0, 136, 185,0.35)'}},
    },
    legend: {
      textStyle: {color: chartColors.axis, fontSize: 11},
      itemWidth: 10,
      itemHeight: 10,
      icon: 'circle',
    },
    xAxis: {type: 'category', ...axisBase},
    yAxis: {
      type: 'value',
      ...axisBase,
      splitLine: {lineStyle: {color: chartColors.grid, type: 'dashed'}},
    },
    animationDuration: 600,
    animationEasing: 'cubicOut',
  }
}

export function limeAreaSeries(name: string, data: number[], extra?: Partial<SeriesOption>): SeriesOption {
  return {
    name,
    type: 'line',
    smooth: true,
    symbol: 'circle',
    symbolSize: 7,
    showSymbol: false,
    data,
    lineStyle: {width: 2.5, color: chartColors.lime},
    itemStyle: {color: chartColors.lime, borderColor: '#ffffff', borderWidth: 2},
    emphasis: {scale: 1.4},
    areaStyle: {
      color: {
        type: 'linear',
        x: 0, y: 0, x2: 0, y2: 1,
        colorStops: [
          {offset: 0, color: 'rgba(0, 136, 185,0.25)'},
          {offset: 1, color: 'rgba(0, 136, 185,0)'},
        ],
      },
    },
    ...extra,
  } as SeriesOption
}

export function roundedBarSeries(name: string, data: (number | null)[], color: string = chartColors.lime, extra?: Partial<SeriesOption>): SeriesOption {
  return {
    name,
    type: 'bar',
    data,
    barMaxWidth: 26,
    itemStyle: {color, borderRadius: [999, 999, 0, 0]},
    ...extra,
  } as SeriesOption
}
