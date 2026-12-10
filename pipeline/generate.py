"""Render validated DSL cases into a Playwright suite, validate it, and execute it in fresh browser contexts.

All page-derived strings are embedded as JSON literals (ensure_ascii) so untrusted page content cannot inject
code. The generated suite enforces the same origin/method policy as the explorer at the browser context."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PW_CLI = (ROOT / "node_modules" / "@playwright" / "test" / "cli.js").resolve()
AXE_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]


def js(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True)


def _loc(loc: dict[str, Any]) -> str:
    if loc.get("strategy", "role") == "test_id":
        return f"page.getByTestId({js(loc['test_id'])})"
    return f"page.getByRole({js(loc['role'])}, {{ name: {js(loc['name'])}, exact: true }})"


def _step(s: dict[str, Any]) -> str:
    op = s["op"]
    if op == "goto":
        return f"S.res = await page.goto({js(s['url'])}, {{ waitUntil: 'load' }});"
    if op == "click":
        return f"await {_loc(s['locator'])}.click(); await page.waitForLoadState('load');"
    if op == "fill":
        return f"await {_loc(s['locator'])}.fill({js(s['value'])});"
    if op == "press":
        return f"await {_loc(s['locator'])}.press({js(s['key'])}); await page.waitForLoadState('load');"
    raise ValueError(op)


def _assert(a: dict[str, Any]) -> str:
    t = a["type"]
    if t == "status_below":
        return f"expect(S.res?.status() ?? 0, 'HTTP status').toBeLessThan({int(a.get('value', 400))});"
    if t == "status_between":
        return (f"expect(S.res?.status() ?? 0, 'HTTP status').toBeGreaterThanOrEqual({int(a['min'])}); "
                f"expect(S.res?.status() ?? 0, 'HTTP status').toBeLessThanOrEqual({int(a['max'])});")
    if t == "title_nonempty":
        return "await expect.poll(async () => (await page.title()).trim(), { message: 'document title' }).not.toBe('');"
    if t == "title_equals":
        return f"await expect(page).toHaveTitle({js(a['value'])});"
    if t == "h1_present":
        return "await expect.poll(async () => (await page.locator('h1').allInnerTexts()).filter(t => t.trim()), { message: 'non-empty <h1> elements' }).not.toEqual([]);"
    if t == "h1_equals":
        return f"await expect(page.locator('h1').first()).toHaveText({js(a['value'])});"
    if t == "text_visible":
        return f"await expect(page.getByText({js(a['value'])}, {{ exact: true }}).first()).toBeVisible();"
    if t == "locator_visible":
        return f"await expect({_loc(a['locator'])}).toBeVisible();"
    if t == "attribute_equals":
        return f"await expect({_loc(a['locator'])}).toHaveAttribute({js(a['attribute'])}, {js(a['value'])});"
    if t == "url_contains":
        return f"expect(page.url()).toContain({js(a['value'])});"
    if t == "axe_no_violations":
        impacts = a.get("impacts", ["serious", "critical"])
        return (f"{{ const r = await new AxeBuilder({{ page }}).withTags({js(AXE_TAGS)}).analyze(); "
                f"const bad = r.violations.filter(v => {js(impacts)}.includes(v.impact)).map(v => `${{v.id}} (${{v.impact}}): ${{v.help}} [${{v.nodes.length}} node(s): ${{v.nodes.slice(0, 3).map(n => n.target.join(' ')).join(', ')}}]`); "
                "expect(bad, 'axe violations').toEqual([]); }")
    if t == "no_horizontal_overflow":
        w = int(a.get("width", 375))
        return (f"{{ await page.setViewportSize({{ width: {w}, height: 812 }}); await page.waitForTimeout(150); "
                "const m = await page.evaluate(() => ({ scrollWidth: document.documentElement.scrollWidth })); "
                f"expect(m.scrollWidth, 'document scrollWidth at {w}px').toBeLessThanOrEqual({w + 1}); }}")
    if t == "no_console_errors":
        return "await page.waitForLoadState('networkidle').catch(() => {}); expect(S.consoleErrors, 'console errors').toEqual([]);"
    if t == "visual_matches":
        name, ratio = js(a["name"]), float(a.get("max_diff_ratio", 0.001))
        return (f"await page.waitForLoadState('networkidle').catch(() => {{}}); "
                f"if (hasBaseline({name})) {{ await expect(page).toHaveScreenshot({name}, {{ fullPage: true, animations: 'disabled', maxDiffPixelRatio: {ratio} }}); }} "
                f"else {{ await proposeBaseline(page, {name}); test.skip(true, 'visual-baseline-proposed'); }}")
    raise ValueError(t)


DESKTOP = {"chromium": "Desktop Chrome", "firefox": "Desktop Firefox", "webkit": "Desktop Safari"}


def projects_for(matrix: dict[str, Any] | None) -> list[dict[str, str]]:
    """[{name, device}] — desktop browsers first (the first project is the primary one), then emulated devices."""
    matrix = matrix or {}
    out = [{"name": b, "device": DESKTOP[b]} for b in (matrix.get("browsers") or ["chromium"])]
    for device in matrix.get("devices") or []:
        out.append({"name": "device-" + "".join(c if c.isalnum() else "-" for c in device.lower()).strip("-"), "device": device})
    return out


def render_suite(test_cases: dict[str, Any], allowed_origins: list[str], dependency_origins: list[str], timeout_ms: int,
                 matrix: dict[str, Any] | None = None, baseline_key: str | None = None) -> tuple[str, str]:
    # Portable: bare package imports (resolved from the repo's node_modules wherever the run directory lives) and the
    # baseline store resolved at run time from STLC_BASELINE_ROOT, so a suite can be exported and replayed in CI.
    projects = projects_for(matrix)
    header = f"""// Generated by the STLC pipeline. Do not edit by hand: regenerate from test-cases.json.
