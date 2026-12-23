import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'

import { useAuthStore } from '@/stores/auth'

// tree: 1 company → 2 支付 → 3 支付 API → 4 prod ; 1 → 5 會員
const parents: Record<number, number | null> = { 1: null, 2: 1, 3: 2, 4: 3, 5: 1 }
const ancestors = (id: number) => {
  const out: number[] = []
  let cur = parents[id] ?? null
  while (cur !== null) {
    out.push(cur)
    cur = parents[cur] ?? null
  }
  return out
}

describe('auth store permission helpers', () => {
  beforeEach(() => setActivePinia(createPinia()))

  it('scopes a line binding to that line and its subtree', () => {
    const auth = useAuthStore()
    auth.perms = {
      is_superuser: false,
      codes: ['resource.view', 'resource.change'],
      scopes: {
        'resource.view': { everything: false, node_ids: [2] },
        'resource.change': { everything: false, node_ids: [2] },
      },
    }
    expect(auth.can('resource.change')).toBe(true)
    expect(auth.can('idc.change')).toBe(false)
    expect(auth.canOnNode('resource.change', 4, ancestors)).toBe(true)
    expect(auth.canOnNode('resource.change', 5, ancestors)).toBe(false)
    expect(auth.canOnNode('resource.change', null, ancestors)).toBe(false)
    expect(auth.canEverywhere('resource.view')).toBe(false)
  })

  it('treats a company binding as everything, including 未歸屬', () => {
    const auth = useAuthStore()
    auth.perms = { is_superuser: false, codes: ['resource.view'], scopes: { 'resource.view': { everything: true, node_ids: [] } } }
    expect(auth.canOnNode('resource.view', null, ancestors)).toBe(true)
    expect(auth.canEverywhere('resource.view')).toBe(true)
  })

  it('knows nothing before login', () => {
    expect(useAuthStore().can('resource.view')).toBe(false)
  })
})
