#!/usr/bin/env node
import { chromium } from '@playwright/test';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import process from 'node:process';
import { randomUUID } from 'node:crypto';

process.on('uncaughtException', error => {
  console.error(JSON.stringify({ status: 'blocked', error: String(error.message || error) }));
  process.exit(2);
});

function args(argv) {
  const result = {};
  for (let i = 0; i < argv.length; i++) {
    if (!argv[i].startsWith('--') || !argv[i + 1]) throw new Error(`Expected --option value near ${argv[i]}`);
    result[argv[i].slice(2)] = argv[++i];
  }
  return result;
}

const options = args(process.argv.slice(2));
if (!options.url || !options.policy) {
  console.error('Usage: node scripts/website-smoke.mjs --url <http(s)://...> --policy <json> [--output artifacts/website-report.json]');
  process.exit(2);
}

const target = new URL(options.url);
if (!['http:', 'https:'].includes(target.protocol) || target.username || target.password || target.hash) {
  throw new Error('Target must be an http(s) URL without embedded credentials or a fragment');
}
const policyPath = path.resolve(options.policy);
const policy = JSON.parse(await (await import('node:fs/promises')).readFile(policyPath, 'utf8'));
if (!Array.isArray(policy.allowed_origins) || !policy.allowed_origins.includes(target.origin)) {
  throw new Error(`Target origin is not explicitly authorized: ${target.origin}`);
}
const maxPages = Math.min(Math.max(Number(policy.max_pages) || 10, 1), 100);
const timeoutMs = Math.min(Math.max(Number(policy.timeout_ms) || 10000, 1000), 30000);
const runId = randomUUID();
const output = path.resolve(options.output || `artifacts/website-runs/${runId}/test-report.json`);
const evidenceDir = path.join(path.dirname(output), `${path.basename(output, path.extname(output))}-evidence`);
const suitePath = path.join(path.dirname(output), `${path.basename(output, path.extname(output))}-suite.json`);
await mkdir(evidenceDir, { recursive: true });

