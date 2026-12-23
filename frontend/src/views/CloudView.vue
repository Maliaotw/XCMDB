<script setup lang="ts">
import { Search } from '@element-plus/icons-vue'
import { keepPreviousData } from '@tanstack/vue-query'
import { computed, ref, watch } from 'vue'

import { useCloudAccountsList } from '@/api/generated/endpoints/cloud-accounts/cloud-accounts'
import { useCloudDatabasesList } from '@/api/generated/endpoints/cloud-databases/cloud-databases'
import { useCloudInstancesList } from '@/api/generated/endpoints/cloud-instances/cloud-instances'
import type { CloudInstancesListParams } from '@/api/generated/model'
import ResourceDetailDrawer from '@/components/ResourceDetailDrawer.vue'
import { SOURCE_LABEL } from '@/utils/labels'

type Sel = { type: 'all' } | { type: 'acct' | 'region' | 'vpc'; id: number; label: string }

const accounts = useCloudAccountsList({ page_size: 100 })
const treeData = computed(() =>
  (accounts.data.value?.results ?? []).map((a) => ({
    key: `a-${a.id}`,
    sel: { type: 'acct', id: a.id, label: `${SOURCE_LABEL[a.provider]} ${a.name}` } as Sel,
    label: a.name,
    meta: SOURCE_LABEL[a.provider],
    children: a.regions.map((r) => ({
      key: `r-${r.id}`,
      sel: { type: 'region', id: r.id, label: `${a.name} / ${r.code}` } as Sel,
      label: r.code,
      meta: r.name,
      children: r.vpcs.map((v) => ({
        key: `v-${v.id}`,
        sel: { type: 'vpc', id: v.id, label: `${r.code} / ${v.name || v.vpc_id}` } as Sel,
        label: v.name || v.vpc_id,
        meta: v.cidr,
      })),
    })),
  })),
)

const sel = ref<Sel>({ type: 'all' })
const tab = ref<'instances' | 'databases'>('instances')
const q = ref('')
const page = ref(1)
watch([sel, q, tab], () => (page.value = 1))
const params = computed<CloudInstancesListParams>(() => {
  const p: CloudInstancesListParams = { page: page.value, page_size: 20, ordering: 'name' }
  if (q.value) p.search = q.value
  const s = sel.value
  if (s.type === 'acct') p.region__account = s.id
  if (s.type === 'region') p.region = s.id
  if (s.type === 'vpc') p.vpc = s.id
  return p
})
const instances = useCloudInstancesList(params, { query: { placeholderData: keepPreviousData, enabled: computed(() => tab.value === 'instances') } })
const databases = useCloudDatabasesList(params, { query: { placeholderData: keepPreviousData, enabled: computed(() => tab.value === 'databases') } })
const current = computed(() => (tab.value === 'instances' ? instances : databases))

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
      <div class="tree-head">雲帳號 → Region → VPC</div>
      <div class="tree-all" :class="{ active: sel.type === 'all' }" @click="sel = { type: 'all' }">全部（AWS + 阿里雲）</div>
      <el-tree
        v-loading="accounts.isLoading.value"
        :data="treeData"
        node-key="key"
        :default-expanded-keys="treeData.map((a) => a.key)"
        :expand-on-click-node="false"
        highlight-current
        data-testid="cloud-tree"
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
          <b>{{ sel.type === 'all' ? '全部雲資源' : sel.label }}</b>
          <span class="muted"> · {{ current.data.value?.count ?? 0 }} 筆（你的範圍）</span>
        </div>
        <el-input v-model.lazy="q" :prefix-icon="Search" placeholder="名稱、ID、IP" clearable style="width: 220px" />
      </div>
      <el-tabs v-model="tab">
        <el-tab-pane label="雲主機" name="instances" />
        <el-tab-pane label="雲資料庫" name="databases" />
      </el-tabs>
      <el-table
        v-loading="current.isFetching.value"
        :data="current.data.value?.results ?? []"
        size="small"
        :data-testid="`cloud-${tab}`"
        @row-click="(r: { id: number }) => openResource(r.id)"
      >
        <el-table-column label="名稱" min-width="190">
          <template #default="{ row }">
            <span :class="{ gone: row.gone_at }">{{ row.name }}</span>
            <el-tag v-if="row.gone_at" size="small" type="danger" effect="plain" class="ml">已消失</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="雲" width="80">
          <template #default="{ row }"><el-tag size="small" effect="plain" :type="row.provider === 'aws' ? 'warning' : 'primary'">{{ SOURCE_LABEL[row.provider] }}</el-tag></template>
        </el-table-column>
        <el-table-column label="帳號 / Region" min-width="230" show-overflow-tooltip>
          <template #default="{ row }">{{ row.account_name }} / {{ row.region_code }}</template>
        </el-table-column>
        <template v-if="tab === 'instances'">
          <el-table-column label="規格" prop="instance_type" width="130" />
          <el-table-column label="狀態" prop="state" width="90" />
          <el-table-column label="內網 IP" width="130"><template #default="{ row }"><span class="mono">{{ row.ip ?? '—' }}</span></template></el-table-column>
        </template>
        <template v-else>
          <el-table-column label="引擎" width="140"><template #default="{ row }">{{ row.engine }} {{ row.engine_version }}</template></el-table-column>
          <el-table-column label="規格" prop="db_class" width="150" />
        </template>
        <el-table-column label="VPC" min-width="150" show-overflow-tooltip><template #default="{ row }">{{ row.vpc_name ?? '—' }}</template></el-table-column>
        <el-table-column label="業務線" min-width="180">
          <template #default="{ row }">
            <span v-if="row.node_label">{{ row.node_label }}</span>
            <el-tag v-else size="small" type="warning">未歸屬</el-tag>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination v-model:current-page="page" class="pager" layout="total, prev, pager, next" :page-size="20" :total="current.data.value?.count ?? 0" />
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
