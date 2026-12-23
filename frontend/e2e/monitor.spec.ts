import { expect, test, type Page } from '@playwright/test'

// Phase-5 demo story: 支付的維運 sees which hosts are 納管 / 失聯, opens a fake host whose real
// agent reports from inside its container (curves, top processes, listening ports), then follows
// 支付 API in the topology down to ESXi and racks. Admin draws the ~330-node virtualization view.
async function evidence(page: Page, name: string) {
  if (process.env.EVIDENCE_DIR) await page.screenshot({ path: `${process.env.EVIDENCE_DIR}/${name}.png`, fullPage: true })
}

async function loginAs(page: Page, who: 'admin' | 'ops' | 'viewer') {
  await page.context().clearCookies()
  await page.goto('/login')
  await page.getByTestId(`demo-${who}`).click()
  await expect(page.getByTestId('current-user')).toBeVisible()
}

async function drawn(page: Page) {
  const stat = page.getByTestId('topo-stat')
  await expect(stat).not.toHaveAttribute('data-ms', '', { timeout: 20_000 })
  const nodes = Number(await stat.getAttribute('data-nodes'))
  const ms = Number(await stat.getAttribute('data-ms'))
  return { nodes, ms }
}

test('dashboard and agent list show 納管 / 失聯 / 未納管 in scope', async ({ page }) => {
  await loginAs(page, 'ops')
  const card = page.getByTestId('managed-card')
  await expect(card.getByTestId('managed-count-lost')).toContainText('1')
  await evidence(page, 'monitor-dashboard')
  await page.getByRole('menuitem', { name: 'Agent 與納管' }).click()
  await expect(page.getByTestId('agents').locator('.el-table__row').first()).toBeVisible()
  await page.getByTestId('agent-state-filter').click()
  await page.getByRole('option', { name: '失聯' }).click()
  const rows = page.getByTestId('agents').locator('.el-table__row')
  await expect(rows).toHaveCount(1)
  await expect(rows.first()).toContainText('pay-api-prod-vm-001')
  await rows.first().getByText('pay-api-prod-vm-001').click()
  await expect(page.getByTestId('managed-state')).toHaveText('失聯')
  await evidence(page, 'monitor-lost-host')
})

test('a fake host reports from a real agent: curves, processes, listening ports', async ({ page }) => {
  await loginAs(page, 'ops')
  await page.getByRole('menuitem', { name: '資源清單' }).click()
  await page.getByTestId('search').fill('pay-api-prod-web-01')
  await page.getByTestId('search').press('Enter')
  const row = page.getByTestId('resource-table').locator('.el-table__row', { hasText: 'pay-api-prod-web-01' })
  await expect(row.getByTestId('managed-managed')).toBeVisible({ timeout: 90_000 })
  await row.click()
  await page.getByTestId('open-host').click()
  await expect(page.getByTestId('host-name')).toHaveText('pay-api-prod-web-01')
  await expect(page.getByTestId('managed-state')).toHaveText('已納管')
  await expect(page.getByTestId('agent-facts')).toContainText('Agent 2.0.0')
  await expect(page.getByTestId('processes')).toContainText('sshd')
  await expect(page.getByTestId('listening')).toContainText('22')
  // the stack is minutes old: in the 1-hour view (1-minute buckets) the curve is a real line, not one dot
  await page.getByTestId('hours').getByText('1 小時').click()
  await expect(page.getByTestId('chart-CPU').locator('path')).toHaveAttribute('d', /L/)
  await expect(page.getByTestId('register-agent')).toHaveCount(0)
  await evidence(page, 'monitor-host-real-agent')
})

test('ops can register an agent on an unmanaged 支付 host; viewer cannot', async ({ page }) => {
  await loginAs(page, 'ops')
  await page.goto('/resources?managed_state=unmanaged')
  await page.getByTestId('search').fill('pay-api-prod-vm')
  await page.getByTestId('search').press('Enter')
  const first = page.getByTestId('resource-table').locator('.el-table__row').first()
  await expect(first.getByTestId('managed-unmanaged')).toBeVisible()
  await first.click()
  await page.getByTestId('open-host').click()
  await expect(page.getByTestId('no-agent')).toBeVisible()
  const url = page.url()
  await expect(page.getByTestId('register-agent')).toBeVisible()
  await loginAs(page, 'viewer')
  await page.goto(url.replace(/^https?:\/\/[^/]+/, ''))
  await expect(page.getByTestId('host-name')).not.toHaveText('主機')
  await expect(page.getByTestId('register-agent')).toHaveCount(0)
})

test('ops follows 支付 in the topology; out-of-scope switches are masked; click opens the host', async ({ page }) => {
  await loginAs(page, 'ops')
  await page.getByRole('menuitem', { name: '拓樸圖' }).click()
  const business = await drawn(page)
  expect(business.nodes).toBeGreaterThan(100)
  await expect(page.locator('[data-testid="topo-node-hypervisor"]').first()).toBeAttached()
  await expect(page.locator('[data-testid="topo-node-rack"]').first()).toBeAttached()
  await evidence(page, 'topology-ops-business')

  await page.getByTestId('topo-view').getByText('網路').click()
  await drawn(page)
  await expect(page.locator('[data-testid="topo-node-masked"]').first()).toBeAttached()
  await expect(page.getByTestId('topo-canvas')).not.toContainText('sw-tor')
  await evidence(page, 'topology-ops-network-masked')

  await page.getByTestId('topo-view').getByText('雲端').click()
  await drawn(page)
  const node = page.locator('[data-testid="topo-node-resource"]').first()
  await node.click()
  await expect(page.getByTestId('host-page')).toBeVisible()
})

// The plan's target is ~250 nodes in 2 s (the next test). This view is bigger (~330 nodes): it must
// stay under 3 s; the measured numbers go into the acceptance record.
test('admin: the ~330-node virtualization view draws within 3 seconds', async ({ page }) => {
  await loginAs(page, 'admin')
  await page.goto('/topology?view=virtualization')
  const { nodes, ms } = await drawn(page)
  expect(nodes).toBeGreaterThanOrEqual(300)
  expect(ms).toBeLessThan(3000)
  await evidence(page, 'topology-admin-virtualization')
  const elk = await page.getByTestId('topo-stat').getAttribute('data-elk-ms')
  test.info().annotations.push({ type: 'timing', description: `virtualization: ${nodes} nodes, ${ms} ms (elk ${elk} ms)` })
})

test('admin: 支付 business view and the whole network view also draw within 2 seconds', async ({ page }) => {
  await loginAs(page, 'admin')
  await page.goto('/topology?view=network')
  const network = await drawn(page)
  expect(network.nodes).toBeGreaterThanOrEqual(150)
  expect(network.ms).toBeLessThan(2000)
  await evidence(page, 'topology-admin-network')
  await page.getByTestId('topo-view').getByText('業務線').click()
  // switching tabs starts from one line, not the whole company (~720 nodes)
  const firstLine = await drawn(page)
  expect(firstLine.nodes).toBeLessThan(400)
  await page.getByTestId('topo-node-filter').first().click()
  await page.getByRole('option', { name: '支付', exact: true }).click()
  const business = await drawn(page)
  expect(business.nodes).toBeGreaterThanOrEqual(150)
  expect(business.ms).toBeLessThan(2000)
  test.info().annotations.push({ type: 'timing', description: `network ${network.nodes}/${network.ms} ms, 支付 ${business.nodes}/${business.ms} ms` })
})
