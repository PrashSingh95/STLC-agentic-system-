#!/usr/bin/env node
// Bounded, policy-gated website explorer. Produces website-map.json: page and UI states, transitions,
// interactive-element inventory with validated role/name locators, forms (never submitted except approved
// GET search), accessibility (axe), console errors, failed requests, phone-width overflow and evidence.
//
// Usage: node scripts/website-explore.mjs --url URL --policy policy.json --output-dir DIR
import { chromium } from '@playwright/test';
import { AxeBuilder } from '@axe-core/playwright';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { createHash, randomUUID } from 'node:crypto';
import path from 'node:path';
import process from 'node:process';

const RISKY = /\b(buy|purchase|pay|checkout|order|add to (cart|bag|basket)|delete|remove|cancel|submit|send|subscribe|sign ?(in|up|out)|log ?(in|out)|register|book|reserve|confirm|apply|upload|whatsapp|call|email us|share)\b/i;
const MOBILE = { width: 375, height: 812 };

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i += 2) {
    if (!argv[i]?.startsWith('--') || argv[i + 1] === undefined) throw new Error(`bad argument near ${argv[i]}`);
    out[argv[i].slice(2)] = argv[i + 1];
  }
  return out;
}

const clamp = (v, lo, hi, d) => Math.min(Math.max(Number.isFinite(Number(v)) ? Number(v) : d, lo), hi);
const sha = s => createHash('sha256').update(s).digest('hex').slice(0, 16);

function normalizeUrl(raw, base) {
  const u = new URL(raw, base);
  u.hash = '';
  for (const key of [...u.searchParams.keys()]) if (/^(utm_|fbclid|gclid)/i.test(key)) u.searchParams.delete(key);
  u.searchParams.sort();
  return u;
}

const opts = parseArgs(process.argv.slice(2));
if (!opts.url || !opts.policy || !opts['output-dir']) {
  console.error('Usage: node scripts/website-explore.mjs --url URL --policy policy.json --output-dir DIR');
  process.exit(2);
}
const target = new URL(opts.url);
const policy = JSON.parse(await readFile(path.resolve(opts.policy), 'utf8'));
const outDir = path.resolve(opts['output-dir']);
const evidenceDir = path.join(outDir, 'evidence');
await mkdir(evidenceDir, { recursive: true });

const map = {
  schema_version: '1.0', run_id: opts['run-id'] || randomUUID(), target: { url: target.href, origin: target.origin },
  started_at: new Date().toISOString(), policy: {}, states: [], transitions: [], broken_links: [], blocked_requests: [],
  exclusions: [], auth_required: [], search: { forms: [], exercised: [] }, coverage: { limitations: [] }, status: 'completed',
};

async function finish(code) {
  map.finished_at = new Date().toISOString();
  await writeFile(path.join(outDir, 'website-map.json'), `${JSON.stringify(map, null, 2)}\n`);
  console.log(JSON.stringify({ run_id: map.run_id, status: map.status, map: path.join(outDir, 'website-map.json'),
    states: map.states.length, transitions: map.transitions.length, broken_links: map.broken_links.length }));
  process.exit(code);
}

if (!['http:', 'https:'].includes(target.protocol) || target.username || target.password) {
  map.status = 'blocked'; map.error = 'target must be http(s) without credentials'; await finish(2);
}
if (!Array.isArray(policy.allowed_origins) || !policy.allowed_origins.includes(target.origin)) {
  map.status = 'blocked'; map.error = `target origin ${target.origin} is not explicitly authorized`; await finish(2);
}

const limits = {
  max_pages: clamp(policy.max_pages, 1, 100, 30),
  max_depth: clamp(policy.max_depth, 0, 10, 4),
  max_actions: clamp(policy.max_actions, 0, 500, 150),
  max_toggles_per_page: clamp(policy.max_toggles_per_page, 0, 25, 8),
  max_query_variants_per_path: clamp(policy.max_query_variants_per_path, 1, 20, 3),
  timeout_ms: clamp(policy.timeout_ms, 1000, 30000, 10000),
  budget_ms: clamp(policy.budget_ms, 10000, 1800000, 600000),
};
const dependencyOrigins = new Set(policy.allowed_dependency_origins || []);
const searchQueries = (policy.search_queries || []).filter(q => typeof q === 'string' && q.length <= 100).slice(0, 3);
map.policy = { authorized_origin: target.origin, dependency_origins: [...dependencyOrigins], ...limits,
  allow_search: policy.allow_search !== false, search_queries: searchQueries,
  actions: 'read-only navigation, ARIA tab/disclosure toggles, approved GET search only' };

