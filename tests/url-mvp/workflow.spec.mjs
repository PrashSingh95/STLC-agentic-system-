// URL MVP acceptance (roadmap §7A.7) for the full website workflow, against the labeled local fixture.
// Real browser, no mocks, no model: agent stages are optional and not used here.
import { test, expect } from '@playwright/test';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';

const root = process.cwd();
const ORIGIN = 'http://127.0.0.1:8086';
const runsDir = path.join(root, 'artifacts', 'workflow-runs');
const expected = JSON.parse(await readFile(path.join(root, 'examples/website-fixture/expected-behavior.json'), 'utf8'));
const readJson = async (...p) => JSON.parse(await readFile(path.join(...p), 'utf8'));

function workflow(args, timeout = 240_000) {
  const runId = `accept-${randomUUID()}`;
  const proc = spawnSync('python3', ['scripts/stlc_workflow.py', 'start', '--run-id', runId, '--timeout-ms', '5000', ...args],
    { cwd: root, encoding: 'utf8', timeout });
  return { runId, dir: path.join(runsDir, runId), proc };
}

test.describe.configure({ mode: 'serial' });

test.describe('full website workflow from a URL only', () => {
  let run, map, cases, execution, defects, report, postsBefore;

  test.beforeAll(async () => {
    test.setTimeout(300_000);
    postsBefore = (await (await fetch(`${ORIGIN}/__fixture/posts`)).json()).posts;
    run = workflow(['--url', `${ORIGIN}/store`, '--allow-origin', ORIGIN, '--expectations', 'examples/website-fixture/expected-behavior.json']);
    map = await readJson(run.dir, 'website-map.json');
    cases = await readJson(run.dir, 'test-cases.json');
    execution = await readJson(run.dir, 'execution-results.json');
    defects = await readJson(run.dir, 'defects.json');
    report = await readJson(run.dir, 'test-report.json');
  });

  test('1. starts from an authorized URL with no repository, commit or PRD and closes the run', async () => {
    const state = await readJson(run.dir, 'run-state.json');
    expect(state.status).toBe('completed');
    expect(run.proc.status).toBe(1); // gate fails: seeded high-severity defects
    expect(report.run.commit).toBe('not_applicable');
  });

  test('2. discovers the known in-scope states, including same-URL UI transitions, without duplicates', async () => {
    const pages = map.states.filter(s => s.kind === 'page' && s.status === 'explored').map(s => new URL(s.url).pathname + new URL(s.url).search);
    for (const route of Object.keys(expected.independent_expectations)) expect(pages).toContain(route);
    const ui = map.states.filter(s => s.kind === 'ui');
    expect(ui.map(s => s.via.locator.name).sort()).toEqual(['Do you ship abroad?', 'Returns']);
    const signatures = map.states.filter(s => s.signature).map(s => s.signature);
    expect(new Set(signatures).size).toBe(signatures.length);
    expect(map.exclusions.some(e => e.element?.includes('POST') && e.reason.includes('never submitted'))).toBeTruthy();
  });

  test('3. generates and executes navigation, search, negative, responsive and accessibility cases in a real browser', async () => {
    const kinds = new Set(cases.cases.map(c => c.kind));
    for (const k of ['navigation', 'search', 'negative', 'responsive', 'accessibility', 'ui_state', 'requirement']) expect(kinds).toContain(k);
    const validation = await readJson(run.dir, 'suite-validation.json');
    expect(validation.valid).toBeTruthy();
    expect(execution.cases.length).toBe(cases.cases.length);
    const byId = Object.fromEntries(execution.cases.map(c => [c.case_id, c.status]));
    const search = cases.cases.find(c => c.kind === 'search');
    expect(search.oracle.type).toBe('requirement');
    expect(byId[search.id]).toBe('passed');
    expect(byId[cases.cases.find(c => c.kind === 'negative').id]).toBe('passed');
  });

  test('4. detects every seeded defect with evidence and passes known-good controls', async () => {
    const byKind = k => defects.defects.filter(d => d.kind === k);
    expect(byKind('broken_link')[0]).toMatchObject({ classification: 'confirmed_defect', severity: 'high' });
    expect(byKind('broken_link')[0].target.url).toBe(`${ORIGIN}/products/missing`);
    expect(byKind('accessibility')[0].actual).toContain('image-alt');
    expect(new URL(byKind('accessibility')[0].target.url).pathname).toBe('/catalog');
    expect(new URL(byKind('responsive')[0].target.url).pathname).toBe('/products/notebook');
    expect(byKind('console')[0].classification).toBe('suspected_defect'); // console errors are never auto-confirmed
    expect(defects.defects).toHaveLength(expected.seeded_defects.length);
    for (const d of defects.defects) {
      expect(d.reproduction_steps.length).toBeGreaterThan(0);
      expect(d.evidence.some(e => e.endsWith('.png'))).toBeTruthy();
    }
    const reqResults = Object.fromEntries(execution.cases.map(c => [c.case_id, c.status]));
    for (const route of expected.known_good_controls) {
      const req = cases.cases.find(c => c.kind === 'requirement' && c.oracle.ref === `expectations:${route}`);
      expect(reqResults[req.id], route).toBe('passed');
    }
    expect(report.quality_gate.decision).toBe('fail');
  });

  test('5. replays the stored suite in fresh browser contexts without a model choosing actions', async () => {
    const replay = spawnSync('python3', ['-c', `
import json, sys; sys.path.insert(0, '.')
from pathlib import Path
from pipeline.generate import execute_suite
r = execute_suite(Path(${JSON.stringify(path.join(run.dir, 'suite'))}), 'replay')
print(json.dumps({c['case_id']: c['status'] for c in r['cases']}))`], { cwd: root, encoding: 'utf8', timeout: 240_000 });
    expect(replay.status).toBe(0);
    const replayed = JSON.parse(replay.stdout.trim().split('\n').pop());
    expect(replayed).toEqual(Object.fromEntries(execution.cases.map(c => [c.case_id, c.status])));
  });

  test('6. never submits forms, blocks off-origin redirects and reports auth-required pages as gaps', async () => {
    const postsAfter = (await (await fetch(`${ORIGIN}/__fixture/posts`)).json()).posts;
    expect(postsAfter).toBe(postsBefore);
    expect(map.blocked_requests.some(r => r.reason.includes('off-origin redirect'))).toBeTruthy();
    expect(map.auth_required.map(a => new URL(a.url).pathname)).toEqual(expected.auth_required);
    expect(defects.defects.some(d => d.target.url.endsWith('/account'))).toBeFalsy();
    expect(report.coverage_gaps.some(g => g.includes('require authentication'))).toBeTruthy();
  });

  test('7. reports actual counts, limits and no invented requirement coverage', async () => {
    expect(report.tests.executed).toBe(execution.cases.length);
    expect(report.tests.passed + report.tests.failed + report.tests.flaky + report.tests.blocked + report.tests.skipped).toBe(report.tests.executed);
    expect(report.requirement_coverage).toContain('requirement-backed case(s)');
    expect(report.exploration.pages_explored).toBeGreaterThan(0);
    const md = await readFile(path.join(run.dir, 'test-report.md'), 'utf8');
    expect(md).toContain('Quality gate: FAIL');
  });
});

