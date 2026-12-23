<script setup lang="ts">
/** A small SVG line chart: one or two series over time, with min/max/last. No chart library. */
import { computed } from 'vue'

export interface Series {
  name: string
  color: string
  values: (number | null)[]
}

const props = withDefaults(
  defineProps<{
    title: string
    times: string[]
    series: Series[]
    max?: number | null
    format?: (v: number) => string
    height?: number
  }>(),
  { max: null, format: (v: number) => v.toFixed(1), height: 120 },
)

const W = 480
const pad = { l: 44, r: 8, t: 8, b: 20 }

const top = computed(() => {
  if (props.max !== null) return props.max
  const all = props.series.flatMap((s) => s.values).filter((v): v is number => v !== null)
  const m = all.length ? Math.max(...all) : 1
  return m <= 0 ? 1 : m * 1.15
})

function x(i: number) {
  const n = Math.max(1, props.times.length - 1)
  return pad.l + (i / n) * (W - pad.l - pad.r)
}
function y(v: number) {
  return pad.t + (1 - v / top.value) * (props.height - pad.t - pad.b)
}

const paths = computed(() =>
  props.series.map((s) => {
    let d = ''
    let pen = false
    s.values.forEach((v, i) => {
      if (v === null) {
        pen = false
        return
      }
      d += `${pen ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`
      pen = true
    })
    return { ...s, d }
  }),
)

const last = computed(() =>
  props.series.map((s) => {
    const vals = s.values.filter((v): v is number => v !== null)
    return { name: s.name, color: s.color, last: vals.at(-1) ?? null, max: vals.length ? Math.max(...vals) : null }
  }),
)

function label(t: string) {
  const d = new Date(t)
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}
const ticks = computed(() => {
  const n = props.times.length
  if (n < 2) return []
  return [0, Math.floor(n / 2), n - 1].map((i) => ({ x: x(i), text: label(props.times[i]!) }))
})
</script>

<template>
  <div class="chart" :data-testid="`chart-${title}`">
    <div class="head">
      <b>{{ title }}</b>
      <span v-for="s in last" :key="s.name" class="legend">
        <i :style="{ background: s.color }" />{{ s.name }}
        <span class="num">{{ s.last === null ? '—' : format(s.last) }}</span>
        <span v-if="s.max !== null" class="muted">（最高 {{ format(s.max) }}）</span>
      </span>
    </div>
    <svg :viewBox="`0 0 ${W} ${height}`" preserveAspectRatio="none" role="img" :aria-label="title">
      <line :x1="pad.l" :x2="W - pad.r" :y1="y(0)" :y2="y(0)" class="axis" />
      <line :x1="pad.l" :x2="W - pad.r" :y1="y(top / 2)" :y2="y(top / 2)" class="grid" />
      <text :x="pad.l - 4" :y="y(top) + 8" text-anchor="end" class="tick">{{ format(top) }}</text>
      <text :x="pad.l - 4" :y="y(0)" text-anchor="end" class="tick">0</text>
      <text v-for="t in ticks" :key="t.x" :x="t.x" :y="height - 4" text-anchor="middle" class="tick">{{ t.text }}</text>
      <path v-for="p in paths" :key="p.name" :d="p.d" :stroke="p.color" fill="none" stroke-width="1.6" vector-effect="non-scaling-stroke" />
    </svg>
    <div v-if="!times.length" class="empty">這段時間沒有資料</div>
  </div>
</template>

<style scoped>
.chart {
  position: relative;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 6px;
  padding: 8px 10px 4px;
  background: #fff;
}
.head {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  font-size: 13px;
  margin-bottom: 4px;
}
.legend i {
  display: inline-block;
  width: 10px;
  height: 3px;
  margin-right: 4px;
  vertical-align: middle;
}
.num {
  font-variant-numeric: tabular-nums;
  margin-left: 4px;
}
.muted {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}
svg {
  width: 100%;
  height: 120px;
  display: block;
}
.axis {
  stroke: #cbd5e1;
}
.grid {
  stroke: #eef2f7;
  stroke-dasharray: 3 3;
}
.tick {
  font-size: 10px;
  fill: #94a3b8;
}
.empty {
  position: absolute;
  inset: 30px 0 0 0;
  display: grid;
  place-items: center;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
</style>
