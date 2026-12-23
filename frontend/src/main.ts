import 'element-plus/dist/index.css'
import './assets/main.css'

import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import ElementPlus from 'element-plus'
import zhTw from 'element-plus/es/locale/lang/zh-tw'
import { createPinia } from 'pinia'
import { createApp } from 'vue'

import { setSessionExpiredHandler } from './api/http'
import App from './App.vue'
import { vPerm } from './directives/perm'
import router from './router'
import { useAuthStore } from './stores/auth'

const app = createApp(App)
const pinia = createPinia()

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: (count, error: unknown) => {
        const status = (error as { response?: { status?: number } })?.response?.status
        return status !== undefined && status < 500 ? false : count < 2
      },
      refetchOnWindowFocus: false,
    },
  },
})

app.use(pinia)
app.use(router)
app.use(VueQueryPlugin, { queryClient })
app.use(ElementPlus, { locale: zhTw })
app.directive('perm', vPerm)

setSessionExpiredHandler(() => {
  useAuthStore(pinia).clear()
  queryClient.clear()
  router.push({ name: 'login', query: { next: router.currentRoute.value.fullPath } })
})

app.mount('#app')
