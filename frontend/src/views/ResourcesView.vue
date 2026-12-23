<script setup lang="ts">
import { Search } from '@element-plus/icons-vue'
import { keepPreviousData } from '@tanstack/vue-query'
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useResourcesList } from '@/api/generated/endpoints/resources/resources'
import type { Resource, ResourcesListParams, TreeNode } from '@/api/generated/model'
import AssignDialog from '@/components/AssignDialog.vue'
import ResourceDetailDrawer from '@/components/ResourceDetailDrawer.vue'
import { useBusinessTree } from '@/composables/useBusinessTree'
import { useAuthStore } from '@/stores/auth'
import { KIND_LABEL, MANAGED_LABEL, MANAGED_TAG, NODE_KIND_LABEL, SOURCE_LABEL, STATUS_LABEL, STATUS_TAG, options } from '@/utils/labels'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const tree = useBusinessTree()

const UNASSIGNED = -1
const selected = ref<number | null>(route.query.unassigned ? UNASSIGNED : route.query.node ? Number(route.query.node) : null)
const filters = reactive({
  q: '',
  kind: [] as string[],
  source: [] as string[],
  status: [] as string[],
  managed: (route.query.managed_state as string) || '',
})
const page = ref(1)
const pageSize = ref(20)
const ordering = ref('name')

const params = computed<ResourcesListParams>(() => {
  const p: ResourcesListParams = { page: page.value, page_size: pageSize.value, ordering: ordering.value }
  if (selected.value === UNASSIGNED) p.unassigned = true
  else if (selected.value !== null) p.node = selected.value
  if (filters.q) p.q = filters.q
  if (filters.kind.length) p.kind = filters.kind as ResourcesListParams['kind']
  if (filters.source.length) p.source = filters.source as ResourcesListParams['source']
  if (filters.status.length) p.status = filters.status as ResourcesListParams['status']
  if (filters.managed) p.managed_state = [filters.managed] as ResourcesListParams['managed_state']
  return p
})

const list = useResourcesList(params, { query: { placeholderData: keepPreviousData } })
const rows = computed(() => list.data.value?.results ?? [])
const total = computed(() => list.data.value?.count ?? 0)

watch([filters, selected], () => (page.value = 1), { deep: true })
watch(selected, (v) => {
  const query = v === UNASSIGNED ? { unassigned: '1' } : v !== null ? { node: String(v) } : {}
  router.replace({ query })
})

const treeData = computed(() => {
  const map = (list: TreeNode[]): unknown[] =>
    list.map((n) => ({
      id: n.id,
      label: n.name,
      kind: n.kind,
      count: n.resource_count,
      accessible: n.accessible,
      children: map((n.children ?? []) as unknown as TreeNode[]),
    }))
  return map(tree.nodes.value)
})

const selectedLabel = computed(() => {
  if (selected.value === UNASSIGNED) return '未歸屬'
  if (selected.value === null) return '全部（你的範圍）'
  return tree.flat.value.get(selected.value)?.label ?? ''
})

function onNodeClick(data: { id: number; accessible: boolean }) {
  if (!data.accessible) return
  selected.value = data.id
}

function onSort({ prop, order }: { prop: string; order: 'ascending' | 'descending' | null }) {
  ordering.value = order ? `${order === 'descending' ? '-' : ''}${prop}` : 'name'
}

const detailId = ref<number | null>(null)
const detailOpen = ref(false)
function openDetail(row: Resource) {
  detailId.value = row.id
  detailOpen.value = true
}

const assignTarget = ref<Resource | null>(null)
const assignOpen = ref(false)
function assign(row: Resource) {
  assignTarget.value = row
  assignOpen.value = true
}
function canEdit(row: Resource) {
  return auth.canOnNode('resource.change', row.node ?? null, tree.ancestors)
}
</script>

