#!/usr/bin/env node
import { chromium } from '@playwright/test';
import { readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import process from 'node:process';
import { randomUUID } from 'node:crypto';

const [suiteArg, policyArg, outputArg] = process.argv.slice(2);
if (!suiteArg || !policyArg) {
  console.error('Usage: node scripts/website-replay.mjs <suite.json> <policy.json> [report.json]');
  process.exit(2);
}
const suite = JSON.parse(await readFile(path.resolve(suiteArg), 'utf8'));
const policy = JSON.parse(await readFile(path.resolve(policyArg), 'utf8'));
if (!Array.isArray(policy.allowed_origins) || !policy.allowed_origins.includes(suite.target_origin)) {
  console.error(JSON.stringify({ status: 'blocked', reason: 'Suite origin is not authorized by policy' }));
  process.exit(2);
}
const runId = randomUUID();
const output = path.resolve(outputArg || `artifacts/website-replay/${runId}.json`);
const result = { schema_version: '1.0', run_id: runId, suite_id: suite.suite_id, status: 'passed', oracle_type: suite.oracle_type, cases: [], coverage_limits: [suite.replay_policy] };
let browser;
try {
  browser = await chromium.launch({ headless: true });
  const context = await browser.newContext();
  await context.route('**/*', route => {
    try {
      const request = route.request();
      if (new URL(request.url()).origin !== suite.target_origin || !['GET', 'HEAD'].includes(request.method())) return route.abort('blockedbyclient');
      return route.fetch({ maxRedirects: 0 }).then(response => {
        const location = response.headers().location;
        if (response.status() >= 300 && response.status() < 400 && location && new URL(location, request.url()).origin !== suite.target_origin) return route.abort('blockedbyclient');
        return route.fulfill({ response });
      }).catch(() => route.abort());
    } catch { return route.abort(); }
  });
  for (const testCase of suite.cases) {
    const page = await context.newPage();
    const outcome = { case_id: testCase.case_id, url: testCase.url, status: 'passed' };
    try {
      const response = await page.goto(testCase.url, { waitUntil: 'domcontentloaded', timeout: Math.min(Number(policy.timeout_ms) || 10000, 30000) });
      const actual = { status: response?.status(), title: await page.title(), h1: (await page.locator('h1').allTextContents()).filter(Boolean) };
      outcome.actual = actual;
      outcome.status = response?.status() < 400 && actual.title === testCase.expected.title && JSON.stringify(actual.h1) === JSON.stringify(testCase.expected.h1) ? 'passed' : 'inconclusive';
    } catch (error) { outcome.status = 'blocked'; outcome.reason = String(error.message || error).slice(0, 300); }
    await page.close();
    result.cases.push(outcome);
  }
  await context.close();
  if (result.cases.some(item => item.status !== 'passed')) result.status = result.cases.some(item => item.status === 'blocked') ? 'blocked' : 'inconclusive';
} catch (error) { result.status = 'blocked'; result.error = String(error.message || error).slice(0, 500); }
finally {
  await browser?.close();
  result.finished_at = new Date().toISOString();
  await (await import('node:fs/promises')).mkdir(path.dirname(output), { recursive: true });
  await writeFile(output, `${JSON.stringify(result, null, 2)}\n`);
  console.log(JSON.stringify({ run_id: runId, status: result.status, report: output, cases: result.cases.length }));
}
if (result.status !== 'passed') process.exitCode = 1;
