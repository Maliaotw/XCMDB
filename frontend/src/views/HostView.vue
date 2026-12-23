<script setup lang="ts">
/** 主機詳情：納管狀態、負載曲線、前 20 個進程、監聽埠、硬體；註冊與撤銷 agent. */
import { ArrowLeft, Key } from '@element-plus/icons-vue'
import { useQueryClient } from '@tanstack/vue-query'
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import {
  agentsCreate,
  agentsDestroy,
  useAgentsList,
  useAgentsRetrieve,
  useAgentsSamples,
} from '@/api/generated/endpoints/agents/agents'
import { useResourcesRetrieve } from '@/api/generated/endpoints/resources/resources'
import type { AgentCreated } from '@/api/generated/model'
import { problemMessage } from '@/api/http'
import LineChart from '@/components/LineChart.vue'
import { useBusinessTree } from '@/composables/useBusinessTree'
import { useAuthStore } from '@/stores/auth'
import { HOST_KINDS, MANAGED_LABEL, MANAGED_TAG, fmtAgo, fmtBytes, fmtRate, fmtTime } from '@/utils/labels'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const tree = useBusinessTree()
const qc = useQueryClient()

const id = computed(() => Number(route.params.id))
const resource = useResourcesRetrieve(id)
const canView = computed(() => auth.can('agent.view'))
const agents = useAgentsList(
  computed(() => ({ resource: id.value })),
  { query: { enabled: canView, refetchInterval: 30_000 } },
)
const agentRow = computed(() => agents.data.value?.results[0] ?? null)
const agentId = computed(() => agentRow.value?.id ?? 0)
const active = computed(() => !!agentRow.value && !agentRow.value.revoked_at)
const detail = useAgentsRetrieve(agentId, { query: { enabled: computed(() => !!agentId.value), refetchInterval: 30_000 } })
const hours = ref(24)
const samples = useAgentsSamples(
  agentId,
  computed(() => ({ hours: hours.value })),
  { query: { enabled: computed(() => !!agentId.value), refetchInterval: 60_000 } },
)

const state = computed(() => (active.value ? (detail.data.value?.state ?? agentRow.value?.state) : 'unmanaged') ?? 'unmanaged')
const canManage = computed(() => auth.canOnNode('agent.manage', resource.data.value?.node ?? null, tree.ancestors))
const isHost = computed(() => HOST_KINDS.has(resource.data.value?.kind ?? ''))

const points = computed(() => samples.data.value?.points ?? [])
// The window is [now − hours, now], re-read whenever the samples refresh.
const windowTo = computed(() => (samples.dataUpdatedAt.value || Date.now()))
const windowFrom = computed(() => windowTo.value - hours.value * 3600_000)
const bucket = computed(() => samples.data.value?.bucket_seconds ?? 60)
const lostAfter = computed(() => {
  const s = detail.data.value?.lost_after_seconds ?? 300
  return s < 120 ? `${s} 秒` : `${Math.round(s / 60)} 分鐘`
})
const times = computed(() => points.value.map((p) => p.at))
const pct = (v: number) => `${v.toFixed(0)}%`
const charts = computed(() => [
  { title: 'CPU', max: 100, format: pct, series: [{ name: 'CPU', color: '#2563eb', values: points.value.map((p) => p.cpu_percent) }] },
  { title: '記憶體', max: 100, format: pct, series: [{ name: '已用', color: '#9333ea', values: points.value.map((p) => p.mem_percent) }] },
  { title: 'Load', max: null, format: (v: number) => v.toFixed(2), series: [{ name: '1 分鐘', color: '#ea580c', values: points.value.map((p) => p.load1) }] },
  {
    title: '網路',
    max: null,
    format: (v: number) => fmtRate(v),
    series: [
      { name: '收', color: '#0891b2', values: points.value.map((p) => p.net_rx_bps ?? null) },
      { name: '送', color: '#16a34a', values: points.value.map((p) => p.net_tx_bps ?? null) },
    ],
  },
])

const hw = computed(() => (detail.data.value?.hardware ?? null) as Record<string, unknown> | null)
const load = computed(() => (detail.data.value?.load ?? null) as Record<string, number | null> | null)

