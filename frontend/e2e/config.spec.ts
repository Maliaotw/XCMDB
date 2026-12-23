import { expect, test, type Page } from '@playwright/test'

// Phase-4 demo story: viewer can look but not push → ops dry-runs nginx v2 on 支付 API and reads the
// diff → turns it into a real push, which waits for 審批 because prod is in it → admin approves →
// Ansible pushes to the 5 fake hosts. Runs after verify_config.py (hosts already carry v1).
async function evidence(page: Page, name: string) {
  if (process.env.EVIDENCE_DIR) await page.screenshot({ path: `${process.env.EVIDENCE_DIR}/${name}.png`, fullPage: true })
}

async function loginAs(page: Page, who: 'admin' | 'ops' | 'viewer') {
  await page.context().clearCookies()
  await page.goto('/login')
  await page.getByTestId(`demo-${who}`).click()
  await expect(page.getByTestId('current-user')).toBeVisible()
}

test('viewer sees config pushes but has no push button', async ({ page }) => {
  await loginAs(page, 'viewer')
  await page.getByRole('menuitem', { name: '配置下發' }).click()
  await expect(page.getByTestId('config-runs').locator('.el-table__row').first()).toBeVisible()
  await page.getByRole('tab', { name: '模板' }).click()
  await expect(page.getByTestId('config-templates')).toContainText('nginx 站台設定')
  await expect(page.getByTestId('push-nginx-site')).toHaveCount(0)
  await expect(page.getByTestId('new-template')).toHaveCount(0)
  await evidence(page, 'config-viewer')
})

test('ops dry-runs, promotes to a real push that waits for approval, admin approves, every host changes', async ({ page }) => {
  test.setTimeout(150_000)
  await loginAs(page, 'ops')
  await page.getByRole('menuitem', { name: '配置下發' }).click()
  await page.getByRole('tab', { name: '模板' }).click()
  await page.getByTestId('push-nginx-site').click()

  const dialog = page.getByTestId('config-push-dialog')
  await expect(dialog.getByTestId('push-version')).toContainText('v2')
  await dialog.getByTestId('push-node').click()
  await page.getByRole('option', { name: '支付 API', exact: true }).click()
  await expect(dialog.getByTestId('push-preview')).toContainText('5 台')
  await evidence(page, 'config-push-dialog')
  await dialog.getByTestId('push-submit').click()

  // dry-run: the drawer shows each host's diff; v2 adds gzip on top of v1
  const detail = page.getByTestId('config-run-detail')
  await expect(detail.getByTestId('run-status')).toHaveText('成功', { timeout: 60_000 })
  await expect(detail.getByTestId('run-stats')).toContainText('5 有變更')
  await detail.getByTestId('run-hosts').locator('.el-table__expand-icon').first().click()
  await expect(detail.getByTestId('diff').first()).toContainText('+    gzip on;')
  await evidence(page, 'config-dry-run-diff')

  // promote → prod is in the target, so it waits for 審批
  await detail.getByTestId('promote').click()
  await expect(detail.getByTestId('run-status')).toHaveText('待核准')
  await expect(detail).toContainText('要有審批權限的另一個人')
  await evidence(page, 'config-awaiting-approval')

  // admin approves from the 審批 inbox; the push runs and every host changes
  await loginAs(page, 'admin')
  await page.getByRole('menuitem', { name: '審批' }).click()
  const row = page.getByTestId('approvals').locator('.el-table__row', { hasText: 'nginx 站台設定 v2' }).first()
  await expect(row).toContainText('正式環境配置下發')
  await row.getByRole('button', { name: '核准' }).click()
  await page.getByRole('dialog', { name: '核准申請' }).getByRole('button', { name: '核准' }).click()
  await expect(page.getByText('已核准，開始下發')).toBeVisible()
  // decided: it left the 待審批 tab; open it from 全部
  await page.getByRole('tab', { name: '全部' }).click()
  await page.getByTestId('approvals').locator('.el-table__row', { hasText: 'nginx 站台設定 v2' }).first().click()
  await expect(detail.getByTestId('run-status')).toHaveText('成功', { timeout: 60_000 })
  await expect(detail.getByTestId('run-stats')).toHaveText('5 有變更')
  await expect(detail.getByTestId('run-log')).toContainText('核准，排隊執行')
  await evidence(page, 'config-pushed')
})
