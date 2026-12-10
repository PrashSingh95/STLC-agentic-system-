#!/usr/bin/env python3
"""STLC website workflow CLI: URL -> policy -> exploration -> website map -> test design -> generated Playwright
suite -> validation -> real-browser execution -> defects -> deterministic quality gate -> report.

  python3 scripts/stlc_workflow.py start --url http://localhost:3000/ --allow-origin http://localhost:3000
  python3 scripts/stlc_workflow.py status RUN_ID
  python3 scripts/stlc_workflow.py report RUN_ID
  python3 scripts/stlc_workflow.py cancel RUN_ID      (takes effect at the next stage boundary)
  python3 scripts/stlc_workflow.py resume RUN_ID      (re-runs only stages that are not completed)
  python3 scripts/stlc_workflow.py list
  python3 scripts/stlc_workflow.py regress BASE_RUN_ID   (re-run the same suite; report new failures, fixes, site changes)
  python3 scripts/stlc_workflow.py approve-baseline RUN_ID [--name store.png] [--project chromium]
  python3 scripts/stlc_workflow.py baselines --origin http://localhost:3000
  python3 scripts/stlc_workflow.py export-run RUN_ID --out .stlc/base-run   (portable bundle for an app repo / CI)
  python3 scripts/stlc_workflow.py import-run .stlc/base-run
  python3 scripts/stlc_workflow.py ci --event pull_request --sha SHA --pr 42 --url URL --allow-origin ORIGIN [--base-bundle DIR]

Exit codes (start/resume): 0 quality gate pass, 1 gate fail, 2 inconclusive/blocked/cancelled, 3 workflow error.
"""
import argparse
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline import baselines  # noqa: E402
from pipeline import ci as ci_mod  # noqa: E402
from pipeline.workflow import RUNS_DIR, Workflow  # noqa: E402


def _client_factory(enabled: bool):
    if not enabled:
        return None

    def make():
        import anthropic
        return anthropic.Anthropic()
    return make


def _exit_code(state):
    if state["status"] == "failed":
        return 3
    if state["status"] != "completed":
        return 2
    return {"pass": 0, "fail": 1}.get(state.get("quality_gate"), 2)


def _summary(wf):
    st = wf.state
    out = {"run_id": st["run_id"], "status": st["status"], "quality_gate": st.get("quality_gate"),
           "stages": {k: v["status"] + (f" ({v['error'][:120]})" if v.get("error") else "") for k, v in st["stages"].items()},
           "run_dir": str(wf.dir)}
    report = wf.dir / "test-report.json"
    if report.exists():
        r = json.loads(report.read_text())
        out["tests"] = {k: r.get("tests", {}).get(k) for k in ("designed", "executed", "passed", "failed", "flaky", "blocked")}
        out["defects"] = r.get("defects")
        out["report"] = str(wf.dir / "test-report.md")
    return out


def _open(run_id, agents=False):
    path = RUNS_DIR / run_id
    if not (path / "run-state.json").exists():
        sys.exit(f"unknown run: {run_id}")
    return Workflow(path, agent_client_factory=_client_factory(agents))


def cmd_start(a):
    origins = []
    for o in a.allow_origin:
        p = urlparse(o)
        if p.scheme not in ("http", "https") or not p.netloc or p.path not in ("", "/"):
            sys.exit(f"--allow-origin must be scheme://host[:port], got {o}")
        origins.append(f"{p.scheme}://{p.netloc}")
    request = {"url": a.url, "allowed_origins": origins, "allowed_dependency_origins": a.allow_dependency_origin or [],
               "max_pages": a.max_pages, "max_depth": a.max_depth, "max_actions": a.max_actions, "timeout_ms": a.timeout_ms,
               "budget_ms": a.budget_minutes * 60_000, "search_queries": a.search_query or [], "agents": a.agents,
               "trigger": a.trigger, "browsers": [b.strip() for b in a.browsers.split(",") if b.strip()],
               "devices": a.device or [], "visual": a.visual, "visual_threshold": a.visual_threshold}
    if a.fail_on:
        request["gate"] = {"fail_on_confirmed_severities": _severities(a.fail_on)}
    if a.expectations:
        request["expectations"] = str(Path(a.expectations).resolve())
    for key in ("commit", "build", "app_version", "parent_sdlc_run_id", "run_id"):
        if getattr(a, key):
            request[key] = getattr(a, key)
    wf = Workflow.create(request, agent_client_factory=_client_factory(a.agents))
    print(json.dumps({"run_id": wf.state["run_id"], "run_dir": str(wf.dir)}), flush=True)
    wf.run()
    print(json.dumps(_summary(wf), indent=2))
    return _exit_code(wf.state)


