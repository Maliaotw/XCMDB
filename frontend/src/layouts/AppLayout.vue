<script setup lang="ts">
import {
  Checked,
  Cloudy,
  DataBoard,
  Document,
  Files,
  Key,
  Lock,
  Monitor,
  OfficeBuilding,
  Plus,
  Promotion,
  Share,
  Connection,
  Refresh,
  SwitchButton,
  Tickets,
  Timer,
} from '@element-plus/icons-vue'
import { useQueryClient } from '@tanstack/vue-query'
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { useAuthStore } from '@/stores/auth'

const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()

const menu = computed(() =>
  [
    { path: '/', title: '儀表板', icon: DataBoard },
    { path: '/resources', title: '資源清單', icon: Files, perm: 'resource.view' },
    { path: '/idc', title: '機房與機櫃', icon: OfficeBuilding, perm: 'idc.view' },
    { path: '/virtualization', title: '虛擬化', icon: Monitor, perm: 'resource.view' },
    { path: '/cloud', title: '雲資源', icon: Cloudy, perm: 'resource.view' },
    { path: '/topology', title: '拓樸圖', icon: Share, perm: 'resource.view' },
    { path: '/agents', title: 'Agent 與納管', icon: Connection, perm: 'agent.view' },
    { path: '/jobs', title: '採集任務', icon: Refresh, perm: 'job.view' },
    { path: '/changes', title: '變更紀錄', icon: Tickets, perm: 'resource.view' },
    { path: '/vm-requests', title: 'VM 申請', icon: Plus, perm: 'request.view' },
    { path: '/config', title: '配置下發', icon: Promotion, perm: 'config.view' },
    { path: '/approvals', title: '審批', icon: Checked, perm: 'approval.decide' },
    { path: '/audit', title: '稽核時間軸', icon: Timer, perm: 'audit.view' },
    { path: '/rbac', title: '權限管理', icon: Lock, perm: 'rbac.view' },
  ].filter((m) => !m.perm || auth.can(m.perm)),
)

const active = computed(() => {
  if (route.path.startsWith('/racks')) return '/idc'
  if (route.path.startsWith('/hosts')) return '/resources'
  return route.path
})

const scopeText = computed(() => {
  if (!auth.perms) return ''
  if (auth.canEverywhere('resource.view')) return '範圍：全公司'
  return '範圍：部分業務線'
})

async function logout() {
  await auth.logout()
  queryClient.clear()
  router.push({ name: 'login' })
}
</script>

<template>
  <el-container class="shell">
    <el-aside width="208px" class="aside">
      <div class="brand">XCMDB <span>v2</span></div>
      <el-menu :default-active="active" router class="menu" background-color="transparent" text-color="#cbd5e1" active-text-color="#fff">
        <el-menu-item v-for="m in menu" :key="m.path" :index="m.path">
          <el-icon><component :is="m.icon" /></el-icon>
          <span>{{ m.title }}</span>
        </el-menu-item>
      </el-menu>
      <a class="docs" href="/api/docs" target="_blank" rel="noopener">
        <el-icon><Document /></el-icon> API 文件
      </a>
    </el-aside>
    <el-container>
      <el-header class="header">
        <div class="crumb">{{ route.meta.title }}</div>
        <div class="who">
          <el-tag size="small" type="info" effect="plain">{{ scopeText }}</el-tag>
          <span data-testid="current-user">{{ auth.me?.name }}</span>
          <el-button text :icon="Key" data-testid="my-tokens" @click="router.push({ name: 'tokens' })">API Token</el-button>
          <el-button text :icon="SwitchButton" @click="logout">登出</el-button>
        </div>
      </el-header>
      <el-main class="main">
        <RouterView />
      </el-main>
    </el-container>
  </el-container>
</template>

<style scoped>
.shell {
  height: 100%;
}
.aside {
  background: var(--xc-sidebar);
  display: flex;
  flex-direction: column;
}
.brand {
  color: #fff;
  font-weight: 700;
  font-size: 18px;
  padding: 18px 20px;
  letter-spacing: 0.5px;
}
.brand span {
  font-size: 12px;
  color: #93c5fd;
  margin-left: 4px;
}
.menu {
  border-right: none;
  flex: 1;
}
.menu :deep(.el-menu-item.is-active) {
  background: var(--xc-sidebar-active);
}
.docs {
  color: #94a3b8;
  padding: 14px 20px;
  text-decoration: none;
  font-size: 13px;
  display: flex;
  gap: 6px;
  align-items: center;
}
.header {
  background: #fff;
  border-bottom: 1px solid #e5e7eb;
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.crumb {
  font-weight: 600;
}
.who {
  display: flex;
  align-items: center;
  gap: 12px;
}
.main {
  padding: 0;
}
</style>
