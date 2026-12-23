import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import { describe, expect, it } from 'vitest'

import type { ChangeRecord } from '@/api/generated/model'
import ChangeList from '@/components/ChangeList.vue'

const rows: ChangeRecord[] = [
  {
    id: 1,
    job: 7,
    source: 1,
    source_name: '模擬 AWS（moto）',
    resource: 42,
    resource_kind: 'cloud_instance',
    resource_name: 'member-api-tokyo-02',
    action: 'created',
    action_label: '新增',
    changes: [{ field: 'node', label: '業務線', old: null, new: '青石網路 / 會員 / 會員 API / prod', reason: '標籤 business=member' }],
    created_at: '2026-12-23T08:00:00Z',
  },
  {
    id: 2,
    job: 7,
    source: 1,
    source_name: '模擬 vCenter（vcsim）',
    resource: 43,
    resource_kind: 'vm',
    resource_name: 'report-stg-vm-01',
    action: 'updated',
    action_label: '更新',
    changes: [{ field: 'power_state', label: '電源', old: 'on', new: 'off' }],
    created_at: '2026-12-23T08:00:01Z',
  },
  {
    id: 3,
    job: 7,
    source: 1,
    source_name: '模擬 AWS（moto）',
    resource: null,
    resource_kind: 'cloud_instance',
    resource_name: 'tmp-tokyo-01',
    action: 'gone',
    action_label: '消失',
    changes: [],
    created_at: '2026-12-23T08:00:02Z',
  },
]

describe('ChangeList', () => {
  it('shows the action, the old → new diff and why a resource was attributed', async () => {
    const wrapper = mount(ChangeList, { props: { rows, showSource: true }, global: { plugins: [ElementPlus] } })
    const text = wrapper.text()
    expect(text).toContain('新增')
    expect(text).toContain('member-api-tokyo-02')
    expect(text).toContain('（標籤 business=member）')
    expect(text).not.toContain('（空）→')
    expect(text).toMatch(/電源\s*on\s*→\s*off/)
    expect(text).toContain('消失')
    expect(text).toContain('模擬 vCenter（vcsim）')
  })

  it('emits open-resource only for resources that still exist', async () => {
    const wrapper = mount(ChangeList, { props: { rows }, global: { plugins: [ElementPlus] } })
    const links = wrapper.findAll('.el-link')
    expect(links).toHaveLength(2)
    await links[0]!.trigger('click')
    expect(wrapper.emitted('open-resource')?.[0]).toEqual([42])
  })

  it('says so when there is nothing', () => {
    const wrapper = mount(ChangeList, { props: { rows: [] }, global: { plugins: [ElementPlus] } })
    expect(wrapper.text()).toContain('沒有變更紀錄')
  })
})
