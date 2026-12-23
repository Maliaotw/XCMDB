<script setup lang="ts">
import { useQueryClient } from '@tanstack/vue-query'
import { ElMessage } from 'element-plus'
import { computed, ref } from 'vue'

import {
  configRunsCancelCreate,
  configRunsPromoteCreate,
  configRunsRerunCreate,
  useConfigRunsRetrieve,
} from '@/api/generated/endpoints/config-runs/config-runs'
import { useConfigTemplatesVersionsList } from '@/api/generated/endpoints/config-templates/config-templates'
import { problemMessage } from '@/api/http'
import DiffView from '@/components/DiffView.vue'
import { useBusinessTree } from '@/composables/useBusinessTree'
import { useAuthStore } from '@/stores/auth'
import { CONFIG_ACTIVE, CONFIG_HOST_STATUS_TAG, CONFIG_RUN_STATUS_TAG, configStats, fmtTime } from '@/utils/labels'

const props = defineProps<{ id: number | null }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ open: [id: number] }>()

const auth = useAuthStore()
const tree = useBusinessTree()
const qc = useQueryClient()
const detail = useConfigRunsRetrieve(computed(() => props.id ?? 0), {
  query: {
    enabled: computed(() => open.value && props.id !== null),
    refetchInterval: (q) => (CONFIG_ACTIVE.includes(q.state.data?.status ?? '') ? 1500 : false),
  },
})
const run = computed(() => detail.data.value)
const finished = computed(() => !!run.value && ['succeeded', 'partial', 'failed'].includes(run.value.status))
const canPush = computed(() => !!run.value && auth.canOnNode('config.push', run.value.node, tree.ancestors))
const hasFailed = computed(() => !!run.value?.hosts.some((h) => h.status === 'failed' || h.status === 'unreachable'))

const versions = useConfigTemplatesVersionsList(computed(() => run.value?.template ?? 0), {
  query: { enabled: computed(() => open.value && !!run.value && canPush.value) },
})
const otherVersion = ref<number | null>(null)
const versionOptions = computed(() =>
  (versions.data.value ?? []).filter((v) => v.id !== run.value?.version).map((v) => ({ value: v.id, label: `v${v.number}${v.note ? `：${v.note}` : ''}` })),
)

async function act(kind: 'promote' | 'rerun-failed' | 'rerun-version' | 'cancel') {
  if (!run.value) return
  try {
    let next: { id: number } | null = null
    if (kind === 'promote') next = await configRunsPromoteCreate(run.value.id)
    if (kind === 'rerun-failed') next = await configRunsRerunCreate(run.value.id, { only_failed: true })
    if (kind === 'rerun-version' && otherVersion.value) next = await configRunsRerunCreate(run.value.id, { only_failed: false, version: otherVersion.value })
    if (kind === 'cancel') await configRunsCancelCreate(run.value.id)
    ElMessage.success({ promote: '已建立正式下發', 'rerun-failed': '已重跑失敗的主機', 'rerun-version': '已用這個版本重跑', cancel: '已取消' }[kind])
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'config-runs'] })
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'approvals'] })
    if (next) emit('open', next.id)
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}

function vars(v: unknown) {
  return JSON.stringify(v, null, 2)
}
</script>

