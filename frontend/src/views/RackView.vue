<script setup lang="ts">
import { ArrowLeft } from '@element-plus/icons-vue'
import { useQueryClient } from '@tanstack/vue-query'
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'

import { useDevicesPartialUpdate } from '@/api/generated/endpoints/devices/devices'
import { useRacksElevation } from '@/api/generated/endpoints/racks/racks'
import type { RackUnit } from '@/api/generated/model'
import { problemMessage } from '@/api/http'
import DeviceFormDialog from '@/components/DeviceFormDialog.vue'
import ResourceDetailDrawer from '@/components/ResourceDetailDrawer.vue'
import { useBusinessTree } from '@/composables/useBusinessTree'
import { useAuthStore } from '@/stores/auth'
import { KIND_LABEL } from '@/utils/labels'

const route = useRoute()
const id = computed(() => Number(route.params.id))
const { data, isLoading } = useRacksElevation(id)
const auth = useAuthStore()
useBusinessTree() // warm the tree for the dialogs
const queryClient = useQueryClient()
const unrack = useDevicesPartialUpdate()

const height = computed(() => data.value?.rack.height ?? 42)
const canRack = computed(() => auth.can('resource.change'))

const occupied = computed(() => {
  const set = new Set<number>()
  for (const u of data.value?.units ?? []) for (let i = 0; i < u.u_height; i++) set.add(u.u_start + i)
  return set
})
const emptyUnits = computed(() =>
  Array.from({ length: height.value }, (_, i) => height.value - i).filter((u) => !occupied.value.has(u)),
)

/** CSS grid row for a U range; row 1 is the top of the rack. */
function rowOf(uStart: number, uHeight: number) {
  const top = uStart + uHeight - 1
  return `${height.value - top + 1} / span ${uHeight}`
}

const formOpen = ref(false)
const formU = ref(1)
function addAt(u: number) {
  if (!canRack.value) return
  formU.value = u
  formOpen.value = true
}

const detailOpen = ref(false)
const detailId = ref<number | null>(null)
function openDevice(unit: RackUnit) {
  if (unit.masked || unit.device === null) return
  detailId.value = unit.device
  detailOpen.value = true
}

