import process from 'node:process'
import { defineConfig, devices } from '@playwright/test'

/**
 * The public demo's click-through (docs/demo.md), against the one-container demo
 * (deploy/demo) or its public URL: E2E_BASE_URL=https://… pnpm test:e2e:demo
 * The demo host has a fraction of a CPU, so waits are longer than the local suite's.
 */
export default defineConfig({
  testDir: './e2e-demo',
  timeout: 240_000,
  expect: { timeout: 20_000 },
  forbidOnly: !!process.env.CI,
  retries: 0,
  workers: 1,
  reporter: process.env.CI ? 'github' : 'list',
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://localhost:10000',
    trace: 'retain-on-failure',
    video: process.env.E2E_VIDEO ? 'on' : 'off',
    headless: true,
    locale: 'zh-TW',
    launchOptions: process.env.PW_CHROMIUM_PATH ? { executablePath: process.env.PW_CHROMIUM_PATH, args: ['--no-sandbox'] } : {},
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } }],
})