<template>
  <el-drawer v-model="open" size="760px" :title="run ? `下發 #${run.id} ${run.template_name} v${run.version_number}` : '下發任務'">
    <div v-if="run" class="body" data-testid="config-run-detail">
      <el-descriptions :column="2" border size="small">
        <el-descriptions-item label="狀態">
          <el-tag :type="CONFIG_RUN_STATUS_TAG[run.status]" data-testid="run-status">{{ run.status_label }}</el-tag>
          <span v-if="CONFIG_ACTIVE.includes(run.status)" class="muted"> 背景執行中…</span>
        </el-descriptions-item>
        <el-descriptions-item label="方式">
          <el-tag :type="run.mode === 'check' ? 'info' : 'primary'" effect="plain">{{ run.mode_label }}</el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="目標" :span="2">{{ run.node_label }}（{{ run.host_count }} 台）</el-descriptions-item>
        <el-descriptions-item label="檔案">{{ run.dest || '系統帳號' }}</el-descriptions-item>
        <el-descriptions-item label="結果"><span data-testid="run-stats">{{ configStats(run.stats) }}</span></el-descriptions-item>
        <el-descriptions-item label="下發人">{{ run.requested_by_name }} · {{ fmtTime(run.created_at) }}</el-descriptions-item>
        <el-descriptions-item label="審批">
          <template v-if="run.needs_approval">{{ run.decided_by_name ?? '等待審批' }}</template>
          <template v-else>不需要</template>
        </el-descriptions-item>
        <el-descriptions-item v-if="run.parent" label="根據" :span="2">
          <el-link type="primary" @click="emit('open', run.parent)">下發 #{{ run.parent }}</el-link>
        </el-descriptions-item>
        <el-descriptions-item v-if="run.error" label="錯誤" :span="2"><span class="err">{{ run.error }}</span></el-descriptions-item>
      </el-descriptions>

      <div v-if="canPush" class="actions">
        <el-button v-if="run.mode === 'check' && finished" type="primary" data-testid="promote" @click="act('promote')">
          轉成正式下發
        </el-button>
        <el-button v-if="finished && hasFailed" type="warning" data-testid="rerun-failed" @click="act('rerun-failed')">重跑失敗的主機</el-button>
        <template v-if="finished && versionOptions.length">
          <el-select v-model="otherVersion" placeholder="換版本重跑（回滾）" size="default" style="width: 220px" data-testid="rerun-version-select">
            <el-option v-for="o in versionOptions" :key="o.value" :value="o.value" :label="o.label" />
          </el-select>
          <el-button :disabled="!otherVersion" data-testid="rerun-version" @click="act('rerun-version')">用這版重跑</el-button>
        </template>
        <el-button v-if="['awaiting_approval', 'queued'].includes(run.status)" data-testid="cancel-run" @click="act('cancel')">取消</el-button>
      </div>
      <el-alert v-if="run.status === 'awaiting_approval'" type="warning" :closable="false" show-icon>
        目標含正式環境（prod），要有審批權限的另一個人到「審批」核准後才會執行。
      </el-alert>

      <el-table :data="run.hosts" size="small" row-key="id" data-testid="run-hosts">
        <el-table-column type="expand">
          <template #default="{ row }">
            <div class="expand">
              <DiffView v-if="row.diff" :diff="row.diff" />
              <div v-else-if="row.status === 'ok'" class="muted">主機上已經是這個內容。</div>
              <div v-if="row.message" class="err">{{ row.message }}</div>
              <details>
                <summary class="muted">實際用到的變數</summary>
                <pre class="vars">{{ vars(row.variables) }}</pre>
              </details>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="主機" prop="name" min-width="190" />
        <el-table-column label="連線" prop="address" min-width="200" class-name="mono" />
        <el-table-column label="結果" width="110">
          <template #default="{ row }">
            <el-tag size="small" :type="CONFIG_HOST_STATUS_TAG[row.status]" :data-testid="`host-status-${row.name}`">{{ row.status_label }}</el-tag>
          </template>
        </el-table-column>
      </el-table>

      <div class="log-head">日誌</div>
      <pre class="log" data-testid="run-log">{{ run.log }}</pre>
    </div>
  </el-drawer>
</template>

<style scoped>
.body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.expand {
  padding: 4px 12px 8px 48px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.vars {
  font-size: 12px;
  background: #f8fafc;
  padding: 6px 8px;
  border-radius: 4px;
}
.log-head {
  font-weight: 600;
  font-size: 13px;
}
.log {
  background: #0f172a;
  color: #e2e8f0;
  padding: 10px;
  border-radius: 6px;
  font-size: 12px;
  white-space: pre-wrap;
  max-height: 260px;
  overflow: auto;
}
.muted {
  color: #6b7280;
  font-size: 12px;
}
.err {
  color: #dc2626;
  font-size: 12px;
  white-space: pre-wrap;
}
:deep(.mono) {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
}
</style>