import {{ test as base, expect }} from '@playwright/test';
import {{ AxeBuilder }} from '@axe-core/playwright';
import {{ existsSync, mkdirSync }} from 'node:fs';
import {{ dirname, join }} from 'node:path';
import {{ fileURLToPath }} from 'node:url';

const PRIMARY = {js(projects[0]["name"])};
const BASELINE_KEY = {js(baseline_key or "")};
const BASELINE_DIR = BASELINE_KEY && process.env.STLC_BASELINE_ROOT ? join(process.env.STLC_BASELINE_ROOT, BASELINE_KEY) : '';  // looked up at run time
const PROPOSED_DIR = join(dirname(fileURLToPath(import.meta.url)), '..', 'visual', 'proposed');
const hasBaseline = name => !!BASELINE_DIR && existsSync(join(BASELINE_DIR, test.info().project.name, name));
async function proposeBaseline(page, name) {{
  const out = join(PROPOSED_DIR, test.info().project.name, name);
  mkdirSync(dirname(out), {{ recursive: true }});
  // Same capture settings as toHaveScreenshot, so proposed baselines are comparable (CSS pixels, no caret/animations).
  await page.screenshot({{ path: out, fullPage: true, animations: 'disabled', caret: 'hide', scale: 'css' }});
}}

const ALLOWED = new Set({js(sorted(allowed_origins))});
const DEPENDENCIES = new Set({js(sorted(dependency_origins))});

const test = base.extend({{
  context: async ({{ context }}, use) => {{
    await context.route('**/*', async route => {{
      const request = route.request();
      let u; try {{ u = new URL(request.url()); }} catch {{ return route.abort(); }}
      if (u.protocol === 'data:' || u.protocol === 'blob:') return route.continue();
      if (!['GET', 'HEAD'].includes(request.method()) || (!ALLOWED.has(u.origin) && !DEPENDENCIES.has(u.origin))) return route.abort('blockedbyclient');
      try {{
        const response = await route.fetch({{ maxRedirects: 0 }});
        const location = response.headers().location;
        if (response.status() >= 300 && response.status() < 400 && location) {{
          const dest = new URL(location, request.url());
          if (!ALLOWED.has(dest.origin) && !DEPENDENCIES.has(dest.origin)) return await route.abort('blockedbyclient');
        }}
        return await route.fulfill({{ response }});
      }} catch {{ await route.abort().catch(() => {{}}); }}  // page closed or navigated mid-request: not an app failure
    }});
    await use(context);
  }},
}});

