import { computed } from 'vue'

import { useBusinessNodesTree } from '@/api/generated/endpoints/business-nodes/business-nodes'
import type { TreeNode } from '@/api/generated/model'
import { useAuthStore } from '@/stores/auth'

export interface FlatNode {
  id: number
  name: string
  kind: string
  parent: number | null
  accessible: boolean
  label: string // "支付 / 支付 API / prod"
}

/** The 業務線樹 the caller may see, plus helpers for permissions and labels. */
export function useBusinessTree() {
  const query = useBusinessNodesTree({ query: { staleTime: 30_000 } })
  const auth = useAuthStore()

  const nodes = computed<TreeNode[]>(() => (query.data.value?.nodes ?? []) as TreeNode[])

  const flat = computed(() => {
    const out = new Map<number, FlatNode>()
    const walk = (list: TreeNode[], trail: string[]) => {
      for (const n of list) {
        const isRoot = n.parent === null
        const names = isRoot ? [] : [...trail, n.name]
        out.set(n.id, {
          id: n.id,
          name: n.name,
          kind: n.kind,
          parent: n.parent,
          accessible: n.accessible,
          label: isRoot ? n.name : names.join(' / '),
        })
        walk((n.children ?? []) as unknown as TreeNode[], names)
      }
    }
    walk(nodes.value, [])
    return out
  })

  function ancestors(id: number): number[] {
    const out: number[] = []
    let cur = flat.value.get(id)?.parent ?? null
    while (cur !== null) {
      out.push(cur)
      cur = flat.value.get(cur)?.parent ?? null
    }
    return out
  }

  /** Tree for <el-tree-select>, only nodes where the user holds `code` are selectable. */
  function selectable(code: string) {
    const map = (list: TreeNode[]): unknown[] =>
      list.map((n) => ({
        value: n.id,
        label: n.name,
        disabled: !auth.canOnNode(code, n.id, ancestors),
        children: map((n.children ?? []) as unknown as TreeNode[]),
      }))
    return map(nodes.value)
  }

  return {
    query,
    nodes,
    flat,
    ancestors,
    selectable,
    unassignedCount: computed(() => query.data.value?.unassigned_count ?? null),
  }
}