def cmd_resume(a):
    wf = _open(a.run_id, agents=json.loads((RUNS_DIR / a.run_id / "request.json").read_text()).get("agents", False))
    (wf.dir / "CANCEL").unlink(missing_ok=True)
    if a.from_stage:
        wf.reset_from(a.from_stage)
    wf.run()
    print(json.dumps(_summary(wf), indent=2))
    return _exit_code(wf.state)


def cmd_regress(a):
    base = _open(a.base_run_id)
    if base.state["stages"]["execute"]["status"] != "completed":
        sys.exit("base run has no completed execution to compare against")
    request = {k: v for k, v in base.request.items() if k not in ("run_id", "agents")}
    request.update({"regression_of": a.base_run_id, "trigger": a.trigger, "agents": False})
    if a.run_id:
        request["run_id"] = a.run_id
    wf = Workflow.create(request)
    print(json.dumps({"run_id": wf.state["run_id"], "regression_of": a.base_run_id}), flush=True)
    wf.run()
    out = _summary(wf)
    report = wf.dir / "test-report.json"
    if report.exists():
        reg = json.loads(report.read_text()).get("regression") or {}
        out["regression"] = {k: len(v) if isinstance(v, list) else v for k, v in reg.items() if k != "site_changes"}
    print(json.dumps(out, indent=2))
    return _exit_code(wf.state)


def cmd_approve(a):
    wf = _open(a.run_id)
    proposed = baselines.proposed(wf.dir)
    if not proposed:
        sys.exit("this run proposed no visual baselines (start it with --visual)")
    origin = "{0.scheme}://{0.netloc}".format(urlparse(wf.request["url"]))
    approved = baselines.approve(wf.dir, origin, names=a.name, projects=a.project, approver=a.approver, note=a.note or "")
    print(json.dumps({"origin": origin, "approved": approved, "store": str(baselines.store_dir(origin))}, indent=2))
    return 0 if approved else 2


def cmd_baselines(a):
    p = urlparse(a.origin)
    origin = f"{p.scheme}://{p.netloc}"
    log = baselines.store_dir(origin) / "approvals.json"
    print(json.dumps({"origin": origin, "baselines": baselines.available(origin),
                      "approvals": json.loads(log.read_text()) if log.exists() else []}, indent=2))
    return 0


def _severities(text):
    allowed = ["critical", "high", "medium", "low", "info"]
    values = [s.strip() for s in text.split(",") if s.strip()]
    bad = [s for s in values if s not in allowed]
    if bad:
        sys.exit(f"--fail-on accepts {','.join(allowed)}; got {bad}")
    return values


def cmd_export(a):
    wf = _open(a.run_id)
    print(json.dumps(ci_mod.export_run(wf.dir, Path(a.out)), indent=2))
    return 0


def cmd_import(a):
    run_id = ci_mod.import_run(Path(a.bundle))
    print(json.dumps({"run_id": run_id, "run_dir": str(RUNS_DIR / run_id)}))
    return 0


