<script setup lang="ts">
import { Refresh } from '@element-plus/icons-vue'
import { keepPreviousData, useQueryClient } from '@tanstack/vue-query'
import { ElMessage } from 'element-plus'
import { computed, ref } from 'vue'

import { useCollectSourcesList, useCollectSourcesRunCreate } from '@/api/generated/endpoints/collect-sources/collect-sources'
import { useJobsList } from '@/api/generated/endpoints/jobs/jobs'
import type { CollectSource, Job } from '@/api/generated/model'
import JobDetailDrawer from '@/components/JobDetailDrawer.vue'
import ResourceDetailDrawer from '@/components/ResourceDetailDrawer.vue'
import { useAuthStore } from '@/stores/auth'
import { ACTIVE_JOB, JOB_STATUS_TAG, SOURCE_KIND_LABEL, STAT_LABEL, fmtTime } from '@/utils/labels'

const auth = useAuthStore()
const qc = useQueryClient()

const page = ref(1)
const jobParams = computed(() => ({ page: page.value, page_size: 15 }))
const jobs = useJobsList(jobParams, {
  query: {
    placeholderData: keepPreviousData,
    // Poll only while something is queued or running.
    refetchInterval: (q) => (q.state.data?.results.some((j) => ACTIVE_JOB.has(j.status)) ? 1500 : false),
  },
})
// Each list decides from its own latest data whether to keep polling: a shared flag goes stale
// because refetchInterval is only re-evaluated after that query's own fetch.
const sources = useCollectSourcesList(
  { page_size: 100 },
  {
    query: {
      refetchInterval: (q) =>
        q.state.data?.results.some((s) => s.last_job && ACTIVE_JOB.has(s.last_job.status)) ? 1500 : false,
    },
  },
)

const run = useCollectSourcesRunCreate()
const running = ref<number | null>(null)
async function runNow(src: CollectSource) {
  running.value = src.id
  try {
    const job = await run.mutateAsync({ id: src.id })
    ElMessage.success(`已排入任務 #${job.id}`)
  } catch (err: unknown) {
    const status = (err as { response?: { status?: number; data?: { id?: number } } }).response
    if (status?.status === 409 && status.data?.id) ElMessage.info(`已經有任務 #${status.data.id} 在跑`)
    else throw err
  } finally {
    running.value = null
    qc.invalidateQueries({ queryKey: ['api', 'v1', 'jobs'] })
    qc.invalidateQueries({ queryKey: ['api', 'v1', 'collect-sources'] })
  }
}

const detailId = ref<number | null>(null)
const detailOpen = ref(false)
function openJob(job: { id: number }) {
  detailId.value = job.id
  detailOpen.value = true
}
const resId = ref<number | null>(null)
const resOpen = ref(false)
function openResource(id: number) {
  resId.value = id
  resOpen.value = true
}

function summary(job: Job): string {
  const s = (job.stats ?? {}) as Record<string, number>
  return STAT_LABEL.filter(([k]) => k !== 'unchanged' && s[k])
    .map(([k, l]) => `${l} ${s[k]}`)
    .join('、') || (job.status === 'succeeded' ? '沒有變更' : '')
}
</script>

<template>
  <div class="page">
    <section class="card">
      <div class="card-head">
        <b>採集來源</b>
        <span class="muted">全部連本機模擬器（vcsim、Redfish Mockup、moto、模擬阿里雲），不需要任何真的帳號或金鑰</span>
      </div>
      <el-table v-loading="sources.isLoading.value" :data="sources.data.value?.results ?? []" size="small" data-testid="sources">
        <el-table-column label="名稱" prop="name" min-width="170" />
        <el-table-column label="類型" width="140">
          <template #default="{ row }">{{ SOURCE_KIND_LABEL[row.kind] }}</template>
        </el-table-column>
        <el-table-column label="位址" min-width="170">
          <template #default="{ row }"><span class="mono">{{ row.endpoint || '官方位址' }}</span></template>
        </el-table-column>
        <el-table-column label="資源數" prop="resource_count" width="80" align="right" />
        <el-table-column label="最近一次" min-width="240">
          <template #default="{ row }">
            <template v-if="row.last_job">
              <el-tag size="small" :type="JOB_STATUS_TAG[row.last_job.status]">{{ row.last_job.status_label }}</el-tag>
              <span class="muted"> {{ fmtTime(row.last_job.finished_at ?? row.last_job.created_at) }}</span>
              <el-link class="ml" type="primary" :underline="false" @click="openJob(row.last_job)">#{{ row.last_job.id }}</el-link>
            </template>
            <span v-else class="muted">還沒跑過</span>
          </template>
        </el-table-column>
        <el-table-column label="排程" width="90">
          <template #default="{ row }">{{ row.interval_minutes ? `${row.interval_minutes} 分鐘` : '手動' }}</template>
        </el-table-column>
        <el-table-column v-if="auth.can('job.run')" label="" width="120" align="right">
          <template #default="{ row }">
            <el-button
              size="small"
              type="primary"
              :icon="Refresh"
              :disabled="!row.enabled || (row.last_job && ACTIVE_JOB.has(row.last_job.status))"
              :loading="running === row.id"
              :data-testid="`run-source-${row.id}`"
              @click="runNow(row)"
              >立即採集</el-button
            >
          </template>
        </el-table-column>
      </el-table>
    </section>

    <section class="card">
      <div class="card-head">
        <b>任務</b>
        <span class="muted">失敗會自動重試 3 次；執行中的 worker 被中斷，任務會重新排隊</span>
      </div>
      <el-table :data="jobs.data.value?.results ?? []" size="small" data-testid="jobs" @row-click="openJob">
        <el-table-column label="#" prop="id" width="64" />
        <el-table-column label="來源" prop="source_name" min-width="160" />
        <el-table-column label="狀態" width="170">
          <template #default="{ row }">
            <el-tag size="small" :type="JOB_STATUS_TAG[row.status]">{{ row.status_label }}</el-tag>
            <el-progress v-if="row.status === 'running'" class="inline-bar" :percentage="row.progress" :show-text="false" :stroke-width="6" />
          </template>
        </el-table-column>
        <el-table-column label="結果" min-width="220">
          <template #default="{ row }">
            <span v-if="row.error" class="err">{{ row.error }}</span>
            <span v-else>{{ summary(row) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="次數" width="70">
          <template #default="{ row }">{{ row.attempts }}/{{ row.max_attempts }}</template>
        </el-table-column>
        <el-table-column label="觸發" width="120">
          <template #default="{ row }">{{ row.trigger_label }} · {{ row.requested_by_name ?? '系統' }}</template>
        </el-table-column>
        <el-table-column label="建立時間" width="130">
          <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
        </el-table-column>
      </el-table>
      <el-pagination
        v-model:current-page="page"
        class="pager"
        layout="total, prev, pager, next"
        :page-size="15"
        :total="jobs.data.value?.count ?? 0"
      />
    </section>

    <JobDetailDrawer v-model="detailOpen" :id="detailId" @open-resource="openResource" />
    <ResourceDetailDrawer v-model="resOpen" :id="resId" @navigate="openResource" />
  </div>
</template>

<style scoped>
.page {
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 16px;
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
  margin-bottom: 8px;
}
.muted {
  color: #6b7280;
  font-size: 12px;
}
.ml {
  margin-left: 6px;
}
.inline-bar {
  display: inline-block;
  width: 70px;
  margin-left: 8px;
  vertical-align: middle;
}
.err {
  color: #b91c1c;
}
.pager {
  margin-top: 10px;
  justify-content: flex-end;
}
:deep(.el-table__row) {
  cursor: pointer;
}
</style>
