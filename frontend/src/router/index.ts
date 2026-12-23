import { createRouter, createWebHistory } from 'vue-router'

import { useAuthStore } from '@/stores/auth'

declare module 'vue-router' {
  interface RouteMeta {
    title?: string
    public?: boolean
    perm?: string
  }
}

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    { path: '/login', name: 'login', component: () => import('@/views/LoginView.vue'), meta: { public: true, title: '登入' } },
    {
      path: '/',
      component: () => import('@/layouts/AppLayout.vue'),
      children: [
        { path: '', name: 'dashboard', component: () => import('@/views/DashboardView.vue'), meta: { title: '儀表板' } },
        {
          path: 'resources',
          name: 'resources',
          component: () => import('@/views/ResourcesView.vue'),
          meta: { title: '資源清單', perm: 'resource.view' },
        },
        {
          path: 'idc',
          name: 'idc',
          component: () => import('@/views/IdcView.vue'),
          meta: { title: '機房與機櫃', perm: 'idc.view' },
        },
        {
          path: 'racks/:id',
          name: 'rack',
          component: () => import('@/views/RackView.vue'),
          meta: { title: '機櫃圖', perm: 'idc.view' },
        },
        {
          path: 'virtualization',
          name: 'virtualization',
          component: () => import('@/views/VirtualizationView.vue'),
          meta: { title: '虛擬化', perm: 'resource.view' },
        },
        {
          path: 'cloud',
          name: 'cloud',
          component: () => import('@/views/CloudView.vue'),
          meta: { title: '雲資源', perm: 'resource.view' },
        },
        {
          path: 'jobs',
          name: 'jobs',
          component: () => import('@/views/JobsView.vue'),
          meta: { title: '採集任務', perm: 'job.view' },
        },
        {
          path: 'changes',
          name: 'changes',
          component: () => import('@/views/ChangesView.vue'),
          meta: { title: '變更紀錄', perm: 'resource.view' },
        },
        {
          path: 'vm-requests',
          name: 'vm-requests',
          component: () => import('@/views/VmRequestsView.vue'),
          meta: { title: 'VM 申請', perm: 'request.view' },
        },
        {
          path: 'approvals',
          name: 'approvals',
          component: () => import('@/views/ApprovalsView.vue'),
          meta: { title: '審批', perm: 'request.view' },
        },
        {
          path: 'config',
          name: 'config',
          component: () => import('@/views/ConfigView.vue'),
          meta: { title: '配置下發', perm: 'config.view' },
        },
        {
          path: 'audit',
          name: 'audit',
          component: () => import('@/views/AuditView.vue'),
          meta: { title: '稽核時間軸', perm: 'audit.view' },
        },
        {
          path: 'rbac',
          name: 'rbac',
          component: () => import('@/views/RbacView.vue'),
          meta: { title: '權限管理', perm: 'rbac.view' },
        },
        {
          path: 'hosts/:id',
          name: 'host',
          component: () => import('@/views/HostView.vue'),
          meta: { title: '主機詳情', perm: 'resource.view' },
        },
        {
          path: 'agents',
          name: 'agents',
          component: () => import('@/views/AgentsView.vue'),
          meta: { title: 'Agent 與納管', perm: 'agent.view' },
        },
        {
          path: 'topology',
          name: 'topology',
          component: () => import('@/views/TopologyView.vue'),
          meta: { title: '拓樸圖', perm: 'resource.view' },
        },
        { path: 'tokens', name: 'tokens', component: () => import('@/views/TokensView.vue'), meta: { title: '我的 API Token' } },
        { path: 'forbidden', name: 'forbidden', component: () => import('@/views/ForbiddenView.vue'), meta: { title: '沒有權限' } },
      ],
    },
    { path: '/:pathMatch(.*)*', name: 'not-found', component: () => import('@/views/NotFoundView.vue'), meta: { public: true } },
  ],
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()
  await auth.bootstrap()
  if (to.meta.public) {
    if (to.name === 'login' && auth.isLoggedIn) return { name: 'dashboard' }
    return true
  }
  if (!auth.isLoggedIn) return { name: 'login', query: { next: to.fullPath } }
  if (to.meta.perm && !auth.can(to.meta.perm)) return { name: 'forbidden' }
  return true
})

router.afterEach((to) => {
  document.title = to.meta.title ? `${to.meta.title} · XCMDB` : 'XCMDB'
})

export default router
