import { flushPromises, mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { createPinia, setActivePinia } from 'pinia'
import { describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

vi.mock('vue-router', () => ({ useRoute: () => ({ params: { id: '1' } }) }))
vi.mock('@tanstack/vue-query', () => ({ useQueryClient: () => ({ invalidateQueries: vi.fn<() => Promise<void>>() }) }))
vi.mock('@/composables/useBusinessTree', () => ({ useBusinessTree: () => ({ ancestors: () => [] }) }))
vi.mock('@/api/generated/endpoints/devices/devices', () => ({ useDevicesPartialUpdate: () => ({ mutateAsync: vi.fn<() => Promise<void>>() }) }))
vi.mock('@/api/generated/endpoints/racks/racks', () => ({
  useRacksElevation: () => ({
    isLoading: ref(false),
    data: ref({
      rack: { id: 1, idc: 1, idc_name: '台北內湖', name: 'A01', height: 6, used_u: 3, device_count: 2 },
      free_u: 3,
      units: [
        { u_start: 4, u_height: 2, masked: false, device: 10, name: 'pay-db-01', device_kind: 'server', status: 'in_use', node_label: '支付 / 清結算 / prod' },
        { u_start: 1, u_height: 1, masked: true, device: null, name: null, device_kind: null, status: null, node_label: null },
      ],
    }),
  }),
}))

import RackView from '@/views/RackView.vue'

describe('RackView', () => {
  it('draws devices, masks out-of-scope ones and lists the free U', async () => {
    setActivePinia(createPinia())
    const wrapper = mount(RackView, {
      global: {
        plugins: [ElementPlus],
        stubs: { DeviceFormDialog: true, ResourceDetailDrawer: true },
      },
    })
    await flushPromises()
    expect(wrapper.get('[data-testid="unit-4"]').text()).toContain('pay-db-01')
    const masked = wrapper.get('[data-testid="unit-1"]').text()
    expect(masked).toContain('已佔用（不在你的範圍）')
    expect(masked).not.toContain('pay')
    // 6U rack, U4–5 and U1 taken → U6, U3, U2 free, listed top-down
    expect(wrapper.findAll('[data-testid^="slot-"]').map((s) => s.attributes('data-testid'))).toEqual([
      'slot-6',
      'slot-3',
      'slot-2',
    ])
    // grid row 1 is the top of the rack: a 2U device at U4–5 starts at row 2
    expect(wrapper.get('[data-testid="unit-4"]').attributes('style')).toContain('grid-row: 2 / span 2')
  })
})