const created = ref<AgentCreated | null>(null)
const credentialJson = computed(() =>
  created.value
    ? JSON.stringify({ server: window.location.origin, key_id: created.value.key_id, secret: created.value.secret }, null, 2)
    : '',
)
async function register() {
  try {
    created.value = await agentsCreate({ resource: id.value })
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'agents'] })
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}
async function revoke() {
  if (!agentRow.value) return
  try {
    await ElMessageBox.confirm('撤銷後這把金鑰立刻失效，主機變回「未納管」；負載歷史保留到過期。', '撤銷 Agent', {
      type: 'warning',
      confirmButtonText: '撤銷',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  try {
    await agentsDestroy(agentRow.value.id)
    ElMessage.success('已撤銷')
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'agents'] })
    await qc.invalidateQueries({ queryKey: ['api', 'v1', 'resources'] })
  } catch (err) {
    ElMessage.error(problemMessage(err))
  }
}
async function copy() {
  await navigator.clipboard?.writeText(credentialJson.value)
  ElMessage.success('已複製')
}
</script>

<template>
  <div class="page" data-testid="host-page">
    <section class="card head-card" v-loading="resource.isLoading.value">
      <div class="title-row">
        <el-button :icon="ArrowLeft" link @click="router.back()">返回</el-button>
        <h2 data-testid="host-name">{{ resource.data.value?.name ?? '主機' }}</h2>
        <el-tag :type="MANAGED_TAG[state]" effect="dark" data-testid="managed-state">{{ MANAGED_LABEL[state] }}</el-tag>
        <span class="muted">{{ resource.data.value?.kind_label }} · {{ resource.data.value?.ip ?? '沒有 IP' }} · {{ resource.data.value?.node_label ?? '未歸屬' }}</span>
        <div class="grow" />
        <el-button v-if="isHost && canManage && !active" type="primary" :icon="Key" data-testid="register-agent" @click="register">註冊 Agent</el-button>
        <el-button v-if="canManage && active" type="danger" plain data-testid="revoke-agent" @click="revoke">撤銷 Agent</el-button>
      </div>
      <div v-if="agentRow && active" class="facts" data-testid="agent-facts">
        <span>最後回報：<b>{{ fmtAgo(agentRow.last_seen_at) }}</b>（{{ fmtTime(agentRow.last_seen_at) }}）</span>
        <span>每 {{ agentRow.interval }} 秒回報；超過 {{ lostAfter }}沒回報算失聯</span>
        <span>Agent {{ agentRow.agent_version || '—' }} · 主機名稱 {{ agentRow.hostname || '—' }} · <span class="mono">{{ agentRow.key_id }}</span></span>
      </div>
      <el-alert v-else-if="resource.isError.value" type="error" :closable="false" data-testid="host-missing" title="找不到這台主機，或它不在你的範圍裡" />
      <el-alert v-else-if="!canView" type="info" :closable="false" title="你沒有檢視 agent 負載的權限（agent.view）" />
      <el-alert v-else-if="resource.data.value && !isHost" type="info" :closable="false" title="這類資源不跑 agent：只有實體機、VM 和雲主機能裝" />
      <el-alert v-else-if="resource.data.value" type="info" :closable="false" data-testid="no-agent" title="這台主機沒有裝 agent（未納管）：只有 vCenter、雲端或人工知道它。" />
    </section>

    <el-dialog :model-value="!!created" title="Agent 金鑰（只顯示這一次）" width="620px" @close="created = null">
      <p>把這份設定存成主機上的 <code>/etc/xcmdb/agent.json</code>，再執行 <code>xcmdb-agent</code>（<code>pipx install ./agent</code>）。secret 不會再顯示，弄丟了就撤銷再註冊一次。</p>
      <pre class="cred" data-testid="agent-credentials">{{ credentialJson }}</pre>
      <template #footer>
        <el-button @click="copy">複製</el-button>
        <el-button type="primary" @click="created = null">我存好了</el-button>
      </template>
    </el-dialog>

    <template v-if="agentRow && canView">
      <section class="card">
        <div class="card-head">
          <b>負載</b>
          <span v-if="!active" class="muted" data-testid="history-note">這台主機目前沒有有效的 agent，下面是之前回報的紀錄（保留 7 天）。</span>
          <span v-else-if="load" class="muted">
            目前 CPU {{ load.cpu_percent?.toFixed(0) }}%、記憶體 {{ load.mem_percent?.toFixed(0) }}%（{{ fmtBytes(load.mem_used) }} / {{ fmtBytes(load.mem_total) }}）、
            根目錄 {{ load.disk_percent == null ? '—' : `${load.disk_percent.toFixed(0)}%` }}、{{ load.process_count ?? '—' }} 個進程
          </span>
          <div class="grow" />
          <el-radio-group v-model="hours" size="small" data-testid="hours">
            <el-radio-button :value="1">1 小時</el-radio-button>
            <el-radio-button :value="6">6 小時</el-radio-button>
            <el-radio-button :value="24">24 小時</el-radio-button>
            <el-radio-button :value="168">7 天</el-radio-button>
          </el-radio-group>
        </div>
        <div class="charts" v-loading="samples.isLoading.value">
          <LineChart
            v-for="c in charts"
            :key="c.title"
            :title="c.title"
            :times="times"
            :series="c.series"
            :max="c.max"
            :format="c.format"
            :from="windowFrom"
            :to="windowTo"
            :bucket-seconds="bucket"
          />
        </div>
        <div class="muted small">負載只保留 7 天；長期趨勢和告警交給 Prometheus 或 Zabbix。</div>
      </section>

      <div v-if="active" class="two">
        <section class="card">
          <div class="card-head"><b>前 20 個進程</b><span class="muted">依 CPU 排序；不收命令列參數（常帶密碼）</span></div>
          <el-table :data="detail.data.value?.processes ?? []" size="small" max-height="420" data-testid="processes">
            <el-table-column prop="pid" label="PID" width="70" />
            <el-table-column prop="name" label="名稱" min-width="120" />
            <el-table-column prop="user" label="使用者" width="90" />
            <el-table-column label="CPU" width="70" align="right"><template #default="{ row }">{{ row.cpu_percent.toFixed(1) }}%</template></el-table-column>
            <el-table-column label="記憶體" width="80" align="right"><template #default="{ row }">{{ row.mem_percent.toFixed(1) }}%</template></el-table-column>
            <el-table-column label="RSS" width="80" align="right"><template #default="{ row }">{{ fmtBytes(row.rss) }}</template></el-table-column>
          </el-table>
        </section>
        <section class="card">
          <div class="card-head"><b>監聽埠</b></div>
          <el-table :data="detail.data.value?.listening ?? []" size="small" max-height="420" data-testid="listening">
            <el-table-column prop="proto" label="協定" width="70" />
            <el-table-column label="位址" min-width="120"><template #default="{ row }"><span class="mono">{{ row.address }}</span></template></el-table-column>
            <el-table-column prop="port" label="埠" width="80" />
            <el-table-column label="進程" min-width="100"><template #default="{ row }">{{ row.process || '—' }}</template></el-table-column>
          </el-table>
        </section>
      </div>

      <section v-if="hw && active" class="card">
        <div class="card-head"><b>硬體與系統</b><span class="muted">每 10 分鐘更新（{{ fmtTime(detail.data.value?.hardware_at) }}）</span></div>
        <el-descriptions :column="3" size="small" border>
          <el-descriptions-item label="作業系統">{{ hw.os }}</el-descriptions-item>
          <el-descriptions-item label="架構">{{ hw.arch }}</el-descriptions-item>
          <el-descriptions-item label="CPU">{{ hw.cpu_model }} × {{ hw.cpu_count }}</el-descriptions-item>
          <el-descriptions-item label="記憶體">{{ fmtBytes(hw.mem_total as number) }}</el-descriptions-item>
          <el-descriptions-item label="磁碟" :span="2">
            <span v-for="d in (hw.disks as { mount: string; total: number }[]) ?? []" :key="d.mount" class="disk">{{ d.mount }} {{ fmtBytes(d.total) }}</span>
          </el-descriptions-item>
        </el-descriptions>
      </section>
    </template>
  </div>
</template>

<style scoped>
.page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.card {
  background: #fff;
  border-radius: 8px;
  padding: 14px 16px;
  border: 1px solid var(--el-border-color-lighter);
}
.title-row,
.card-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}
.title-row h2 {
  margin: 0;
  font-size: 18px;
}
.grow {
  flex: 1;
}
.muted {
  color: var(--el-text-color-secondary);
  font-size: 13px;
}
.small {
  font-size: 12px;
  margin-top: 6px;
}
.facts {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 22px;
  font-size: 13px;
}
.charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}
.two {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}
.mono {
  font-family: ui-monospace, monospace;
  font-size: 12px;
}
.cred {
  background: #0f172a;
  color: #e2e8f0;
  padding: 12px;
  border-radius: 6px;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-all;
}
.disk {
  margin-right: 14px;
}
</style>
