import type { Directive } from 'vue'

import { useAuthStore } from '@/stores/auth'

/**
 * v-perm="'resource.change'" removes the element when the user lacks the code anywhere.
 * UI sugar only; the backend checks every request again.
 */
export const vPerm: Directive<HTMLElement, string | string[]> = {
  mounted(el, binding) {
    const codes = Array.isArray(binding.value) ? binding.value : [binding.value]
    const auth = useAuthStore()
    if (!codes.some((c) => auth.can(c))) el.remove()
  },
}