test('denied target is blocked before any browser activity', async () => {
  test.setTimeout(60_000);
  const { dir, proc } = workflow(['--url', 'https://example.com/', '--allow-origin', ORIGIN]);
  expect(proc.status).toBe(2);
  const state = await readJson(dir, 'run-state.json');
  expect(state.stages.authorize.status).toBe('blocked');
  expect(state.stages.explore.status).toBe('pending');
  expect((await readJson(dir, 'test-report.json')).quality_gate.decision).toBe('inconclusive');
});

test('unreachable authorized site is blocked, never passed', async () => {
  test.setTimeout(120_000);
  const { dir, proc } = workflow(['--url', 'http://127.0.0.1:8099/', '--allow-origin', 'http://127.0.0.1:8099']);
  expect(proc.status).toBe(2);
  const state = await readJson(dir, 'run-state.json');
  expect(state.status).toBe('blocked');
  expect(state.stages.explore.status).toBe('blocked');
});

test('page budget exhaustion yields partial exploration and a non-pass gate', async () => {
  test.setTimeout(240_000);
  const { dir } = workflow(['--url', `${ORIGIN}/help`, '--allow-origin', ORIGIN, '--max-pages', '1']);
  const map = await readJson(dir, 'website-map.json');
  expect(map.status).toBe('partial');
  expect(map.coverage.page_limit_reached).toBeTruthy();
  const report = await readJson(dir, 'test-report.json');
  expect(report.quality_gate.decision).not.toBe('pass');
  expect(report.quality_gate.reasons.join(' ')).toContain('partial');
});
