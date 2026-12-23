<script setup lang="ts">
import { Plus } from '@element-plus/icons-vue'
import { useQueryClient } from '@tanstack/vue-query'
import { ElMessage } from 'element-plus'
import { computed, reactive, ref } from 'vue'

import { meTokensCreate, meTokensRevoke, useMeTokensList } from '@/api/generated/endpoints/me/me'
import { usePermissionsList } from '@/api/generated/endpoints/permissions/permissions'
import { problemMessage } from '@/api/http'
import { useBusinessTree } from '@/composables/useBusinessTree'
import { useAuthStore } from '@/stores/auth'
import { fmtTime } from '@/utils/labels'

const auth = useAuthStore()
const tree = useBusinessTree()
const qc = useQueryClient()
const tokens = useMeTokensList()
const perms = usePermissionsList(undefined, { query: { enabled: computed(() => auth.can('rbac.view')) } })
const permName = computed(() => new Map((perms.data.value ?? []).map((p) => [p.code, p.name])))
const myCodes = computed(() => auth.perms?.codes ?? [])

const open = ref(false)
const form = reactive({ name: '', codes: ['resource.view'] as string[], node: null as number | null, expires_in_days: 30 })
const shown = ref<string | null>(null)
const nodeTree = computed(() => tree.selectable('business.view'))

async function create() {
  try {
    const created = await meTokensCreate({ ...form })
    shown.value = created.token
    open.value = false
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'me', 'tokens'] })
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}
async function revoke(id: number) {
  try {
    await meTokensRevoke(id)
    ElMessage.success('已撤銷')
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'me', 'tokens'] })
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}
async function copy() {
  if (shown.value) await navigator.clipboard?.writeText(shown.value)
  ElMessage.success('已複製')
}
</script>

<template>
  <div class="page">
    <section class="card">
      <div class="card-head">
        <b>我的 API Token</b>
        <span class="muted">給腳本用：<code>Authorization: Token xcmdb_…</code>。Token 不會比你的權限多，只能用建立時選的權限碼，可再限定業務線；會過期，也不能拿來建新的 Token。</span>
        <div class="grow" />
        <el-button type="primary" size="small" :icon="Plus" data-testid="new-token" @click="open = true">建立 Token</el-button>
      </div>
      <el-alert v-if="shown" type="success" :closable="true" show-icon class="shown" title="Token 只會顯示這一次，請現在存好" @close="shown = null">
        <code class="token" data-testid="token-value">{{ shown }}</code>
        <el-button size="small" link type="primary" @click="copy">複製</el-button>
      </el-alert>
      <el-table :data="tokens.data.value ?? []" size="small" data-testid="tokens">
        <el-table-column label="名稱" prop="name" min-width="140" />
        <el-table-column label="前綴" width="110"><template #default="{ row }"><span class="mono">{{ row.prefix }}…</span></template></el-table-column>
        <el-table-column label="權限碼" min-width="240">
          <template #default="{ row }"><el-tag v-for="c in row.codes" :key="c" size="small" effect="plain" class="perm">{{ permName.get(c) ?? c }}</el-tag></template>
        </el-table-column>
        <el-table-column label="限定業務線" min-width="160"><template #default="{ row }">{{ row.node_label ?? '不另外限定' }}</template></el-table-column>
        <el-table-column label="到期" width="120"><template #default="{ row }">{{ fmtTime(row.expires_at) }}</template></el-table-column>
        <el-table-column label="最後使用" width="120"><template #default="{ row }">{{ fmtTime(row.last_used_at) }}</template></el-table-column>
        <el-table-column label="狀態" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.active ? 'success' : 'info'">{{ row.revoked_at ? '已撤銷' : row.active ? '有效' : '已過期' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="" width="70" align="right">
          <template #default="{ row }"><el-button v-if="!row.revoked_at" size="small" link type="danger" @click="revoke(row.id)">撤銷</el-button></template>
        </el-table-column>
      </el-table>
    </section>

    <el-dialog v-model="open" title="建立 API Token" width="520px">
      <el-form label-width="100px">
        <el-form-item label="名稱"><el-input v-model="form.name" placeholder="例如 nightly-report" data-testid="token-name" /></el-form-item>
        <el-form-item label="權限碼">
          <el-select v-model="form.codes" multiple style="width: 100%" data-testid="token-codes">
            <el-option v-for="c in myCodes" :key="c" :value="c" :label="permName.get(c) ?? c" />
          </el-select>
        </el-form-item>
        <el-form-item label="限定業務線">
          <el-tree-select v-model="form.node" :data="nodeTree" check-strictly clearable default-expand-all placeholder="不另外限定" style="width: 100%" />
        </el-form-item>
        <el-form-item label="有效天數"><el-input-number v-model="form.expires_in_days" :min="1" :max="365" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="open = false">取消</el-button>
        <el-button type="primary" data-testid="token-create" @click="create">建立</el-button>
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
  align-items: baseline;
  margin-bottom: 10px;
}
.grow {
  flex: 1;
}
.shown {
  margin-bottom: 10px;
}
.token {
  word-break: break-all;
  font-size: 12px;
}
.perm {
  margin: 2px 4px 2px 0;
}
.mono {
  font-family: ui-monospace, monospace;
}
.muted {
  color: #6b7280;
  font-size: 12px;
}
</style>
