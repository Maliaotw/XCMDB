<script setup lang="ts">
import { Plus } from '@element-plus/icons-vue'
import { keepPreviousData, useQueryClient } from '@tanstack/vue-query'
import { ElMessage } from 'element-plus'
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useConfigHostsList } from '@/api/generated/endpoints/config-hosts/config-hosts'
import { useConfigRunsList } from '@/api/generated/endpoints/config-runs/config-runs'
import { configTemplatesCreate, useConfigTemplatesList } from '@/api/generated/endpoints/config-templates/config-templates'
import type { ConfigTemplate } from '@/api/generated/model'
import { problemMessage } from '@/api/http'
import ConfigPushDialog from '@/components/ConfigPushDialog.vue'
import ConfigRunDrawer from '@/components/ConfigRunDrawer.vue'
import ConfigTemplateDrawer from '@/components/ConfigTemplateDrawer.vue'
import { useBusinessTree } from '@/composables/useBusinessTree'
import { useAuthStore } from '@/stores/auth'
import { CONFIG_ACTIVE, CONFIG_RUN_STATUS_TAG, configStats, fmtTime } from '@/utils/labels'

const auth = useAuthStore()
const tree = useBusinessTree()
const qc = useQueryClient()
const route = useRoute()
const router = useRouter()
const tab = ref<'runs' | 'templates' | 'hosts'>((route.query.tab as 'runs' | 'templates' | 'hosts') ?? 'runs')
watch(tab, (t) => router.replace({ query: { ...route.query, tab: t } }))

// runs
const page = ref(1)
const runParams = computed(() => ({ page: page.value, page_size: 15 }))
const runs = useConfigRunsList(runParams, {
  query: {
    placeholderData: keepPreviousData,
    refetchInterval: (q) => (q.state.data?.results.some((r) => CONFIG_ACTIVE.includes(r.status)) ? 2000 : false),
  },
})
const runId = ref<number | null>(Number(route.query.run) || null)
const runOpen = ref(runId.value !== null)
function openRun(id: number) {
  runId.value = id
  runOpen.value = true
}

// templates
const templates = useConfigTemplatesList(computed(() => ({ page_size: 100 })), { query: { placeholderData: keepPreviousData } })
const tplId = ref<number | null>(null)
const tplOpen = ref(false)
function openTemplate(row: ConfigTemplate) {
  tplId.value = row.id
  tplOpen.value = true
}
const pushing = ref<ConfigTemplate | null>(null)
const pushOpen = ref(false)
function push(row: ConfigTemplate) {
  pushing.value = row
  pushOpen.value = true
}
function pushFromDrawer() {
  const row = templates.data.value?.results.find((t) => t.id === tplId.value)
  if (row) {
    tplOpen.value = false
    push(row)
  }
}

const newOpen = ref(false)
const newForm = reactive({ name: '', code: '', kind: 'file' as 'file' | 'users', node: null as number | null, description: '' })
const editableNodes = computed(() => tree.selectable('config.edit'))
async function createTemplate() {
  try {
    const t = await configTemplatesCreate({ ...newForm, node: newForm.node || null })
    ElMessage.success('模板已建立，接著出第一個版本')
    newOpen.value = false
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'config-templates'] })
    openTemplate(t)
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}

// hosts
const hosts = useConfigHostsList(computed(() => ({ page_size: 200 })), { query: { enabled: computed(() => tab.value === 'hosts') } })
</script>

