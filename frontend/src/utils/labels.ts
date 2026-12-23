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
