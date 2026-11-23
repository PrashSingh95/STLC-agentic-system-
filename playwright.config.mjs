import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './tests/browser',
  fullyParallel: true,
  retries: process.env.CI ? 1 : 0,
  workers: process.env.CI ? 2 : undefined,
  timeout: 15_000,
  expect: { timeout: 5_000 },
  reporter: [['list'], ['junit', {outputFile: 'artifacts/playwright-results.xml'}], ['html', {outputFolder: 'artifacts/playwright-report', open: 'never'}]],
  use: {
    baseURL: 'http://127.0.0.1:8085',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: {
    command: 'node examples/demo-repo/server.mjs',
    url: 'http://127.0.0.1:8085/api/health',
    reuseExistingServer: !process.env.CI,
    timeout: 15_000,
    env: { PORT: '8085' },
  },
});
