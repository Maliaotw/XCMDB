<script setup lang="ts">
import { useQueryClient } from '@tanstack/vue-query'
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, reactive, ref, watch } from 'vue'

import {
  configTemplatesVersionsCreate,
  useConfigTemplatesRetrieve,
  useConfigTemplatesVersionsList,
} from '@/api/generated/endpoints/config-templates/config-templates'
import { configVarsCreate, configVarsDestroy, configVarsPartialUpdate, useConfigVarsList } from '@/api/generated/endpoints/config-vars/config-vars'
import type { TemplateVars } from '@/api/generated/model'
import { problemMessage } from '@/api/http'
import { useBusinessTree } from '@/composables/useBusinessTree'
import { useAuthStore } from '@/stores/auth'
import { fmtTime } from '@/utils/labels'

const props = defineProps<{ id: number | null }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ push: [] }>()

const auth = useAuthStore()
const tree = useBusinessTree()
const qc = useQueryClient()
const enabled = computed(() => open.value && props.id !== null)
const tpl = useConfigTemplatesRetrieve(computed(() => props.id ?? 0), { query: { enabled } })
const versions = useConfigTemplatesVersionsList(computed(() => props.id ?? 0), { query: { enabled } })
const overrides = useConfigVarsList(computed(() => ({ template: props.id ?? 0, page_size: 100 })), { query: { enabled } })
const t = computed(() => tpl.data.value)
const latest = computed(() => versions.data.value?.[0])

// --- new version -----------------------------------------------------------------------------
const editing = ref(false)
const form = reactive({ content: '', dest: '', mode: '0644', validate: 'none', defaults: '{}', note: '' })
function startEdit() {
  const v = latest.value
  Object.assign(form, {
    content: v?.content ?? '',
    dest: v?.dest ?? '',
    mode: v?.mode ?? '0644',
    validate: v?.validate ?? 'none',
    defaults: JSON.stringify(v?.defaults ?? {}, null, 2),
    note: '',
  })
  editing.value = true
}
watch(open, (v) => {
  if (!v) editing.value = false
})
async function saveVersion() {
  if (!t.value) return
  let defaults: unknown
  try {
    defaults = JSON.parse(form.defaults || '{}')
  } catch {
    ElMessage.error('預設變數不是合法的 JSON')
    return
  }
  try {
    const v = await configTemplatesVersionsCreate(t.value.id, {
      content: form.content,
      dest: form.dest,
      mode: form.mode,
      validate: form.validate as 'none' | 'sshd',
      defaults,
      note: form.note,
    })
    ElMessage.success(`已存成 v${v.number}`)
    editing.value = false
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'config-templates'] })
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}

// --- overrides -------------------------------------------------------------------------------
const nodeTree = computed(() => tree.selectable('config.edit'))
const draft = reactive({ node: 0, values: '{}' })
async function addOverride() {
  if (!t.value || !draft.node) return
  try {
    await configVarsCreate({ template: t.value.id, node: draft.node, values: JSON.parse(draft.values || '{}') })
    draft.node = 0
    draft.values = '{}'
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'config-vars'] })
  } catch (err) {
    ElMessage.error(err instanceof SyntaxError ? '變數不是合法的 JSON' : problemMessage(err))
  }
}
async function editOverride(row: TemplateVars) {
  try {
    const answer = await ElMessageBox.prompt(`${row.scope_label} 的變數（JSON）`, '修改變數覆蓋', {
      inputValue: JSON.stringify(row.values ?? {}),
      confirmButtonText: '儲存',
      cancelButtonText: '取消',
    })
    await configVarsPartialUpdate(row.id, { values: JSON.parse(answer.value || '{}') })
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'config-vars'] })
  } catch (err) {
    if (err === 'cancel' || err === 'close') return
    ElMessage.error(err instanceof SyntaxError ? '變數不是合法的 JSON' : problemMessage(err))
  }
}
async function removeOverride(row: TemplateVars) {
  try {
    await configVarsDestroy(row.id)
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'config-vars'] })
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}
function canEditAt(row: TemplateVars) {
  return row.node ? auth.canOnNode('config.edit', row.node, tree.ancestors) : auth.can('config.edit')
}
const json = (v: unknown) => JSON.stringify(v ?? {}, null, 2)
</script>

