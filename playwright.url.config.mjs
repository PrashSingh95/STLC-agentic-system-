import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './tests/url-mvp',
  fullyParallel: false,
  workers: 1, // suites share one fixture server and some switch its variant
  timeout: 30_000,
  expect: { timeout: 5_000 },
  reporter: [['list']],
  use: { ...devices['Desktop Chrome'] },
  webServer: {
    command: 'node examples/website-fixture/server.mjs',
    url: 'http://127.0.0.1:8086/store',
    reuseExistingServer: !process.env.CI,
    timeout: 15_000,
    env: { PORT: '8086' },
  },
});
