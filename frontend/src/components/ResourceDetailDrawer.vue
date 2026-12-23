<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'

import { useChangesList } from '@/api/generated/endpoints/changes/changes'
import { useResourcesRetrieve } from '@/api/generated/endpoints/resources/resources'
import type { Resource } from '@/api/generated/model'
import AssignDialog from '@/components/AssignDialog.vue'
import ChangeList from '@/components/ChangeList.vue'
import { useBusinessTree } from '@/composables/useBusinessTree'
import { useAuthStore } from '@/stores/auth'
import { CHAIN_LABEL, DETAIL_LABEL, HOST_KINDS, MANAGED_LABEL, MANAGED_TAG, STATUS_TAG, fmtTime } from '@/utils/labels'

const props = defineProps<{ id: number | null }>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ (e: 'navigate', id: number): void }>()

const id = computed(() => props.id ?? 0)
const { data, isLoading } = useResourcesRetrieve(id, { query: { enabled: computed(() => !!props.id) } })
const auth = useAuthStore()
const router = useRouter()
const tree = useBusinessTree()
const assigning = ref(false)
const changeParams = computed(() => ({ resource: id.value, page_size: 20 }))
const changes = useChangesList(changeParams, { query: { enabled: computed(() => !!props.id && open.value) } })

const canEdit = computed(() => {
  const r = data.value
  if (!r) return false
  return auth.canOnNode('resource.change', r.node ?? null, tree.ancestors)
})

const detailRows = computed(() =>
  Object.entries((data.value?.detail ?? {}) as Record<string, unknown>)
    .filter(([k, v]) => k in DETAIL_LABEL && v !== null && v !== '' && typeof v !== 'object')
    .map(([k, v]) => ({ k: DETAIL_LABEL[k] ?? k, v: String(v) })),
)
</script>

<template>
  <el-drawer v-model="open" size="560px" :title="data?.name ?? '資源詳情'" destroy-on-close>
    <div v-loading="isLoading" data-testid="resource-detail">
      <template v-if="data">
        <div class="chain" data-testid="chain">
          <template v-for="(hop, i) in data.chain" :key="i">
            <span class="hop">
              <span class="muted">{{ CHAIN_LABEL[hop.type] ?? hop.type }}</span>
              <el-link v-if="hop.resource_id && hop.resource_id !== data.id" type="primary" @click="emit('navigate', hop.resource_id)">{{ hop.name }}</el-link>
              <b v-else>{{ hop.name }}</b>
            </span>
            <span v-if="i < data.chain.length - 1" class="arrow">→</span>
          </template>
        </div>

        <el-descriptions :column="2" border size="small">
          <el-descriptions-item label="類型">{{ data.kind_label }}</el-descriptions-item>
          <el-descriptions-item label="來源">{{ data.source_label }}</el-descriptions-item>
          <el-descriptions-item label="IP"><span class="mono">{{ data.ip ?? '—' }}</span></el-descriptions-item>
          <el-descriptions-item label="狀態">
            <el-tag size="small" :type="STATUS_TAG[data.status ?? 'in_use']">{{ data.status_label }}</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="業務線" :span="2">
            <span v-if="data.node_label">{{ data.node_label }}</span>
            <el-tag v-else size="small" type="warning">未歸屬</el-tag>
          </el-descriptions-item>
          <el-descriptions-item label="負責人">{{ data.owner_detail?.name ?? '—' }}</el-descriptions-item>
          <el-descriptions-item label="納管狀態">
            <el-tag size="small" :type="MANAGED_TAG[data.managed_state ?? 'unmanaged']">{{ MANAGED_LABEL[data.managed_state ?? 'unmanaged'] }}</el-tag>
            <el-link v-if="HOST_KINDS.has(data.kind ?? '')" type="primary" class="host-link" data-testid="open-host" @click="router.push({ name: 'host', params: { id: data.id } })">負載與進程 →</el-link>
          </el-descriptions-item>
          <el-descriptions-item label="採集來源">{{ data.collected_by_name ?? '手動建立' }}</el-descriptions-item>
          <el-descriptions-item label="最後採集到">
            {{ fmtTime(data.last_seen_at) }}
            <el-tag v-if="data.gone_at" size="small" type="danger" data-testid="gone-tag">{{ fmtTime(data.gone_at) }} 起已消失</el-tag>
          </el-descriptions-item>
        </el-descriptions>

        <el-button v-if="canEdit" class="assign" type="primary" plain @click="assigning = true">指派業務線</el-button>

        <h4>細節</h4>
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item v-for="row in detailRows" :key="row.k" :label="row.k">
            <span class="mono">{{ row.v }}</span>
          </el-descriptions-item>
        </el-descriptions>
        <h4 v-if="Object.keys(data.tags ?? {}).length">標籤</h4>
        <el-tag v-for="(v, k) in data.tags as Record<string, string>" :key="k" class="tag" size="small" effect="plain">{{ k }}={{ v }}</el-tag>
        <h4>變更紀錄</h4>
        <ChangeList :rows="changes.data.value?.results ?? []" />
      </template>
    </div>
    <AssignDialog v-model="assigning" :resource="(data as Resource | undefined) ?? null" />
  </el-drawer>
</template>

<style scoped>
.host-link {
  margin-left: 8px;
}
.chain {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  background: #f8fafc;
  border: 1px solid #e5e7eb;
  padding: 10px 12px;
  border-radius: 8px;
  margin-bottom: 16px;
  font-size: 13px;
}
.hop {
  display: inline-flex;
  gap: 4px;
  align-items: baseline;
}
.arrow {
  color: #9ca3af;
}
.assign {
  margin-top: 12px;
}
.tag {
  margin: 0 6px 6px 0;
}
h4 {
  margin: 20px 0 8px;
}
</style>
