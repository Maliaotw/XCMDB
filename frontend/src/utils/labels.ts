export const KIND_LABEL: Record<string, string> = {
  server: '伺服器',
  network: '網通設備',
  storage: '儲存設備',
  other: '其他設備',
  vm: '虛擬機',
  cloud_instance: '雲主機',
  cloud_database: '雲資料庫',
}

export const SOURCE_LABEL: Record<string, string> = {
  idc: '機房',
  vcenter: 'vCenter',
  aws: 'AWS',
  aliyun: '阿里雲',
}

export const STATUS_LABEL: Record<string, string> = {
  in_use: '使用中',
  idle: '閒置',
  maintenance: '維修中',
  retired: '已下線',
}

export const NODE_KIND_LABEL: Record<string, string> = {
  company: '公司',
  line: '業務線',
  service: '服務',
  env: '環境',
}

export const DEVICE_KINDS = ['server', 'network', 'storage', 'other'] as const

export const STATUS_TAG: Record<string, 'success' | 'info' | 'warning' | 'danger'> = {
  in_use: 'success',
  idle: 'info',
  maintenance: 'warning',
  retired: 'danger',
}

export function options(map: Record<string, string>) {
  return Object.entries(map).map(([value, label]) => ({ value, label }))
}

/** Labels for the type-specific fields on the resource detail page; others are hidden. */
export const DETAIL_LABEL: Record<string, string> = {
  sn: '序號',
  asset_no: '資產編號',
  manufacturer: '廠牌',
  model: '型號',
  mgmt_ip: '管理 IP',
  cpu_cores: 'CPU 核心',
  memory_gb: '記憶體 (GB)',
  disk_gb: '磁碟 (GB)',
  warranty_until: '保固到期',
  u_start: '起始 U',
  u_end: '結束 U',
  u_height: '高度 (U)',
  uuid: 'UUID',
  os: '作業系統',
  cpu: 'vCPU',
  power_state: '電源',
  instance_id: '實例 ID',
  instance_type: '規格',
  public_ip: '公網 IP',
  state: '狀態',
  zone: '可用區',
  db_id: '資料庫 ID',
  engine: '引擎',
  engine_version: '版本',
  db_class: '規格',
  endpoint: '連線位址',
}

export const CHAIN_LABEL: Record<string, string> = {
  idc: '機房',
  rack: '機櫃',
  device: '實體機',
  vcenter: 'vCenter',
  cluster: '叢集',
  hypervisor: 'ESXi',
  vm: 'VM',
  cloud_account: '雲帳號',
  region: 'Region',
  vpc: 'VPC',
  cloud_instance: '雲主機',
  cloud_database: '雲資料庫',
}

// --- 採集（phase 2）---------------------------------------------------------------------------
export const SOURCE_KIND_LABEL: Record<string, string> = {
  vcenter: 'vCenter',
  redfish: 'iDRAC（Redfish）',
  aws: 'AWS',
  aliyun: '阿里雲',
}

export const JOB_STATUS_LABEL: Record<string, string> = {
  pending: '排隊中',
  running: '執行中',
  succeeded: '成功',
  failed: '失敗',
  cancelled: '已取消',
}

export const JOB_STATUS_TAG: Record<string, 'success' | 'info' | 'warning' | 'danger' | 'primary'> = {
  pending: 'info',
  running: 'primary',
  succeeded: 'success',
  failed: 'danger',
  cancelled: 'warning',
}

export const ACTIVE_JOB = new Set(['pending', 'running'])

export const ACTION_LABEL: Record<string, string> = {
  created: '新增',
  updated: '更新',
  gone: '消失',
  restored: '重新出現',
}

export const ACTION_TAG: Record<string, 'success' | 'info' | 'warning' | 'danger' | 'primary'> = {
  created: 'success',
  updated: 'primary',
  gone: 'danger',
  restored: 'warning',
}

/** 對帳結果 keys in the order people read them. */
export const STAT_LABEL: [string, string][] = [
  ['created', '新增'],
  ['updated', '更新'],
  ['gone', '消失'],
  ['restored', '重新出現'],
  ['assigned', '自動歸屬'],
  ['unchanged', '沒變'],
  ['skipped', '略過'],
]

export const POWER_LABEL: Record<string, string> = { on: '開機', off: '關機', suspended: '暫停' }

