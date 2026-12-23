import { expect, test, type Page } from '@playwright/test'

// The public demo's 6-to-8-minute story (docs/demo.md), step by step, the way an interviewer clicks it.
// Safe to run against the live demo: what it adds it takes back (the racked server) or is what the
// story is meant to leave behind (a VM request, a config push); the nightly reset clears the rest.
async function evidence(page: Page, name: string) {
  if (process.env.EVIDENCE_DIR) await page.screenshot({ path: `${process.env.EVIDENCE_DIR}/${name}.png`, fullPage: true })
}

async function loginAs(page: Page, who: 'admin' | 'ops' | 'viewer') {
  await page.context().clearCookies()
  await page.goto('/login')
  await expect(page.getByTestId('public-demo-notice')).toBeVisible()
  await page.getByTestId(`demo-${who}`).click()
  await expect(page.getByTestId('current-user')).toBeVisible()
}

const stamp = Date.now().toString(36)

test('the public demo story, step by step', async ({ page }) => {
  await test.step('1. ops (支付) sees only 支付 on the dashboard; admin sees the whole company', async () => {
    await loginAs(page, 'ops')
    const opsTotal = Number((await page.getByTestId('stat-total').innerText()).replace(/\D/g, ''))
    await evidence(page, 'demo-1-ops-dashboard')
    await loginAs(page, 'admin')
    const adminTotal = Number((await page.getByTestId('stat-total').innerText()).replace(/\D/g, ''))
    expect(opsTotal).toBeGreaterThan(0)
    expect(adminTotal).toBeGreaterThan(opsTotal)
    await evidence(page, 'demo-1-admin-dashboard')
  })

  await test.step('2. 支付 → 支付 API → prod lists servers, VMs and both clouds in one table', async () => {
    await loginAs(page, 'ops')
    await page.getByRole('menuitem', { name: '資源清單' }).click()
    const tree = page.getByTestId('business-tree')
    await expect(tree.getByText('會員', { exact: true })).toHaveCount(0)
    await tree.getByText('支付 API', { exact: true }).click()
    const table = page.getByTestId('resource-table')
    await expect(table.locator('.el-table__row').first()).toBeVisible()
    await evidence(page, 'demo-2-pay-api')
  })

  await test.step('3. rack a server for 支付; a U taken by another line is masked', async () => {
    await page.getByRole('menuitem', { name: '機房與機櫃' }).click()
    await page.getByTestId('rack-tpe-nh-A01').click()
    const rack = page.getByTestId('rack-elevation')
    await expect(rack.getByText('已佔用（不在你的範圍）').first()).toBeVisible()
    await page.getByTestId('slot-41').click()
    const dialog = page.getByRole('dialog', { name: /上架設備/ })
    await dialog.getByRole('textbox', { name: '名稱' }).fill(`pay-demo-${stamp}`)
    await dialog.getByRole('textbox', { name: '序號' }).fill(`DEMO-${stamp}`)
    await dialog.getByTestId('device-node').click()
    await page.locator('.el-tree-select__popper .el-tree-node:not(.is-disabled)').getByText('prod', { exact: true }).first().click()
    await dialog.getByTestId('device-submit').click()
    await expect(rack.getByText(`pay-demo-${stamp}`)).toBeVisible()
    await evidence(page, 'demo-3-racked')
    await rack.getByTestId('unit-41').getByRole('button', { name: '下架' }).click()
    await page.locator('.el-message-box').getByRole('button').last().click()
    await expect(rack.getByText(`pay-demo-${stamp}`)).toHaveCount(0)
  })

  await test.step('4. admin runs 立即採集; the job, its diff and the change records show up', async () => {
    await loginAs(page, 'admin')
    await page.getByRole('menuitem', { name: '採集任務' }).click()
    for (const source of ['模擬 AWS（moto）', '模擬阿里雲']) {
      const row = page.getByTestId('sources').locator('.el-table__row', { hasText: source })
      const [res] = await Promise.all([
        page.waitForResponse((r) => r.url().includes('/run') && r.request().method() === 'POST'),
        row.getByRole('button', { name: '立即採集' }).click(),
      ])
      const job = await res.json()
      await expect(row).toContainText(`#${job.id}`, { timeout: 120_000 })
      await expect(row).toContainText('成功', { timeout: 120_000 })
    }
    await page.getByTestId('jobs').locator('.el-table__row').first().click()
    await expect(page.getByTestId('job-detail').getByTestId('job-log')).toContainText('對帳完成')
    await evidence(page, 'demo-4-job')
    await page.keyboard.press('Escape')
    await page.getByRole('menuitem', { name: '變更紀錄' }).click()
    await expect(page.getByTestId('change-list').locator('.el-timeline-item').first()).toBeVisible()
    await evidence(page, 'demo-4-changes')
  })

  const vm = `pay-demo-${stamp}`
  await test.step('5. ops requests a VM, admin approves, it is built under 支付 with an audit trail', async () => {
    await loginAs(page, 'ops')
    await page.getByRole('menuitem', { name: 'VM 申請' }).click()
    await page.getByTestId('new-vm-request').click()
    const dialog = page.getByRole('dialog', { name: '申請 VM' })
    await dialog.getByTestId('vmr-cluster').click()
    await page.locator('.el-select-dropdown__item:visible').first().click()
    await dialog.getByTestId('vmr-name').fill(vm)
    await dialog.getByTestId('vmr-submit').click()
    const detail = page.getByTestId('vm-request-detail')
    await expect(detail.getByTestId('vmr-status')).toHaveText('待核准')

    await loginAs(page, 'admin')
    await page.getByRole('menuitem', { name: '審批' }).click()
    const row = page.getByTestId('approvals').locator('.el-table__row', { hasText: vm })
    await row.getByRole('button', { name: '核准' }).click()
    await page.getByRole('dialog', { name: '核准申請' }).getByRole('button', { name: '核准' }).click()
    await expect(page.getByText('已核准，開始佈建')).toBeVisible()
    await page.getByRole('menuitem', { name: 'VM 申請' }).click()
    await page.getByTestId('vm-requests').locator('.el-table__row', { hasText: vm }).click()
    await expect(detail.getByTestId('vmr-status')).toHaveText('完成', { timeout: 120_000 })
    await evidence(page, 'demo-5-vm-built')
    await page.keyboard.press('Escape')
    await page.getByRole('menuitem', { name: '稽核時間軸' }).click()
    await page.getByPlaceholder('對象名稱').fill(vm)
    await page.getByPlaceholder('對象名稱').press('Enter')
    for (const action of ['provision', 'approve', 'submit']) {
      await expect(page.getByTestId('timeline').getByTestId(`tl-audit-${action}`).first()).toBeVisible()
    }
    await evidence(page, 'demo-5-timeline')
  })

  await test.step('6. ops dry-runs nginx v2 on 支付 API / staging, reads the diff, then pushes it', async () => {
    await loginAs(page, 'ops')
    await page.getByRole('menuitem', { name: '配置下發' }).click()
    await page.getByRole('tab', { name: '模板' }).click()
    await page.getByTestId('push-nginx-site').click()
    const dialog = page.getByTestId('config-push-dialog')
    await expect(dialog.getByTestId('push-version')).toContainText('v2')
    await dialog.getByTestId('push-node').click()
    await page.getByRole('option', { name: 'staging' }).first().click()
    await expect(dialog.getByTestId('push-preview')).toContainText('2 台')
    await dialog.getByTestId('push-submit').click()
    const detail = page.getByTestId('config-run-detail')
    await expect(detail.getByTestId('run-status')).toHaveText('成功', { timeout: 120_000 })
    // The reset leaves v1 on staging, so the first visitor sees v2's diff; after someone has pushed v2
    // the same dry-run correctly says nothing would change.
    await expect(detail.getByTestId('run-stats')).toHaveText(/\d+ (沒)?有變更/)
    const stats = await detail.getByTestId('run-stats').innerText()
    if (/\d+ 有變更/.test(stats)) {
      await detail.getByTestId('run-hosts').locator('.el-table__expand-icon').first().click()
      await expect(detail.getByTestId('diff').first()).toContainText('gzip')
      await evidence(page, 'demo-6-dry-run')
      await detail.getByTestId('promote').click()
      await expect(detail.getByTestId('run-status')).toHaveText('成功', { timeout: 120_000 })
      await evidence(page, 'demo-6-pushed')
    } else {
      test.info().annotations.push({ type: 'note', description: `staging already on v2: ${stats}` })
      await evidence(page, 'demo-6-dry-run-unchanged')
    }
  })

  await test.step('7. a host page shows load, processes and 納管; the topology follows 支付 down to racks', async () => {
    // (the push drawers from step 6 may still be open: go by address, as a visitor following the menu would land)
    await page.goto('/agents')
    const rows = page.getByTestId('agents').locator('.el-table__row')
    await expect(rows.first()).toBeVisible()
    await rows.first().locator('.el-link').first().click()
    await expect(page.getByTestId('host-page')).toBeVisible()
    await expect(page.getByTestId('processes')).not.toBeEmpty()
    await expect(page.getByTestId('chart-CPU').locator('path')).toHaveAttribute('d', /L/)
    await evidence(page, 'demo-7-host')
    await page.goto('/topology?view=business')
    const stat = page.getByTestId('topo-stat')
    await expect(stat).not.toHaveAttribute('data-ms', '', { timeout: 60_000 })
    expect(Number(await stat.getAttribute('data-nodes'))).toBeGreaterThan(10)
    await evidence(page, 'demo-7-topology')
  })

  await test.step('8. the API docs (Swagger) open', async () => {
    await page.goto('/api/docs')
    await expect(page.locator('.swagger-ui')).toBeVisible({ timeout: 60_000 })
    await evidence(page, 'demo-8-swagger')
  })
})