const report = {
  schema_version: '1.0', run_id: runId, mode: 'website_url', target_url: target.href,
  started_at: new Date().toISOString(), policy: { authorized_origin: target.origin, max_pages: maxPages, timeout_ms: timeoutMs, actions: 'read_only_navigation' },
  status: 'passed', pages: [], defects: [], limitations: ['Read-only same-origin link discovery only; no authenticated flows, form submission, accessibility audit, or business-rule oracle.'],
};
let browser;
try {
  browser = await chromium.launch({ headless: true });
  const context = await browser.newContext();
  await context.route('**/*', route => {
    const request = route.request();
    let requestUrl;
    try { requestUrl = new URL(request.url()); } catch { return route.abort(); }
    if (requestUrl.origin !== target.origin || !['GET', 'HEAD'].includes(request.method())) return route.abort('blockedbyclient');
    return route.fetch({ maxRedirects: 0 }).then(response => {
      const location = response.headers().location;
      if (response.status() >= 300 && response.status() < 400 && location) {
        const destination = new URL(location, request.url());
        if (destination.origin !== target.origin) {
          report.defects.push({ severity: 'blocked', title: 'Off-origin redirect blocked', url: request.url(), destination_origin: destination.origin, oracle_type: 'authorization_policy' });
          return route.abort('blockedbyclient');
        }
      }
      return route.fulfill({ response });
    }).catch(() => route.abort());
  });
  const queue = [{ url: target.href, depth: 0 }];
  const visited = new Set();
  while (queue.length && visited.size < maxPages) {
    const item = queue.shift();
    const normalized = new URL(item.url); normalized.hash = '';
    const url = normalized.href;
    if (visited.has(url)) continue;
    visited.add(url);
    const page = await context.newPage();
    page.setDefaultTimeout(timeoutMs);
    const entry = { url, depth: item.depth, status: 'passed', links_discovered: 0, evidence: null };
    try {
      const response = await page.goto(url, { waitUntil: 'domcontentloaded', timeout: timeoutMs });
      entry.http_status = response?.status() ?? null;
      const redirectLocation = response?.headers()?.location;
      if (redirectLocation) {
        const redirectUrl = new URL(redirectLocation, url);
        if (redirectUrl.origin !== target.origin) {
          entry.status = 'blocked';
          entry.error = `Off-origin redirect blocked: ${redirectUrl.origin}`;
          report.defects.push({ severity: 'blocked', title: 'Off-origin redirect blocked', url, destination_origin: redirectUrl.origin, oracle_type: 'authorization_policy' });
        }
      }
      entry.title = await page.title().catch(() => '');
      entry.headings = await page.locator('h1').allTextContents().catch(() => []);
      entry.assertions = [
        { name: 'http_success', status: response && response.status() >= 200 && response.status() < 300 ? 'passed' : 'failed' },
        { name: 'has_document_title', status: entry.title.trim() ? 'passed' : 'failed' },
        { name: 'has_primary_heading', status: entry.headings.some(h => h.trim()) ? 'passed' : 'failed' },
      ];
      const screenshot = path.join(evidenceDir, `${visited.size}.png`);
      await page.screenshot({ path: screenshot, fullPage: true, timeout: timeoutMs }).catch(() => {});
      entry.evidence = path.relative(path.dirname(output), screenshot);
      const anchors = await page.locator('a[href]').evaluateAll(els => els.map(a => ({ href: a.href, text: (a.innerText || a.getAttribute('aria-label') || '').trim() })).filter(x => x.href));
      const sameOrigin = new Map();
      for (const anchor of anchors) {
        try {
          const link = new URL(anchor.href);
          if (link.origin === target.origin && ['http:', 'https:'].includes(link.protocol)) {
            link.hash = '';
            sameOrigin.set(link.href, anchor.text);
          }
        } catch {}
      }
      entry.links_discovered = sameOrigin.size;
      if (entry.status === 'blocked') entry.assertions.forEach(assertion => { assertion.status = 'blocked'; });
      if (item.depth < (Number(policy.max_depth) || 3)) {
        for (const link of sameOrigin.keys()) if (!visited.has(link) && queue.length + visited.size < maxPages * 2) queue.push({ url: link, depth: item.depth + 1 });
      }
      for (const assertion of entry.assertions) {
        if (assertion.status === 'failed') report.defects.push({ severity: 'suspected', title: `${assertion.name} failed`, url, evidence: entry.evidence, oracle_type: 'standard_invariant' });
      }
      if (entry.http_status >= 400) report.defects.push({ severity: 'suspected', title: `Page returned HTTP ${entry.http_status}`, url, evidence: entry.evidence, oracle_type: 'standard_invariant' });
    } catch (error) {
      entry.status = 'blocked'; entry.error = String(error.message || error).slice(0, 300);
      report.defects.push({ severity: 'inconclusive', title: 'Page could not be inspected', url, reason: entry.error, oracle_type: 'observed_behavior' });
    } finally { await page.close(); }
    report.pages.push(entry);
  }
  await context.close();
  report.exploration = { discovered_pages: visited.size, inspected_pages: report.pages.filter(p => p.status === 'passed').length, queued_pages_remaining: queue.length, page_limit_reached: visited.size >= maxPages && queue.length > 0 };
  if (report.exploration.page_limit_reached) report.limitations.push(`Page limit reached (${maxPages}); remaining discovered pages were not inspected.`);
  if (report.pages.length && report.pages.every(p => p.status === 'blocked')) report.status = 'blocked';
  else if (report.pages.some(p => p.status === 'blocked') || report.defects.length || report.exploration.page_limit_reached) report.status = 'inconclusive';
} catch (error) {
  report.status = 'blocked'; report.error = String(error.message || error).slice(0, 500);
} finally {
  await browser?.close();
  const suite = {
    schema_version: '1.0', suite_id: `${runId}-observed-suite`, target_origin: target.origin,
    oracle_type: 'observed_behavior', replay_policy: 'mismatches are drift/inconclusive until independently confirmed',
    cases: report.pages.filter(entry => entry.status === 'passed' && entry.http_status < 400).map((entry, index) => ({
      case_id: `WEB-${String(index + 1).padStart(3, '0')}`, url: entry.url,
      expected: { title: entry.title || '', h1: (entry.headings || []).filter(Boolean) },
    })),
  };
  report.test_suite = path.relative(path.dirname(output), suitePath);
  report.test_cases = suite.cases.map(testCase => ({ ...testCase, status: 'recorded', oracle_type: suite.oracle_type }));
  report.finished_at = new Date().toISOString();
  await mkdir(path.dirname(output), { recursive: true });
  await writeFile(suitePath, `${JSON.stringify(suite, null, 2)}\n`);
  await writeFile(output, `${JSON.stringify(report, null, 2)}\n`);
  console.log(JSON.stringify({ run_id: runId, status: report.status, report: output, pages: report.pages.length, defects: report.defects.length }, null, 2));
}
if (report.status !== 'passed') process.exitCode = 1;
