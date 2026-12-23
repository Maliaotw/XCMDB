<script setup lang="ts">
import { Search } from '@element-plus/icons-vue'
import { keepPreviousData } from '@tanstack/vue-query'
import { computed, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { useChangesList } from '@/api/generated/endpoints/changes/changes'
import { useCollectSourcesList } from '@/api/generated/endpoints/collect-sources/collect-sources'
import type { ChangesListParams } from '@/api/generated/model'
import ChangeList from '@/components/ChangeList.vue'
import ResourceDetailDrawer from '@/components/ResourceDetailDrawer.vue'
import { ACTION_LABEL, KIND_LABEL, options } from '@/utils/labels'

const route = useRoute()
const filters = reactive({
  q: '',
  action: [] as string[],
  source: (route.query.source ? Number(route.query.source) : undefined) as number | undefined,
  kind: '' as string,
})
const page = ref(1)
watch(filters, () => (page.value = 1), { deep: true })

const params = computed<ChangesListParams>(() => {
  const p: ChangesListParams = { page: page.value, page_size: 30 }
  if (filters.q) p.q = filters.q
  if (filters.action.length) p.action = filters.action as ChangesListParams['action']
  if (filters.source) p.source = filters.source
  if (filters.kind) p.resource_kind = filters.kind
  return p
})
const list = useChangesList(params, { query: { placeholderData: keepPreviousData } })
const sources = useCollectSourcesList({ page_size: 100 })

const resId = ref<number | null>(null)
const resOpen = ref(false)
function openResource(id: number) {
  resId.value = id
  resOpen.value = true
}
</script>

<template>
  <div class="page">
    <section class="card">
      <div class="toolbar">
        <b>變更紀錄</b>
        <span class="muted">{{ list.data.value?.count ?? 0 }} 筆 · 只列出你範圍內資源的變更</span>
        <span class="grow" />
        <el-input v-model.lazy="filters.q" :prefix-icon="Search" placeholder="資源名稱" clearable style="width: 180px" />
        <el-select v-model="filters.action" multiple collapse-tags placeholder="動作" clearable style="width: 150px" data-testid="action-filter">
          <el-option v-for="o in options(ACTION_LABEL)" :key="o.value" v-bind="o" />
        </el-select>
        <el-select v-model="filters.kind" placeholder="資源類型" clearable style="width: 130px">
          <el-option v-for="o in options(KIND_LABEL)" :key="o.value" v-bind="o" />
        </el-select>
        <el-select v-model="filters.source" placeholder="來源" clearable style="width: 190px">
          <el-option v-for="s in sources.data.value?.results ?? []" :key="s.id" :label="s.name" :value="s.id" />
        </el-select>
      </div>
      <div v-loading="list.isFetching.value">
        <ChangeList :rows="list.data.value?.results ?? []" show-source @open-resource="openResource" />
      </div>
      <el-pagination
        v-model:current-page="page"
        class="pager"
        layout="total, prev, pager, next"
        :page-size="30"
        :total="list.data.value?.count ?? 0"
      />
    </section>
    <ResourceDetailDrawer v-model="resOpen" :id="resId" @navigate="openResource" />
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
  padding: 12px 16px;
}
.toolbar {
  display: flex;
  gap: 10px;
  align-items: center;
  margin-bottom: 12px;
  flex-wrap: wrap;
}
.grow {
  flex: 1;
}
.muted {
  color: #6b7280;
  font-size: 12px;
}
.pager {
  justify-content: flex-end;
}
</style>
