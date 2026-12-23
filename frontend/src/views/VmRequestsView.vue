<script setup lang="ts">
import { Plus } from '@element-plus/icons-vue'
import { keepPreviousData } from '@tanstack/vue-query'
import { computed, ref } from 'vue'

import { useVmRequestsList } from '@/api/generated/endpoints/vm-requests/vm-requests'
import type { VMRequest, VMRequestDetail, VmRequestsListStatusItem } from '@/api/generated/model'
import ResourceDetailDrawer from '@/components/ResourceDetailDrawer.vue'
import VmRequestDialog from '@/components/VmRequestDialog.vue'
import VmRequestDrawer from '@/components/VmRequestDrawer.vue'
import { useAuthStore } from '@/stores/auth'
import { VM_REQUEST_STATUS_TAG, fmtTime } from '@/utils/labels'

const auth = useAuthStore()
const page = ref(1)
const status = ref<VmRequestsListStatusItem[]>([])
const mine = ref(false)
const params = computed(() => ({ page: page.value, page_size: 15, status: status.value.length ? status.value : undefined, mine: mine.value || undefined }))
const list = useVmRequestsList(params, {
  query: {
    placeholderData: keepPreviousData,
    refetchInterval: (q) => (q.state.data?.results.some((r) => r.status === 'provisioning') ? 2000 : false),
  },
})

const formOpen = ref(false)
const editing = ref<VMRequest | null>(null)
function create() {
  editing.value = null
  formOpen.value = true
}
function edit(req: VMRequestDetail) {
  editing.value = req
  formOpen.value = true
}

const detailId = ref<number | null>(null)
const detailOpen = ref(false)
function openDetail(row: { id: number }) {
  detailId.value = row.id
  detailOpen.value = true
}
const resId = ref<number | null>(null)
const resOpen = ref(false)
function openResource(id: number) {
  resId.value = id
  resOpen.value = true
}

const statusOptions = [
  ['draft', '草稿'],
  ['pending', '待核准'],
  ['provisioning', '佈建中'],
  ['done', '完成'],
  ['failed', '失敗'],
  ['rejected', '已駁回'],
  ['withdrawn', '已撤回'],
] as const
</script>

<template>
  <div class="page">
    <section class="card">
      <div class="card-head">
        <b>VM 申請</b>
        <span class="muted">送出 → 有審批權限的人核准 → 背景建機 → 自動掛到申請的業務線</span>
        <div class="grow" />
        <el-checkbox v-model="mine">只看我送的</el-checkbox>
        <el-select v-model="status" multiple collapse-tags clearable placeholder="狀態" style="width: 180px" size="small">
          <el-option v-for="[v, l] in statusOptions" :key="v" :value="v" :label="l" />
        </el-select>
        <el-button v-if="auth.can('vm.request')" type="primary" :icon="Plus" data-testid="new-vm-request" @click="create">申請 VM</el-button>
      </div>
      <el-table v-loading="list.isLoading.value" :data="list.data.value?.results ?? []" size="small" data-testid="vm-requests" @row-click="openDetail">
        <el-table-column label="#" prop="id" width="60" />
        <el-table-column label="VM 名稱" prop="name" min-width="170" />
        <el-table-column label="業務線" prop="node_label" min-width="200" />
        <el-table-column label="規格" width="150">
          <template #default="{ row }">{{ row.cpu }}C / {{ row.memory_gb }}G / {{ row.disk_gb }}G</template>
        </el-table-column>
        <el-table-column label="叢集" prop="cluster_name" min-width="150" />
        <el-table-column label="狀態" width="100">
          <template #default="{ row }"><el-tag size="small" :type="VM_REQUEST_STATUS_TAG[row.status]">{{ row.status_label }}</el-tag></template>
        </el-table-column>
        <el-table-column label="申請人" prop="requester_name" width="140" />
        <el-table-column label="建立時間" width="120">
          <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
        </el-table-column>
      </el-table>
      <el-pagination v-model:current-page="page" class="pager" layout="total, prev, pager, next" :page-size="15" :total="list.data.value?.count ?? 0" />
    </section>

    <VmRequestDialog v-model="formOpen" :draft="editing" @saved="(id) => openDetail({ id })" />
    <VmRequestDrawer v-model="detailOpen" :id="detailId" @edit="edit" @open-resource="openResource" />
    <ResourceDetailDrawer v-model="resOpen" :id="resId" @navigate="openResource" />
  </div>
</template>

<style scoped>
.page {
  padding: 16px;
}
.card {
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  padding: 12px 14px;
}
.card-head {
  display: flex;
  gap: 10px;
  align-items: center;
  margin-bottom: 8px;
}
.grow {
  flex: 1;
}
.muted {
  color: #6b7280;
  font-size: 12px;
}
.pager {
  margin-top: 10px;
  justify-content: flex-end;
}
:deep(.el-table__row) {
  cursor: pointer;
}
</style>
