<script setup lang="ts">
import { useQueryClient } from '@tanstack/vue-query'
import { ElMessage } from 'element-plus'
import { computed, reactive, ref, watch } from 'vue'

import { configRunsCreate, configRunsPreviewCreate } from '@/api/generated/endpoints/config-runs/config-runs'
import { useConfigTemplatesVersionsList } from '@/api/generated/endpoints/config-templates/config-templates'
import type { ConfigTemplate, RunPreview } from '@/api/generated/model'
import { problemMessage } from '@/api/http'
import { useBusinessTree } from '@/composables/useBusinessTree'

const props = defineProps<{ template: ConfigTemplate | null }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ created: [id: number] }>()

const tree = useBusinessTree()
const qc = useQueryClient()
const form = reactive({ version: 0, node: 0, mode: 'check' as 'check' | 'apply' })
const preview = ref<RunPreview | null>(null)
const saving = ref(false)

const versions = useConfigTemplatesVersionsList(computed(() => props.template?.id ?? 0), {
  query: { enabled: computed(() => open.value && !!props.template) },
})
watch(
  () => [open.value, versions.data.value] as const,
  ([isOpen, list]) => {
    if (isOpen && list?.length && !list.some((v) => v.id === form.version)) form.version = list[0]!.id
  },
)
watch(open, (v) => {
  if (v) {
    preview.value = null
    form.mode = 'check'
  }
})

/** Only nodes where the user may push, and only inside a line template's own line. */
const treeData = computed(() => {
  const own = props.template?.node ?? null
  const inside = (id: number) => own === null || id === own || tree.ancestors(id).includes(own)
  const mark = (list: { value: number; disabled: boolean; children: unknown[] }[]): unknown[] =>
    list.map((n) => ({ ...n, disabled: n.disabled || !inside(n.value), children: mark(n.children as typeof list) }))
  return mark(tree.selectable('config.push') as { value: number; disabled: boolean; children: unknown[] }[])
})

const body = computed(() => ({ version: form.version, node: form.node, mode: form.mode }))
watch(body, async (b) => {
  preview.value = null
  if (!open.value || !b.version || !b.node) return
  try {
    preview.value = await configRunsPreviewCreate(b)
  } catch {
    preview.value = null
  }
})

async function submit() {
  saving.value = true
  try {
    const run = await configRunsCreate(body.value)
    ElMessage.success(run.status === 'awaiting_approval' ? '已送出，等待審批' : form.mode === 'check' ? '已開始 dry-run' : '已開始下發')
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'config-runs'] })
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'approvals'] })
    open.value = false
    emit('created', run.id)
  } catch (err) {
    ElMessage.error(problemMessage(err))
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <el-dialog v-model="open" :title="`下發：${template?.name ?? ''}`" width="560px" data-testid="config-push-dialog">
    <el-form label-width="96px">
      <el-form-item label="版本">
        <el-select v-model="form.version" style="width: 100%" data-testid="push-version">
          <el-option v-for="v in versions.data.value ?? []" :key="v.id" :value="v.id" :label="`v${v.number}${v.note ? `：${v.note}` : ''}`" />
        </el-select>
      </el-form-item>
      <el-form-item label="目標業務線">
        <el-tree-select
          v-model="form.node"
          :data="treeData"
          check-strictly
          default-expand-all
          :render-after-expand="false"
          placeholder="選業務線、服務或環境"
          style="width: 100%"
          data-testid="push-node"
        />
      </el-form-item>
      <el-form-item label="方式">
        <el-radio-group v-model="form.mode" data-testid="push-mode">
          <el-radio value="check">dry-run（只看差異，不改主機）</el-radio>
          <el-radio value="apply">正式下發</el-radio>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="preview" label="會下發到">
        <div data-testid="push-preview">
          <b>{{ preview.host_count }} 台</b>
          <span class="muted">：{{ preview.hosts.slice(0, 6).join('、') }}{{ preview.hosts.length > 6 ? '…' : '' }}</span>
          <el-alert v-if="preview.needs_approval" type="warning" :closable="false" show-icon class="warn" title="含正式環境（prod）：送出後要等審批" />
          <el-alert v-if="preview.host_count === 0" type="info" :closable="false" show-icon class="warn" title="這個範圍沒有可下發的主機" />
        </div>
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="open = false">取消</el-button>
      <el-button type="primary" :loading="saving" :disabled="!preview?.host_count" data-testid="push-submit" @click="submit">
        {{ form.mode === 'check' ? '開始 dry-run' : preview?.needs_approval ? '送出審批' : '開始下發' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.muted {
  color: #6b7280;
  font-size: 12px;
}
.warn {
  margin-top: 6px;
}
</style>