async function remove(unit: RackUnit) {
  if (unit.device === null) return
  try {
    await ElMessageBox.confirm(`把「${unit.name}」從 U${unit.u_start} 下架？設備資料會保留，只是不在機櫃裡。`, '下架', { type: 'warning' })
  } catch {
    return
  }
  try {
    await unrack.mutateAsync({ id: unit.device, data: { rack: null, u_start: null } })
    ElMessage.success('已下架')
    await queryClient.invalidateQueries()
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}
</script>

<template>
  <div class="page" v-loading="isLoading">
    <div class="head">
      <el-button :icon="ArrowLeft" text @click="$router.push({ name: 'idc' })">機房與機櫃</el-button>
      <h2 class="page-title" v-if="data">{{ data.rack.idc_name }} · {{ data.rack.name }}</h2>
    </div>

    <div v-if="data" class="wrap">
      <div class="rack" :style="{ gridTemplateRows: `repeat(${height}, 22px)` }" data-testid="rack-elevation">
        <div
          v-for="u in emptyUnits"
          :key="`e${u}`"
          class="slot empty"
          :class="{ addable: canRack }"
          :style="{ gridRow: rowOf(u, 1) }"
          :data-testid="`slot-${u}`"
          @click="addAt(u)"
        >
          <span class="u">U{{ u }}</span>
          <span v-if="canRack" class="plus">＋ 上架</span>
        </div>
        <div
          v-for="unit in data.units"
          :key="`d${unit.u_start}`"
          class="slot device"
          :class="[unit.masked ? 'masked' : unit.device_kind ?? '']"
          :style="{ gridRow: rowOf(unit.u_start, unit.u_height) }"
          :data-testid="`unit-${unit.u_start}`"
          @click="openDevice(unit)"
        >
          <span class="u">U{{ unit.u_start }}<template v-if="unit.u_height > 1">–{{ unit.u_start + unit.u_height - 1 }}</template></span>
          <template v-if="unit.masked">
            <span class="name">已佔用（不在你的範圍）</span>
          </template>
          <template v-else>
            <span class="name">{{ unit.name }}</span>
            <span class="meta">{{ KIND_LABEL[unit.device_kind ?? ''] }} · {{ unit.node_label ?? '未歸屬' }}</span>
            <el-button v-if="canRack" class="off" link size="small" @click.stop="remove(unit)">下架</el-button>
          </template>
        </div>
      </div>

      <el-card shadow="never" class="side">
        <el-descriptions :column="1" size="small" border>
          <el-descriptions-item label="高度">{{ data.rack.height }}U</el-descriptions-item>
          <el-descriptions-item label="已用">{{ height - data.free_u }}U</el-descriptions-item>
          <el-descriptions-item label="剩餘">{{ data.free_u }}U</el-descriptions-item>
          <el-descriptions-item label="設備">{{ data.rack.device_count }} 台</el-descriptions-item>
        </el-descriptions>
        <div class="legend">
          <span><i class="sw server" />伺服器</span>
          <span><i class="sw network" />網通</span>
          <span><i class="sw storage" />儲存</span>
          <span><i class="sw other" />其他</span>
          <span><i class="sw masked" />不在你的範圍</span>
        </div>
        <p class="muted small">點空的 U 位上架設備；同一個 U 位只能放一台，資料庫也會擋。</p>
      </el-card>
    </div>

    <DeviceFormDialog
      v-if="data"
      v-model="formOpen"
      :rack-id="data.rack.id"
      :rack-name="`${data.rack.idc_name} ${data.rack.name}`"
      :u-start="formU"
      :max-u="height"
    />
    <ResourceDetailDrawer v-model="detailOpen" :id="detailId" @navigate="(i) => (detailId = i)" />
  </div>
</template>

<style scoped>
.head {
  display: flex;
  align-items: center;
  gap: 8px;
}
.head .page-title {
  margin: 0;
}
.wrap {
  display: flex;
  gap: 24px;
  margin-top: 16px;
  align-items: flex-start;
}
.rack {
  display: grid;
  width: 460px;
  background: #374151;
  padding: 10px 14px;
  border-radius: 8px;
  gap: 2px;
}
.slot {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 0 8px;
  border-radius: 3px;
  font-size: 12px;
  overflow: hidden;
}
.slot .u {
  width: 52px;
  color: #9ca3af;
  font-family: ui-monospace, monospace;
}
.empty {
  background: #4b5563;
  color: #d1d5db;
}
.empty .plus {
  display: none;
}
.empty.addable {
  cursor: pointer;
}
.empty.addable:hover {
  background: #2f6fed;
}
.empty.addable:hover .plus {
  display: inline;
}
.device {
  color: #fff;
  cursor: pointer;
}
.device .u {
  color: rgba(255, 255, 255, 0.75);
}
.device .name {
  font-weight: 600;
}
.device .meta {
  opacity: 0.8;
  margin-left: auto;
}
.device .off {
  color: #fff;
}
.server,
.sw.server {
  background: #2563eb;
}
.network,
.sw.network {
  background: #059669;
}
.storage,
.sw.storage {
  background: #7c3aed;
}
.other,
.sw.other {
  background: #b45309;
}
.masked,
.sw.masked {
  background: repeating-linear-gradient(45deg, #6b7280, #6b7280 6px, #4b5563 6px, #4b5563 12px);
  cursor: not-allowed;
}
.side {
  width: 280px;
}
.legend {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  margin: 12px 0;
  font-size: 12px;
}
.sw {
  display: inline-block;
  width: 12px;
  height: 12px;
  border-radius: 2px;
  margin-right: 4px;
  vertical-align: -2px;
}
.small {
  font-size: 12px;
}
</style>