<template>
  <el-drawer v-model="open" size="760px" :title="t ? `模板：${t.name}` : '配置模板'">
    <div v-if="t" class="body" data-testid="config-template-detail">
      <el-descriptions :column="2" border size="small">
        <el-descriptions-item label="代碼"><span class="mono">{{ t.code }}</span></el-descriptions-item>
        <el-descriptions-item label="類型">{{ t.kind_label }}</el-descriptions-item>
        <el-descriptions-item label="所屬">{{ t.node_label }}</el-descriptions-item>
        <el-descriptions-item label="最新版本">v{{ t.latest_version?.number ?? '—' }}</el-descriptions-item>
        <el-descriptions-item label="說明" :span="2">{{ t.description || '—' }}</el-descriptions-item>
      </el-descriptions>
      <div class="actions">
        <el-button v-if="t.can_push" type="primary" data-testid="template-push" @click="emit('push')">下發</el-button>
        <el-button v-if="t.can_edit && !editing" data-testid="template-new-version" @click="startEdit">出新版本</el-button>
      </div>

      <section v-if="editing" class="box" data-testid="version-form">
        <div class="head">新版本（從 v{{ latest?.number ?? 0 }} 改起；舊版本會留著，可以用來回滾）</div>
        <el-form label-width="96px" size="small">
          <template v-if="t.kind === 'file'">
            <el-form-item label="目的路徑"><el-input v-model="form.dest" placeholder="/etc/nginx/http.d/app.conf" /></el-form-item>
            <el-form-item label="權限"><el-input v-model="form.mode" style="width: 100px" /></el-form-item>
            <el-form-item label="寫入前檢查">
              <el-select v-model="form.validate" style="width: 220px">
                <el-option value="none" label="不檢查" />
                <el-option value="sshd" label="sshd -t（sshd 設定）" />
              </el-select>
            </el-form-item>
            <el-form-item label="內容（Jinja2）">
              <el-input v-model="form.content" type="textarea" :rows="12" class="mono" data-testid="version-content" />
            </el-form-item>
          </template>
          <el-form-item label="預設變數">
            <el-input v-model="form.defaults" type="textarea" :rows="5" class="mono" data-testid="version-defaults" />
          </el-form-item>
          <el-form-item label="這版改了什麼"><el-input v-model="form.note" data-testid="version-note" /></el-form-item>
          <el-form-item>
            <el-button type="primary" data-testid="version-save" @click="saveVersion">存成新版本</el-button>
            <el-button @click="editing = false">取消</el-button>
          </el-form-item>
        </el-form>
        <div class="muted">
          可以用的變數：預設變數和覆蓋的 key、<span class="mono">host.name</span>、<span class="mono">host.env</span>、
          <span class="mono">host.node_path</span>。模板在沙盒裡渲染，不能呼叫 lookup 或執行指令。
        </div>
      </section>

      <div class="head">版本</div>
      <el-collapse data-testid="versions">
        <el-collapse-item v-for="v in versions.data.value ?? []" :key="v.id" :name="v.id">
          <template #title>
            <b>v{{ v.number }}</b><span class="muted">&nbsp;{{ v.note || '' }} · {{ v.created_by_name ?? '系統' }} · {{ fmtTime(v.created_at) }}</span>
          </template>
          <div v-if="t.kind === 'file'" class="muted">寫到 <span class="mono">{{ v.dest }}</span>（{{ v.mode }}，{{ v.validate_label }}）</div>
          <pre v-if="t.kind === 'file'" class="code">{{ v.content }}</pre>
          <div class="muted">預設變數</div>
          <pre class="code">{{ json(v.defaults) }}</pre>
        </el-collapse-item>
      </el-collapse>

      <div class="head">變數覆蓋 <span class="muted">（預設值 → 業務線 → 服務 → 環境 → 主機，越後面越優先）</span></div>
      <el-table :data="overrides.data.value?.results ?? []" size="small" data-testid="overrides">
        <el-table-column label="範圍" prop="scope_label" min-width="220" />
        <el-table-column label="變數" min-width="260">
          <template #default="{ row }"><span class="mono">{{ JSON.stringify(row.values) }}</span></template>
        </el-table-column>
        <el-table-column width="120">
          <template #default="{ row }">
            <template v-if="canEditAt(row)">
              <el-button link type="primary" @click="editOverride(row)">改</el-button>
              <el-button link type="danger" @click="removeOverride(row)">刪</el-button>
            </template>
          </template>
        </el-table-column>
      </el-table>
      <div v-if="auth.can('config.edit')" class="add">
        <el-tree-select v-model="draft.node" :data="nodeTree" check-strictly default-expand-all :render-after-expand="false" placeholder="業務線節點" style="width: 220px" size="small" />
        <el-input v-model="draft.values" size="small" class="mono" placeholder='{"client_max_body_size": "20m"}' style="flex: 1" />
        <el-button size="small" :disabled="!draft.node" @click="addOverride">新增覆蓋</el-button>
      </div>
    </div>
  </el-drawer>
</template>

<style scoped>
.body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.actions,
.add {
  display: flex;
  gap: 8px;
}
.head {
  font-weight: 600;
  font-size: 13px;
}
.box {
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  padding: 10px;
}
.code {
  background: #f8fafc;
  border-radius: 4px;
  padding: 8px;
  font-size: 12px;
  white-space: pre-wrap;
}
.muted {
  color: #6b7280;
  font-size: 12px;
  font-weight: normal;
}
.mono,
:deep(.mono textarea),
:deep(.mono input) {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
}
</style>
