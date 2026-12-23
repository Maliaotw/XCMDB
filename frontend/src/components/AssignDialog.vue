<script setup lang="ts">
import { useQueryClient } from '@tanstack/vue-query'
import { ElMessage } from 'element-plus'
import { computed, ref, watch } from 'vue'

import { useResourcesPartialUpdate } from '@/api/generated/endpoints/resources/resources'
import { useUsersList } from '@/api/generated/endpoints/users/users'
import type { Resource } from '@/api/generated/model'
import { problemMessage } from '@/api/http'
import { useBusinessTree } from '@/composables/useBusinessTree'

const props = defineProps<{ resource: Resource | null }>()
const open = defineModel<boolean>({ required: true })

const tree = useBusinessTree()
const users = useUsersList()
const queryClient = useQueryClient()
const patch = useResourcesPartialUpdate()

const node = ref<number | null>(null)
const owner = ref<number | null>(null)

watch(
  () => props.resource,
  (r) => {
    node.value = r?.node ?? null
    owner.value = r?.owner ?? null
  },
  { immediate: true },
)

const treeData = computed(() => tree.selectable('resource.change'))

async function save() {
  if (!props.resource) return
  try {
    await patch.mutateAsync({ id: props.resource.id, data: { node: node.value, owner: owner.value } })
    ElMessage.success('已更新歸屬')
    open.value = false
    await queryClient.invalidateQueries()
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}
</script>

<template>
  <el-dialog v-model="open" title="指派業務線與負責人" width="480px">
    <el-form label-width="96px">
      <el-form-item label="資源">{{ resource?.name }}</el-form-item>
      <el-form-item label="業務線節點">
        <el-tree-select
          v-model="node"
          :data="treeData"
          check-strictly
          default-expand-all
          clearable
          placeholder="未歸屬"
          style="width: 100%"
          data-testid="assign-node"
        />
      </el-form-item>
      <el-form-item label="負責人">
        <el-select v-model="owner" clearable filterable placeholder="未指定" style="width: 100%">
          <el-option v-for="u in users.data.value ?? []" :key="u.id" :label="`${u.name}（${u.username}）`" :value="u.id" />
        </el-select>
      </el-form-item>
      <p class="muted small">只能選你有「修改資源」權限的節點，灰色的是範圍外。</p>
    </el-form>
    <template #footer>
      <el-button @click="open = false">取消</el-button>
      <el-button type="primary" :loading="patch.isPending.value" @click="save">儲存</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.small {
  font-size: 12px;
}
</style>
