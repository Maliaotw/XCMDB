<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'

import { useDashboardSummary } from '@/api/generated/endpoints/dashboard/dashboard'
import { MANAGED_COLOR } from '@/utils/labels'

const router = useRouter()
const { data, isLoading } = useDashboardSummary()

const maxLine = computed(() => Math.max(1, ...(data.value?.by_line ?? []).map((l) => l.count)))
const kinds = computed(() => (data.value?.by_kind ?? []).filter((k) => k.count > 0))

function openLine(node: number) {
  router.push({ name: 'resources', query: { node: String(node) } })
}
</script>

<template>
  <div class="page" v-loading="isLoading">
    <h2 class="page-title">儀表板</h2>
    <template v-if="data">
      <el-row :gutter="16">
        <el-col :span="6">
          <el-card shadow="never"><el-statistic title="看得到的資源" :value="data.total" data-testid="stat-total" /></el-card>
        </el-col>
        <el-col :span="6">
          <el-card shadow="never" class="clickable" @click="data.unassigned !== null && router.push({ name: 'resources', query: { unassigned: '1' } })">
            <el-statistic title="未歸屬" :value="data.unassigned ?? '—'" />
            <div v-if="data.unassigned === null" class="muted small">只有公司層級的角色看得到</div>
          </el-card>
        </el-col>
        <el-col :span="6">
          <el-card shadow="never"><el-statistic title="90 天內過保" :value="data.warranty_expiring" /></el-card>
        </el-col>
        <el-col :span="6">
          <el-card shadow="never">
            <div class="muted small">來源</div>
            <div class="sources">
              <span v-for="s in data.by_source" :key="s.key"><b>{{ s.count }}</b> {{ s.label }}</span>
            </div>
          </el-card>
        </el-col>
      </el-row>

      <el-card shadow="never" class="row" data-testid="managed-card">
        <div class="managed-head">
          <b>納管狀態</b>
          <span class="muted small">只算主機（實體伺服器、VM、雲主機）。agent 在門檻內（預設 5 分鐘）有回報＝已納管；回報過、後來沒聲音＝失聯；沒裝或還沒回報過＝未納管</span>
        </div>
        <div class="managed">
          <div
            v-for="m in data.by_managed"
            :key="m.key"
            class="managed-item clickable"
            :data-testid="`managed-count-${m.key}`"
            @click="router.push({ name: 'resources', query: { managed_state: m.key } })"
          >
            <i :style="{ background: MANAGED_COLOR[m.key] }" />
            <b>{{ m.count }}</b> {{ m.label }}
          </div>
        </div>
      </el-card>

      <el-row :gutter="16" class="row">
        <el-col :span="14">
          <el-card shadow="never" header="各業務線資源數">
            <div v-for="line in data.by_line" :key="line.node" class="bar-row clickable" @click="openLine(line.node)">
              <div class="bar-label">{{ line.name }}</div>
              <div class="bar-track"><div class="bar" :style="{ width: `${(line.count / maxLine) * 100}%` }" /></div>
              <div class="bar-num">{{ line.count }}</div>
            </div>
          </el-card>
        </el-col>
        <el-col :span="10">
          <el-card shadow="never" header="資源類型">
            <el-table :data="kinds" size="small" :show-header="false">
              <el-table-column prop="label" />
              <el-table-column prop="count" align="right" width="80" />
            </el-table>
          </el-card>
        </el-col>
      </el-row>
    </template>
  </div>
</template>

<style scoped>
.managed-head {
  display: flex;
  gap: 12px;
  align-items: baseline;
}
.managed {
  display: flex;
  gap: 28px;
  margin-top: 10px;
  font-size: 15px;
}
.managed-item i {
  display: inline-block;
  width: 12px;
  height: 12px;
  border-radius: 3px;
  margin-right: 6px;
  vertical-align: -1px;
}
.managed-item b {
  font-size: 22px;
  margin-right: 4px;
}
.row {
  margin-top: 16px;
}
.small {
  font-size: 12px;
  margin-top: 4px;
}
.sources {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  margin-top: 8px;
  font-size: 13px;
}
.clickable {
  cursor: pointer;
}
.bar-row {
  display: grid;
  grid-template-columns: 80px 1fr 48px;
  align-items: center;
  gap: 12px;
  padding: 6px 0;
}
.bar-track {
  background: #eef2f7;
  border-radius: 4px;
  height: 14px;
}
.bar {
  background: #2f6fed;
  height: 100%;
  border-radius: 4px;
}
.bar-num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
</style>
