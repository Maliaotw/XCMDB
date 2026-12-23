<script setup lang="ts">
import { useQueryClient } from '@tanstack/vue-query'
import { ElMessage } from 'element-plus'
import { computed, reactive, ref, watch } from 'vue'

import { useClustersList } from '@/api/generated/endpoints/clusters/clusters'
import { vmRequestsCreate, vmRequestsPartialUpdate, vmRequestsSubmitCreate } from '@/api/generated/endpoints/vm-requests/vm-requests'
import type { VMRequest, VMRequestRequest } from '@/api/generated/model'
import { problemMessage } from '@/api/http'
import { useBusinessTree } from '@/composables/useBusinessTree'
import { useAuthStore } from '@/stores/auth'
import { GUEST_OS_OPTIONS } from '@/utils/labels'

/** 新增或修改草稿. `draft` set = editing that draft. */
const props = defineProps<{ draft?: VMRequest | null }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ saved: [id: number] }>()

const tree = useBusinessTree()
const auth = useAuthStore()
const clusters = useClustersList({ page_size: 200 })
const qc = useQueryClient()

const blank = (): VMRequestRequest => ({
  node: 0,
  cluster: 0,
  name: '',
  cpu: 2,
  memory_gb: 4,
  disk_gb: 60,
  network: 'VM Network',
  os: 'ubuntu-24.04',
  reason: '',
})
const form = reactive<VMRequestRequest>(blank())
const saving = ref(false)

// The first environment the user may request in (the 支付 ops lands on 支付 API / prod).
const firstEnvId = computed(
  () => [...tree.flat.value.values()].find((n) => n.kind === 'env' && auth.canOnNode('vm.request', n.id, tree.ancestors))?.id ?? 0,
)
// On a slow host the tree or the permissions can arrive after the dialog opened: fill the node then.
watch(firstEnvId, (id) => {
  if (open.value && !form.node && !props.draft) form.node = id
})

watch(open, (isOpen) => {
  if (!isOpen) return
  Object.assign(form, blank())
  form.node = firstEnvId.value
  if (props.draft) {
    const d = props.draft
    Object.assign(form, {
      node: d.node,
      cluster: d.cluster,
      name: d.name,
      cpu: d.cpu,
      memory_gb: d.memory_gb,
      disk_gb: d.disk_gb,
      network: d.network,
      os: d.os,
      reason: d.reason,
    })
  }
})

/** Only 環境 nodes where the user may request VMs are selectable. */
const treeData = computed(() => {
  const all = tree.selectable('vm.request') as { value: number; disabled: boolean; children: unknown[] }[]
  const envOnly = (list: typeof all): typeof all =>
    list.map((n) => ({
      ...n,
      disabled: n.disabled || tree.flat.value.get(n.value)?.kind !== 'env',
      children: envOnly(n.children as typeof all),
    }))
  return envOnly(all)
})

async function save(submit: boolean) {
  if (!form.node || !form.cluster) {
    ElMessage.warning(!form.node ? '請選擇要申請的環境' : '請選擇叢集')
    return
  }
  saving.value = true
  try {
    const body = { ...form }
    const saved = props.draft ? await vmRequestsPartialUpdate(props.draft.id, body) : await vmRequestsCreate(body)
    if (submit) await vmRequestsSubmitCreate(saved.id)
    ElMessage.success(submit ? '已送出，等待核准' : '已存成草稿')
    open.value = false
    emit('saved', saved.id)
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'vm-requests'] })
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'approvals'] })
  } catch (err) {
    ElMessage.error(problemMessage(err))
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <el-dialog v-model="open" :title="draft ? `修改草稿 #${draft.id}` : '申請 VM'" width="560px">
    <el-form label-width="110px" data-testid="vm-request-form">
      <el-form-item label="業務線（環境）" required>
        <el-tree-select
          v-model="form.node"
          :data="treeData"
          check-strictly
          default-expand-all
          placeholder="選到 prod 或 staging"
          style="width: 100%"
          data-testid="vmr-node"
        />
      </el-form-item>
      <el-form-item label="叢集" required>
        <el-select v-model="form.cluster" filterable style="width: 100%" placeholder="選一個叢集" data-testid="vmr-cluster">
          <el-option
            v-for="c in clusters.data.value?.results ?? []"
            :key="c.id"
            :label="`${c.vcenter_name} / ${c.name}`"
            :value="c.id"
          />
        </el-select>
      </el-form-item>
      <el-form-item label="VM 名稱" required>
        <el-input v-model="form.name" placeholder="小寫英數字和 -，例如 pay-api-prod-03" data-testid="vmr-name" />
      </el-form-item>
      <el-form-item label="規格">
        <div class="spec">
          <el-input-number v-model="form.cpu" :min="1" :max="32" size="small" /> vCPU
          <el-input-number v-model="form.memory_gb" :min="1" :max="256" size="small" /> GB 記憶體
          <el-input-number v-model="form.disk_gb" :min="10" :max="2048" :step="10" size="small" /> GB 磁碟
        </div>
      </el-form-item>
      <el-form-item label="網段">
        <el-input v-model="form.network" placeholder="vCenter 的 Port Group 名稱" />
      </el-form-item>
      <el-form-item label="作業系統">
        <el-select v-model="form.os" style="width: 100%">
          <el-option v-for="o in GUEST_OS_OPTIONS" :key="o.value" :label="o.label" :value="o.value" />
        </el-select>
      </el-form-item>
      <el-form-item label="用途">
        <el-input v-model="form.reason" type="textarea" :rows="2" placeholder="給審批人看的說明" />
      </el-form-item>
      <p class="muted">核准後由背景任務建機：叢集是 vCenter 採集來源採到的（本機是 vcsim），就真的在 vCenter 建；否則模擬。</p>
    </el-form>
    <template #footer>
      <el-button @click="open = false">取消</el-button>
      <el-button :loading="saving" data-testid="vmr-save-draft" @click="save(false)">存草稿</el-button>
      <el-button type="primary" :loading="saving" data-testid="vmr-submit" @click="save(true)">送出申請</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.spec {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}
.muted {
  color: #6b7280;
  font-size: 12px;
  margin: 0;
}
</style>
