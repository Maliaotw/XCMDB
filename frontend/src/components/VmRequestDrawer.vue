<script setup lang="ts">
import { useQueryClient } from '@tanstack/vue-query'
import { ElMessage } from 'element-plus'
import { computed } from 'vue'

import {
  useVmRequestsRetrieve,
  vmRequestsRetryCreate,
  vmRequestsSubmitCreate,
  vmRequestsWithdrawCreate,
} from '@/api/generated/endpoints/vm-requests/vm-requests'
import type { VMRequestDetail } from '@/api/generated/model'
import { problemMessage } from '@/api/http'
import { useBusinessTree } from '@/composables/useBusinessTree'
import { useAuthStore } from '@/stores/auth'
import { VM_REQUEST_STATUS_TAG, VM_REQUEST_STEP, fmtTime } from '@/utils/labels'

const props = defineProps<{ id: number | null }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ edit: [req: VMRequestDetail]; 'open-resource': [id: number] }>()

const auth = useAuthStore()
const tree = useBusinessTree()
const qc = useQueryClient()
const enabled = computed(() => open.value && props.id !== null)
const detail = useVmRequestsRetrieve(computed(() => props.id ?? 0), {
  query: {
    enabled,
    // Keep watching while the worker builds the VM.
    refetchInterval: (q) => (q.state.data?.status === 'provisioning' ? 1500 : false),
  },
})
const req = computed(() => detail.data.value)

const mine = computed(() => req.value?.requester === auth.me?.id)
const canDecide = computed(() => !!req.value && auth.canOnNode('approval.decide', req.value.node, tree.ancestors))
const failedStep = computed(() => (req.value && ['failed', 'rejected', 'withdrawn'].includes(req.value.status) ? 'error' : 'process'))

async function act(kind: 'submit' | 'withdraw' | 'retry') {
  if (!req.value) return
  const call = { submit: vmRequestsSubmitCreate, withdraw: vmRequestsWithdrawCreate, retry: vmRequestsRetryCreate }[kind]
  try {
    await call(req.value.id)
    ElMessage.success({ submit: '已送出', withdraw: '已撤回', retry: '已重新開始佈建' }[kind])
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'vm-requests'] })
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'approvals'] })
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}
</script>

<template>
  <el-drawer v-model="open" size="520px" :title="req ? `VM 申請 #${req.id} ${req.name}` : 'VM 申請'">
    <div v-if="req" class="body" data-testid="vm-request-detail">
      <el-steps :active="VM_REQUEST_STEP[req.status]" :process-status="failedStep" finish-status="success" align-center>
        <el-step title="草稿" />
        <el-step :title="req.status === 'rejected' ? '已駁回' : req.status === 'withdrawn' ? '已撤回' : '待核准'" />
        <el-step :title="req.status === 'failed' ? '佈建失敗' : '佈建中'" />
        <el-step title="完成" />
      </el-steps>

      <el-descriptions :column="1" border size="small" class="desc">
        <el-descriptions-item label="狀態">
          <el-tag :type="VM_REQUEST_STATUS_TAG[req.status]" data-testid="vmr-status">{{ req.status_label }}</el-tag>
          <span v-if="req.status === 'provisioning'" class="muted"> 背景任務建機中…</span>
        </el-descriptions-item>
        <el-descriptions-item label="業務線">{{ req.node_label }}</el-descriptions-item>
        <el-descriptions-item label="叢集">{{ req.cluster_name }}</el-descriptions-item>
        <el-descriptions-item label="規格">{{ req.cpu }} vCPU / {{ req.memory_gb }} GB / {{ req.disk_gb }} GB · {{ req.os_label }}</el-descriptions-item>
        <el-descriptions-item label="網段">{{ req.network }}</el-descriptions-item>
        <el-descriptions-item label="用途">{{ req.reason || '—' }}</el-descriptions-item>
        <el-descriptions-item label="申請人">{{ req.requester_name }} · {{ fmtTime(req.submitted_at ?? req.created_at) }}</el-descriptions-item>
        <el-descriptions-item v-if="req.decided_by_name" label="審批">
          {{ req.decided_by_name }}<span v-if="req.decision_comment">：{{ req.decision_comment }}</span>
        </el-descriptions-item>
        <el-descriptions-item v-if="req.provisioner" label="佈建方式">{{ req.provisioner_label }}</el-descriptions-item>
        <el-descriptions-item v-if="req.vm" label="建出的 VM">
          <el-link type="primary" data-testid="vmr-vm-link" @click="emit('open-resource', req.vm)">{{ req.name }}</el-link>
          <div class="mono muted">{{ req.vm_uuid }}</div>
        </el-descriptions-item>
        <el-descriptions-item v-if="req.error" label="失敗原因"><span class="err">{{ req.error }}</span></el-descriptions-item>
      </el-descriptions>

      <div class="actions">
        <template v-if="mine && req.status === 'draft'">
          <el-button @click="emit('edit', req)">修改</el-button>
          <el-button type="primary" @click="act('submit')">送出</el-button>
        </template>
        <el-button v-if="mine && ['draft', 'pending'].includes(req.status)" data-testid="vmr-withdraw" @click="act('withdraw')">撤回</el-button>
        <el-button v-if="canDecide && req.status === 'failed'" type="warning" data-testid="vmr-retry" @click="act('retry')">重試佈建</el-button>
      </div>

      <div class="log-head">佈建日誌</div>
      <pre class="log" data-testid="vmr-log">{{ req.log || '（還沒有）' }}</pre>
    </div>
  </el-drawer>
</template>

<style scoped>
.body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.desc {
  margin-top: 4px;
}
.actions {
  display: flex;
  gap: 8px;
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
  margin: 0;
  max-height: 240px;
  overflow: auto;
}
.muted {
  color: #6b7280;
  font-size: 12px;
}
.mono {
  font-family: ui-monospace, monospace;
  word-break: break-all;
}
.err {
  color: #b91c1c;
}
</style>
