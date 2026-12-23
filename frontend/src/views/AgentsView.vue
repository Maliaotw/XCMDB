<script setup lang="ts">
import { Search } from '@element-plus/icons-vue'
import { keepPreviousData } from '@tanstack/vue-query'
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'

import { useAgentsList } from '@/api/generated/endpoints/agents/agents'
import type { AgentsListParams } from '@/api/generated/model'
import { KIND_LABEL, MANAGED_LABEL, MANAGED_TAG, fmtAgo, options } from '@/utils/labels'

const router = useRouter()
const q = ref('')
const state = ref<string>('')
const page = ref(1)
watch([q, state], () => (page.value = 1))
const params = computed<AgentsListParams>(() => {
  const p: AgentsListParams = { page: page.value, page_size: 20, ordering: 'resource__name' }
  if (q.value) p.search = q.value
  if (state.value) p.resource__managed_state = state.value as AgentsListParams['resource__managed_state']
  return p
})
const list = useAgentsList(params, { query: { placeholderData: keepPreviousData, refetchInterval: 30_000 } })
</script>

<template>
  <section class="card">
    <div class="card-head">
      <b>Agent</b>
      <span class="muted">每台主機一把金鑰；超過門檻（預設 5 分鐘，或兩倍回報間隔，最多 15 分鐘）沒回報就算失聯。要裝新的，到主機頁按「註冊 Agent」。</span>
      <div class="grow" />
      <el-input v-model.lazy="q" :prefix-icon="Search" placeholder="主機名稱或 key" clearable style="width: 200px" />
      <el-select v-model="state" placeholder="納管狀態" clearable style="width: 130px" data-testid="agent-state-filter">
        <el-option v-for="o in options(MANAGED_LABEL)" :key="o.value" :value="o.value" :label="o.label" />
      </el-select>
    </div>
    <el-table v-loading="list.isLoading.value" :data="list.data.value?.results ?? []" size="small" data-testid="agents">
      <el-table-column label="主機" min-width="200">
        <template #default="{ row }">
          <el-link type="primary" @click="router.push({ name: 'host', params: { id: row.resource } })">{{ row.resource_name }}</el-link>
        </template>
      </el-table-column>
      <el-table-column label="類型" width="90"><template #default="{ row }">{{ KIND_LABEL[row.resource_kind] }}</template></el-table-column>
      <el-table-column label="業務線" min-width="170" show-overflow-tooltip><template #default="{ row }">{{ row.node_label ?? '未歸屬' }}</template></el-table-column>
      <el-table-column label="狀態" width="90">
        <template #default="{ row }">
          <el-tag size="small" :type="MANAGED_TAG[row.revoked_at ? 'unmanaged' : row.state]">{{ row.revoked_at ? '已撤銷' : MANAGED_LABEL[row.state] }}</el-tag>
        </template>
      </el-table-column>
      <el-table-column label="最後回報" width="110"><template #default="{ row }">{{ fmtAgo(row.last_seen_at) }}</template></el-table-column>
      <el-table-column label="間隔" width="70"><template #default="{ row }">{{ row.interval }} 秒</template></el-table-column>
      <el-table-column prop="agent_version" label="版本" width="90" />
      <el-table-column label="Key" width="170"><template #default="{ row }"><span class="mono">{{ row.key_id }}</span></template></el-table-column>
    </el-table>
    <el-pagination
      v-model:current-page="page"
      class="pager"
      layout="total, prev, pager, next"
      :page-size="20"
      :total="list.data.value?.count ?? 0"
    />
  </section>
</template>

<style scoped>
.card {
  background: #fff;
  border-radius: 8px;
  padding: 14px 16px;
  border: 1px solid var(--el-border-color-lighter);
}
.card-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}
.grow {
  flex: 1;
}
.muted {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.mono {
  font-family: ui-monospace, monospace;
  font-size: 12px;
}
.pager {
  margin-top: 10px;
  justify-content: flex-end;
}
</style>
