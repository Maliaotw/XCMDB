<script setup lang="ts">
/** 拓樸圖：網路、虛擬化、業務線、雲端四種視圖。只看不改；elkjs 自動排版，Vue Flow 畫。 */
import '@vue-flow/core/dist/style.css'
import '@vue-flow/core/dist/theme-default.css'

import { type Edge, MarkerType, type Node, type NodeMouseEvent, VueFlow, useVueFlow } from '@vue-flow/core'
import ELK from 'elkjs/lib/elk.bundled.js'
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useIdcsList } from '@/api/generated/endpoints/idcs/idcs'
import { useTopologyRetrieve } from '@/api/generated/endpoints/topology/topology'
import type { Topology } from '@/api/generated/model'
import TopoNode, { type TopoData } from '@/components/topology/TopoNode.vue'
import { useBusinessTree } from '@/composables/useBusinessTree'
import { useAuthStore } from '@/stores/auth'
import { MANAGED_COLOR, MANAGED_LABEL } from '@/utils/labels'

type View = 'network' | 'virtualization' | 'business' | 'cloud'
const VIEWS: { value: View; label: string; hint: string }[] = [
  { value: 'business', label: '業務線', hint: '服務 → 它用到的 VM、實體機、雲主機 → ESXi、機櫃、Region' },
  { value: 'network', label: '網路', hint: '核心交換器 → 匯聚 → 機櫃頂（ToR）→ 伺服器、儲存' },
  { value: 'virtualization', label: '虛擬化', hint: 'vCenter → 叢集 → ESXi → VM' },
  { value: 'cloud', label: '雲端', hint: '雲帳號 → Region → VPC → 雲主機、雲資料庫' },
]

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const tree = useBusinessTree()
const idcs = useIdcsList({ page_size: 100 }, { query: { enabled: computed(() => auth.can('idc.view')) } })

const asView = (v: unknown): View => (VIEWS.some((x) => x.value === v) ? (v as View) : 'business')
const view = ref<View>(asView(route.query.view))
const node = ref<number | null>(route.query.node ? Number(route.query.node) : null)
const idc = ref<number | null>(route.query.idc ? Number(route.query.idc) : null)

// The whole company in the business view is ~700 nodes: start from the first line you can see,
// whether you land on the page or switch to the tab (the filter stays clearable).
watch(
  [() => tree.nodes.value, view],
  ([roots, v], [, before]) => {
    if (v !== 'business' || node.value !== null) return
    if (before === undefined && route.query.node) return
    const first = roots[0]?.children?.[0]
    if (first) node.value = (first as { id: number }).id
  },
  { immediate: true },
)
watch([view, node, idc], () => {
  router.replace({ query: { view: view.value, ...(node.value ? { node: node.value } : {}), ...(idc.value ? { idc: idc.value } : {}) } })
})

const params = computed(() => ({ ...(node.value ? { node: node.value } : {}), ...(idc.value ? { idc: idc.value } : {}) }))
const topo = useTopologyRetrieve(view, params, { query: { refetchInterval: 30_000, staleTime: 10_000 } })
const nodeTree = computed(() => tree.selectable('business.view'))

const elk = new ELK()
// elk is compiled Java (GWT): its first layout pays a one-off warm-up. Pay it while the API call
// is still in flight, not after the data arrives.
void elk.layout({ id: 'warm', children: [{ id: 'a', width: 1, height: 1 }, { id: 'b', width: 1, height: 1 }], edges: [{ id: 'e', sources: ['a'], targets: ['b'] }] })
const nodes = shallowRef<Node<TopoData>[]>([])
const edges = shallowRef<Edge[]>([])
const layoutMs = ref<number | null>(null)
const elkMs = ref<number | null>(null)
const drawing = ref(false)
const { fitView, getViewport, setViewport, onNodesInitialized } = useVueFlow('topology')
let started = 0
const W = 190
const H = 44

