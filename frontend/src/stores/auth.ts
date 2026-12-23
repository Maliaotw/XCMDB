import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import { authLogin, authLogout } from '@/api/generated/endpoints/auth/auth'
import { mePermissions, meRetrieve } from '@/api/generated/endpoints/me/me'
import type { Me, MyPermissions } from '@/api/generated/model'
import { refreshAccessToken, setAccessToken } from '@/api/http'

export const useAuthStore = defineStore('auth', () => {
  const me = ref<Me | null>(null)
  const perms = ref<MyPermissions | null>(null)
  const ready = ref(false)

  const isLoggedIn = computed(() => me.value !== null)

  async function loadProfile() {
    const [profile, permissions] = await Promise.all([meRetrieve(), mePermissions()])
    me.value = profile
    perms.value = permissions
  }

  /** On page load: the access token is gone (memory only), so try the refresh cookie once. */
  async function bootstrap() {
    if (ready.value) return
    try {
      if (await refreshAccessToken()) await loadProfile()
    } catch {
      clear()
    } finally {
      ready.value = true
    }
  }

  async function login(username: string, password: string) {
    const { access } = await authLogin({ username, password })
    setAccessToken(access)
    await loadProfile()
  }

  async function logout() {
    try {
      await authLogout()
    } finally {
      clear()
    }
  }

  function clear() {
    setAccessToken(null)
    me.value = null
    perms.value = null
  }

  /** Has the permission code anywhere (menus, page access). */
  function can(code: string): boolean {
    if (!perms.value) return false
    return perms.value.is_superuser || perms.value.codes.includes(code)
  }

  /** Company-wide scope for the code (e.g. may see 未歸屬, may edit 機房). */
  function canEverywhere(code: string): boolean {
    if (!perms.value) return false
    return perms.value.is_superuser || perms.value.scopes[code]?.everything === true
  }

  /** Has the code on this node, given the node's ancestor ids (from the tree). */
  function canOnNode(code: string, nodeId: number | null, ancestors: (id: number) => number[]): boolean {
    if (canEverywhere(code)) return true
    if (nodeId === null || !perms.value) return false
    const granted = perms.value.scopes[code]?.node_ids ?? []
    return [nodeId, ...ancestors(nodeId)].some((id) => granted.includes(id))
  }

  return { me, perms, ready, isLoggedIn, bootstrap, login, logout, clear, can, canEverywhere, canOnNode }
})
