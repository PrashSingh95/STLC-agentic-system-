// Phase 7 acceptance: CI events against the fixture with a real browser (dedupe, gate, bundle, targeted PR run).
import { test, expect } from '@playwright/test';
import { mkdtemp, readFile, writeFile, readdir } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';

const root = process.cwd();
const ORIGIN = 'http://127.0.0.1:8086';
const runsDir = path.join(root, 'artifacts', 'workflow-runs');
const readJson = async (...p) => JSON.parse(await readFile(path.join(...p), 'utf8'));

function ci(args, env = process.env) {
  const proc = spawnSync('python3', ['scripts/stlc_workflow.py', 'ci', '--url', `${ORIGIN}/store`, '--allow-origin', ORIGIN,
    '--timeout-ms', '5000', '--repo', 'acme/shop', ...args], { cwd: root, encoding: 'utf8', timeout: 600_000, env });
  return { status: proc.status, out: JSON.parse(proc.stdout.slice(proc.stdout.indexOf('{'))), stderr: proc.stderr };
}

test.describe.configure({ mode: 'serial' });

test.describe('CI integration', () => {
  const sha = randomUUID().replace(/-/g, '');
  let tmp, push;

  test.beforeAll(async () => {
    test.setTimeout(600_000);
    await fetch(`${ORIGIN}/__fixture/variant?name=default`);
    tmp = await mkdtemp(path.join(os.tmpdir(), 'stlc-ci-'));
    push = ci(['--event', 'push', '--sha', sha, '--expectations', 'examples/website-fixture/expected-behavior.json'],
      { ...process.env, GITHUB_STEP_SUMMARY: path.join(tmp, 'summary.md') });
  });

  test('push event pins the commit, fails the gate on the known high-severity defects and writes a job summary', async () => {
    expect(push.status).toBe(1);
    expect(push.out).toMatchObject({ deduplicated: false, status: 'completed', quality_gate: 'fail' });
    const report = await readJson(push.out.run_dir, 'test-report.json');
    expect(report.run.commit).toBe(sha);
    const summary = await readFile(path.join(tmp, 'summary.md'), 'utf8');
    expect(summary).toContain('quality gate **FAIL**');
    expect(summary).toContain(sha);
  });

  test('a repeated event reuses the run instead of executing again', async () => {
    const before = (await readdir(runsDir)).length;
    const again = ci(['--event', 'push', '--sha', sha, '--expectations', 'examples/website-fixture/expected-behavior.json']);
    expect(again.status).toBe(push.status);
    expect(again.out).toMatchObject({ deduplicated: true, run_id: push.out.run_id });
    expect((await readdir(runsDir)).length).toBe(before);
  });

  test('--fail-on changes which confirmed severities block', async () => {
    const lenient = ci(['--event', 'push', '--sha', `${sha}-lenient`, '--fail-on', 'critical']);
    expect(lenient.out.quality_gate).toBe('pass');
    expect(lenient.status).toBe(0);
  });

  test('a PR event replays an exported bundle, running only cases for the changed routes', async () => {
    test.setTimeout(600_000);
    const bundle = path.join(tmp, 'bundle');
    expect(spawnSync('python3', ['scripts/stlc_workflow.py', 'export-run', push.out.run_id, '--out', bundle], { cwd: root }).status).toBe(0);
    await writeFile(path.join(tmp, 'changed.txt'), 'src/pages/help/Tabs.tsx\n');
    await writeFile(path.join(tmp, 'impact.json'), JSON.stringify({
      rules: [{ files: ['src/pages/help/**'], routes: ['/help'] }], always_routes: ['/store'], always_kinds: ['negative'] }));
    const pr = ci(['--event', 'pull_request', '--pr', '7', '--sha', `${sha}-pr`, '--base-bundle', bundle,
      '--changed-files', path.join(tmp, 'changed.txt'), '--impact-map', path.join(tmp, 'impact.json')]);
    expect(pr.status).toBe(0);
    const report = await readJson(pr.out.run_dir, 'test-report.json');
    expect(report.selection.mode).toBe('targeted');
    const cases = Object.fromEntries((await readJson(pr.out.run_dir, 'test-cases.json')).cases.map(c => [c.id, c]));
    const executed = (await readJson(pr.out.run_dir, 'execution-results.json')).cases;
    expect(executed.length).toBe(report.selection.selected.length);
    const paths = new Set(executed.map(r => new URL(cases[r.case_id].target_url).pathname));
    for (const p of paths) expect(['/help', '/store'].includes(p) || p.startsWith('/__stlc_missing')).toBeTruthy();
    expect(paths.has('/help')).toBeTruthy();
    expect(report.regression.new_failures).toEqual([]);
    const baseManifest = await readJson(push.out.run_dir, 'suite', 'test-manifest.json');
    expect((await readJson(pr.out.run_dir, 'suite', 'test-manifest.json')).checksums).toEqual(baseManifest.checksums);
  });
});