def cmd_ci(a):
    origins = [f"{urlparse(o).scheme}://{urlparse(o).netloc}" for o in a.allow_origin or []]
    request = {"url": a.url, "allowed_origins": origins, "allowed_dependency_origins": a.allow_dependency_origin or [],
               "max_pages": a.max_pages, "timeout_ms": a.timeout_ms, "budget_ms": a.budget_minutes * 60_000,
               "browsers": [b.strip() for b in a.browsers.split(",") if b.strip()], "devices": a.device or [],
               "visual": a.visual, "agents": False}
    if a.expectations:
        request["expectations"] = str(Path(a.expectations).resolve())
    if a.fail_on:
        request["gate"] = {"fail_on_confirmed_severities": _severities(a.fail_on)}
    if a.run_id:
        request["run_id"] = a.run_id
    try:  # input problems are workflow errors (exit 3), never confused with a failing quality gate (exit 1)
        changed = None
        if a.changed_files:
            changed = [l.strip() for l in Path(a.changed_files).read_text().splitlines() if l.strip()]
        impact = json.loads(Path(a.impact_map).read_text()) if a.impact_map else None
        for label, value in (("--base-bundle", a.base_bundle), ("--expectations", a.expectations)):
            if value and not Path(value).exists():
                raise FileNotFoundError(f"{label} not found: {value}")
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"status": "error", "error": f"invalid CI input: {exc}"}))
        return 3
    event = {"event": a.event, "repo": a.repo, "pr": a.pr, "sha": a.sha, "ref": a.ref, "url": a.url,
             "browsers": request["browsers"], "devices": request["devices"], "visual": a.visual, "fail_on": a.fail_on}
    try:
        result = ci_mod.handle_event(event, request, base_bundle=Path(a.base_bundle) if a.base_bundle else None,
                                     changed_files=changed, impact_map=impact)
    except ValueError as exc:
        print(json.dumps({"status": "error", "error": str(exc)}))
        return 3
    run_dir = RUNS_DIR / result["run_id"]
    summary = ci_mod.ci_summary(run_dir, result)
    (run_dir / "ci-summary.md").write_text(summary, encoding="utf-8")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(summary)
    out = {k: result[k] for k in ("run_id", "event_key", "deduplicated", "superseded")}
    out.update(status=result["state"]["status"], quality_gate=result["state"].get("quality_gate"), run_dir=str(run_dir))
    print(json.dumps(out, indent=2))
    code = _exit_code(result["state"])
    if result["state"]["status"] in ("pending", "running"):
        code = 2  # duplicate of an event that is still running
    return code


def cmd_status(a):
    print(json.dumps(_summary(_open(a.run_id)), indent=2))
    return 0


def cmd_report(a):
    wf = _open(a.run_id)
    md = wf.dir / "test-report.md"
    if md.exists():
        print(md.read_text())
    elif (wf.dir / "test-report.json").exists():
        print((wf.dir / "test-report.json").read_text())
    else:
        print(f"no report yet; status: {wf.state['status']}")
        return 2
    return 0


def cmd_cancel(a):
    wf = _open(a.run_id)
    wf.cancel()
    print(json.dumps({"run_id": a.run_id, "cancel_requested": True, "status": wf.state["status"]}))
    return 0