const started = Date.now();
let actions = 0;
const overBudget = () => Date.now() - started > limits.budget_ms;
const states = new Map(); // signature -> state

let browser;
try {
  browser = await chromium.launch({ headless: true });
  map.browser = { name: 'chromium', version: browser.version(), viewport: '1280x720', mobile_viewport: `${MOBILE.width}x${MOBILE.height}` };
  const context = await browser.newContext({ viewport: { width: 1280, height: 720 } });
  await context.route('**/*', async route => {
    const request = route.request();
    let u;
    try { u = new URL(request.url()); } catch { return route.abort(); }
    if (u.protocol === 'data:' || u.protocol === 'blob:') return route.continue();
    const method = request.method();
    const sameOrigin = u.origin === target.origin;
    if (!['GET', 'HEAD'].includes(method) || (!sameOrigin && !dependencyOrigins.has(u.origin))) {
      if (map.blocked_requests.length < 200) map.blocked_requests.push({ method, url: u.href.slice(0, 300), reason: method === 'GET' || method === 'HEAD' ? 'origin not authorized' : 'non-read-only method' });
      return route.abort('blockedbyclient');
    }
    try {
      const response = await route.fetch({ maxRedirects: 0 });
      const location = response.headers().location;
      if (response.status() >= 300 && response.status() < 400 && location) {
        const dest = new URL(location, request.url());
        if (dest.origin !== target.origin && !dependencyOrigins.has(dest.origin)) {
          map.blocked_requests.push({ method, url: u.href, reason: `off-origin redirect to ${dest.origin}` });
          return route.abort('blockedbyclient');
        }
      }
      return await route.fulfill({ response });
    } catch { await route.abort().catch(() => {}); }
  });

  async function openPage(url) {
    const page = await context.newPage();
    page.setDefaultTimeout(limits.timeout_ms);
    const consoleErrors = [];
    const failedRequests = [];
    page.on('console', m => { if (m.type() === 'error' && !m.text().includes('ERR_BLOCKED_BY_CLIENT') && consoleErrors.length < 20) consoleErrors.push(m.text().slice(0, 300)); });
    page.on('pageerror', e => { if (consoleErrors.length < 20) consoleErrors.push(`pageerror: ${String(e.message).slice(0, 300)}`); });
    page.on('response', r => { const o = new URL(r.url()).origin; if (r.status() >= 400 && (o === target.origin || dependencyOrigins.has(o)) && r.url() !== url && failedRequests.length < 20) failedRequests.push({ method: r.request().method(), url: r.url().split('?')[0], status: r.status() }); });
    const response = await page.goto(url, { waitUntil: 'load', timeout: limits.timeout_ms });
    await page.waitForLoadState('networkidle', { timeout: Math.min(3000, limits.timeout_ms) }).catch(() => {});
    return { page, response, consoleErrors, failedRequests };
  }

  async function signature(page) {
    return sha(await page.evaluate(() => {
      const vis = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
      return location.pathname + location.search + '|' + [...document.querySelectorAll('h1,h2,h3,[role=tabpanel],section,dialog,[aria-expanded],[aria-selected]')]
        .filter(vis).map(e => `${e.tagName}:${e.getAttribute('aria-expanded') ?? ''}${e.getAttribute('aria-selected') ?? ''}:${(e.innerText || '').slice(0, 80)}`).join('|');
    }));
  }

  async function inventory(page) {
    const raw = await page.evaluate(() => {
      const vis = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
      const label = el => {
        if (el.getAttribute('aria-label')) return el.getAttribute('aria-label');
        const by = el.getAttribute('aria-labelledby');
        if (by) return by.split(/\s+/).map(id => document.getElementById(id)?.innerText || '').join(' ');
        if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) return l.innerText; }
        if (el.closest('label')) return el.closest('label').innerText;
        return el.innerText || el.value || el.getAttribute('title') || el.getAttribute('placeholder') || el.getAttribute('alt') || '';
      };
      const roleOf = el => {
        const r = el.getAttribute('role'); if (r) return r;
        const t = el.tagName.toLowerCase(), type = (el.getAttribute('type') || '').toLowerCase();
        if (t === 'a') return 'link';
        if (t === 'button' || (t === 'input' && ['button', 'submit', 'reset'].includes(type))) return 'button';
        if (t === 'select') return 'combobox';
        if (t === 'textarea') return 'textbox';
        if (t === 'input') return type === 'search' ? 'searchbox' : type === 'checkbox' ? 'checkbox' : type === 'radio' ? 'radio' : 'textbox';
        return t;
      };
      const els = [...document.querySelectorAll('a[href],button,input:not([type=hidden]),select,textarea,[role=tab],[role=button],[role=link],[role=menuitem],[role=searchbox]')].filter(vis).slice(0, 300);
      const forms = [...document.forms].map((f, i) => ({ index: i, method: (f.getAttribute('method') || 'get').toLowerCase(), action: f.action, role: f.getAttribute('role') || null,
        fields: [...f.elements].filter(e => e.name).map(e => ({ name: e.name, type: (e.getAttribute('type') || e.tagName).toLowerCase(), label: label(e).trim().slice(0, 80) })) }));
      return { forms, elements: els.map(el => {
        const form = el.form || el.closest('form');
        return { role: roleOf(el), name: label(el).replace(/\s+/g, ' ').trim().slice(0, 120), tag: el.tagName.toLowerCase(),
          type: (el.getAttribute('type') || '').toLowerCase() || null, href: el.tagName === 'A' ? el.href : null,
          expanded: el.getAttribute('aria-expanded'), selected: el.getAttribute('aria-selected'), controls: el.getAttribute('aria-controls'),
          form_index: form ? [...document.forms].indexOf(form) : null, form_method: form ? (form.getAttribute('method') || 'get').toLowerCase() : null,
          form_role: form ? form.getAttribute('role') : null, input_name: el.getAttribute('name'), test_id: el.getAttribute('data-testid') };
      }) };
    });
    const elements = [];
    for (const el of raw.elements) {
      let safety = 'not_exercised';
      if (el.role === 'link' && el.href) safety = new URL(el.href).origin === target.origin ? 'navigate' : 'external_link';
      else if (el.role === 'tab' || (el.role === 'button' && el.expanded !== null && el.form_index === null)) safety = 'toggle';
      else if ((el.role === 'searchbox' || /search|query|^q$/i.test(`${el.input_name || ''} ${el.name}`)) && el.form_method === 'get') safety = 'search_input';
      else if (el.form_method === 'post' || el.type === 'submit' || RISKY.test(el.name)) safety = 'unsafe';
      let locator = null;
      if (el.name && ['link', 'button', 'tab', 'searchbox', 'textbox', 'combobox', 'checkbox', 'radio', 'menuitem'].includes(el.role)) {
        const count = await page.getByRole(el.role, { name: el.name, exact: true }).count().catch(() => 0);
        locator = count === 1 ? { strategy: 'role', role: el.role, name: el.name } : null;
        if (!locator && el.test_id) locator = { strategy: 'test_id', test_id: el.test_id };
      }
      elements.push({ ...el, safety, locator, locator_status: locator ? 'unique' : 'unstable_or_unnamed' });
    }
    const forms = raw.forms.map(f => ({ ...f, classification: f.method === 'get' && (f.role === 'search' || f.fields.some(x => x.type === 'search' || /search|query|^q$/i.test(x.name))) ? 'search_get' : f.method === 'get' ? 'other_get' : 'mutating_never_submitted' }));
    return { elements, forms };
  }

  async function analyzePage(page, stateId) {
    const accessibility = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()
      .then(r => ({ violations: r.violations.map(v => ({ id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.length, targets: v.nodes.slice(0, 3).map(n => n.target.join(' ')) })) }))
      .catch(e => ({ violations: [], error: String(e.message || e).slice(0, 200) }));
    const desktop = path.join(evidenceDir, `${stateId}-desktop.png`);
    await page.screenshot({ path: desktop, fullPage: true }).catch(() => {});
    const original = page.viewportSize();
    await page.setViewportSize(MOBILE);
    await page.waitForTimeout(150);
    const responsive = await page.evaluate(w => {
      const doc = document.documentElement;
      const offenders = [...document.body.querySelectorAll('*')].filter(e => e.getBoundingClientRect().right > w + 1).slice(0, 5)
        .map(e => e.tagName.toLowerCase() + (e.id ? `#${e.id}` : '') + (e.className && typeof e.className === 'string' ? `.${e.className.split(' ')[0]}` : ''));
      return { viewport: `${w}px`, scroll_width: doc.scrollWidth, overflow: doc.scrollWidth > w + 1, offenders };
    }, MOBILE.width);
    const mobile = path.join(evidenceDir, `${stateId}-mobile.png`);
    await page.screenshot({ path: mobile, fullPage: false }).catch(() => {});
    if (original) await page.setViewportSize(original);
    return { accessibility, responsive, evidence: { desktop: path.relative(outDir, desktop), mobile: path.relative(outDir, mobile) } };
  }

  const queue = [{ url: normalizeUrl(target.href).href, depth: 0, from: null }];
  const visited = new Set();
  const variants = new Map();
  const incoming = new Map(); // url -> [{from, text}]
  let pageCount = 0;

  while (queue.length && pageCount < limits.max_pages) {
    if (overBudget()) { map.coverage.limitations.push(`Time budget exhausted (${limits.budget_ms} ms).`); map.status = 'partial'; break; }
    const item = queue.shift();
    if (visited.has(item.url)) continue;
    const u = new URL(item.url);
    const variantKey = u.pathname;
    if (u.search) {
      const n = (variants.get(variantKey) || 0) + 1;
      variants.set(variantKey, n);
      if (n > limits.max_query_variants_per_path) { map.exclusions.push({ url: item.url, reason: 'query-variant cap reached for path (trap protection)' }); continue; }
    }
    visited.add(item.url);
    pageCount += 1;
    const stateId = `S${String(map.states.length + 1).padStart(3, '0')}`;
    let opened;
    try { opened = await openPage(item.url); }
    catch (e) {
      map.states.push({ id: stateId, kind: 'page', url: item.url, depth: item.depth, status: 'blocked', error: String(e.message || e).slice(0, 300) });
      continue;
    }
    const { page, response, consoleErrors, failedRequests } = opened;
    try {
      const httpStatus = response?.status() ?? null;
      const finalUrl = normalizeUrl(page.url()).href;
      const state = { id: stateId, kind: 'page', url: item.url, final_url: finalUrl, depth: item.depth, status: 'explored', http_status: httpStatus,
        title: await page.title().catch(() => ''), h1: (await page.locator('h1').allInnerTexts().catch(() => [])).map(s => s.trim()).filter(Boolean),
        signature: await signature(page) };
      if (httpStatus === 401 || httpStatus === 403) {
        map.auth_required.push({ url: item.url, status: httpStatus, linked_from: (incoming.get(item.url) || []).map(e => e.from) });
      } else if (httpStatus >= 400) {
        for (const edge of incoming.get(item.url) || []) map.broken_links.push({ from: edge.from, to: item.url, text: edge.text, status: httpStatus });
      }
      Object.assign(state, await analyzePage(page, stateId));
      state.console_errors = consoleErrors; state.failed_requests = failedRequests;
      const inv = await inventory(page);
      state.elements = inv.elements; state.forms = inv.forms;
      state.links = [];
      for (const el of inv.elements.filter(e => e.safety === 'navigate')) {
        const to = normalizeUrl(el.href).href;
        state.links.push({ to, text: el.name, locator: el.locator });
        if (!incoming.has(to)) incoming.set(to, []);
        incoming.get(to).push({ from: item.url, text: el.name });
        if (to === item.url) continue;
        map.transitions.push({ from: stateId, to_url: to, action: { type: 'navigate', locator: el.locator, text: el.name } });
        if (!visited.has(to) && item.depth < limits.max_depth && !queue.some(q => q.url === to)) queue.push({ url: to, depth: item.depth + 1, from: item.url });
      }
      for (const f of inv.forms) {
        if (f.classification === 'mutating_never_submitted') map.exclusions.push({ url: item.url, element: `form[${f.index}] ${f.method.toUpperCase()} ${f.action}`, reason: 'state-changing form; never submitted without an approved test-environment policy' });
        if (f.classification === 'search_get' && !map.search.forms.some(s => s.action === f.action)) map.search.forms.push({ state: stateId, url: item.url, ...f, input: inv.elements.find(e => e.safety === 'search_input' && e.form_index === f.index)?.locator || null });
      }
      for (const el of inv.elements.filter(e => e.safety === 'unsafe')) map.exclusions.push({ url: item.url, element: `${el.role} "${el.name}"`, reason: 'potentially state-changing control; not exercised' });
      map.states.push(state);
      states.set(state.signature, state);
      await page.close();

      // Exercise ARIA toggles (tabs, disclosures) in a fresh page each, recording new UI states.
      const toggles = inv.elements.filter(e => e.safety === 'toggle' && e.locator).slice(0, limits.max_toggles_per_page);
      for (const toggle of toggles) {
        if (actions >= limits.max_actions || overBudget()) { map.coverage.limitations.push(`Action budget reached (${limits.max_actions}).`); break; }
        if (toggle.role === 'tab' && toggle.selected === 'true') continue; // already the visible state
        actions += 1;
        const fresh = await openPage(item.url);
        try {
          const loc = toggle.locator.strategy === 'role' ? fresh.page.getByRole(toggle.locator.role, { name: toggle.locator.name, exact: true }) : fresh.page.getByTestId(toggle.locator.test_id);
          const attr = toggle.role === 'tab' ? 'aria-selected' : 'aria-expanded';
          const before = await loc.getAttribute(attr);
          await loc.click({ timeout: limits.timeout_ms });
          await fresh.page.waitForTimeout(150);
          const after = await loc.getAttribute(attr);
          const controlsVisible = toggle.controls ? await fresh.page.locator(`#${toggle.controls}`).isVisible().catch(() => null) : null;
          const sig = await signature(fresh.page);
          const observed = { attribute: attr, before, after, controls: toggle.controls, controls_visible_after: controlsVisible };
          let toState = states.get(sig);
          if (!toState) {
            const uiId = `S${String(map.states.length + 1).padStart(3, '0')}`;
            const shot = path.join(evidenceDir, `${uiId}-desktop.png`);
            await fresh.page.screenshot({ path: shot, fullPage: true }).catch(() => {});
            toState = { id: uiId, kind: 'ui', url: item.url, depth: item.depth, status: 'explored', parent: stateId, signature: sig,
              via: { type: 'toggle', locator: toggle.locator }, observed, evidence: { desktop: path.relative(outDir, shot) },
              console_errors: fresh.consoleErrors };
            map.states.push(toState); states.set(sig, toState);
          }
          map.transitions.push({ from: stateId, to: toState.id, action: { type: 'toggle', locator: toggle.locator }, observed });
        } catch (e) {
          map.exclusions.push({ url: item.url, element: `${toggle.role} "${toggle.name}"`, reason: `toggle failed: ${String(e.message || e).slice(0, 150)}` });
        } finally { await fresh.page.close(); }
      }
    } catch (e) {
      map.states.push({ id: stateId, kind: 'page', url: item.url, depth: item.depth, status: 'blocked', error: String(e.message || e).slice(0, 300) });
      await page.close().catch(() => {});
    }
  }

  // Approved read-only search journeys (GET search forms only, approved queries only).
  if (map.policy.allow_search && searchQueries.length) {
    for (const form of map.search.forms.filter(f => f.input)) {
      for (const query of searchQueries) {
        if (actions >= limits.max_actions || overBudget()) break;
        actions += 1;
        const fresh = await openPage(form.url);
        try {
          const input = form.input.strategy === 'role' ? fresh.page.getByRole(form.input.role, { name: form.input.name, exact: true }) : fresh.page.getByTestId(form.input.test_id);
          await input.fill(query);
          await Promise.all([fresh.page.waitForLoadState('load'), input.press('Enter')]);
          await fresh.page.waitForLoadState('networkidle', { timeout: 3000 }).catch(() => {});
          map.search.exercised.push({ from_state: form.state, input: form.input, query, result_url: normalizeUrl(fresh.page.url()).href,
            title: await fresh.page.title(), h1: (await fresh.page.locator('h1').allInnerTexts()).map(s => s.trim()) });
        } catch (e) {
          map.search.exercised.push({ from_state: form.state, query, error: String(e.message || e).slice(0, 200) });
        } finally { await fresh.page.close(); }
      }
    }
  } else if (map.search.forms.length) {
    map.coverage.limitations.push('Search forms found but not exercised: no approved search_queries in policy.');
  }

  await context.close();
  const pageStates = map.states.filter(s => s.kind === 'page');
  map.coverage = { ...map.coverage, pages_explored: pageStates.filter(s => s.status === 'explored').length, pages_blocked: pageStates.filter(s => s.status === 'blocked').length,
    ui_states: map.states.filter(s => s.kind === 'ui').length, queued_remaining: queue.length, actions_used: actions, elapsed_ms: Date.now() - started,
    page_limit_reached: pageCount >= limits.max_pages && queue.length > 0 };
  if (map.coverage.page_limit_reached) { map.coverage.limitations.push(`Page limit reached (${limits.max_pages}); ${queue.length} discovered page(s) not explored.`); map.status = 'partial'; }
  if (!pageStates.some(s => s.status === 'explored')) map.status = 'blocked';
  if (map.auth_required.length) map.coverage.limitations.push(`${map.auth_required.length} page(s) require authentication (HTTP 401/403) and were not tested: no approved credentials.`);
  map.coverage.limitations.push('No authenticated areas, no state-changing actions; observed behavior is not proof of correctness.');
} catch (e) {
  map.status = 'blocked'; map.error = String(e.message || e).slice(0, 500);
} finally {
  await browser?.close();
}
await finish(map.status === 'blocked' ? 2 : 0);