function state(page) {{
  const S = {{ res: null, consoleErrors: [] }};
  // ERR_BLOCKED_BY_CLIENT comes from this suite's own origin policy, not from the application.
  page.on('console', m => {{ if (m.type() === 'error' && !m.text().includes('ERR_BLOCKED_BY_CLIENT')) S.consoleErrors.push(m.text().slice(0, 300)); }});
  page.on('pageerror', e => S.consoleErrors.push(`pageerror: ${{String(e.message).slice(0, 300)}}`));
  return S;
}}
"""
    body = []
    for case in test_cases["cases"]:
        lines = [_step(s) for s in case["steps"]] + [_assert(a) for a in case["assertions"]]
        inner = "\n  ".join(lines)
        scope = "\n  test.skip(test.info().project.name !== PRIMARY, 'primary-project-only');" if case.get("scope") == "primary" else ""
        body.append(f"test({js(case['id'] + ' ' + case['title'])}, async ({{ page }}) => {{{scope}\n  const S = state(page);\n  {inner}\n}});\n")
    spec = header + "\n" + "\n".join(body)
    project_lines = ",\n    ".join(f"{{ name: {js(p['name'])}, use: {{ ...devices[{js(p['device'])}] }} }}" for p in projects)
    snapshot_template = (f"  snapshotPathTemplate: join(process.env.STLC_BASELINE_ROOT || 'baselines', {js(baseline_key or 'none')}, '{{projectName}}', '{{arg}}{{ext}}'),\n"
                         "  updateSnapshots: 'none',\n")
    config = f"""// Generated Playwright config for an STLC suite.
import {{ devices }} from '@playwright/test';
import {{ join }} from 'node:path';

