import { expect, test, type Page } from '@playwright/test'

// Phase-2 demo story: 立即採集 against the simulators → see the job and its diff → one list for both clouds.
async function evidence(page: Page, name: string) {
  if (process.env.EVIDENCE_DIR) await page.screenshot({ path: `${process.env.EVIDENCE_DIR}/${name}.png`, fullPage: true })
}

async function loginAs(page: Page, who: 'admin' | 'ops' | 'viewer') {
  await page.goto('/login')
  await page.getByTestId(`demo-${who}`).click()
  await expect(page.getByTestId('current-user')).toBeVisible()
}

async function runAndWait(page: Page, sourceName: string) {
  // Find the row by the source's name: verify may have added more sources of the same kind.
  const row = page.getByTestId('sources').locator('.el-table__row', { hasText: sourceName })
  const button = row.getByRole('button', { name: '立即採集' })
  await expect(button).toBeEnabled()
  const [res] = await Promise.all([
    page.waitForResponse((r) => r.url().includes('/run') && r.request().method() === 'POST'),
    button.click(),
  ])
  const job = await res.json()
  // The source row's "最近一次" shows this job as 成功 once it settles (the page polls while it runs).
  await expect(row).toContainText(`#${job.id}`, { timeout: 45_000 })
  await expect(row).toContainText('成功', { timeout: 45_000 })
}

test('admin runs AWS and 阿里雲 collection and reads the job, its changes and one cloud list', async ({ page }) => {
  test.setTimeout(120_000)
  await loginAs(page, 'admin')
  await page.getByRole('menuitem', { name: '採集任務' }).click()
  await runAndWait(page, '模擬 AWS（moto）')
  await runAndWait(page, '模擬阿里雲')
  await runAndWait(page, '模擬 vCenter（vcsim）')
  await evidence(page, 'collect-jobs')

  await page.getByTestId('jobs').locator('.el-table__row').first().click()
  const detail = page.getByTestId('job-detail')
  await expect(detail.getByTestId('job-status')).toHaveText('成功')
  await expect(detail.getByTestId('job-log')).toContainText('對帳完成')
  await expect(detail.getByTestId('job-stats')).toBeVisible()
  await evidence(page, 'collect-job-detail')
  await page.keyboard.press('Escape')

  await page.getByRole('menuitem', { name: '變更紀錄' }).click()
  await expect(page.getByTestId('change-list').locator('.el-timeline-item').first()).toBeVisible()
  await evidence(page, 'collect-changes')

  await page.getByRole('menuitem', { name: '雲資源' }).click()
  const table = page.getByTestId('cloud-instances')
  await page.getByPlaceholder('名稱、ID、IP').fill('pay-api')
  await page.getByPlaceholder('名稱、ID、IP').press('Enter')
  await expect(table.getByText('AWS', { exact: true }).first()).toBeVisible()
  await expect(table.getByText('阿里雲', { exact: true }).first()).toBeVisible()
  await evidence(page, 'cloud-one-list')

  await page.getByRole('menuitem', { name: '虛擬化' }).click()
  await expect(page.getByTestId('virt-tree').getByText('模擬 vCenter（vcsim）')).toBeVisible()
  await page.getByTestId('virt-tree').getByText('模擬 vCenter（vcsim）').click()
  await expect(page.getByTestId('vm-table').getByText('pay-api-prod-vm-01')).toBeVisible()
  await evidence(page, 'virtualization-vcsim')
})

test('ops (支付) sees no platform sources and only 支付 changes', async ({ page }) => {
  await loginAs(page, 'ops')
  await page.getByRole('menuitem', { name: '採集任務' }).click()
  await expect(page.getByTestId('sources').getByText('No Data').or(page.getByTestId('sources').getByText('暫無資料'))).toBeVisible()
  await expect(page.getByTestId('sources').getByRole('button', { name: '立即採集' })).toHaveCount(0)
  await page.getByRole('menuitem', { name: '變更紀錄' }).click()
  const list = page.getByTestId('change-list')
  await expect(list.locator('.el-timeline-item').first()).toBeVisible()
  // Every change ops can see is on a 支付 resource (seed/sim names start with the service code).
  const names = await list.locator('.head .el-link').allInnerTexts()
  expect(names.length).toBeGreaterThan(0)
  for (const n of names) expect(n).toMatch(/^(pay|settle|risk)-|^支付/)
  await evidence(page, 'ops-changes-scoped')
})
