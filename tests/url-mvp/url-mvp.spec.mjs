import { test, expect } from '@playwright/test';
import { mkdtemp, readFile, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';

const root = process.cwd();
const runCli = async (request, output) => {
  const requestPath = path.join(path.dirname(output), `${path.basename(output)}-request.json`);
  await writeFile(requestPath, JSON.stringify(request));
  return spawnSync('python3', ['scripts/stlc_run.py', '--request', requestPath, '--output', output], { cwd: root, encoding: 'utf8', timeout: 30_000 });
};

test('independently specified search journey returns the expected item', async ({ page }) => {
  await page.goto('http://127.0.0.1:8086/search?q=notebook');
  const expected = JSON.parse(await readFile(path.join(root, 'examples/website-fixture/expected-behavior.json'), 'utf8'));
  await expect(page.getByRole('heading', { name: expected.independent_expectations['/search?q=notebook'].h1 })).toBeVisible();
  await expect(page.locator('main li')).toHaveText(expected.independent_expectations['/search?q=notebook'].result);
});

test('URL run finds known-good routes, reports seeded 404, writes suite and replays it', async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'stlc-url-mvp-'));
  const reportPath = path.join(dir, 'report.json');
  const request = { mode: 'website_url', target: { url: 'http://127.0.0.1:8086/store' }, test_scope: null,
    authorization: { allowed_origins: ['http://127.0.0.1:8086'], max_pages: 20, max_depth: 4, timeout_ms: 3000 } };
  const result = await runCli(request, reportPath);
  expect(result.status).toBe(2);
  const report = JSON.parse(await readFile(reportPath, 'utf8'));
  expect(report.status).toBe('inconclusive');
  expect(report.test_scope).toEqual({ value: 'safe_smoke', source: 'default' });
  expect(report.report.page_count).toBeGreaterThanOrEqual(4);
  expect(report.findings.some(f => f.title?.includes('HTTP 404'))).toBeTruthy();
  const expected = JSON.parse(await readFile(path.join(root, 'examples/website-fixture/expected-behavior.json'), 'utf8'));
  const adapterPath = path.join(dir, `${report.run_id}-website-report.json`);
  const adapter = JSON.parse(await readFile(adapterPath, 'utf8'));
  for (const [route, behavior] of Object.entries(expected.independent_expectations)) {
    const observed = adapter.pages.find(p => new URL(p.url).pathname + new URL(p.url).search === route);
    expect(observed?.title).toBe(behavior.title);
    expect(observed?.headings?.[0]).toBe(behavior.h1);
  }
  expect(adapter.pages.find(p => new URL(p.url).pathname === expected.seeded_defect.path)?.http_status).toBe(expected.seeded_defect.actual_status);
  expect(adapter.pages.some(p => p.url.endsWith('/off-origin-redirect') && p.status === 'blocked')).toBeTruthy();
  expect(adapter.exploration.page_limit_reached).toBeFalsy();
  expect(adapter.test_cases.length).toBeGreaterThan(0);
  const suitePath = path.join(dir, adapter.test_suite);
  const suite = JSON.parse(await readFile(suitePath, 'utf8'));
  const replayPath = path.join(dir, 'replay.json');
  const replay = spawnSync('node', ['scripts/website-replay.mjs', suitePath, 'examples/website-fixture/policy.json', replayPath], { cwd: root, encoding: 'utf8', timeout: 30_000 });
  expect(replay.status).toBe(0);
  const replayReport = JSON.parse(await readFile(replayPath, 'utf8'));
  expect(replayReport.status).toBe('passed');
  expect(replayReport.cases.length).toBe(suite.cases.length);
});

test('URL run honors page limit and reports omitted pages', async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'stlc-url-budget-'));
  const reportPath = path.join(dir, 'report.json');
  const request = { mode: 'website_url', target: { url: 'http://127.0.0.1:8086/store' },
    authorization: { allowed_origins: ['http://127.0.0.1:8086'], max_pages: 2, max_depth: 5, timeout_ms: 3000 } };
  expect((await runCli(request, reportPath)).status).toBe(2);
  const report = JSON.parse(await readFile(reportPath, 'utf8'));
  const adapter = JSON.parse(await readFile(path.join(dir, `${report.run_id}-website-report.json`), 'utf8'));
  expect(adapter.pages.length).toBe(2);
  expect(adapter.exploration.page_limit_reached).toBeTruthy();
});

test('URL run bounds navigation time and exits cleanly after timeout', async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'stlc-url-timeout-'));
  const reportPath = path.join(dir, 'report.json');
  const request = { mode: 'website_url', target: { url: 'http://127.0.0.1:8086/slow' },
    authorization: { allowed_origins: ['http://127.0.0.1:8086'], max_pages: 1, max_depth: 1, timeout_ms: 1000 } };
  expect((await runCli(request, reportPath)).status).toBe(2);
  const report = JSON.parse(await readFile(reportPath, 'utf8'));
  expect(report.status).toBe('blocked');
  expect(report.report.exit_code).toBe(1);
});

test('URL authorization denial returns a blocked report before browser execution', async () => {
  const dir = await mkdtemp(path.join(os.tmpdir(), 'stlc-url-denied-'));
  const reportPath = path.join(dir, 'report.json');
  const request = { mode: 'website_url', target: { url: 'https://example.com/' },
    authorization: { allowed_origins: ['http://127.0.0.1:8086'] } };
  expect((await runCli(request, reportPath)).status).toBe(2);
  const report = JSON.parse(await readFile(reportPath, 'utf8'));
  expect(report.status).toBe('blocked');
  expect(report.findings[0].message).toContain('explicitly authorized');
  expect(report.cases).toHaveLength(0);
});