export function fmtTime(value: string | null | undefined): string {
  if (!value) return '—'
  const d = new Date(value)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

// --- 第三期：VM 申請、審批、稽核 --------------------------------------------------------------------
type Tag = 'success' | 'info' | 'warning' | 'danger' | 'primary'

export const VM_REQUEST_STATUS_TAG: Record<string, Tag> = {
  draft: 'info',
  pending: 'warning',
  provisioning: 'primary',
  done: 'success',
  failed: 'danger',
  rejected: 'danger',
  withdrawn: 'info',
}

/** 申請單的進度條：每個狀態落在第幾步（0 草稿、1 待核准、2 佈建中、3 完成） */
export const VM_REQUEST_STEP: Record<string, number> = {
  draft: 0,
  pending: 1,
  rejected: 1,
  withdrawn: 1,
  provisioning: 2,
  failed: 2,
  done: 4,
}

export const APPROVAL_STATUS_TAG: Record<string, Tag> = {
  pending: 'warning',
  approved: 'success',
  rejected: 'danger',
  withdrawn: 'info',
}

export const GUEST_OS_OPTIONS = [
  { value: 'ubuntu-24.04', label: 'Ubuntu 24.04' },
  { value: 'rocky-9', label: 'Rocky Linux 9' },
  { value: 'debian-12', label: 'Debian 12' },
  { value: 'windows-2022', label: 'Windows Server 2022' },
]

export const AUDIT_ACTION_TAG: Record<string, Tag> = {
  create: 'success',
  update: 'primary',
  delete: 'danger',
  login: 'info',
  login_failed: 'warning',
  approve: 'success',
  reject: 'danger',
  provision: 'success',
  provision_failed: 'danger',
  config_run: 'primary',
  config_done: 'success',
}

export const TARGET_TYPE_LABEL: Record<string, string> = {
  resource: '資源',
  device: '實體設備',
  virtualmachine: 'VM',
  vm: 'VM',
  server: '伺服器',
  cloud_instance: '雲主機',
  cloud_database: '雲資料庫',
  businessnode: '業務線節點',
  idc: '機房',
  rack: '機櫃',
  role: '角色',
  rolebinding: '授權',
  vmrequest: 'VM 申請',
  approval: '審批',
  apitoken: 'API Token',
  user: '帳號',
  collectsource: '採集來源',
  job: '採集任務',
  attributionrule: '歸屬規則',
  configtemplate: '配置模板',
  templateversion: '模板版本',
  templatevars: '變數覆蓋',
  hostaccess: '可下發主機',
  configrun: '下發任務',
}

// --- 第四期：配置下發 ------------------------------------------------------------------------------
export const CONFIG_RUN_STATUS_TAG: Record<string, Tag> = {
  awaiting_approval: 'warning',
  rejected: 'danger',
  queued: 'info',
  running: 'primary',
  succeeded: 'success',
  partial: 'warning',
  failed: 'danger',
  cancelled: 'info',
}

export const CONFIG_HOST_STATUS_TAG: Record<string, Tag> = {
  pending: 'info',
  running: 'primary',
  ok: 'success',
  changed: 'warning',
  failed: 'danger',
  unreachable: 'danger',
}

export const CONFIG_ACTIVE = ['queued', 'running']

/** "2 有變更、1 沒有變更、1 連不上" from a run's stats */
export function configStats(stats: unknown): string {
  const s = (stats ?? {}) as Record<string, number>
  const parts: string[] = []
  if (s.changed) parts.push(`${s.changed} 有變更`)
  if (s.ok) parts.push(`${s.ok} 沒有變更`)
  if (s.unreachable) parts.push(`${s.unreachable} 連不上`)
  if (s.failed) parts.push(`${s.failed} 失敗`)
  return parts.join('、') || '—'
}

// --- 第五期：納管狀態、負載、拓樸 ------------------------------------------------------------------
export const MANAGED_LABEL: Record<string, string> = { managed: '已納管', lost: '失聯', unmanaged: '未納管' }

export const MANAGED_TAG: Record<string, Tag> = { managed: 'success', lost: 'danger', unmanaged: 'info' }

/** Same colours as the tags, for dots and topology nodes. */
export const MANAGED_COLOR: Record<string, string> = { managed: '#16a34a', lost: '#dc2626', unmanaged: '#94a3b8' }

export const HOST_KINDS = new Set(['server', 'vm', 'cloud_instance'])

export function fmtBytes(n: number | null | undefined): string {
  if (n === null || n === undefined) return '—'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let v = n
  let i = 0
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i++
  }
  return `${v >= 10 || i === 0 ? v.toFixed(0) : v.toFixed(1)} ${units[i]}`
}

export function fmtRate(bps: number | null | undefined): string {
  return bps === null || bps === undefined ? '—' : `${fmtBytes(bps)}/s`
}

export function fmtAgo(value: string | null | undefined): string {
  if (!value) return '從未回報'
  const s = Math.max(0, Math.round((Date.now() - new Date(value).getTime()) / 1000))
  if (s < 60) return `${s} 秒前`
  if (s < 3600) return `${Math.round(s / 60)} 分鐘前`
  if (s < 86400) return `${Math.round(s / 3600)} 小時前`
  return `${Math.round(s / 86400)} 天前`
}