<template>
  <div class="page">
    <section class="card">
      <div class="card-head">
        <b>配置下發</b>
        <span class="muted">主機清單從 CMDB 依業務線產生；先 dry-run 看每台的差異，正式環境下發要審批；用舊版本重跑就是回滾</span>
      </div>
      <el-tabs v-model="tab">
        <el-tab-pane label="下發任務" name="runs">
          <el-table v-loading="runs.isLoading.value" :data="runs.data.value?.results ?? []" size="small" data-testid="config-runs" @row-click="(r: { id: number }) => openRun(r.id)">
            <el-table-column label="#" prop="id" width="60" />
            <el-table-column label="模板" min-width="170">
              <template #default="{ row }">{{ row.template_name }} <span class="muted">v{{ row.version_number }}</span></template>
            </el-table-column>
            <el-table-column label="目標" prop="node_label" min-width="200" />
            <el-table-column label="方式" width="110">
              <template #default="{ row }"><el-tag size="small" effect="plain" :type="row.mode === 'check' ? 'info' : 'primary'">{{ row.mode === 'check' ? 'dry-run' : '正式' }}</el-tag></template>
            </el-table-column>
            <el-table-column label="狀態" width="100">
              <template #default="{ row }"><el-tag size="small" :type="CONFIG_RUN_STATUS_TAG[row.status]">{{ row.status_label }}</el-tag></template>
            </el-table-column>
            <el-table-column label="結果" min-width="170">
              <template #default="{ row }">{{ configStats(row.stats) }}</template>
            </el-table-column>
            <el-table-column label="下發人" prop="requested_by_name" width="140" />
            <el-table-column label="建立時間" width="120">
              <template #default="{ row }">{{ fmtTime(row.created_at) }}</template>
            </el-table-column>
          </el-table>
          <el-pagination v-model:current-page="page" class="pager" layout="total, prev, pager, next" :page-size="15" :total="runs.data.value?.count ?? 0" />
        </el-tab-pane>

        <el-tab-pane label="模板" name="templates">
          <div class="bar">
            <el-button v-if="auth.can('config.edit')" :icon="Plus" size="small" data-testid="new-template" @click="newOpen = true">新增模板</el-button>
          </div>
          <el-table :data="templates.data.value?.results ?? []" size="small" data-testid="config-templates" @row-click="openTemplate">
            <el-table-column label="模板" prop="name" min-width="160" />
            <el-table-column label="類型" prop="kind_label" width="140" />
            <el-table-column label="所屬" prop="node_label" min-width="160" />
            <el-table-column label="最新版本" width="200">
              <template #default="{ row }">
                <template v-if="row.latest_version">v{{ row.latest_version.number }} <span class="muted">{{ row.latest_version.note }}</span></template>
                <span v-else class="muted">還沒有版本</span>
              </template>
            </el-table-column>
            <el-table-column label="說明" prop="description" min-width="260" show-overflow-tooltip />
            <el-table-column width="90">
              <template #default="{ row }">
                <el-button v-if="row.can_push && row.latest_version" link type="primary" :data-testid="`push-${row.code}`" @click.stop="push(row)">下發</el-button>
              </template>
            </el-table-column>
          </el-table>
        </el-tab-pane>

        <el-tab-pane label="可下發主機" name="hosts">
          <el-table v-loading="hosts.isLoading.value" :data="hosts.data.value?.results ?? []" size="small" data-testid="config-hosts">
            <el-table-column label="主機" prop="resource_name" min-width="200" />
            <el-table-column label="業務線" prop="node_label" min-width="220" />
            <el-table-column label="SSH" min-width="200">
              <template #default="{ row }"><span class="mono">{{ row.user }}@{{ row.address || row.resource_ip }}:{{ row.port }}</span></template>
            </el-table-column>
            <el-table-column label="允許下發" width="100">
              <template #default="{ row }"><el-tag size="small" :type="row.enabled ? 'success' : 'info'">{{ row.enabled ? '是' : '停用' }}</el-tag></template>
            </el-table-column>
          </el-table>
          <div class="muted hint">SSH 金鑰只放在 worker 上（compose 的 ssh-key 服務產生），資料庫只存帳號、位址和埠。</div>
        </el-tab-pane>
      </el-tabs>
    </section>

    <ConfigPushDialog v-model="pushOpen" :template="pushing" @created="(id) => { tab = 'runs'; openRun(id) }" />
    <ConfigRunDrawer v-model="runOpen" :id="runId" @open="openRun" />
    <ConfigTemplateDrawer v-model="tplOpen" :id="tplId" @push="pushFromDrawer" />

    <el-dialog v-model="newOpen" title="新增模板" width="480px">
      <el-form label-width="80px">
        <el-form-item label="名稱"><el-input v-model="newForm.name" /></el-form-item>
        <el-form-item label="代碼"><el-input v-model="newForm.code" placeholder="小寫英數字和 -，例如 logrotate-app" /></el-form-item>
        <el-form-item label="類型">
          <el-radio-group v-model="newForm.kind">
            <el-radio value="file">設定檔（Jinja2）</el-radio>
            <el-radio value="users">系統使用者</el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="所屬">
          <el-tree-select v-model="newForm.node" :data="editableNodes" check-strictly clearable default-expand-all :render-after-expand="false" placeholder="留空＝平台共用（要公司層級權限）" style="width: 100%" />
        </el-form-item>
        <el-form-item label="說明"><el-input v-model="newForm.description" type="textarea" :rows="2" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="newOpen = false">取消</el-button>
        <el-button type="primary" :disabled="!newForm.name || !newForm.code" @click="createTemplate">建立</el-button>
      </template>
    </el-dialog>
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
  margin-bottom: 4px;
}
.bar {
  margin-bottom: 8px;
}
.muted {
  color: #6b7280;
  font-size: 12px;
}
.hint {
  margin-top: 8px;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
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
