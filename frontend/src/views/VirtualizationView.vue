<script setup lang="ts">
import { Search } from '@element-plus/icons-vue'
import { keepPreviousData } from '@tanstack/vue-query'
import { computed, ref, watch } from 'vue'

import { useClustersList } from '@/api/generated/endpoints/clusters/clusters'
import { useHypervisorsList } from '@/api/generated/endpoints/hypervisors/hypervisors'
import { useVcentersList } from '@/api/generated/endpoints/vcenters/vcenters'
import { useVmsList } from '@/api/generated/endpoints/vms/vms'
import type { VmsListParams } from '@/api/generated/model'
import ResourceDetailDrawer from '@/components/ResourceDetailDrawer.vue'
import { POWER_LABEL } from '@/utils/labels'

type Sel = { type: 'all' } | { type: 'vc' | 'cl' | 'hv'; id: number; label: string }

const vcenters = useVcentersList({ page_size: 100 })
const clusters = useClustersList({ page_size: 500 })
const hosts = useHypervisorsList({ page_size: 1000 })

const treeData = computed(() =>
  (vcenters.data.value?.results ?? []).map((vc) => ({
    key: `vc-${vc.id}`,
    sel: { type: 'vc', id: vc.id, label: vc.name } as Sel,
    label: vc.name,
    meta: vc.version,
    children: (clusters.data.value?.results ?? [])
      .filter((c) => c.vcenter === vc.id)
      .map((c) => ({
        key: `cl-${c.id}`,
        sel: { type: 'cl', id: c.id, label: `${vc.name} / ${c.name}` } as Sel,
        label: c.name,
        meta: `${c.hypervisor_count} 台`,
        children: (hosts.data.value?.results ?? [])
          .filter((h) => h.cluster === c.id)
          .map((h) => ({
            key: `hv-${h.id}`,
            sel: { type: 'hv', id: h.id, label: h.name } as Sel,
            label: h.name,
            meta: `${h.vm_count} VM`,
          })),
      })),
  })),
)

const sel = ref<Sel>({ type: 'all' })
const q = ref('')
const page = ref(1)
watch([sel, q], () => (page.value = 1))
const params = computed<VmsListParams>(() => {
  const p: VmsListParams = { page: page.value, page_size: 20, ordering: 'name' }
  if (q.value) p.search = q.value
  const s = sel.value
  if (s.type === 'vc') p.hypervisor__cluster__vcenter = s.id
  if (s.type === 'cl') p.hypervisor__cluster = s.id
  if (s.type === 'hv') p.hypervisor = s.id
  return p
})
const vms = useVmsList(params, { query: { placeholderData: keepPreviousData } })
const selectedHost = computed(() => {
  const s = sel.value
  return s.type === 'hv' ? hosts.data.value?.results.find((h) => h.id === s.id) : undefined
})

const resId = ref<number | null>(null)
const resOpen = ref(false)
function openResource(id: number) {
  resId.value = id
  resOpen.value = true
}
</script>

<template>
  <div class="layout">
    <aside class="tree-pane">
      <div class="tree-head">vCenter → 叢集 → ESXi</div>
      <div class="tree-all" :class="{ active: sel.type === 'all' }" @click="sel = { type: 'all' }">全部虛擬機</div>
      <el-tree
        v-loading="vcenters.isLoading.value"
        :data="treeData"
        node-key="key"
        :default-expand-all="false"
        :default-expanded-keys="treeData.map((v) => v.key)"
        :expand-on-click-node="false"
        highlight-current
        data-testid="virt-tree"
        @node-click="(d: { sel: Sel }) => (sel = d.sel)"
      >
        <template #default="{ data }">
          <span class="tree-node"><span>{{ data.label }}</span><span class="count">{{ data.meta }}</span></span>
        </template>
      </el-tree>
    </aside>
    <section class="content">
      <div class="toolbar">
        <div class="title">
          <b>{{ sel.type === 'all' ? '全部虛擬機' : sel.label }}</b>
          <span class="muted"> · {{ vms.data.value?.count ?? 0 }} 台（你的範圍）</span>
        </div>
        <el-input v-model.lazy="q" :prefix-icon="Search" placeholder="名稱、IP、UUID" clearable style="width: 220px" />
      </div>
      <el-descriptions v-if="selectedHost" :column="4" border size="small" class="host">
        <el-descriptions-item label="ESXi">{{ selectedHost.version || '—' }}</el-descriptions-item>
        <el-descriptions-item label="CPU 核心">{{ selectedHost.cpu_cores ?? '—' }}</el-descriptions-item>
        <el-descriptions-item label="記憶體">{{ selectedHost.memory_gb ?? '—' }} GB</el-descriptions-item>
        <el-descriptions-item label="VM 總數">{{ selectedHost.vm_count }}</el-descriptions-item>
      </el-descriptions>
      <el-table v-loading="vms.isFetching.value" :data="vms.data.value?.results ?? []" size="small" data-testid="vm-table" @row-click="(r: { id: number }) => openResource(r.id)">
        <el-table-column label="名稱" min-width="200">
          <template #default="{ row }">
            <span :class="{ gone: row.gone_at }">{{ row.name }}</span>
            <el-tag v-if="row.gone_at" size="small" type="danger" effect="plain" class="ml">已消失</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="電源" width="80">
          <template #default="{ row }">
            <el-tag size="small" :type="row.power_state === 'on' ? 'success' : 'info'">{{ POWER_LABEL[row.power_state] }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="IP" width="130"><template #default="{ row }"><span class="mono">{{ row.ip ?? '—' }}</span></template></el-table-column>
        <el-table-column label="規格" width="130"><template #default="{ row }">{{ row.cpu }} vCPU / {{ row.memory_gb }} GB</template></el-table-column>
        <el-table-column label="ESXi" prop="hypervisor_name" min-width="160" />
        <el-table-column label="業務線" min-width="180">
          <template #default="{ row }">
            <span v-if="row.node_label">{{ row.node_label }}</span>
            <el-tag v-else size="small" type="warning">未歸屬</el-tag>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination v-model:current-page="page" class="pager" layout="total, prev, pager, next" :page-size="20" :total="vms.data.value?.count ?? 0" />
    </section>
    <ResourceDetailDrawer v-model="resOpen" :id="resId" @navigate="openResource" />
  </div>
</template>

<style scoped>
.layout {
  display: flex;
  height: 100%;
}
.tree-pane {
  width: 300px;
  background: #fff;
  border-right: 1px solid #e5e7eb;
  padding: 12px 8px;
  overflow: auto;
}
.tree-head {
  font-weight: 600;
  padding: 0 8px 8px;
}
.tree-all {
  padding: 6px 10px;
  cursor: pointer;
  border-radius: 4px;
}
.tree-all.active {
  background: #eff6ff;
  color: #1d4ed8;
}
.tree-node {
  display: flex;
  justify-content: space-between;
  width: 100%;
  padding-right: 8px;
  gap: 8px;
}
.count {
  color: #6b7280;
  font-size: 12px;
}
.content {
  flex: 1;
  padding: 16px;
  overflow: auto;
}
.toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}
.host {
  margin-bottom: 12px;
}
.muted {
  color: #6b7280;
  font-size: 12px;
}
.gone {
  text-decoration: line-through;
  color: #9ca3af;
}
.ml {
  margin-left: 6px;
}
.pager {
  margin-top: 10px;
  justify-content: flex-end;
}
:deep(.el-table__row) {
  cursor: pointer;
}
</style>
