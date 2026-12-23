<script setup lang="ts">
import { keepPreviousData, useQueryClient } from '@tanstack/vue-query'
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, ref } from 'vue'

import { approvalsApproveCreate, approvalsRejectCreate, useApprovalsList } from '@/api/generated/endpoints/approvals/approvals'
import type { ApprovalRequest, ApprovalsListStatusItem } from '@/api/generated/model'
import { problemMessage } from '@/api/http'
import ConfigRunDrawer from '@/components/ConfigRunDrawer.vue'
import ResourceDetailDrawer from '@/components/ResourceDetailDrawer.vue'
import VmRequestDrawer from '@/components/VmRequestDrawer.vue'
import { APPROVAL_STATUS_TAG, fmtTime } from '@/utils/labels'

const qc = useQueryClient()
const tab = ref<'pending' | 'all'>('pending')
const page = ref(1)
const params = computed(() => ({
  page: page.value,
  page_size: 15,
  status: tab.value === 'pending' ? (['pending'] as ApprovalsListStatusItem[]) : undefined,
}))
const list = useApprovalsList(params, { query: { placeholderData: keepPreviousData } })
const busy = ref<number | null>(null)

async function decide(row: ApprovalRequest, approve: boolean) {
  let comment = ''
  try {
    const answer = await ElMessageBox.prompt(
      approve
        ? `核准「${row.title}」？${row.kind === 'config.push' ? '核准後會立刻對這些主機下發。' : '核准後會立刻開始建機。'}`
        : `駁回「${row.title}」？`,
      approve ? '核准申請' : '駁回申請',
      {
        confirmButtonText: approve ? '核准' : '駁回',
        cancelButtonText: '取消',
        inputPlaceholder: approve ? '意見（可不填）' : '駁回原因',
        inputValidator: (v) => approve || !!v?.trim() || '駁回請寫原因',
        confirmButtonClass: approve ? '' : 'el-button--danger',
      },
    )
    comment = answer.value ?? ''
  } catch {
    return // cancelled
  }
  busy.value = row.id
  try {
    await (approve ? approvalsApproveCreate : approvalsRejectCreate)(row.id, { comment })
    ElMessage.success(approve ? (row.kind === 'config.push' ? '已核准，開始下發' : '已核准，開始佈建') : '已駁回')
  } catch (err) {
    ElMessage.error(problemMessage(err))
  } finally {
    busy.value = null
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'approvals'] })
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'vm-requests'] })
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'config-runs'] })
  }
}

const detailId = ref<number | null>(null)
const detailOpen = ref(false)
const runId = ref<number | null>(null)
const runOpen = ref(false)
function openSubject(row: ApprovalRequest) {
  if (row.subject_id === null) return
  if (row.kind === 'config.push') {
    runId.value = row.subject_id
    runOpen.value = true
    return
  }
  detailId.value = row.subject_id
  detailOpen.value = true
}
function openRun(id: number) {
  runId.value = id
  runOpen.value = true
}
const resId = ref<number | null>(null)
const resOpen = ref(false)
function openResource(id: number) {
  resId.value = id
  resOpen.value = true
}
</script>

<template>
  <div class="page">
    <section class="card">
      <div class="card-head">
        <b>審批</b>
        <span class="muted">同一張申請只能被決定一次；不能審批自己送的申請</span>
      </div>
      <el-tabs v-model="tab" @tab-change="page = 1">
        <el-tab-pane label="待審批" name="pending" />
        <el-tab-pane label="全部" name="all" />
      </el-tabs>
      <el-table v-loading="list.isLoading.value" :data="list.data.value?.results ?? []" size="small" data-testid="approvals" @row-click="openSubject">
        <el-table-column label="#" prop="id" width="60" />
        <el-table-column label="類型" prop="kind_label" width="140" />
        <el-table-column label="內容" prop="title" min-width="260" />
        <el-table-column label="業務線" prop="node_label" min-width="190" />
        <el-table-column label="申請人" prop="requester_name" width="140" />
        <el-table-column label="狀態" width="150">
          <template #default="{ row }">
            <el-tag size="small" :type="APPROVAL_STATUS_TAG[row.status]">{{ row.status_label }}</el-tag>
            <span v-if="row.decided_by_name" class="muted"> {{ row.decided_by_name }}</span>
          </template>
        </el-table-column>
        <el-table-column label="送出時間" width="120">
          <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
        </el-table-column>
        <el-table-column label="" width="150" align="right">
          <template #default="{ row }">
            <template v-if="row.can_decide">
              <el-button size="small" type="primary" :loading="busy === row.id" :data-testid="`approve-${row.id}`" @click.stop="decide(row, true)">核准</el-button>
              <el-button size="small" type="danger" plain :loading="busy === row.id" :data-testid="`reject-${row.id}`" @click.stop="decide(row, false)">駁回</el-button>
            </template>
            <span v-else-if="row.status === 'pending'" class="muted">不能審批</span>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination v-model:current-page="page" class="pager" layout="total, prev, pager, next" :page-size="15" :total="list.data.value?.count ?? 0" />
    </section>
    <VmRequestDrawer v-model="detailOpen" :id="detailId" @open-resource="openResource" />
    <ConfigRunDrawer v-model="runOpen" :id="runId" @open="openRun" />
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
  align-items: baseline;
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
