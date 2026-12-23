<script setup lang="ts">
import { useQueryClient } from '@tanstack/vue-query'
import { ElMessage } from 'element-plus'
import { computed, reactive, ref, watch } from 'vue'

import { useDevicesCreate } from '@/api/generated/endpoints/devices/devices'
import { useUsersList } from '@/api/generated/endpoints/users/users'
import type { DeviceKindEnum } from '@/api/generated/model'
import { problemOf } from '@/api/http'
import { useBusinessTree } from '@/composables/useBusinessTree'
import { DEVICE_KINDS, KIND_LABEL } from '@/utils/labels'

const props = defineProps<{ rackId: number; rackName: string; uStart: number; maxU: number }>()
const open = defineModel<boolean>({ required: true })

const tree = useBusinessTree()
const users = useUsersList()
const create = useDevicesCreate()
const queryClient = useQueryClient()

const empty = () => ({
  name: '',
  sn: '',
  device_kind: 'server' as DeviceKindEnum,
  u_height: 1,
  node: null as number | null,
  owner: null as number | null,
  ip: '',
  manufacturer: '',
  model: '',
})
const form = reactive(empty())
const errors = ref<Record<string, string>>({})

watch(open, (v) => {
  if (v) {
    Object.assign(form, empty())
    errors.value = {}
  }
})

const treeData = computed(() => tree.selectable('resource.change'))
const uEnd = computed(() => props.uStart + form.u_height - 1)

async function submit() {
  errors.value = {}
  try {
    await create.mutateAsync({
      data: {
        ...form,
        ip: form.ip || null,
        rack: props.rackId,
        u_start: props.uStart,
      },
    })
    ElMessage.success(`已上架到 ${props.rackName} U${props.uStart}`)
    open.value = false
    await queryClient.invalidateQueries()
  } catch (err) {
    const p = problemOf(err)
    if (p?.errors) {
      errors.value = Object.fromEntries(Object.entries(p.errors).map(([k, v]) => [k, String(v[0])]))
    }
    ElMessage.error(p?.errors?.u_start?.[0] ?? p?.detail ?? '上架失敗')
  }
}
</script>

<template>
  <el-dialog v-model="open" :title="`上架設備到 ${rackName}`" width="520px">
    <el-form label-width="96px">
      <el-form-item label="位置">
        U{{ uStart }}<template v-if="form.u_height > 1">–U{{ uEnd }}</template>
        <span v-if="uEnd > maxU" class="err">（超出機櫃）</span>
      </el-form-item>
      <el-form-item label="高度 (U)" :error="errors.u_height ?? errors.u_start">
        <el-input-number v-model="form.u_height" :min="1" :max="8" data-testid="device-u-height" />
      </el-form-item>
      <el-form-item label="名稱" required :error="errors.name">
        <el-input v-model="form.name" data-testid="device-name" />
      </el-form-item>
      <el-form-item label="序號" required :error="errors.sn">
        <el-input v-model="form.sn" data-testid="device-sn" />
      </el-form-item>
      <el-form-item label="類型">
        <el-radio-group v-model="form.device_kind">
          <el-radio-button v-for="k in DEVICE_KINDS" :key="k" :value="k">{{ KIND_LABEL[k] }}</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item label="業務線節點" required :error="errors.node">
        <el-tree-select v-model="form.node" :data="treeData" check-strictly default-expand-all style="width: 100%" data-testid="device-node" />
      </el-form-item>
      <el-form-item label="負責人">
        <el-select v-model="form.owner" clearable filterable style="width: 100%">
          <el-option v-for="u in users.data.value ?? []" :key="u.id" :label="u.name" :value="u.id" />
        </el-select>
      </el-form-item>
      <el-form-item label="IP" :error="errors.ip"><el-input v-model="form.ip" /></el-form-item>
      <el-form-item label="廠牌 / 型號">
        <div class="pair">
          <el-input v-model="form.manufacturer" placeholder="Dell" />
          <el-input v-model="form.model" placeholder="R650" />
        </div>
      </el-form-item>
    </el-form>
    <template #footer>
      <el-button @click="open = false">取消</el-button>
      <el-button type="primary" :loading="create.isPending.value" data-testid="device-submit" @click="submit">上架</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.pair {
  display: flex;
  gap: 8px;
  width: 100%;
}
.err {
  color: #dc2626;
  margin-left: 6px;
}
</style>
