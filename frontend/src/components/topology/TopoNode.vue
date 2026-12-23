<script setup lang="ts">
import { Handle, Position } from '@vue-flow/core'
import { computed } from 'vue'

import { KIND_LABEL, MANAGED_COLOR, MANAGED_LABEL } from '@/utils/labels'

export interface TopoData {
  type: string
  label: string
  sublabel: string
  resource_id: number | null
  kind: string | null
  managed_state: string | null
}

const props = defineProps<{ data: TopoData }>()

const TYPE_LABEL: Record<string, string> = {
  business: '業務線',
  rack: '機櫃',
  vcenter: 'vCenter',
  cluster: '叢集',
  hypervisor: 'ESXi',
  cloud_account: '雲帳號',
  region: 'Region',
  vpc: 'VPC',
  group: '分組',
  masked: '範圍外',
}

const badge = computed(() => {
  const d = props.data
  if (d.type === 'resource') return KIND_LABEL[d.kind ?? ''] ?? '資源'
  return TYPE_LABEL[d.type] ?? d.type
})
const color = computed(() => (props.data.managed_state ? MANAGED_COLOR[props.data.managed_state] : 'transparent'))
</script>

<template>
  <div
    class="topo-node"
    :class="[`t-${data.type}`, { clickable: !!data.resource_id }]"
    :style="{ borderLeftColor: color }"
    :title="data.managed_state ? `${data.label}：${MANAGED_LABEL[data.managed_state]}` : data.label"
    :data-testid="`topo-node-${data.type}`"
    :data-state="data.managed_state ?? ''"
  >
    <Handle type="target" :position="Position.Left" />
    <div class="row">
      <span class="badge">{{ badge }}</span>
      <span class="label">{{ data.label }}</span>
    </div>
    <div v-if="data.sublabel" class="sub">{{ data.sublabel }}</div>
    <Handle type="source" :position="Position.Right" />
  </div>
</template>

<style scoped>
.topo-node {
  width: 190px;
  min-height: 40px;
  padding: 4px 8px;
  background: #fff;
  border: 1px solid #cbd5e1;
  border-left: 5px solid transparent;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.35;
  box-sizing: border-box;
}
.topo-node.clickable {
  cursor: pointer;
}
.topo-node.clickable:hover {
  border-color: #2563eb;
}
.row {
  display: flex;
  gap: 6px;
  align-items: center;
  min-width: 0;
}
.badge {
  flex: none;
  font-size: 10px;
  padding: 0 4px;
  border-radius: 3px;
  background: #eef2f7;
  color: #475569;
}
.label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 600;
}
.sub {
  color: #64748b;
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.t-business {
  background: #eff6ff;
}
.t-vcenter,
.t-cluster,
.t-cloud_account,
.t-region,
.t-rack {
  background: #f8fafc;
}
.t-masked {
  background: repeating-linear-gradient(45deg, #f1f5f9, #f1f5f9 6px, #e2e8f0 6px, #e2e8f0 12px);
  border-style: dashed;
  color: #64748b;
}
.t-group {
  background: #fefce8;
}
</style>
