import { expect, test, type Page } from '@playwright/test'

// Phase-3 demo story: ops 申請 VM → admin 核准 → 背景建機（vcsim）→ VM 掛在支付 → 稽核時間軸串起整段.
async function evidence(page: Page, name: string) {
  if (process.env.EVIDENCE_DIR) await page.screenshot({ path: `${process.env.EVIDENCE_DIR}/${name}.png`, fullPage: true })
}

async function loginAs(page: Page, who: 'admin' | 'ops' | 'viewer') {
  await page.context().clearCookies()
  await page.goto('/login')
  await page.getByTestId(`demo-${who}`).click()
  await expect(page.getByTestId('current-user')).toBeVisible()
}

test('ops requests a VM, admin approves it, it is built and lands in 支付 with an audit trail', async ({ page }) => {
  test.setTimeout(150_000)
  const name = `pay-e2e-${Date.now().toString(36)}`

  // --- ops: fill and submit the form -----------------------------------------------------------
  await loginAs(page, 'ops')
  await page.getByRole('menuitem', { name: 'VM 申請' }).click()
  await page.getByTestId('new-vm-request').click()
  const dialog = page.getByRole('dialog', { name: '申請 VM' })
  await dialog.getByTestId('vmr-cluster').click()
  // The vcsim cluster (collected by the 採集 journey) builds for real; any other cluster is simulated.
  const options = page.locator('.el-select-dropdown__item:visible')
  await expect(options.first()).toBeVisible()
  const vcsim = options.filter({ hasText: 'DC0_C0' })
  const onVcsim = (await vcsim.count()) > 0
  await (onVcsim ? vcsim.first() : options.first()).click()
  await dialog.getByTestId('vmr-name').fill(name)
  await evidence(page, 'vmr-form')
  await dialog.getByTestId('vmr-submit').click()

  const detail = page.getByTestId('vm-request-detail')
  await expect(detail.getByTestId('vmr-status')).toHaveText('待核准')
  await expect(detail).toContainText('支付')
  await evidence(page, 'vmr-submitted')
  // ops can't approve: the 審批 menu isn't there for them
  await expect(page.getByRole('menuitem', { name: '審批' })).toHaveCount(0)

  // --- admin: approve from the 審批 inbox ------------------------------------------------------
  await loginAs(page, 'admin')
  await page.getByRole('menuitem', { name: '審批' }).click()
  const row = page.getByTestId('approvals').locator('.el-table__row', { hasText: name })
  await expect(row).toBeVisible()
  await row.getByRole('button', { name: '核准' }).click()
  await page.getByRole('dialog', { name: '核准申請' }).getByRole('textbox').fill('同意擴容')
  await page.getByRole('dialog', { name: '核准申請' }).getByRole('button', { name: '核准' }).click()
  await expect(page.getByText('已核准，開始佈建')).toBeVisible()
  await evidence(page, 'vmr-approved')

  // --- the worker builds it; the request shows 完成 and links to the new VM ----------------------
  await page.getByRole('menuitem', { name: 'VM 申請' }).click()
  await page.getByTestId('vm-requests').locator('.el-table__row', { hasText: name }).click()
  await expect(detail.getByTestId('vmr-status')).toHaveText('完成', { timeout: 60_000 })
  await expect(detail.getByTestId('vmr-log')).toContainText('完成：VM UUID')
  if (onVcsim) await expect(detail).toContainText('vCenter（本機是 vcsim）')
  await evidence(page, 'vmr-done')
  await detail.getByTestId('vmr-vm-link').click()
  await expect(page.getByTestId('resource-detail')).toContainText(name)
  await page.keyboard.press('Escape')
  await page.keyboard.press('Escape')

  // --- the audit timeline tells the whole story --------------------------------------------------
  await page.getByRole('menuitem', { name: '稽核時間軸' }).click()
  await page.getByPlaceholder('對象名稱').fill(name)
  await page.getByPlaceholder('對象名稱').press('Enter')
  const tl = page.getByTestId('timeline')
  for (const action of ['provision', 'approve', 'submit', 'create']) {
    await expect(tl.getByTestId(`tl-audit-${action}`).first()).toBeVisible()
  }
  await expect(tl.getByTestId('tl-change-created').first()).toBeVisible()
  await evidence(page, 'vmr-timeline')
})

test('admin edits roles and grants, viewer sees but cannot change them', async ({ page }) => {
  test.setTimeout(60_000)
  const code = `e2e${Date.now().toString(36)}`
  await loginAs(page, 'admin')
  await page.getByRole('menuitem', { name: '權限管理' }).click()
  await page.getByTestId('new-role').click()
  const form = page.getByTestId('role-form')
  await form.getByTestId('role-code').fill(code)
  await form.getByTestId('role-name').fill('E2E 唯讀')
  await form.getByTestId('perm-resource.view').click()
  await form.getByTestId('perm-business.view').click()
  await page.getByTestId('role-save').click()
  await expect(page.getByTestId('roles')).toContainText('E2E 唯讀')
  await evidence(page, 'rbac-roles')

  await page.getByRole('tab', { name: '有效權限' }).click()
  await page.getByTestId('effective-user').click()
  await page.locator('.el-select-dropdown__item:visible', { hasText: '（ops）' }).click()
  await expect(page.getByTestId('effective')).toContainText('vm.request')
  await expect(page.getByTestId('effective')).toContainText('支付')
  await evidence(page, 'rbac-effective')

  await loginAs(page, 'viewer')
  await page.getByRole('menuitem', { name: '權限管理' }).click()
  await expect(page.getByTestId('roles')).toContainText('E2E 唯讀')
  await expect(page.getByTestId('new-role')).toHaveCount(0)
})
