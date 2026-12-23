import process from 'node:process'
import { defineConfig, devices } from '@playwright/test'

/**
 * End-to-end against the real stack: `docker compose up --build` first, then `pnpm test:e2e`.
 * Override the target with E2E_BASE_URL.
 */
export default defineConfig({
  testDir: './e2e',
  timeout: 30_000,
  expect: { timeout: 7_000 },
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  workers: 1,
  reporter: process.env.CI ? 'github' : 'list',
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://localhost:8080',
    trace: 'retain-on-failure',
    headless: true,
    locale: 'zh-TW',
    // Use an already-installed Chromium instead of Playwright's download, e.g. inside a container.
    launchOptions: process.env.PW_CHROMIUM_PATH ? { executablePath: process.env.PW_CHROMIUM_PATH, args: ['--no-sandbox'] } : {},
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } }],
})