export default {{
{snapshot_template}  projects: [
    {project_lines}
  ],
  testDir: '.',
  testMatch: 'stlc.spec.mjs',
  fullyParallel: false,
  workers: 1,
  retries: 1,
  timeout: {int(timeout_ms) * 3},
  expect: {{ timeout: {min(int(timeout_ms), 5000)} }},
  outputDir: 'test-output',
  reporter: [['json', {{ outputFile: 'results.json' }}]],
  use: {{ headless: true, screenshot: 'only-on-failure', trace: 'retain-on-failure',
          navigationTimeout: {int(timeout_ms)}, actionTimeout: {int(timeout_ms)} }},
}};
"""
    return spec, config


def write_suite(suite_dir: Path, test_cases: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    suite_dir.mkdir(parents=True, exist_ok=True)
    spec, config = render_suite(test_cases, policy["allowed_origins"], policy.get("allowed_dependency_origins", []),
                                int(policy.get("timeout_ms", 10000)), policy.get("matrix"), policy.get("baseline_key"))
    (suite_dir / "stlc.spec.mjs").write_text(spec, encoding="utf-8")
    (suite_dir / "playwright.config.mjs").write_text(config, encoding="utf-8")
    manifest = {
        "schema_version": "1.0", "runner": "playwright", "runner_version": json.loads((ROOT / "node_modules/@playwright/test/package.json").read_text())["version"],
        "spec": "stlc.spec.mjs", "config": "playwright.config.mjs",
        "checksums": {name: hashlib.sha256((suite_dir / name).read_bytes()).hexdigest() for name in ("stlc.spec.mjs", "playwright.config.mjs")},
        "cases": [c["id"] for c in test_cases["cases"]],
        "command": f"node {PW_CLI} test -c playwright.config.mjs",
        "retries": 1, "isolation": "fresh browser context per test (Playwright default)",
        "projects": projects_for(policy.get("matrix")), "baseline_key": policy.get("baseline_key"),
    }
    (suite_dir / "test-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def verify_checksums(suite_dir: Path) -> list[str]:
    manifest = json.loads((suite_dir / "test-manifest.json").read_text())
    return [name for name, digest in manifest["checksums"].items()
            if hashlib.sha256((suite_dir / name).read_bytes()).hexdigest() != digest]


def _walk(suites, out):
    for suite in suites or []:
        for spec in suite.get("specs", []):
            out.append(spec)
        _walk(suite.get("suites"), out)
    return out


def validate_suite(suite_dir: Path, expected_ids: list[str]) -> dict[str, Any]:
    tampered = verify_checksums(suite_dir)
    if tampered:
        return {"valid": False, "errors": [f"checksum mismatch: {tampered}"]}
    proc = subprocess.run(["node", str(PW_CLI), "test", "-c", "playwright.config.mjs", "--list", "--reporter=json"],
                          cwd=suite_dir, capture_output=True, text=True, timeout=120, env=_env())
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"valid": False, "errors": [f"playwright --list failed (exit {proc.returncode}): {(proc.stderr or proc.stdout)[-800:]}"]}
    listed = [s["title"].split(" ", 1)[0] for s in _walk(report.get("suites"), [])]
    projects = sorted({t.get("projectName") for s in _walk(report.get("suites"), []) for t in s.get("tests", [])})
    errors = [e.get("message", str(e))[:500] for e in report.get("errors", [])]
    missing = sorted(set(expected_ids) - set(listed))
    if missing:
        errors.append(f"cases missing from suite: {missing[:20]}")
    return {"valid": not errors, "errors": errors, "listed": len(listed), "projects": projects}


def _env() -> dict[str, str]:
    from .baselines import BASELINES_DIR
    return {**os.environ, "STLC_BASELINE_ROOT": str(BASELINES_DIR)}


def execute_suite(suite_dir: Path, run_id: str, timeout_s: int = 1800, select: list[str] | None = None) -> dict[str, Any]:
    if verify_checksums(suite_dir):
        raise RuntimeError("suite files changed after validation; refusing to execute")
    results_path = suite_dir / "results.json"
    results_path.unlink(missing_ok=True)
    args = ["node", str(PW_CLI), "test", "-c", "playwright.config.mjs"]
    if select:  # targeted regression: run only the selected case IDs of the same checksummed suite
        # Playwright greps the whole title path ("<project> <file> <title>"); case IDs start the title and end with a space.
        args += ["--grep", "(^|\\s)(" + "|".join(sorted(select)) + ")\\s"]
    proc = subprocess.run(args, cwd=suite_dir, capture_output=True, text=True, timeout=timeout_s, env=_env())
    if not results_path.is_file():
        return {"schema_version": "1.0", "run_id": run_id, "status": "blocked", "cases": [],
                "error": f"runner produced no results (exit {proc.returncode}): {proc.stderr[-800:]}"}
    report = json.loads(results_path.read_text())
    cases = []
    for spec in _walk(report.get("suites"), []):
        case_id = spec["title"].split(" ", 1)[0]
        for test in spec.get("tests", []):
            attempts = []
            evidence = []
            for r in test.get("results", []):
                err = (r.get("error") or {}).get("message") or ""
                attempts.append({"status": r.get("status"), "duration_ms": r.get("duration"), "error": _strip_ansi(err)[:1500]})
                for att in r.get("attachments", []):
                    p = Path(att.get("path") or "").resolve()
                    if att.get("path") and p.is_relative_to(suite_dir.resolve().parent):
                        evidence.append(str(p.relative_to(suite_dir.resolve().parent)))  # relative to the run directory
            outcome = test.get("status")
            status = {"expected": "passed", "unexpected": "failed", "flaky": "flaky", "skipped": "skipped"}.get(outcome, "blocked")
            if status == "failed" and all(_is_environment_error(a["error"]) for a in attempts if a["status"] != "passed"):
                status = "blocked"
            notes = test.get("annotations", []) + [a for r in test.get("results", []) for a in r.get("annotations", [])]
            skip_reason = next((a.get("description") for a in notes if a.get("type") == "skip"), None)
            entry = {"case_id": case_id, "project": test.get("projectName") or "default", "status": status, "attempts": attempts,
                     "evidence": evidence, "duration_ms": sum(a["duration_ms"] or 0 for a in attempts)}
            if status == "skipped":
                entry["skip_reason"] = skip_reason
            cases.append(entry)
    stats = report.get("stats", {})
    return {"schema_version": "1.0", "run_id": run_id, "status": "completed", "runner_exit_code": proc.returncode,
            "started_at": stats.get("startTime"), "duration_ms": stats.get("duration"), "cases": cases}


def _strip_ansi(s: str) -> str:
    import re
    return re.sub(r"\x1b\[[0-9;]*m", "", s)


def _is_environment_error(message: str) -> bool:
    if "expect(" in message:  # an assertion ran and failed: that is a test outcome, not an environment problem
        return False
    return any(token in message for token in ("net::ERR_", "ECONNREFUSED", "Target page, context or browser has been closed",
                                              "browserType.launch", "page.goto: Timeout", "route.fulfill", "Fetch response has been disposed"))