let signature = ''
async function layout(data: Topology) {
  const sig = `${data.view}|${data.nodes.map((n) => n.id).join(',')}|${data.edges.length}`
  if (sig === signature) {
    // Same graph, newer numbers (the 30-second refresh): recolour, don't re-layout.
    const fresh = new Map(data.nodes.map((n) => [n.id, n]))
    nodes.value = nodes.value.map((n) => ({
      ...n,
      data: { ...(n.data as TopoData), managed_state: fresh.get(n.id)?.managed_state ?? null },
    }))
    return
  }
  signature = sig
  drawing.value = true
  layoutMs.value = null
  started = performance.now()
  nodes.value = []
  edges.value = []
  await nextTick()
  const t0 = performance.now()
  const graph = await elk.layout({
    id: 'root',
    layoutOptions: {
      'elk.algorithm': 'layered',
      'elk.direction': 'RIGHT',
      'elk.layered.spacing.nodeNodeBetweenLayers': '70',
      'elk.spacing.nodeNode': '14',
      'elk.layered.nodePlacement.strategy': 'BRANDES_KOEPF', // 2–3× faster than NETWORK_SIMPLEX here
    },
    children: data.nodes.map((n) => ({ id: n.id, width: W, height: H })),
    edges: data.edges.map((e) => ({ id: e.id, sources: [e.source], targets: [e.target] })),
  })
  elkMs.value = Math.round(performance.now() - t0)
  const pos = new Map((graph.children ?? []).map((c) => [c.id, { x: c.x ?? 0, y: c.y ?? 0 }]))
  const showLabels = data.view === 'network' && data.edges.length <= 120
  nodes.value = data.nodes.map((n) => ({
    id: n.id,
    type: 'topo',
    position: pos.get(n.id) ?? { x: 0, y: 0 },
    data: { type: n.type, label: n.label, sublabel: n.sublabel, resource_id: n.resource_id ?? null, kind: n.kind ?? null, managed_state: n.managed_state ?? null },
  }))
  edges.value = data.edges.map((e) => ({
    id: e.id,
    source: e.source,
    target: e.target,
    type: 'smoothstep',
    label: showLabels ? e.label : undefined,
    markerEnd: MarkerType.ArrowClosed,
    style: { stroke: '#94a3b8' },
  }))
  if (!nodes.value.length) finish()
}
// Drawn = laid out by elk *and* every node rendered and measured by Vue Flow, then fitted.
onNodesInitialized(async () => {
  await fitView({ padding: 0.08 })
  // A tall graph fitted whole is unreadable: start at its top, at a size you can read, instead.
  if (getViewport().zoom < 0.4) await setViewport({ x: 16, y: 16, zoom: 0.6 })
  await nextTick()
  finish()
})
function finish() {
  requestAnimationFrame(() => {
    layoutMs.value = Math.round(performance.now() - started)
    drawing.value = false
  })
}
watch(
  () => topo.data.value,
  (data) => data && layout(data),
)

function onNodeClick(ev: NodeMouseEvent) {
  const id = (ev.node.data as TopoData).resource_id
  if (id) router.push({ name: 'host', params: { id } })
}
const counts = computed(() => topo.data.value?.managed_counts)
const hint = computed(() => VIEWS.find((v) => v.value === view.value)?.hint)
</script>

<template>
  <div class="topo-page">
    <div class="bar">
      <el-radio-group v-model="view" data-testid="topo-view">
        <el-radio-button v-for="v in VIEWS" :key="v.value" :value="v.value">{{ v.label }}</el-radio-button>
      </el-radio-group>
      <el-tree-select
        v-model="node"
        :data="nodeTree"
        check-strictly
        default-expand-all
        clearable
        placeholder="全部業務線"
        style="width: 220px"
        data-testid="topo-node-filter"
      />
      <el-select v-if="view === 'network' || view === 'business'" v-model="idc" clearable placeholder="全部機房" style="width: 140px">
        <el-option v-for="i in idcs.data.value?.results ?? []" :key="i.id" :value="i.id" :label="i.name" />
      </el-select>
      <span class="hint">{{ hint }}；滾輪縮放、拖曳平移，點主機看負載</span>
      <div class="grow" />
      <span v-if="counts" class="legend" data-testid="topo-legend">
        <span v-for="(label, k) in MANAGED_LABEL" :key="k"><i :style="{ background: MANAGED_COLOR[k] }" />{{ label }} {{ counts[k as keyof typeof counts] }}</span>
      </span>
      <span v-if="topo.data.value" class="stat" data-testid="topo-stat" :data-nodes="nodes.length" :data-ms="layoutMs ?? ''" :data-elk-ms="elkMs ?? ''">
        {{ nodes.length }} 個節點 · {{ layoutMs ?? '…' }} ms（排版 {{ elkMs ?? '…' }}）
      </span>
    </div>
    <el-alert v-if="topo.isError.value" type="error" :closable="false" title="拓樸圖載入失敗，請重新整理再試一次。" />
    <el-alert v-if="topo.data.value?.truncated" type="warning" :closable="false" title="節點太多，只畫了前 2000 個；請用業務線或機房篩選。" />
    <div v-loading="(topo.isLoading.value && !nodes.length) || drawing" class="canvas" data-testid="topo-canvas">
      <VueFlow
        id="topology"
        :nodes="nodes"
        :edges="edges"
        :nodes-draggable="false"
        :nodes-connectable="false"
        :min-zoom="0.05"
        :max-zoom="2"
        @node-click="onNodeClick"
      >
        <template #node-topo="p"><TopoNode :data="p.data" /></template>
      </VueFlow>
      <div v-if="topo.data.value && !topo.data.value.nodes.length" class="empty">這個範圍裡沒有東西可以畫</div>
    </div>
  </div>
</template>

<style scoped>
.topo-page {
  display: flex;
  flex-direction: column;
  gap: 10px;
  height: calc(100vh - 110px);
}
.bar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.hint {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.grow {
  flex: 1;
}
.legend {
  display: flex;
  gap: 12px;
  font-size: 13px;
}
.legend i {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 2px;
  margin-right: 4px;
  vertical-align: -1px;
}
.stat {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}
.canvas {
  position: relative;
  flex: 1;
  min-height: 420px;
  background: #fff;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
}
.empty {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  color: var(--el-text-color-secondary);
}
</style>
