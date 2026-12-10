// Phase 4 acceptance: browser matrix, approved visual baselines and URL regression, on the labeled fixture.
import { test, expect } from '@playwright/test';
import { mkdtemp, readFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';

const root = process.cwd();
const ORIGIN = 'http://127.0.0.1:8086';
const runsDir = path.join(root, 'artifacts', 'workflow-runs');
const readJson = async (...p) => JSON.parse(await readFile(path.join(...p), 'utf8'));
const variant = name => fetch(`${ORIGIN}/__fixture/variant?name=${name}`);
let env;

function cli(args) {
  const proc = spawnSync('python3', ['scripts/stlc_workflow.py', ...args], { cwd: root, encoding: 'utf8', timeout: 600_000, env });
  return proc;
}

test.describe.configure({ mode: 'serial' });

test.describe('matrix, visual baselines and regression', () => {
  const base = `p4-${randomUUID()}`;
  let report;

  test.beforeAll(async () => {
    test.setTimeout(600_000);
    env = { ...process.env, STLC_BASELINES_DIR: await mkdtemp(path.join(os.tmpdir(), 'stlc-baselines-')) };
    await variant('default');
    cli(['start', '--run-id', base, '--url', `${ORIGIN}/store`, '--allow-origin', ORIGIN, '--timeout-ms', '5000',
      '--expectations', 'examples/website-fixture/expected-behavior.json', '--browsers', 'chromium,firefox,webkit', '--visual']);
    report = await readJson(runsDir, base, 'test-report.json');
  });

  test.afterAll(async () => { await variant('default'); });

  test('runs the suite on every browser and reports per-browser results', async () => {
    expect(report.matrix.projects.sort()).toEqual(['chromium', 'firefox', 'webkit']);
    for (const p of ['chromium', 'firefox', 'webkit']) expect(report.matrix.per_project[p].passed).toBeGreaterThan(0);
    const execution = await readJson(runsDir, base, 'execution-results.json');
    const a11y = execution.cases.filter(c => c.case_id.startsWith('A11Y') && c.skip_reason !== 'primary-project-only');
    expect(new Set(a11y.map(c => c.project))).toEqual(new Set(['chromium'])); // browser-independent check runs once
    const broken = (await readJson(runsDir, base, 'defects.json')).defects.find(d => d.kind === 'broken_link');
    expect(broken.projects.sort()).toEqual(['chromium', 'firefox', 'webkit']);
    expect(broken.browser_scope).toBe('all tested browsers');
  });

  test('visual checks only propose baselines until a human approves them', async () => {
    expect(report.tests.visual_pending_approval).toBeGreaterThan(0);
    expect((await readJson(runsDir, base, 'defects.json')).defects.some(d => d.kind === 'visual')).toBeFalsy();
    const listing = JSON.parse(cli(['baselines', '--origin', ORIGIN]).stdout);
    expect(listing.baselines).toEqual({});
    const approve = cli(['approve-baseline', base, '--approver', 'acceptance-test', '--note', 'initial']);
    expect(approve.status).toBe(0);
    const after = JSON.parse(cli(['baselines', '--origin', ORIGIN]).stdout);
    expect(Object.keys(after.baselines).sort()).toEqual(['chromium', 'firefox', 'webkit']);
    expect(after.approvals[0]).toMatchObject({ approver: 'acceptance-test', source_run: base });
  });

  test('regression against an unchanged site finds no new failures and visual checks pass', async () => {
    test.setTimeout(600_000);
    const id = `p4-same-${randomUUID()}`;
    cli(['regress', base, '--run-id', id]);
    const r = await readJson(runsDir, id, 'test-report.json');
    expect(r.regression.new_failures).toEqual([]);
    expect(r.regression.newly_flaky).toEqual([]);
    expect(r.tests.visual_pending_approval).toBe(0);
    const baseManifest = await readJson(runsDir, base, 'suite', 'test-manifest.json');
    const manifest = await readJson(runsDir, id, 'suite', 'test-manifest.json');
    expect(manifest.checksums).toEqual(baseManifest.checksums); // the exact same suite was replayed
  });

  test('regression after a site change reports exactly the changed pages, with visual diffs', async () => {
    test.setTimeout(600_000);
    await variant('changed');
    const id = `p4-changed-${randomUUID()}`;
    const proc = cli(['regress', base, '--run-id', id]);
    await variant('default');
    expect(proc.status).toBe(1); // gate fails: /catalog now returns 500
    const r = await readJson(runsDir, id, 'test-report.json');
    const cases = Object.fromEntries((await readJson(runsDir, id, 'test-cases.json')).cases.map(c => [c.id, c]));
    const newlyFailingPaths = new Set(r.regression.new_failures.map(x => new URL(cases[x.split(' ')[0]].target_url).pathname));
    expect([...newlyFailingPaths].sort()).toEqual(['/catalog', '/store']);
    expect(r.regression.site_changes.status_changed).toContain(`${ORIGIN}/catalog: 200 -> 500`);
    const visual = (await readJson(runsDir, id, 'defects.json')).defects.filter(d => d.kind === 'visual');
    expect(visual.length).toBeGreaterThan(0);
    for (const d of visual) {
      expect(d.oracle.type).toBe('approved_baseline');
      expect(d.evidence.some(e => e.endsWith('-diff.png'))).toBeTruthy();
    }
  });
});

test('unsupported browser is blocked at authorization', async () => {
  const id = `p4-bad-${randomUUID()}`;
  const proc = spawnSync('python3', ['scripts/stlc_workflow.py', 'start', '--run-id', id, '--url', `${ORIGIN}/store`,
    '--allow-origin', ORIGIN, '--browsers', 'chromium,opera'], { cwd: root, encoding: 'utf8', timeout: 60_000 });
  expect(proc.status).toBe(2);
  const state = await readJson(runsDir, id, 'run-state.json');
  expect(state.stages.authorize.error).toContain('unsupported browsers');
});
