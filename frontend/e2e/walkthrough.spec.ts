import { expect, test, type Page } from '@playwright/test'

// Walks the phase-1 demo story on seeded data (see backend seed_demo).
const DEMO_PASSWORD = process.env.DEMO_PASSWORD ?? 'xcmdb-demo'

/** Evidence for scripts/verify.sh: screenshots land in EVIDENCE_DIR when it is set. */
async function evidence(page: Page, name: string) {
  if (process.env.EVIDENCE_DIR) await page.screenshot({ path: `${process.env.EVIDENCE_DIR}/${name}.png` })
}

async function loginAs(page: Page, who: 'admin' | 'ops' | 'viewer') {
  await page.goto('/login')
  await page.getByTestId(`demo-${who}`).click()
  await expect(page.getByTestId('current-user')).toBeVisible()
}

test('ops only sees the 支付 line and can rack a server', async ({ page }) => {
  await loginAs(page, 'ops')
  await expect(page.getByTestId('stat-total')).toContainText(/\d+/)

  await page.getByRole('menuitem', { name: '資源清單' }).click()
  const tree = page.getByTestId('business-tree')
  await expect(tree.getByText('支付', { exact: true })).toBeVisible()
  await expect(tree.getByText('會員', { exact: true })).toHaveCount(0)
  await expect(page.getByTestId('unassigned')).toHaveCount(0)
  await evidence(page, 'ops-resources')

  await page.getByRole('menuitem', { name: '機房與機櫃' }).click()
  await page.getByTestId('rack-tpe-nh-A01').click()
  const rack = page.getByTestId('rack-elevation')
  await expect(rack.getByText('已佔用（不在你的範圍）').first()).toBeVisible()
  await evidence(page, 'ops-rack-masked')

  // The seed keeps the top 2U of every rack free.
  await page.getByTestId('slot-41').click()
  const dialog = page.getByRole('dialog', { name: /上架設備/ })
  await dialog.getByRole('textbox', { name: '名稱' }).fill('pay-e2e-01')
  await dialog.getByRole('textbox', { name: '序號' }).fill(`E2E-${Date.now()}`)
  await dialog.getByTestId('device-node').click()
  // Only nodes inside 支付 are enabled; pick the first prod.
  await page.locator('.el-tree-select__popper .el-tree-node:not(.is-disabled)').getByText('prod', { exact: true }).first().click()
  await dialog.getByTestId('device-submit').click()
  await expect(page.getByText('已上架到')).toBeVisible()
  await expect(rack.getByText('pay-e2e-01')).toBeVisible()
  await evidence(page, 'ops-rack-after-racking')

  // Take it back out so the test can run again.
  await rack.getByTestId('unit-41').getByRole('button', { name: '下架' }).click()
  await page.locator('.el-message-box').getByRole('button').last().click()
  await expect(rack.getByText('pay-e2e-01')).toHaveCount(0)

  // ops has no resource.delete; remove the test device as admin so demo data stays clean.
  const admin = await page.request.post('/api/v1/auth/login', { data: { username: 'admin', password: DEMO_PASSWORD } })
  const headers = { Authorization: `Bearer ${(await admin.json()).access}` }
  const found = await (await page.request.get('/api/v1/devices?search=pay-e2e-01', { headers })).json()
  for (const d of found.results) expect((await page.request.delete(`/api/v1/devices/${d.id}`, { headers })).status()).toBe(204)
})

test('admin sees every line and the 未歸屬 bucket', async ({ page }) => {
  await loginAs(page, 'admin')
  await page.getByRole('menuitem', { name: '資源清單' }).click()
  const tree = page.getByTestId('business-tree')
  for (const line of ['會員', '支付', '內容', '數據', '內部 IT']) {
    await expect(tree.getByText(line, { exact: true })).toBeVisible()
  }
  await page.getByTestId('unassigned').click()
  await expect(page.getByTestId('resource-table').getByText('未歸屬').first()).toBeVisible()
  await evidence(page, 'admin-unassigned')
})
