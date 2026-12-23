<script setup lang="ts">
import { Plus } from '@element-plus/icons-vue'
import { useQueryClient } from '@tanstack/vue-query'
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'

import { useIdcsCreate, useIdcsDestroy, useIdcsList, useIdcsPartialUpdate } from '@/api/generated/endpoints/idcs/idcs'
import { useRacksCreate, useRacksList } from '@/api/generated/endpoints/racks/racks'
import type { Idc as IDC } from '@/api/generated/model'
import { problemMessage } from '@/api/http'
import { useAuthStore } from '@/stores/auth'

const router = useRouter()
const auth = useAuthStore()
const queryClient = useQueryClient()
const canManage = computed(() => auth.canEverywhere('idc.change'))

const idcs = useIdcsList({ page_size: 100 })
const racks = useRacksList({ page_size: 200 })
const racksByIdc = computed(() => {
  const out = new Map<number, NonNullable<typeof racks.data.value>['results']>()
  for (const r of racks.data.value?.results ?? []) {
    out.set(r.idc, [...(out.get(r.idc) ?? []), r])
  }
  return out
})

const createIdc = useIdcsCreate()
const updateIdc = useIdcsPartialUpdate()
const destroyIdc = useIdcsDestroy()
const createRack = useRacksCreate()

const idcDialog = ref(false)
const editing = ref<IDC | null>(null)
const idcForm = reactive({ name: '', code: '', address: '', contact: '' })

function openIdc(idc?: IDC) {
  editing.value = idc ?? null
  Object.assign(idcForm, { name: idc?.name ?? '', code: idc?.code ?? '', address: idc?.address ?? '', contact: idc?.contact ?? '' })
  idcDialog.value = true
}

async function saveIdc() {
  try {
    if (editing.value) await updateIdc.mutateAsync({ id: editing.value.id, data: idcForm })
    else await createIdc.mutateAsync({ data: idcForm })
    idcDialog.value = false
    ElMessage.success('已儲存')
    await queryClient.invalidateQueries()
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}

async function removeIdc(idc: IDC) {
  try {
    await ElMessageBox.confirm(`確定刪除機房「${idc.name}」？`, '刪除機房', { type: 'warning' })
  } catch {
    return
  }
  try {
    await destroyIdc.mutateAsync({ id: idc.id })
    await queryClient.invalidateQueries()
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}

const rackDialog = ref(false)
const rackForm = reactive({ idc: 0, name: '', height: 42, max_power_w: 8000 })
function openRack(idc: IDC) {
  Object.assign(rackForm, { idc: idc.id, name: '', height: 42, max_power_w: 8000 })
  rackDialog.value = true
}
async function saveRack() {
  try {
    await createRack.mutateAsync({ data: rackForm })
    rackDialog.value = false
    await queryClient.invalidateQueries()
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}

function usage(used: number, height: number) {
  return Math.round((used / Math.max(height, 1)) * 100)
}
</script>

<template>
  <div class="page" v-loading="idcs.isLoading.value">
    <div class="head">
      <h2 class="page-title">機房與機櫃</h2>
      <el-button v-if="canManage" type="primary" :icon="Plus" @click="openIdc()">新增機房</el-button>
    </div>
    <p v-if="!canManage" class="muted">機房與機櫃由平台管理員維護；你可以在機櫃圖上架自己業務線的設備。</p>

    <el-card v-for="idc in idcs.data.value?.results ?? []" :key="idc.id" class="idc" shadow="never">
      <template #header>
        <div class="idc-head">
          <div>
            <b>{{ idc.name }}</b>
            <span class="muted"> · {{ idc.address }} · {{ idc.rack_count }} 個機櫃、{{ idc.device_count }} 台設備</span>
          </div>
          <div v-if="canManage">
            <el-button size="small" @click="openRack(idc)">新增機櫃</el-button>
            <el-button size="small" @click="openIdc(idc)">編輯</el-button>
            <el-button size="small" type="danger" plain @click="removeIdc(idc)">刪除</el-button>
          </div>
        </div>
      </template>
      <div class="racks">
        <div
          v-for="rack in racksByIdc.get(idc.id) ?? []"
          :key="rack.id"
          class="rack"
          :data-testid="`rack-${idc.code}-${rack.name}`"
          @click="router.push({ name: 'rack', params: { id: rack.id } })"
        >
          <div class="rack-name">{{ rack.name }}</div>
          <el-progress :percentage="usage(rack.used_u ?? 0, rack.height ?? 42)" :stroke-width="8" :show-text="false" />
          <div class="muted small">{{ rack.used_u }}/{{ rack.height }}U · {{ rack.device_count }} 台</div>
        </div>
      </div>
    </el-card>

    <el-dialog v-model="idcDialog" :title="editing ? '編輯機房' : '新增機房'" width="440px">
      <el-form label-width="80px">
        <el-form-item label="名稱"><el-input v-model="idcForm.name" /></el-form-item>
        <el-form-item label="代碼"><el-input v-model="idcForm.code" placeholder="英數與 -" /></el-form-item>
        <el-form-item label="地址"><el-input v-model="idcForm.address" /></el-form-item>
        <el-form-item label="聯絡窗口"><el-input v-model="idcForm.contact" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="idcDialog = false">取消</el-button>
        <el-button type="primary" @click="saveIdc">儲存</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="rackDialog" title="新增機櫃" width="400px">
      <el-form label-width="96px">
        <el-form-item label="名稱"><el-input v-model="rackForm.name" placeholder="例如 D01" /></el-form-item>
        <el-form-item label="高度 (U)"><el-input-number v-model="rackForm.height" :min="1" :max="60" /></el-form-item>
        <el-form-item label="功率 (W)"><el-input-number v-model="rackForm.max_power_w" :min="0" :step="500" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="rackDialog = false">取消</el-button>
        <el-button type="primary" @click="saveRack">建立</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.idc {
  margin-bottom: 16px;
}
.idc-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.racks {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 12px;
}
.rack {
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  padding: 10px 12px;
  cursor: pointer;
  transition: border-color 0.15s;
}
.rack:hover {
  border-color: #2f6fed;
}
.rack-name {
  font-weight: 600;
  margin-bottom: 6px;
}
.small {
  font-size: 12px;
  margin-top: 4px;
}
</style>