<template>
  <div class="layout">
    <aside class="tree-pane">
      <div class="tree-head">業務線</div>
      <div class="tree-all" :class="{ active: selected === null }" @click="selected = null">全部（你的範圍）</div>
      <el-tree
        v-loading="tree.query.isLoading.value"
        :data="treeData"
        node-key="id"
        default-expand-all
        :expand-on-click-node="false"
        highlight-current
        :current-node-key="selected ?? undefined"
        data-testid="business-tree"
        @node-click="onNodeClick"
      >
        <template #default="{ data }">
          <span class="tree-node" :class="{ dim: !data.accessible }">
            <span>{{ data.label }}</span>
            <span class="kind">{{ NODE_KIND_LABEL[data.kind] }}</span>
            <span class="count">{{ data.accessible ? data.count : '' }}</span>
          </span>
        </template>
      </el-tree>
      <div
        v-if="tree.unassignedCount.value !== null"
        class="tree-all unassigned"
        :class="{ active: selected === UNASSIGNED }"
        data-testid="unassigned"
        @click="selected = UNASSIGNED"
      >
        未歸屬 <el-tag size="small" type="warning">{{ tree.unassignedCount.value }}</el-tag>
      </div>
    </aside>

    <section class="content">
      <div class="toolbar">
        <div class="title">
          <b>{{ selectedLabel }}</b>
          <span class="muted"> · {{ total }} 筆</span>
        </div>
        <el-input v-model.lazy="filters.q" :prefix-icon="Search" placeholder="名稱或 IP" clearable style="width: 200px" data-testid="search" />
        <el-select v-model="filters.kind" multiple collapse-tags placeholder="類型" clearable style="width: 160px">
          <el-option v-for="o in options(KIND_LABEL)" :key="o.value" v-bind="o" />
        </el-select>
        <el-select v-model="filters.source" multiple collapse-tags placeholder="來源" clearable style="width: 150px">
          <el-option v-for="o in options(SOURCE_LABEL)" :key="o.value" v-bind="o" />
        </el-select>
        <el-select v-model="filters.status" multiple collapse-tags placeholder="狀態" clearable style="width: 140px">
          <el-option v-for="o in options(STATUS_LABEL)" :key="o.value" v-bind="o" />
        </el-select>
        <el-select v-model="filters.managed" placeholder="納管狀態" clearable style="width: 120px" data-testid="managed-filter">
          <el-option v-for="o in options(MANAGED_LABEL)" :key="o.value" v-bind="o" />
        </el-select>
      </div>

      <el-table
        v-loading="list.isFetching.value"
        :data="rows"
        size="small"
        stripe
        class="table"
        row-class-name="clickable"
        data-testid="resource-table"
        @sort-change="onSort"
        @row-click="openDetail"
      >
        <el-table-column prop="name" label="名稱" sortable="custom" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">
            <span :class="{ gone: row.gone_at }">{{ row.name }}</span>
            <el-tag v-if="row.gone_at" size="small" type="danger" effect="plain" class="gone-tag">已消失</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="kind" label="類型" sortable="custom" width="100">
          <template #default="{ row }">{{ row.kind_label }}</template>
        </el-table-column>
        <el-table-column prop="source" label="來源" sortable="custom" width="90">
          <template #default="{ row }">{{ row.source_label }}</template>
        </el-table-column>
        <el-table-column prop="ip" label="IP" sortable="custom" width="120">
          <template #default="{ row }"><span class="mono">{{ row.ip ?? '—' }}</span></template>
        </el-table-column>
        <el-table-column label="業務線" min-width="170" show-overflow-tooltip>
          <template #default="{ row }">
            <span v-if="row.node_label">{{ row.node_label }}</span>
            <el-tag v-else size="small" type="warning">未歸屬</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="負責人" width="86">
          <template #default="{ row }">{{ row.owner_detail?.name ?? '—' }}</template>
        </el-table-column>
        <el-table-column prop="status" label="狀態" sortable="custom" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="STATUS_TAG[row.status]">{{ row.status_label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="managed_state" label="納管" width="80">
          <template #default="{ row }">
            <el-tag size="small" effect="plain" :type="MANAGED_TAG[row.managed_state]" :data-testid="`managed-${row.managed_state}`">{{ MANAGED_LABEL[row.managed_state] }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="" width="64">
          <template #default="{ row }">
            <el-button v-if="canEdit(row)" link type="primary" size="small" @click.stop="assign(row)">指派</el-button>
          </template>
        </el-table-column>
      </el-table>

      <el-pagination
        v-model:current-page="page"
        v-model:page-size="pageSize"
        class="pager"
        background
        layout="total, sizes, prev, pager, next"
        :page-sizes="[20, 50, 100]"
        :total="total"
      />
    </section>

    <ResourceDetailDrawer v-model="detailOpen" :id="detailId" @navigate="(id) => (detailId = id)" />
    <AssignDialog v-model="assignOpen" :resource="assignTarget" />
  </div>
</template>

<style scoped>
.gone {
  text-decoration: line-through;
  color: #9ca3af;
}
.gone-tag {
  margin-left: 6px;
}
.layout {
  display: grid;
  grid-template-columns: 280px 1fr;
  height: 100%;
}
.tree-pane {
  background: #fff;
  border-right: 1px solid #e5e7eb;
  padding: 12px 8px;
  overflow: auto;
}
.tree-head {
  font-weight: 600;
  padding: 4px 8px 8px;
}
.tree-all {
  padding: 6px 8px;
  border-radius: 6px;
  cursor: pointer;
  font-size: 14px;
}
.tree-all.active {
  background: #e8f0fe;
  color: #2f6fed;
}
.unassigned {
  margin-top: 8px;
  display: flex;
  justify-content: space-between;
}
.tree-node {
  display: flex;
  gap: 6px;
  align-items: center;
  width: 100%;
  font-size: 14px;
}
.tree-node .kind {
  font-size: 11px;
  color: #9ca3af;
}
.tree-node .count {
  margin-left: auto;
  padding-right: 8px;
  color: #6b7280;
  font-variant-numeric: tabular-nums;
}
.tree-node.dim {
  color: #9ca3af;
  cursor: default;
}
.content {
  padding: 16px 20px;
  overflow: auto;
}
.toolbar {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 12px;
  flex-wrap: wrap;
}
.toolbar .title {
  margin-right: auto;
}
.table :deep(.clickable) {
  cursor: pointer;
}
.pager {
  margin-top: 12px;
  justify-content: flex-end;
}
</style>