def cmd_list(_a):
    for d in sorted(RUNS_DIR.glob("*/run-state.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:30]:
        st = json.loads(d.read_text())
        req = json.loads((d.parent / "request.json").read_text())
        print(f"{st['run_id']}  {st['status']:<10} gate={st.get('quality_gate') or '-':<12} {req.get('url')}  {st['updated_at'][:19]}")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("start", help="Start a website run")
    s.add_argument("--url", required=True)
    s.add_argument("--allow-origin", action="append", required=True, help="Authorized origin (repeatable)")
    s.add_argument("--allow-dependency-origin", action="append", help="Third-party origin allowed for GET subresources (CDN, fonts)")
    s.add_argument("--expectations", help="Independent expectations JSON (requirement oracle)")
    s.add_argument("--search-query", action="append", help="Approved read-only search query (repeatable, max 3)")
    s.add_argument("--max-pages", type=int, default=30)
    s.add_argument("--max-depth", type=int, default=4)
    s.add_argument("--max-actions", type=int, default=150)
    s.add_argument("--timeout-ms", type=int, default=10000)
    s.add_argument("--budget-minutes", type=int, default=10)
    s.add_argument("--agents", action="store_true", help="Enable agent stages (Claude API; billed)")
    s.add_argument("--browsers", default="chromium", help="Comma list of chromium,firefox,webkit (first is primary)")
    s.add_argument("--device", action="append", help="Playwright device profile to emulate, e.g. 'iPhone 13' (repeatable)")
    s.add_argument("--visual", action="store_true", help="Add visual checks against approved baselines (proposes them if none)")
    s.add_argument("--visual-threshold", type=float, default=0.001, help="Max differing pixel ratio for visual checks")
    s.add_argument("--fail-on", help="Confirmed-defect severities that fail the gate (default critical,high)")
    s.add_argument("--trigger", default="manual", choices=["manual", "pull_request", "commit", "schedule", "release", "defect_fix"])
    for key in ("commit", "build", "app-version", "parent-sdlc-run-id", "run-id"):
        s.add_argument(f"--{key}")
    for name in ("status", "report", "cancel", "resume"):
        p = sub.add_parser(name)
        p.add_argument("run_id")
        if name == "resume":
            p.add_argument("--from", dest="from_stage", help="Recompute this stage and all later ones (e.g. analyze)")
    sub.add_parser("list")
    r = sub.add_parser("regress", help="Re-run a stored suite against the current site and compare with its base run")
    r.add_argument("base_run_id")
    r.add_argument("--trigger", default="schedule", choices=["manual", "pull_request", "commit", "schedule", "release", "defect_fix"])
    r.add_argument("--run-id")
    ap = sub.add_parser("approve-baseline", help="Approve proposed visual screenshots from a run (explicit human step)")
    ap.add_argument("run_id")
    ap.add_argument("--name", action="append", help="Only this snapshot (repeatable), e.g. store.png")
    ap.add_argument("--project", action="append", help="Only this browser project (repeatable)")
    ap.add_argument("--approver")
    ap.add_argument("--note")
    b = sub.add_parser("baselines", help="List approved baselines and the approval log for an origin")
    b.add_argument("--origin", required=True)
    ex = sub.add_parser("export-run", help="Export a completed run as a portable, checksummed bundle")
    ex.add_argument("run_id")
    ex.add_argument("--out", required=True)
    im = sub.add_parser("import-run", help="Import a run bundle (verifies checksums)")
    im.add_argument("bundle")
    c = sub.add_parser("ci", help="Handle a CI event: dedupe, supersede, run or regress, write job summary")
    c.add_argument("--event", required=True, choices=["pull_request", "push", "schedule", "manual"])
    c.add_argument("--url", required=True)
    c.add_argument("--allow-origin", action="append", required=True)
    c.add_argument("--allow-dependency-origin", action="append")
    c.add_argument("--sha")
    c.add_argument("--pr")
    c.add_argument("--ref")
    c.add_argument("--repo")
    c.add_argument("--base-bundle", help="Bundle from export-run: replay its suite as a regression instead of a full run")
    c.add_argument("--changed-files", help="File listing changed paths (one per line) for targeted regression")
    c.add_argument("--impact-map", help="JSON mapping file globs to route prefixes")
    c.add_argument("--expectations")
    c.add_argument("--browsers", default="chromium")
    c.add_argument("--device", action="append")
    c.add_argument("--visual", action="store_true")
    c.add_argument("--fail-on")
    c.add_argument("--max-pages", type=int, default=30)
    c.add_argument("--timeout-ms", type=int, default=10000)
    c.add_argument("--budget-minutes", type=int, default=10)
    c.add_argument("--run-id")
    a = parser.parse_args()
    return {"start": cmd_start, "resume": cmd_resume, "status": cmd_status, "report": cmd_report, "cancel": cmd_cancel,
            "list": cmd_list, "regress": cmd_regress, "approve-baseline": cmd_approve, "baselines": cmd_baselines,
            "export-run": cmd_export, "import-run": cmd_import, "ci": cmd_ci}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
