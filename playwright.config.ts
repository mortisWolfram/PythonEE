import { defineConfig, devices } from '@playwright/test';
import { COURIER_URL, CUSTOMER_URL, SELLER_URL } from './tests/e2e/support/identity';

// Playwright-браузеры в окружении не скачаны: на Windows используем установленный Chrome.
const channel = process.env.E2E_CHANNEL ?? (process.platform === 'win32' ? 'chrome' : undefined);

// В compose-режиме SPA уже раздаёт nginx — dev-серверы поднимать не нужно.
const isCompose = process.env.E2E_TARGET === 'compose';

export default defineConfig({
  testDir: './tests/e2e',
  timeout: 90_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: [['list'], ['html', { open: 'never' }]],
  globalSetup: './tests/e2e/global-setup.ts',
  use: {
    baseURL: CUSTOMER_URL,
    channel,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'], channel },
    },
  ],
  webServer: isCompose
    ? undefined
    : [
        {
          command: 'npm run dev:customer',
          url: CUSTOMER_URL,
          reuseExistingServer: !process.env.CI,
          timeout: 180_000,
          stdout: 'ignore',
          stderr: 'pipe',
        },
        {
          command: 'npm run dev:seller',
          url: SELLER_URL,
          reuseExistingServer: !process.env.CI,
          timeout: 180_000,
          stdout: 'ignore',
          stderr: 'pipe',
        },
        {
          command: 'npm run dev:courier',
          url: COURIER_URL,
          reuseExistingServer: !process.env.CI,
          timeout: 180_000,
          stdout: 'ignore',
          stderr: 'pipe',
        },
      ],
});
