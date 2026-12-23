<script setup lang="ts">
import { useQueryClient } from '@tanstack/vue-query'
import { ElMessage } from 'element-plus'
import { computed } from 'vue'

import { useChangesList } from '@/api/generated/endpoints/changes/changes'
import { useJobsCancelCreate, useJobsRetrieve } from '@/api/generated/endpoints/jobs/jobs'
import ChangeList from '@/components/ChangeList.vue'
import { useAuthStore } from '@/stores/auth'
import { ACTIVE_JOB, JOB_STATUS_TAG, STAT_LABEL, fmtTime } from '@/utils/labels'

const props = defineProps<{ id: number | null }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ (e: 'open-resource', id: number): void }>()

const auth = useAuthStore()
const qc = useQueryClient()
const id = computed(() => props.id ?? 0)
const enabled = computed(() => !!props.id && open.value)
const job = useJobsRetrieve(id, {
  query: {
    enabled,
    refetchInterval: (q) => (q.state.data && ACTIVE_JOB.has(q.state.data.status) ? 1500 : false),
  },
})
const changeParams = computed(() => ({ job: id.value, page_size: 100 }))
const changes = useChangesList(changeParams, {
  query: { enabled: computed(() => enabled.value && job.data.value?.status === 'succeeded') },
})

const cancel = useJobsCancelCreate()
async function doCancel() {
  await cancel.mutateAsync({ id: id.value })
  ElMessage.success('已送出取消')
  qc.invalidateQueries({ queryKey: ['api', 'v1', 'jobs'] })
  job.refetch()
}
const stats = computed(() => (job.data.value?.stats ?? {}) as Record<string, number>)
</script>

<template>
  <el-drawer v-model="open" size="620px" :title="job.data.value ? `任務 #${job.data.value.id} · ${job.data.value.source_name}` : '任務'" destroy-on-close>
    <div v-if="job.data.value" data-testid="job-detail">
      <el-descriptions :column="2" border size="small">
        <el-descriptions-item label="狀態">
          <el-tag :type="JOB_STATUS_TAG[job.data.value.status]" data-testid="job-status">{{ job.data.value.status_label }}</el-tag>
          <span v-if="job.data.value.cancel_requested && ACTIVE_JOB.has(job.data.value.status)" class="muted">（取消中）</span>
        </el-descriptions-item>
        <el-descriptions-item label="執行次數">{{ job.data.value.attempts }} / {{ job.data.value.max_attempts }}</el-descriptions-item>
        <el-descriptions-item label="觸發">{{ job.data.value.trigger_label }} · {{ job.data.value.requested_by_name ?? '系統' }}</el-descriptions-item>
        <el-descriptions-item label="建立">{{ fmtTime(job.data.value.created_at) }}</el-descriptions-item>
        <el-descriptions-item label="開始">{{ fmtTime(job.data.value.started_at) }}</el-descriptions-item>
        <el-descriptions-item label="結束">{{ fmtTime(job.data.value.finished_at) }}</el-descriptions-item>
      </el-descriptions>
      <el-progress v-if="ACTIVE_JOB.has(job.data.value.status)" class="bar" :percentage="job.data.value.progress" :stroke-width="10" />
      <el-alert v-if="job.data.value.error" class="bar" type="error" :closable="false" :title="job.data.value.error" show-icon />
      <div v-if="job.data.value.status === 'succeeded'" class="stats" data-testid="job-stats">
        <div v-for="[k, label] in STAT_LABEL" :key="k" class="stat">
          <div class="num">{{ stats[k] ?? 0 }}</div>
          <div class="muted">{{ label }}</div>
        </div>
      </div>
      <el-button
        v-if="ACTIVE_JOB.has(job.data.value.status) && auth.can('job.run') && !job.data.value.cancel_requested"
        type="warning"
        plain
        :loading="cancel.isPending.value"
        @click="doCancel"
        >取消任務</el-button
      >
      <h4>日誌</h4>
      <pre class="log" data-testid="job-log">{{ job.data.value.log }}</pre>
      <template v-if="job.data.value.status === 'succeeded'">
        <h4>這次的變更（{{ changes.data.value?.count ?? 0 }}）<span class="muted">只列出你範圍內的資源</span></h4>
        <ChangeList :rows="changes.data.value?.results ?? []" @open-resource="(rid) => emit('open-resource', rid)" />
      </template>
    </div>
  </el-drawer>
</template>

<style scoped>
.bar {
  margin-top: 12px;
}
.stats {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: 8px;
  margin: 14px 0;
}
.stat {
  background: #f8fafc;
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  text-align: center;
  padding: 8px 4px;
}
.num {
  font-size: 20px;
  font-weight: 700;
}
.log {
  background: #0f172a;
  color: #e2e8f0;
  padding: 10px 12px;
  border-radius: 6px;
  font-size: 12px;
  max-height: 220px;
  overflow: auto;
  white-space: pre-wrap;
}
.muted {
  color: #6b7280;
  font-size: 12px;
  font-weight: normal;
  margin-left: 6px;
}
h4 {
  margin: 18px 0 8px;
}
</style>
