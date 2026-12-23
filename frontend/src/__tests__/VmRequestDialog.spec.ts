import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus, { ElSelect } from 'element-plus'
import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

// The business tree arrives after the dialog opened (slow host): the node must still be filled in.
const flat = ref(new Map<number, { id: number; kind: string }>())
const create = vi.fn<(body: { node: number; cluster: number }) => Promise<{ id: number }>>(async () => ({ id: 9 }))

vi.mock('@tanstack/vue-query', () => ({ useQueryClient: () => ({ invalidateQueries: vi.fn<() => Promise<void>>() }) }))
vi.mock('@/composables/useBusinessTree', () => ({ useBusinessTree: () => ({ flat, ancestors: () => [], selectable: () => [] }) }))
vi.mock('@/stores/auth', () => ({ useAuthStore: () => ({ canOnNode: () => true }) }))
vi.mock('@/api/generated/endpoints/clusters/clusters', () => ({
  useClustersList: () => ({ data: ref({ results: [{ id: 5, name: 'DC0_C0', vcenter_name: 'vc' }] }) }),
}))
vi.mock('@/api/generated/endpoints/vm-requests/vm-requests', () => ({
  vmRequestsCreate: (body: { node: number; cluster: number }) => create(body),
  vmRequestsPartialUpdate: vi.fn<() => Promise<void>>(),
  vmRequestsSubmitCreate: vi.fn<() => Promise<void>>(async () => undefined),
}))

import VmRequestDialog from '@/components/VmRequestDialog.vue'

describe('VmRequestDialog', () => {
  it('fills the environment when the tree arrives after the dialog opened, and never sends node 0', async () => {
    const wrapper = mount(VmRequestDialog, {
      props: { modelValue: true },
      global: { plugins: [ElementPlus] },
      attachTo: document.body,
    })
    await flushPromises()
    const cluster = wrapper.findAllComponents(ElSelect).find((c) => c.attributes('data-testid') === 'vmr-cluster')
    cluster!.vm.$emit('update:modelValue', 5)
    document.querySelector<HTMLButtonElement>('[data-testid="vmr-submit"]')!.click()
    await flushPromises()
    expect(create).not.toHaveBeenCalled() // no environment yet: a warning, not a 400 about node 0

    flat.value = new Map([[42, { id: 42, kind: 'env' }]])
    await flushPromises()
    document.querySelector<HTMLButtonElement>('[data-testid="vmr-submit"]')!.click()
    await flushPromises()
    expect(create).toHaveBeenCalledOnce()
    expect(create.mock.calls[0]![0]).toMatchObject({ node: 42, cluster: 5 })
    wrapper.unmount()
  })
})
