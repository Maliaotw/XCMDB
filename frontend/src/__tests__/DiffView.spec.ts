import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'

import DiffView from '@/components/DiffView.vue'
import { configStats } from '@/utils/labels'

const diff = `--- a/etc/nginx/app.conf
+++ b/etc/nginx/app.conf
@@ -1,3 +1,3 @@
 server {
-    listen 8080;
+    listen 80;
 }
`

describe('DiffView', () => {
  it('marks added, removed, hunk and file lines', () => {
    const w = mount(DiffView, { props: { diff } })
    expect(w.findAll('.file')).toHaveLength(2)
    expect(w.find('.hunk').text()).toBe('@@ -1,3 +1,3 @@')
    expect(w.find('.del').text()).toBe('-    listen 8080;')
    expect(w.find('.add').text()).toBe('+    listen 80;')
    expect(w.findAll('.ctx').map((s) => s.text())).toEqual(['server {', '}'])
  })
})

describe('configStats', () => {
  it('says what happened per host, skipping zeros', () => {
    expect(configStats({ ok: 2, changed: 1, failed: 0, unreachable: 1, pending: 0, running: 0 })).toBe('1 有變更、2 沒有變更、1 連不上')
    expect(configStats({})).toBe('—')
    expect(configStats(null)).toBe('—')
  })
})
