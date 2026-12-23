import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import LineChart from '@/components/LineChart.vue'

const T0 = Date.parse('2026-12-23T00:00:00Z')
const at = (min: number) => new Date(T0 + min * 60_000).toISOString()

function chart(times: string[], values: (number | null)[]) {
  return mount(LineChart, {
    props: {
      title: 'CPU',
      times,
      series: [{ name: 'CPU', color: '#000', values }],
      max: 100,
      from: T0,
      to: T0 + 60 * 60_000,
      bucketSeconds: 60,
    },
  })
}

describe('LineChart', () => {
  it('draws a lone point as a dot instead of an invisible path', () => {
    const w = chart([at(30)], [42])
    expect(w.find('path').attributes('d')).not.toContain('L')
    expect(w.findAll('circle')).toHaveLength(1)
    expect(w.text()).not.toContain('這段時間沒有資料')
  })

  it('places points by time: a sample at the start of the window is at the left, not spread by index', () => {
    const w = chart([at(0), at(1), at(2)], [10, 20, 30])
    const d = w.find('path').attributes('d')!
    const xs = [...d.matchAll(/[ML]([\d.]+),/g)].map((m) => Number(m[1]))
    expect(xs[2]! - xs[0]!).toBeLessThan(30) // 2 minutes of a 60-minute window, not the whole width
  })

  it('breaks the line across a gap in the data', () => {
    const w = chart([at(0), at(1), at(40), at(41)], [10, 20, 30, 40])
    const d = w.find('path').attributes('d')!
    expect(d.match(/M/g)).toHaveLength(2)
  })

  it('says so when there is nothing to draw', () => {
    expect(chart([], []).text()).toContain('這段時間沒有資料')
  })
})
